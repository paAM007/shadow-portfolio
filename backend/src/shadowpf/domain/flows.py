"""Investor flows: mirroring the real fund's subscriptions and redemptions into a shadow portfolio.

Flows are copied as a share of the real fund's AUM by default. A participant whose portfolio has
grown faster than the real fund then receives proportionally larger flows, and one who has fallen
behind is not hit with outsized redemptions. ``absolute`` mode copies rupee amounts instead.

Units are issued and cancelled at the day's NAV (the 3 pm cut-off is assumed met, as funds are
realised the same day). Redemption proceeds are paid out on T+2 working days, the industry
practice under SEBI's three-working-day limit. Exit load is retained in the scheme.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum

from .money import ZERO, D, rupees, safe_div, units


class FlowMode(StrEnum):
    PERCENT_OF_AUM = "percent_of_aum"
    ABSOLUTE = "absolute"


@dataclass(frozen=True)
class RealFundDay:
    """One day of the real scheme, as supplied by the AMC (CSV upload or back-office feed)."""

    on: date
    aum: Decimal  # net assets before today's flows, all plans, ₹
    sip: Decimal = ZERO
    lumpsum: Decimal = ZERO
    switch_in: Decimal = ZERO
    redemptions: Decimal = ZERO  # gross redemption value, before exit load
    switch_out: Decimal = ZERO
    exit_load_share: Decimal = ZERO  # share of redemptions that attract exit load
    nav: dict[str, Decimal] = field(default_factory=dict)  # published NAV per plan
    plan_share_of_flows: dict[str, Decimal] = field(default_factory=dict)  # eg {"direct": 0.55}
    prenotified: bool = False

    @property
    def gross_inflow(self) -> Decimal:
        return self.sip + self.lumpsum + self.switch_in

    @property
    def gross_outflow(self) -> Decimal:
        return self.redemptions + self.switch_out


@dataclass(frozen=True)
class PlanFlow:
    plan: str
    subscriptions: Decimal
    redemptions: Decimal
    exit_load: Decimal
    units_issued: Decimal
    units_redeemed: Decimal

    @property
    def payout(self) -> Decimal:
        return self.redemptions - self.exit_load


@dataclass(frozen=True)
class FlowParams:
    mode: FlowMode = FlowMode.PERCENT_OF_AUM
    exit_load_rate: Decimal = D("0.01")  # 1% if redeemed within 12 months, typical for flexi cap
    default_plan_share: dict[str, Decimal] = field(default_factory=lambda: {"direct": D("0.5"), "regular": D("0.5")})
    redemption_settlement_days: int = 2


def scale_factor(mode: FlowMode, shadow_net_assets: Decimal, real_aum: Decimal) -> Decimal:
    if mode is FlowMode.ABSOLUTE:
        return D(1)
    return safe_div(shadow_net_assets, real_aum, D(1))


def plan_flows(
    real: RealFundDay,
    shadow_net_assets: Decimal,
    navs: dict[str, Decimal],
    params: FlowParams,
) -> list[PlanFlow]:
    """Split the scaled flows across plans and compute units at each plan's NAV."""
    k = scale_factor(params.mode, shadow_net_assets, real.aum)
    inflow = real.gross_inflow * k
    outflow = real.gross_outflow * k
    shares = real.plan_share_of_flows or params.default_plan_share
    total_share = sum(shares.values(), ZERO) or D(1)
    out: list[PlanFlow] = []
    for plan, nav_value in navs.items():
        share = shares.get(plan, ZERO) / total_share
        sub = rupees(inflow * share)
        red = rupees(outflow * share)
        load = rupees(red * real.exit_load_share * params.exit_load_rate)
        u_in = units(safe_div(sub, nav_value))
        u_out = units(safe_div(red, nav_value))
        out.append(PlanFlow(plan, sub, red, load, u_in, u_out))
    return out
