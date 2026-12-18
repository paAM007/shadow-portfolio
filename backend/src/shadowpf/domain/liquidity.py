"""Liquidity: liquid assets, the settlement ladder, margin, and the AMFI-style redemption stress test."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from .instruments import (
    EXCHANGE_TRADED_CASH,
    FUTURES,
    OPTIONS,
    AssetClass,
    Bucket,
)
from .market import MarketData
from .money import ZERO, D, safe_div
from .portfolio import PortfolioState
from .valuation import Valuation

#: Days needed to sell a full position in OTC instruments, by asset class. Conservative and
#: configurable per programme; exchange-traded positions use volume instead.
DEFAULT_OTC_DAYS: dict[AssetClass, int] = {
    AssetClass.TREPS: 0,
    AssetClass.TBILL: 1,
    AssetClass.GSEC: 1,
    AssetClass.SDL: 2,
    AssetClass.CD: 2,
    AssetClass.CP: 3,
    AssetClass.CORPORATE_BOND: 5,
}


@dataclass(frozen=True)
class LiquidityParams:
    participation: Decimal = D("0.20")  # share of average daily volume a fund can trade
    adv_window: int = 63  # about three months of sessions, as in AMFI's stress test
    futures_margin: Decimal = D("0.12")  # initial + exposure margin on futures notional
    short_option_margin: Decimal = D("0.15")
    otc_days: dict[AssetClass, int] | None = None

    def days_for(self, ac: AssetClass) -> int:
        return (self.otc_days or DEFAULT_OTC_DAYS).get(ac, 5)


def liquid_assets(val: Valuation) -> Decimal:
    """Cash plus money market instruments (TREPS, T-bills, CP, CD), less payables net of receivables."""
    mm = sum((p.total_value for p in val.positions if p.instrument.bucket is Bucket.MONEY_MARKET), ZERO)
    b = val.build_up
    net_settlements = (
        b.receivable_sales
        + b.receivable_income
        + b.receivable_subscriptions
        - b.payable_purchases
        - b.payable_redemptions
    )
    return b.cash + mm + min(net_settlements, ZERO)


def margin_required(val: Valuation, params: LiquidityParams) -> Decimal:
    total = ZERO
    for p in val.positions:
        ac = p.instrument.asset_class
        if ac in FUTURES:
            total += abs(p.exposure) * params.futures_margin
        elif ac in OPTIONS and p.quantity < 0:
            total += abs(p.exposure) * params.short_option_margin
    return total


def _daily_capacity(market: MarketData, inst_id: str, on: date, params: LiquidityParams) -> Decimal:
    return market.average_daily_volume(inst_id, on, params.adv_window, inclusive=True) * params.participation


def days_to_liquidate(val: Valuation, market: MarketData, params: LiquidityParams) -> dict[str, Decimal]:
    """Sessions needed to exit each non-derivative position in full."""
    out: dict[str, Decimal] = {}
    for p in val.positions:
        ac = p.instrument.asset_class
        if ac in FUTURES or ac in OPTIONS:
            continue
        if ac in EXCHANGE_TRADED_CASH:
            cap = _daily_capacity(market, p.instrument.id, val.on, params)
            out[p.instrument.id] = safe_div(abs(p.quantity), cap, D(999))
        else:
            out[p.instrument.id] = D(params.days_for(ac))
    return out


def sellable_within(val: Valuation, market: MarketData, days: int, params: LiquidityParams) -> Decimal:
    """Share of net assets that could be turned into cash within ``days`` sessions (cash included)."""
    dtl = days_to_liquidate(val, market, params)
    sellable = val.build_up.cash
    for p in val.positions:
        d = dtl.get(p.instrument.id)
        if d is None:
            continue
        frac = D(1) if d <= days else safe_div(D(days), d)
        sellable += p.total_value * frac
    return safe_div(sellable, val.net_assets)


@dataclass(frozen=True)
class StressResult:
    days_25: Decimal
    days_50: Decimal
    excluded_weight: Decimal  # share of equity value excluded as the least liquid tail


def amfi_stress_test(val: Valuation, market: MarketData, params: LiquidityParams) -> StressResult:
    """Days to sell 25% and 50% of the equity book pro rata, at ``participation`` of 3-month ADV.

    Mirrors the AMFI methodology published monthly by small and mid cap funds: the least liquid
    holdings making up 20% of the equity portfolio are excluded, then each remaining holding is
    sold pro rata and the slowest one sets the answer.
    """
    eq = [p for p in val.positions if p.instrument.asset_class is AssetClass.EQUITY and p.quantity > 0]
    total = sum((p.market_value for p in eq), ZERO)
    if total == ZERO:
        return StressResult(ZERO, ZERO, ZERO)
    dtl = days_to_liquidate(val, market, params)
    eq.sort(key=lambda p: dtl[p.instrument.id], reverse=True)  # least liquid first
    excluded = ZERO
    kept = []
    for p in eq:
        if excluded + p.market_value <= total * D("0.20"):
            excluded += p.market_value
        else:
            kept.append(p)
    worst = max((dtl[p.instrument.id] for p in kept), default=ZERO)
    return StressResult(days_25=worst * D("0.25"), days_50=worst * D("0.50"), excluded_weight=excluded / total)


@dataclass(frozen=True)
class LadderRow:
    day: date
    opening: Decimal
    unit_flows: Decimal
    trade_settlement: Decimal
    income_and_maturities: Decimal
    closing: Decimal


def settlement_ladder(state: PortfolioState, val: Valuation, market: MarketData, days: int = 4) -> list[LadderRow]:
    """Projected liquid assets for today and the next ``days - 1`` sessions from known settlements."""
    from .portfolio import SettlementKind as K

    mm = sum((p.total_value for p in val.positions if p.instrument.bucket is Bucket.MONEY_MARKET), ZERO)
    opening = state.cash + mm
    rows: list[LadderRow] = []
    day = val.on
    for i in range(days):
        if i > 0:
            day = market.next_trading_day(day)
        due = [s for s in state.settlements if (s.due <= day if i == 0 else s.due == day)]
        flows = sum((s.amount for s in due if s.kind in {K.REDEMPTION, K.SUBSCRIPTION}), ZERO)
        trades = sum((s.amount for s in due if s.kind in {K.PURCHASE, K.SALE}), ZERO)
        income = sum((s.amount for s in due if s.kind in {K.DIVIDEND, K.DISTRIBUTION, K.COUPON, K.MATURITY}), ZERO)
        closing = opening + flows + trades + income
        rows.append(LadderRow(day, opening, flows, trades, income, closing))
        opening = closing
    return rows
