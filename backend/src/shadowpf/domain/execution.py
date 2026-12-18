"""Execution simulator: turns orders into realistic fills.

Paper trading flatters people unless execution is honest. The rules here:

* **No look-ahead.** An order fills at the close (or VWAP) of its trade date, which is always a
  session whose price the participant had not seen when placing the order.
* **Volume cap.** At most ``participation`` (default 20%) of the day's traded volume can be
  filled; the rest rolls to the next session until the order expires.
* **Market impact.** Exchange-traded fills pay a square-root impact,
  ``impact = eta * daily_vol * sqrt(quantity / ADV)``, capped at ``max_impact``. This is the
  standard Almgren-style model used by institutional transaction cost analysis.
* **Dealer spread.** OTC debt and money market trades pay half the bid-ask spread.
* **Explicit charges.** Brokerage, STT, exchange and SEBI fees, stamp duty and GST (``costs.py``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_DOWN, Decimal

from .costs import CostSchedule, Side
from .fixed_income import accrued_interest
from .instruments import COUPON_BEARING, EXCHANGE_TRADED_CASH, FIXED_INCOME, AssetClass, Instrument
from .market import Bar, MarketData
from .money import HUNDRED, ZERO, D
from .orders import Fill, Order, OrderStatus

SETTLEMENT_DAYS: dict[AssetClass, int] = {
    AssetClass.EQUITY: 1,
    AssetClass.REIT: 1,
    AssetClass.INVIT: 1,
    AssetClass.OVERSEAS_EQUITY: 2,
    AssetClass.GSEC: 1,
    AssetClass.SDL: 1,
    AssetClass.CORPORATE_BOND: 1,
    AssetClass.TBILL: 0,
    AssetClass.CP: 0,
    AssetClass.CD: 0,
    AssetClass.TREPS: 0,
    AssetClass.INDEX_FUTURE: 1,
    AssetClass.STOCK_FUTURE: 1,
    AssetClass.INDEX_OPTION: 1,
    AssetClass.STOCK_OPTION: 1,
}


@dataclass(frozen=True)
class ExecutionParams:
    participation: Decimal = D("0.20")
    impact_eta: float = 0.5
    max_impact: float = 0.05
    adv_window: int = 20
    use_vwap: bool = False
    settlement_days: dict[AssetClass, int] = field(default_factory=lambda: dict(SETTLEMENT_DAYS))


def round_to_lot(quantity: Decimal, lot: int) -> Decimal:
    if lot <= 1:
        return quantity.to_integral_value(rounding=ROUND_DOWN)
    return (quantity / lot).to_integral_value(rounding=ROUND_DOWN) * lot


def unit_value(inst: Instrument, price: Decimal, fx: Decimal) -> Decimal:
    """INR value of one unit of quantity at ``price`` (bonds and money market are quoted per 100)."""
    if inst.asset_class is AssetClass.TREPS:
        return D(1)
    if inst.asset_class in FIXED_INCOME:
        return price / HUNDRED
    return price * fx


def estimate_impact(inst: Instrument, qty: Decimal, market: MarketData, on: date, p: ExecutionParams) -> float:
    if inst.asset_class not in EXCHANGE_TRADED_CASH and inst.asset_class not in {
        AssetClass.STOCK_FUTURE,
        AssetClass.INDEX_FUTURE,
    }:
        return 0.0
    adv = market.average_daily_volume(inst.id, on, p.adv_window)
    if adv <= 0:
        return p.max_impact
    sigma = market.daily_volatility(inst.id, on, p.adv_window)
    return min(p.max_impact, p.impact_eta * sigma * math.sqrt(float(abs(qty) / adv)))


@dataclass
class FillAttempt:
    fill: Fill | None
    note: str = ""


def try_fill(
    order: Order,
    inst: Instrument,
    market: MarketData,
    costs: CostSchedule,
    on: date,
    params: ExecutionParams,
    max_sell_quantity: Decimal | None = None,
) -> FillAttempt:
    """Attempt to fill (part of) ``order`` on session ``on``. Does not mutate the order or state."""
    bar = market.bar(inst.id, on)
    if inst.asset_class is AssetClass.TREPS:
        bar = Bar(close=HUNDRED)
    if bar is None:
        return FillAttempt(None, "no trade in this instrument today")
    ref = bar.vwap if (params.use_vwap and bar.vwap) else bar.close
    fx = market.fx_rate(inst.currency, on)
    uv_ref = unit_value(inst, ref, fx)
    if uv_ref <= 0:
        return FillAttempt(None, "invalid reference price")

    if order.limit_price is not None:
        if order.side is Side.BUY and ref > order.limit_price:
            return FillAttempt(None, "reference price above limit")
        if order.side is Side.SELL and ref < order.limit_price:
            return FillAttempt(None, "reference price below limit")

    lot = max(1, inst.lot_size)
    if order.quantity is not None:
        want = order.remaining_quantity or ZERO
    else:
        want = round_to_lot((order.remaining_amount or ZERO) / uv_ref, lot)
    if order.side is Side.SELL and max_sell_quantity is not None:
        want = min(want, max_sell_quantity)
    want = round_to_lot(want, lot) if inst.asset_class is not AssetClass.TREPS else want

    capped = False
    if bar.volume > 0 and (inst.asset_class in EXCHANGE_TRADED_CASH or inst.is_derivative):
        cap = round_to_lot(bar.volume * params.participation, lot)
        if want > cap:
            want, capped = cap, True
    if want <= 0:
        return FillAttempt(None, "volume cap leaves nothing to fill today" if capped else "nothing to fill")

    sign = 1 if order.side is Side.BUY else -1
    rates = costs.for_instrument(inst)
    impact = estimate_impact(inst, want, market, on, params)
    if inst.asset_class in FIXED_INCOME:
        price = ref * (1 + sign * rates.half_spread)
    else:
        price = ref * (1 + sign * D(repr(impact)))
    gross = want * unit_value(inst, price, fx)
    accrued = accrued_interest(inst, want, on) if inst.asset_class in COUPON_BEARING else ZERO
    charges = costs.charges(inst, order.side, gross)
    t_plus = params.settlement_days.get(inst.asset_class, 1)
    settle = market.next_trading_day(on, t_plus) if t_plus > 0 else on
    impact_bps = (
        D(repr(round(impact * 10000, 2))) if inst.asset_class not in FIXED_INCOME else rates.half_spread * 10000
    )
    return FillAttempt(
        Fill(
            order_id=order.id,
            instrument_id=inst.id,
            trade_date=on,
            settle_date=settle,
            side=order.side,
            quantity=want,
            reference_price=ref,
            price=price,
            fx=fx,
            gross_value=gross,
            accrued_interest=accrued,
            costs=charges,
            impact_bps=impact_bps,
            capped_by_volume=capped,
            journal_id=order.journal_id,
        )
    )


def register_fill(order: Order, fill: Fill, lot_size: int = 1) -> None:
    order.filled_quantity += fill.quantity
    order.filled_amount += fill.gross_value
    if order.quantity is not None:
        done = order.filled_quantity >= order.quantity
    else:
        # A value order is done when what is left cannot buy one more lot at today's price.
        per_lot = fill.gross_value / fill.quantity * max(1, lot_size) if fill.quantity else ZERO
        done = (order.remaining_amount or ZERO) < per_lot
    order.status = OrderStatus.FILLED if done else OrderStatus.PARTIALLY_FILLED
