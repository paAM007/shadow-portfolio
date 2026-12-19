"""The daily cycle and the pre-trade check: the heart of the platform.

``run_day`` takes yesterday's state and produces today's, in the order a fund's back office works:

1. settle trades, redemptions and income that fall due today
2. pay last month's accrued expenses on the first NAV day of a new month
3. corporate actions going ex today, coupons and maturities, TREPS interest
4. fill participants' orders at today's close (volume caps, impact, charges)
5. daily futures mark-to-market, then expire derivatives
6. value the book, accrue each plan's TER, strike each plan's NAV
7. issue and cancel units for the real fund's (scaled) flows
8. check every investment limit and record passive breaches

``check_order`` runs the same valuation and limits on a hypothetical post-trade book, so the
order ticket can show exactly what the order would do before it is placed.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from .costs import CostBreakdown, CostSchedule, Side
from .execution import ExecutionParams, estimate_impact, register_fill, round_to_lot, try_fill, unit_value
from .expenses import accrual_days, daily_expense
from .fixed_income import accrued_interest
from .flows import FlowParams, PlanFlow, RealFundDay, plan_flows
from .instruments import (
    FUTURES,
    OPTIONS,
    AssetClass,
    DerivativePurpose,
    Instrument,
    OptionType,
)
from .ledger import (
    LedgerEvent,
    accrue_treps,
    apply_corporate_actions,
    apply_fill,
    apply_fixed_income_cashflows,
    expire_derivatives,
    mark_futures,
    settle_due,
)
from .liquidity import LiquidityParams, liquid_assets
from .market import MarketData
from .money import CRORE, ZERO, D, nav, rupees, safe_div, units
from .orders import Fill, Order, OrderStatus
from .portfolio import PlanState, PortfolioState, Position, Settlement, SettlementKind
from .rules import EvalContext, PreTradeCheck, RulePack, RuleResult, Status, pre_trade
from .valuation import Valuation, value_portfolio


@dataclass(frozen=True)
class PlanConfig:
    name: str  # "direct" / "regular"
    ter: Decimal  # annual total expense ratio, fraction


@dataclass(frozen=True)
class SchemeConfig:
    """Everything that defines how a shadow portfolio behaves. Loaded from the scheme YAML."""

    scheme_id: str
    name: str
    category: str
    benchmark: str  # index key in MarketData.indices, eg "NIFTY500_TRI"
    plans: tuple[PlanConfig, ...]
    rule_pack: RulePack
    costs: CostSchedule = field(default_factory=CostSchedule)
    execution: ExecutionParams = field(default_factory=ExecutionParams)
    liquidity: LiquidityParams = field(default_factory=LiquidityParams)
    flows: FlowParams = field(default_factory=FlowParams)
    treps_default_rate: Decimal = D("0.065")
    amc: Mapping[str, Any] = field(default_factory=dict)
    primary_plan: str = "direct"
    #: Treasury sweep: idle bank cash above what tomorrow's settlements need is lent in TREPS overnight
    #: (and pulled back when needed), as a fund's dealing desk does. Not an investment decision, so no journal.
    cash_sweep: bool = True
    cash_buffer: Decimal = D("0.0025")  # share of net assets kept at the bank
    treps_id: str = "TREPS"

    def plan(self, name: str) -> PlanConfig:
        for p in self.plans:
            if p.name == name:
                return p
        raise KeyError(name)


# ---------------------------------------------------------------------------------------------
# inception


def inception_state(
    config: SchemeConfig,
    market: MarketData,
    start: date,
    net_assets: Decimal,
    plan_split: Mapping[str, Decimal],
    plan_navs: Mapping[str, Decimal],
    holdings: Mapping[str, Decimal] | None = None,
) -> PortfolioState:
    """A new shadow portfolio on ``start``.

    ``holdings`` (instrument id -> quantity, already scaled to ``net_assets``) copies the real
    fund's book on day one, so results measure only decisions taken after the start. Whatever
    the holdings do not cover is held as cash. Units are issued at the real plans' NAVs so the
    shadow NAV starts exactly where the real fund's does.
    """
    state = PortfolioState(as_of=start, cash=net_assets)
    for inst_id, qty in (holdings or {}).items():
        inst = market.instruments[inst_id]
        price = market.price(inst_id, start)
        if price is None:
            raise ValueError(f"no starting price for {inst_id}")
        value = qty * unit_value(inst, price, market.fx_rate(inst.currency, start))
        value += accrued_interest(inst, qty, start) if inst.is_fixed_income else ZERO
        state.cash -= value
        state.positions[inst_id] = Position(
            instrument_id=inst_id,
            quantity=qty,
            cost=value - (accrued_interest(inst, qty, start) if inst.is_fixed_income else ZERO),
            opened=start,
            mtm_price=price if inst.asset_class in FUTURES else None,
        )
    if state.cash < ZERO:
        raise ValueError("starting holdings are worth more than the starting net assets")
    total_split = sum(plan_split.values(), ZERO)
    actual_na = value_portfolio(state, market, start).net_assets
    for p in config.plans:
        share = plan_split.get(p.name, ZERO) / total_split
        na_p = actual_na * share
        nav_p = plan_navs[p.name]
        state.plans[p.name] = PlanState(name=p.name, units=units(na_p / nav_p), net_assets=na_p, ter=p.ter, nav=nav_p)
    state.last_expense_payment = start
    return state


# ---------------------------------------------------------------------------------------------
# daily cycle


@dataclass
class DayResult:
    state: PortfolioState
    valuation: Valuation  # after flows
    navs: dict[str, Decimal]
    plan_flows: list[PlanFlow]
    fills: list[Fill]
    events: list[LedgerEvent]
    rule_results: list[RuleResult]
    expense_accrued: Decimal
    order_updates: list[Order]


def run_day(
    config: SchemeConfig,
    state: PortfolioState,
    market: MarketData,
    on: date,
    orders: Iterable[Order],
    real: RealFundDay | None,
) -> DayResult:
    if on <= state.as_of:
        raise ValueError(f"cannot run {on}: the portfolio is already valued at {state.as_of}")
    prev = state.as_of
    s = state.copy()
    s.as_of = on
    events: list[LedgerEvent] = []

    # 1. settlements due
    events += settle_due(s, on)

    # 2. pay accrued expenses monthly
    if s.last_expense_payment is None or (on.year, on.month) != (
        s.last_expense_payment.year,
        s.last_expense_payment.month,
    ):
        if s.accrued_expenses > 0:
            paid = rupees(s.accrued_expenses)
            s.cash -= paid
            events.append(LedgerEvent(on, "expenses_paid", None, -paid, "Monthly expenses paid"))
            s.accrued_expenses -= paid
        s.last_expense_payment = on

    # 3. income and corporate events
    events += apply_corporate_actions(s, market, on)
    events += apply_fixed_income_cashflows(s, market, prev, on)
    events += accrue_treps(s, market, prev, on, config.treps_default_rate)

    # 4. fills
    fills: list[Fill] = []
    updated: list[Order] = []
    for order in sorted(orders, key=lambda o: (o.trade_date, o.id)):
        if not order.is_active or order.trade_date > on:
            continue
        inst = market.instruments[order.instrument_id]
        held = s.quantity(inst.id)
        max_sell = None
        if order.side is Side.SELL and inst.asset_class not in FUTURES | OPTIONS:
            max_sell = max(held, ZERO)  # mutual funds cannot short-sell securities
        attempt = try_fill(order, inst, market, config.costs, on, config.execution, max_sell)
        order.sessions_tried += 1
        if attempt.fill is not None:
            fill = attempt.fill
            events += apply_fill(s, inst, fill)
            if inst.is_derivative and order.purpose is not None and inst.id in s.positions:
                s.positions[inst.id].purpose = order.purpose
            register_fill(order, fill, inst.lot_size)
            fills.append(fill)
        if order.is_active and order.sessions_tried >= order.valid_sessions:
            order.status = OrderStatus.EXPIRED
            order.reason = attempt.note or "unfilled remainder expired"
        updated.append(order)

    # 5. derivatives
    events += mark_futures(s, market, on)
    events += expire_derivatives(s, market, on)

    # 6. NAV: value, accrue expenses per plan, strike NAV
    val = value_portfolio(s, market, on)
    gross = val.net_assets
    prev_total = s.plan_net_assets
    days = accrual_days(prev, on)
    expense_total = ZERO
    navs: dict[str, Decimal] = {}
    for p in s.plans.values():
        share = safe_div(p.net_assets, prev_total, D(1) / D(len(s.plans)))
        pre = gross * share
        exp = rupees(daily_expense(pre, p.ter, days)) if prev is not None else ZERO
        expense_total += exp
        p.net_assets = pre - exp
        p.nav = nav(safe_div(p.net_assets, p.units))
        navs[p.name] = p.nav
    s.accrued_expenses += expense_total
    s.counters.expenses += expense_total

    # 7. flows
    pflows: list[PlanFlow] = []
    if real is not None and (real.gross_inflow > 0 or real.gross_outflow > 0):
        pflows = plan_flows(real, s.plan_net_assets, navs, config.flows)
        redemption_due = market.next_trading_day(on, config.flows.redemption_settlement_days)
        for f in pflows:
            plan = s.plans[f.plan]
            u_out = min(f.units_redeemed, plan.units)
            red = f.redemptions if u_out == f.units_redeemed else rupees(u_out * plan.nav)
            load = f.exit_load if u_out == f.units_redeemed else rupees(red * safe_div(f.exit_load, f.redemptions))
            plan.units += f.units_issued - u_out
            plan.net_assets += f.subscriptions - (red - load)
            s.cash += f.subscriptions
            if red > 0:
                s.settlements.append(Settlement(redemption_due, -(red - load), SettlementKind.REDEMPTION, f.plan))
            s.counters.exit_loads += load
        events.append(
            LedgerEvent(
                on,
                "unit_flows",
                None,
                sum((f.subscriptions - f.payout for f in pflows), ZERO),
                "Unit subscriptions and redemptions",
            )
        )
    if config.cash_sweep and config.treps_id in market.instruments:
        events += _sweep(config, s, market, on)
    val = value_portfolio(s, market, on)
    _reconcile_plans(s, val)

    # 8. limits
    ctx = EvalContext(val=val, market=market, liquidity=config.liquidity, amc=config.amc)
    results = config.rule_pack.evaluate(ctx)
    return DayResult(
        state=s,
        valuation=val,
        navs=navs,
        plan_flows=pflows,
        fills=fills,
        events=events,
        rule_results=results,
        expense_accrued=expense_total,
        order_updates=updated,
    )


def _sweep(config: SchemeConfig, s: PortfolioState, market: MarketData, on: date) -> list[LedgerEvent]:
    nxt = market.next_trading_day(on)
    due_soon = -sum((x.amount for x in s.settlements if x.due <= nxt and x.amount < 0), ZERO)
    target = due_soon + s.plan_net_assets * config.cash_buffer
    excess = rupees(s.cash - target)
    pos = s.positions.get(config.treps_id)
    if excess > 0:
        if pos is None:
            pos = Position(instrument_id=config.treps_id, quantity=ZERO, cost=ZERO, opened=on)
            s.positions[config.treps_id] = pos
        pos.quantity += excess
        pos.cost += excess
        s.cash -= excess
        return [LedgerEvent(on, "treps_sweep", config.treps_id, excess, "Idle cash lent in TREPS")]
    if excess < 0 and pos is not None and pos.quantity > 0:
        pull = min(-excess, pos.quantity)
        pos.quantity -= pull
        pos.cost -= pull
        s.cash += pull
        if pos.quantity == ZERO:
            del s.positions[config.treps_id]
        return [LedgerEvent(on, "treps_sweep", config.treps_id, -pull, "TREPS withdrawn for settlements")]
    return []


def _reconcile_plans(s: PortfolioState, val: Valuation) -> None:
    """Keep plan net assets summing exactly to the pool (rounding residue goes pro rata)."""
    diff = val.net_assets - s.plan_net_assets
    if diff == ZERO or not s.plans:
        return
    total = s.plan_net_assets
    for p in s.plans.values():
        p.net_assets += diff * safe_div(p.net_assets, total, D(1) / D(len(s.plans)))


# ---------------------------------------------------------------------------------------------
# pre-trade


class OrderRejected(ValueError):
    pass


@dataclass(frozen=True)
class ImpactLine:
    label: str
    before: Decimal
    after: Decimal


@dataclass(frozen=True)
class OrderCheck:
    order: Order
    instrument: Instrument
    estimated_quantity: Decimal
    estimated_price: Decimal
    estimated_value: Decimal
    estimated_costs: CostBreakdown
    estimated_impact_bps: Decimal
    days_of_volume: Decimal  # order size / ADV
    checks: list[PreTradeCheck]
    impact: list[ImpactLine]
    problems: list[str]  # structural problems: shorting, borrowing, ineligible instrument

    @property
    def blocked(self) -> bool:
        return bool(self.problems) or any(c.blocks for c in self.checks)

    @property
    def needs_override(self) -> list[PreTradeCheck]:
        return [c for c in self.checks if c.needs_override]

    @property
    def warnings(self) -> list[PreTradeCheck]:
        return [c for c in self.checks if c.after.status is Status.WARN and not c.blocks]


def validate_shape(order: Order, inst: Instrument, state: PortfolioState, config: SchemeConfig) -> list[str]:
    """Rules about *what* a mutual fund may trade, independent of limits."""
    problems: list[str] = []
    held = state.quantity(inst.id)
    if not inst.listed and inst.asset_class not in {
        AssetClass.CP,
        AssetClass.CD,
        AssetClass.TBILL,
        AssetClass.TREPS,
        AssetClass.GSEC,
        AssetClass.SDL,
    }:
        problems.append("Unlisted securities are not permitted for this scheme.")
    if inst.asset_class in FUTURES:
        if order.side is Side.SELL and held <= 0 and order.purpose is not DerivativePurpose.HEDGE:
            problems.append("Short futures are only allowed as a hedge. Mark the order as a hedge.")
        if order.side is Side.BUY and held >= 0 and order.purpose is DerivativePurpose.HEDGE:
            problems.append("A long futures position cannot be a hedge for a long-only book.")
    elif inst.asset_class in OPTIONS:
        if order.side is Side.SELL and held <= 0:
            if inst.option_type is not OptionType.CALL or order.purpose is not DerivativePurpose.COVERED_CALL:
                problems.append("Mutual funds may only write options as covered calls.")
            elif inst.asset_class is not AssetClass.STOCK_OPTION:
                problems.append("Covered calls must be written on stocks held, not on an index.")
        if order.side is Side.BUY and held >= 0 and order.purpose is DerivativePurpose.EXPOSURE:
            problems.append("Options may be bought only to hedge (protective puts) or to close a written call.")
    elif order.side is Side.SELL:
        if held <= 0:
            problems.append("You do not hold this security; mutual funds cannot short-sell.")
        elif order.quantity is not None and order.quantity > held:
            problems.append(f"You hold {_count(held)}; you cannot sell {_count(order.quantity)}.")
    if inst.expiry is not None and inst.expiry < state.as_of:
        problems.append("This contract has expired.")
    if inst.maturity is not None and inst.maturity <= state.as_of:
        problems.append("This security has matured.")
    return problems


def _count(q: Decimal) -> str:
    """A whole count in the Indian grouping used on screen: 10,88,38,000."""
    n = int(q)
    s = str(abs(n))
    head, tail = s[:-3], s[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ("-" if n < 0 else "") + ",".join([*groups, tail])


def _crore(value: Decimal) -> str:
    return f"₹{value / CRORE:,.2f} Cr"


def check_order(
    config: SchemeConfig,
    state: PortfolioState,
    market: MarketData,
    order: Order,
    as_of: date,
    *,
    reserved_cash: Decimal = ZERO,
    committed_sell: Decimal = ZERO,
) -> OrderCheck:
    """Estimate the fill at the latest price and run every limit before and after.

    ``reserved_cash`` is cash already earmarked by working buy orders and ``committed_sell`` the units
    already in working sell orders for this instrument, so two orders cannot spend the same rupee or
    sell the same share.
    """
    inst = market.instruments[order.instrument_id]
    problems = validate_shape(order, inst, state, config)
    if inst.asset_class is AssetClass.STOCK_OPTION and order.purpose is DerivativePurpose.COVERED_CALL:
        under = market.instruments.get(inst.underlying or "")
        if under is None or config.benchmark not in under.indices:
            problems.append("Covered calls are allowed only on stocks in the scheme's benchmark index.")

    lb = market.last_bar(inst.id, as_of)
    price = lb[1].close if lb else (D(100) if inst.asset_class is AssetClass.TREPS else None)
    if price is None:
        raise OrderRejected(f"No price available for {inst.name}.")
    fx = market.fx_rate(inst.currency, as_of)
    uv = unit_value(inst, price, fx)
    if order.quantity is not None:
        qty = order.quantity
    elif inst.asset_class is AssetClass.TREPS:
        qty = order.amount or ZERO
    else:
        qty = round_to_lot((order.amount or ZERO) / uv, max(1, inst.lot_size))
    if qty <= 0:
        problems.append("The amount is too small to buy one lot at the latest price.")
    if order.side is Side.SELL and not inst.is_derivative:
        held = state.quantity(inst.id)
        free = max(held - committed_sell, ZERO)
        if held > 0 and qty > free and not any("cannot sell" in p for p in problems):
            if committed_sell > 0:
                problems.append(
                    f"You hold {_count(held)}, and {_count(min(committed_sell, held))} are already in open sell "
                    f"orders. You can sell at most {_count(free)} more (about {_crore(free * uv)})."
                )
            else:
                problems.append(f"You hold {_count(held)} (about {_crore(held * uv)}); you cannot sell {_count(qty)}.")
        qty_for_impact = min(qty, max(held, ZERO))
    else:
        qty_for_impact = qty
    gross = qty * uv
    costs = config.costs.charges(inst, order.side, gross)
    adv = market.average_daily_volume(inst.id, market.next_trading_day(as_of), config.execution.adv_window)
    impact = estimate_impact(inst, qty, market, market.next_trading_day(as_of), config.execution)

    before_val = value_portfolio(state, market, as_of)
    after_state = state.copy()
    hypo_gross = qty_for_impact * uv
    hypo_costs = costs if qty_for_impact == qty else config.costs.charges(inst, order.side, hypo_gross)
    if qty_for_impact > 0:
        hypo = Order(
            id="__check__",
            instrument_id=inst.id,
            side=order.side,
            trade_date=as_of,
            quantity=qty_for_impact,
            purpose=order.purpose,
        )
        fill = Fill(
            order_id=hypo.id,
            instrument_id=inst.id,
            trade_date=as_of,
            settle_date=as_of,
            side=order.side,
            quantity=qty_for_impact,
            reference_price=price,
            price=price,
            fx=fx,
            gross_value=hypo_gross,
            accrued_interest=ZERO,
            costs=hypo_costs,
            impact_bps=ZERO,
        )
        apply_fill(after_state, inst, fill)
        if inst.is_derivative and inst.id in after_state.positions:
            after_state.positions[inst.id].purpose = order.purpose
    after_val = value_portfolio(after_state, market, as_of)

    # No borrowing to buy securities: cash after all known settlements must stay positive.
    if order.side is Side.BUY and not inst.is_derivative:
        # TREPS is lent overnight and comes back the next morning, so it counts as available cash.
        future_cash = (
            after_state.cash
            + after_state.quantity(config.treps_id)
            + sum((x.amount for x in after_state.settlements), ZERO)
            - reserved_cash
        )
        if future_cash < ZERO:
            problems.append(
                f"Not enough cash: this order would leave the scheme {_crore(-future_cash)} short once open "
                "orders and settlements are counted. Sell something or redeem money market holdings first."
            )

    ctx_b = EvalContext(before_val, market, config.liquidity, config.amc)
    ctx_a = EvalContext(after_val, market, config.liquidity, config.amc)
    checks = pre_trade(config.rule_pack, ctx_b, ctx_a)

    def weight(v: Valuation, iid: str) -> Decimal:
        pv = v.by_id().get(iid)
        return safe_div(pv.exposure if pv else ZERO, v.net_assets)

    buckets_b, buckets_a = before_val.bucket_values(), after_val.bucket_values()
    impact_lines = [ImpactLine(f"{inst.name} weight", weight(before_val, inst.id), weight(after_val, inst.id))]
    impact_lines.append(
        ImpactLine(
            inst.bucket.value.replace("_", " ").capitalize(),
            safe_div(buckets_b[inst.bucket], before_val.net_assets),
            safe_div(buckets_a[inst.bucket], after_val.net_assets),
        )
    )
    impact_lines.append(
        ImpactLine(
            "Liquid assets (cash and money market)",
            safe_div(liquid_assets(before_val), before_val.net_assets),
            safe_div(liquid_assets(after_val), after_val.net_assets),
        )
    )
    return OrderCheck(
        order=order,
        instrument=inst,
        estimated_quantity=qty,
        estimated_price=price,
        estimated_value=gross,
        estimated_costs=costs,
        estimated_impact_bps=D(repr(round(impact * 10000, 1))),
        days_of_volume=safe_div(qty, adv),
        checks=checks,
        impact=impact_lines,
        problems=problems,
    )
