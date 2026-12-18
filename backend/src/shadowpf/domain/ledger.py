"""Book-keeping: how fills, income, maturities and derivatives move positions and cash.

Positions use the average-cost method with signed quantities, so the same code handles long
cash positions, written options and futures. Bond cost is kept on a clean basis; accrued interest
bought or sold is a separate cash flow, matching fund accounting.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from .costs import Side
from .fixed_income import coupon_amount, coupon_dates
from .instruments import (
    COUPON_BEARING,
    DISCOUNTED,
    FUTURES,
    OPTIONS,
    AssetClass,
    Instrument,
    OptionType,
)
from .market import CorporateActionType, MarketData
from .money import ZERO, rupees
from .orders import Fill
from .portfolio import PortfolioState, Position, Settlement, SettlementKind


@dataclass(frozen=True)
class LedgerEvent:
    """Something that happened to the book, for the activity feed and the audit log."""

    on: date
    kind: str
    instrument_id: str | None
    amount: Decimal
    text: str


def _adjust_position(
    state: PortfolioState, inst: Instrument, dq: Decimal, unit_price_inr: Decimal, on: date, fill: Fill | None
) -> Decimal:
    """Apply a signed quantity change at ``unit_price_inr``; returns realised P&L (before costs)."""
    pos = state.positions.get(inst.id)
    if pos is None:
        pos = Position(instrument_id=inst.id, quantity=ZERO, cost=ZERO, opened=on)
        state.positions[inst.id] = pos
    realised = ZERO
    q = pos.quantity
    if q == ZERO or (q > 0) == (dq > 0):
        pos.cost += dq * unit_price_inr
        pos.quantity = q + dq
        if q == ZERO:
            pos.opened = on
    else:
        closing = dq if abs(dq) <= abs(q) else -q
        avg = pos.average_cost
        realised = -closing * (unit_price_inr - avg)
        pos.cost += closing * avg
        pos.quantity = q + closing
        rest = dq - closing
        if rest != ZERO:  # position flips sign: open the remainder fresh
            pos.cost = rest * unit_price_inr
            pos.quantity = rest
            pos.opened = on
    if fill is not None and fill.journal_id and fill.journal_id not in pos.journal_ids:
        pos.journal_ids.append(fill.journal_id)
    if pos.quantity == ZERO:
        del state.positions[inst.id]
    return realised


def apply_fill(state: PortfolioState, inst: Instrument, fill: Fill) -> list[LedgerEvent]:
    sign = 1 if fill.side is Side.BUY else -1
    dq = fill.quantity * sign
    charges = fill.costs.total
    state.counters.trading_costs += charges
    events: list[LedgerEvent] = []

    if inst.asset_class in FUTURES:
        pos = state.positions.get(inst.id)
        if pos is not None and pos.mtm_price is not None:
            # settle the existing position's MTM up to the fill price, so the whole position carries
            # one reference price afterwards
            mtm = pos.quantity * (fill.price - pos.mtm_price) * fill.fx
            state.cash += rupees(mtm)
            state.counters.realised_pnl += rupees(mtm)
        realised = _adjust_position(state, inst, dq, ZERO, fill.trade_date, fill)
        state.counters.realised_pnl += realised
        pos = state.positions.get(inst.id)
        if pos is not None:
            pos.mtm_price = fill.price
        # futures carry no premium; only charges are paid (on T+1)
        state.settlements.append(Settlement(fill.settle_date, -charges, SettlementKind.PURCHASE, fill.order_id))
        return events

    unit_inr = fill.gross_value / fill.quantity
    realised = _adjust_position(state, inst, dq, unit_inr, fill.trade_date, fill)
    state.counters.realised_pnl += realised - (charges if fill.side is Side.SELL else ZERO)
    if fill.side is Side.BUY:
        pos = state.positions.get(inst.id)
        if pos is not None and pos.quantity > 0 and inst.asset_class not in OPTIONS:
            pos.cost += charges  # charges on purchases are capitalised into book cost
        outflow = fill.gross_value + fill.accrued_interest + charges
        _book_cash(state, fill, -rupees(outflow), SettlementKind.PURCHASE)
        if inst.asset_class is not AssetClass.TREPS:
            state.counters.purchases += fill.gross_value
    else:
        inflow = fill.gross_value + fill.accrued_interest - charges
        _book_cash(state, fill, rupees(inflow), SettlementKind.SALE)
        if inst.asset_class is not AssetClass.TREPS:
            state.counters.sales += fill.gross_value
    return events


def _book_cash(state: PortfolioState, fill: Fill, amount: Decimal, kind: SettlementKind) -> None:
    if fill.settle_date <= fill.trade_date:
        state.cash += amount
    else:
        state.settlements.append(Settlement(fill.settle_date, amount, kind, fill.order_id))


def settle_due(state: PortfolioState, on: date) -> list[LedgerEvent]:
    events: list[LedgerEvent] = []
    keep: list[Settlement] = []
    for s in state.settlements:
        if s.due <= on:
            state.cash += s.amount
            events.append(LedgerEvent(on, f"settled_{s.kind.value}", None, s.amount, f"{s.kind.value} settled"))
        else:
            keep.append(s)
    state.settlements = keep
    return events


def apply_corporate_actions(state: PortfolioState, market: MarketData, on: date) -> list[LedgerEvent]:
    events: list[LedgerEvent] = []
    for ca in market.actions_on(on):
        pos = state.positions.get(ca.instrument_id)
        if pos is None or pos.quantity <= 0:
            continue
        inst = market.instruments[ca.instrument_id]
        if ca.kind in {CorporateActionType.DIVIDEND, CorporateActionType.DISTRIBUTION}:
            amount = rupees(pos.quantity * ca.value * market.fx_rate(inst.currency, on))
            kind = SettlementKind.DIVIDEND if ca.kind is CorporateActionType.DIVIDEND else SettlementKind.DISTRIBUTION
            pay = ca.pay_date or market.next_trading_day(on, 5)
            state.settlements.append(Settlement(pay, amount, kind, ca.instrument_id))
            state.counters.income += amount
            events.append(
                LedgerEvent(on, kind.value, inst.id, amount, f"{inst.name}: {ca.kind.value} ₹{ca.value}/unit")
            )
        elif ca.kind is CorporateActionType.SPLIT:
            pos.quantity *= ca.value
            events.append(LedgerEvent(on, "split", inst.id, ZERO, f"{inst.name}: split 1:{ca.value}"))
        elif ca.kind is CorporateActionType.BONUS:
            pos.quantity += (pos.quantity * ca.value).to_integral_value()
            events.append(LedgerEvent(on, "bonus", inst.id, ZERO, f"{inst.name}: bonus {ca.value}:1"))
    return events


def apply_fixed_income_cashflows(
    state: PortfolioState, market: MarketData, prev: date | None, on: date
) -> list[LedgerEvent]:
    """Coupons and redemptions falling in (prev, on]. Paid in cash on the NAV day they fall in."""
    events: list[LedgerEvent] = []
    for inst_id in list(state.positions):
        pos = state.positions[inst_id]
        inst = market.instruments[inst_id]
        if inst.asset_class in COUPON_BEARING:
            for cd in coupon_dates(inst, until=on):
                if (prev is None or cd > prev) and cd <= on:
                    amt = rupees(coupon_amount(inst, pos.quantity, cd))
                    state.cash += amt
                    state.counters.income += amt
                    events.append(LedgerEvent(on, "coupon", inst_id, amt, f"{inst.name}: coupon"))
        if (
            inst.maturity is not None
            and inst.maturity <= on
            and (prev is None or inst.maturity > prev)
            and (inst.asset_class in COUPON_BEARING or inst.asset_class in DISCOUNTED)
        ):
            face = pos.quantity
            state.cash += rupees(face)
            realised = face - pos.cost
            state.counters.realised_pnl += realised
            if inst.asset_class in DISCOUNTED:
                state.counters.income += realised
            del state.positions[inst_id]
            events.append(LedgerEvent(on, "maturity", inst_id, rupees(face), f"{inst.name}: matured"))
    return events


def accrue_treps(
    state: PortfolioState, market: MarketData, prev: date | None, on: date, default_rate: Decimal
) -> list[LedgerEvent]:
    """TREPS rolls overnight; interest for the calendar days since the last NAV is added to principal."""
    if prev is None:
        return []
    days = (on - prev).days
    events = []
    for inst_id, pos in state.positions.items():
        inst = market.instruments[inst_id]
        if inst.asset_class is not AssetClass.TREPS or pos.quantity <= 0:
            continue
        level = market.index_level("TREPS_RATE", prev)
        rate = level / 100 if level is not None else default_rate
        interest = rupees(pos.quantity * rate * days / 365)
        pos.quantity += interest
        pos.cost += interest
        state.counters.income += interest
        events.append(LedgerEvent(on, "treps_interest", inst_id, interest, "TREPS interest"))
    return events


def mark_futures(state: PortfolioState, market: MarketData, on: date) -> list[LedgerEvent]:
    """Daily futures settlement: variation margin moves cash to the settlement price."""
    events = []
    for inst_id, pos in state.positions.items():
        inst = market.instruments[inst_id]
        if inst.asset_class not in FUTURES:
            continue
        px = market.price(inst_id, on)
        if px is None or pos.mtm_price is None:
            continue
        mtm = rupees(pos.quantity * (px - pos.mtm_price) * market.fx_rate(inst.currency, on))
        state.cash += mtm
        state.counters.realised_pnl += mtm
        pos.mtm_price = px
        if mtm:
            events.append(LedgerEvent(on, "futures_mtm", inst_id, mtm, f"{inst.name}: daily MTM"))
    return events


def expire_derivatives(state: PortfolioState, market: MarketData, on: date) -> list[LedgerEvent]:
    """Expire futures and options whose expiry is on or before ``on``.

    Futures close at the final settlement price (already marked). Index options settle in cash at
    intrinsic value. Stock options in India settle physically: an in-the-money written call
    delivers shares at the strike.
    """
    events: list[LedgerEvent] = []
    for inst_id in list(state.positions):
        pos = state.positions[inst_id]
        inst = market.instruments[inst_id]
        if not inst.is_derivative or inst.expiry is None or inst.expiry > on:
            continue
        if inst.asset_class in FUTURES:
            del state.positions[inst_id]
            events.append(LedgerEvent(on, "expiry", inst_id, ZERO, f"{inst.name}: expired"))
            continue
        underlying_px = _underlying_price(inst, market, on)
        strike = inst.strike or ZERO
        intrinsic = (
            max(underlying_px - strike, ZERO)
            if inst.option_type is OptionType.CALL
            else max(strike - underlying_px, ZERO)
        )
        if inst.asset_class is AssetClass.STOCK_OPTION and intrinsic > 0 and inst.underlying in market.instruments:
            # physical settlement: deliver / take delivery of the underlying at the strike
            under = market.instruments[inst.underlying]
            dq = pos.quantity if inst.option_type is OptionType.CALL else -pos.quantity
            state.counters.realised_pnl += _adjust_position(state, under, dq, strike, on, None)
            state.settlements.append(
                Settlement(
                    market.next_trading_day(on),
                    rupees(-dq * strike),
                    SettlementKind.SALE if dq < 0 else SettlementKind.PURCHASE,
                    inst_id,
                )
            )
            settlement_value = ZERO
            text = f"{inst.name}: exercised, {abs(dq)} shares of {under.name} at ₹{strike}"
        else:
            settlement_value = rupees(pos.quantity * intrinsic)
            state.cash += settlement_value
            text = f"{inst.name}: expired, settled at intrinsic ₹{intrinsic}"
        state.counters.realised_pnl += settlement_value - pos.cost
        del state.positions[inst_id]
        events.append(LedgerEvent(on, "expiry", inst_id, ZERO, text))
    return events


def _underlying_price(inst: Instrument, market: MarketData, on: date) -> Decimal:
    if inst.underlying is None:
        return ZERO
    if inst.underlying in market.instruments:
        return market.price(inst.underlying, on) or ZERO
    return market.index_level(inst.underlying, on) or ZERO
