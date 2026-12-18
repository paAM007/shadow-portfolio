"""Valuation: from positions and prices to net assets and NAV.

Net assets are struck the way a fund accountant does it::

      investments at market value (clean value for bonds, premium value for options)
    + interest accrued on bonds
    + cash at bank
    + receivables (sales, dividends declared, coupons due, subscriptions)
    - payables (purchases, redemptions)
    - expenses accrued but not yet paid
    + unsettled futures mark-to-market (zero after the daily settlement)
    = net assets

``NavBuildUp`` keeps each line so the UI can show exactly how the NAV was arrived at.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from .fixed_income import accrued_interest
from .instruments import (
    COUPON_BEARING,
    FIXED_INCOME,
    FUTURES,
    OPTIONS,
    AssetClass,
    Bucket,
    DerivativePurpose,
    Instrument,
)
from .market import Bar, MarketData
from .money import HUNDRED, ZERO, safe_div
from .portfolio import PortfolioState, SettlementKind


class MissingPriceError(LookupError):
    pass


@dataclass(frozen=True, slots=True)
class PositionValue:
    instrument: Instrument
    quantity: Decimal
    price: Decimal  # in instrument currency
    fx: Decimal
    market_value: Decimal  # INR, contributes to net assets (clean value for bonds)
    accrued: Decimal  # INR, accrued interest for coupon bonds
    exposure: Decimal  # INR; equals market value + accrued for cash instruments, notional for derivatives
    unrealised: Decimal  # INR, market value + accrued - book cost (or MTM for futures)
    purpose: DerivativePurpose | None
    price_date: date

    @property
    def total_value(self) -> Decimal:
        return self.market_value + self.accrued


@dataclass(frozen=True, slots=True)
class NavBuildUp:
    investments: Decimal
    accrued_interest: Decimal
    cash: Decimal
    receivable_sales: Decimal
    receivable_income: Decimal
    receivable_subscriptions: Decimal
    payable_purchases: Decimal
    payable_redemptions: Decimal
    accrued_expenses: Decimal
    futures_mtm: Decimal

    @property
    def net_assets(self) -> Decimal:
        return (
            self.investments
            + self.accrued_interest
            + self.cash
            + self.receivable_sales
            + self.receivable_income
            + self.receivable_subscriptions
            - self.payable_purchases
            - self.payable_redemptions
            - self.accrued_expenses
            + self.futures_mtm
        )


@dataclass(frozen=True)
class Valuation:
    on: date
    positions: list[PositionValue]
    build_up: NavBuildUp
    stale_prices: list[str] = field(default_factory=list)  # instruments valued on an older price

    @property
    def net_assets(self) -> Decimal:
        return self.build_up.net_assets

    def weight(self, value: Decimal) -> Decimal:
        return safe_div(value, self.net_assets)

    def by_id(self) -> dict[str, PositionValue]:
        return {p.instrument.id: p for p in self.positions}

    def bucket_values(self) -> dict[Bucket, Decimal]:
        """Value by asset-mix bucket. Derivatives are shown at signed notional; cash is the residual."""
        out: dict[Bucket, Decimal] = {b: ZERO for b in Bucket}
        for p in self.positions:
            b = p.instrument.bucket
            out[b] += p.exposure if b is Bucket.DERIVATIVES else p.total_value
        invested = sum((v for b, v in out.items() if b is not Bucket.DERIVATIVES), ZERO)
        out[Bucket.CASH] = self.net_assets - invested
        return out


def value_position(
    inst: Instrument,
    quantity: Decimal,
    cost: Decimal,
    mtm_price: Decimal | None,
    purpose: DerivativePurpose | None,
    market: MarketData,
    on: date,
) -> PositionValue:
    lb = market.last_bar(inst.id, on)
    if lb is None:
        if inst.asset_class is AssetClass.TREPS:
            lb = (on, Bar(close=HUNDRED))
        else:
            raise MissingPriceError(f"no price for {inst.id} ({inst.name}) on or before {on}")
    price_date, bar = lb
    price = bar.close
    fx = market.fx_rate(inst.currency, on)
    accrued = ZERO
    if inst.asset_class is AssetClass.TREPS:
        mv = quantity
        exposure = mv
        unreal = ZERO
    elif inst.asset_class in FIXED_INCOME:
        mv = quantity * price / HUNDRED
        if inst.asset_class in COUPON_BEARING:
            accrued = accrued_interest(inst, quantity, on)
        exposure = mv + accrued
        unreal = mv - cost  # bond cost is kept clean; accrued interest is income, not price gain
    elif inst.asset_class in FUTURES:
        mv = ZERO
        exposure = quantity * price * fx
        ref = mtm_price if mtm_price is not None else price
        unreal = quantity * (price - ref) * fx  # unsettled MTM since last daily settlement
    elif inst.asset_class in OPTIONS:
        mv = quantity * price * fx
        exposure = quantity * (inst.strike or price) * fx  # notional at strike for limit checks
        unreal = mv - cost
    else:
        mv = quantity * price * fx
        exposure = mv
        unreal = mv - cost
    return PositionValue(
        instrument=inst,
        quantity=quantity,
        price=price,
        fx=fx,
        market_value=mv,
        accrued=accrued,
        exposure=exposure,
        unrealised=unreal,
        purpose=purpose,
        price_date=price_date,
    )


def value_portfolio(state: PortfolioState, market: MarketData, on: date) -> Valuation:
    positions: list[PositionValue] = []
    stale: list[str] = []
    futures_mtm = ZERO
    for pos in state.positions.values():
        if pos.quantity == ZERO:
            continue
        inst = market.instruments[pos.instrument_id]
        pv = value_position(inst, pos.quantity, pos.cost, pos.mtm_price, pos.purpose, market, on)
        if pv.price_date < on and inst.asset_class is not AssetClass.TREPS:
            stale.append(inst.id)
        if inst.asset_class in FUTURES:
            futures_mtm += pv.unrealised
        positions.append(pv)

    investments = sum((p.market_value for p in positions), ZERO)
    accrued = sum((p.accrued for p in positions), ZERO)
    build_up = NavBuildUp(
        investments=investments,
        accrued_interest=accrued,
        cash=state.cash,
        receivable_sales=state.receivables_of(SettlementKind.SALE, SettlementKind.MATURITY),
        receivable_income=state.receivables_of(
            SettlementKind.DIVIDEND, SettlementKind.DISTRIBUTION, SettlementKind.COUPON
        ),
        receivable_subscriptions=state.receivables_of(SettlementKind.SUBSCRIPTION),
        payable_purchases=state.payables_of(SettlementKind.PURCHASE),
        payable_redemptions=state.payables_of(SettlementKind.REDEMPTION),
        accrued_expenses=state.accrued_expenses,
        futures_mtm=futures_mtm,
    )
    positions.sort(key=lambda p: -abs(p.exposure))
    return Valuation(on=on, positions=positions, build_up=build_up, stale_prices=stale)
