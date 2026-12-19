"""The daily batch: run every portfolio of a cohort through one business day and store the results.

Runs as the schema owner, inside one transaction per cohort-day, so a day is either fully
recorded for every participant or not at all. Each portfolio-day writes an audit event whose
payload includes a digest of the stored state, so the stored history is covered by the audit chain.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterable
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from shadowpf.db.models import (
    BreachRow,
    Cohort,
    FillRow,
    OrderRow,
    Portfolio,
    PortfolioDay,
    RealFundDayRow,
    RealFundHoldingRow,
    Scheme,
)
from shadowpf.domain.attribution import drift_weights, segment_day
from shadowpf.domain.audit import canonical
from shadowpf.domain.costs import Side
from shadowpf.domain.engine import DayResult, SchemeConfig, inception_state, run_day
from shadowpf.domain.flows import RealFundDay
from shadowpf.domain.instruments import DerivativePurpose
from shadowpf.domain.liquidity import amfi_stress_test, liquid_assets, margin_required, settlement_ladder
from shadowpf.domain.market import MarketData
from shadowpf.domain.money import safe_div
from shadowpf.domain.orders import Order, OrderStatus
from shadowpf.domain.portfolio import PortfolioState
from shadowpf.domain.rules import EvalContext, RulePack, RuleResult, Status
from shadowpf.domain.scheme import scheme_from_mapping
from shadowpf.domain.valuation import Valuation, value_portfolio

from .audit_log import audit
from .codec import jsonable
from .market_store import load_market


class CycleError(RuntimeError):
    pass


def scheme_config(s: Session, scheme_id: str) -> SchemeConfig:
    sch = s.get(Scheme, scheme_id)
    if sch is None:
        raise CycleError(f"unknown scheme {scheme_id}")
    return scheme_from_mapping(sch.config, RulePack.from_mapping(sch.rule_pack))


def real_fund_day(s: Session, scheme_id: str, on: date) -> RealFundDay | None:
    r = s.get(RealFundDayRow, (scheme_id, on))
    if r is None:
        return None
    return RealFundDay(
        on=r.on,
        aum=r.aum,
        sip=r.sip,
        lumpsum=r.lumpsum,
        switch_in=r.switch_in,
        redemptions=r.redemptions,
        switch_out=r.switch_out,
        exit_load_share=r.exit_load_share,
        nav={k: Decimal(str(v)) for k, v in r.navs.items()},
        plan_share_of_flows={k: Decimal(str(v)) for k, v in r.plan_share_of_flows.items()},
    )


def real_fund_holdings(s: Session, scheme_id: str, on: date) -> tuple[date | None, dict[str, Decimal]]:
    """The latest monthly disclosure on or before ``on``: instrument id -> quantity."""
    latest = s.scalar(
        select(RealFundHoldingRow.as_of)
        .where(RealFundHoldingRow.scheme_id == scheme_id, RealFundHoldingRow.as_of <= on)
        .order_by(RealFundHoldingRow.as_of.desc())
        .limit(1)
    )
    if latest is None:
        return None, {}
    rows = s.scalars(
        select(RealFundHoldingRow).where(RealFundHoldingRow.scheme_id == scheme_id, RealFundHoldingRow.as_of == latest)
    )
    return latest, {r.instrument_id: r.quantity for r in rows}


# ------------------------------------------------------------------------------------ helpers
def holdings_snapshot(val: Valuation) -> list[dict[str, Any]]:
    na = val.net_assets
    return [
        {
            "id": p.instrument.id,
            "q": str(p.quantity),
            "px": str(p.price),
            "fx": str(p.fx),
            "mv": str(p.market_value),
            "acc": str(p.accrued),
            "exp": str(p.exposure),
            "w": float(safe_div(p.exposure if p.instrument.is_derivative else p.total_value, na)),
            "unreal": str(p.unrealised),
            "purpose": p.purpose.value if p.purpose else None,
            "stale": p.price_date < val.on,
        }
        for p in val.positions
    ]


def rule_rows(results: Iterable[RuleResult]) -> list[dict[str, Any]]:
    return [
        {
            "id": r.rule.id,
            "name": r.rule.name,
            "type": r.rule.type,
            "source": r.rule.source,
            "severity": r.rule.severity.value,
            "direction": r.rule.direction.value,
            "limit": str(r.rule.limit),
            "value": str(r.value),
            "status": r.status.value,
            "subject": r.subject,
            "detail": r.detail,
            "citation": r.rule.citation,
        }
        for r in results
    ]


def summary_for(
    config: SchemeConfig, state: PortfolioState, val: Valuation, market: MarketData, extra: dict[str, Any] | None = None
) -> dict[str, Any]:
    b = val.build_up
    stress = amfi_stress_test(val, market, config.liquidity)
    ladder = settlement_ladder(state, val, market, days=4)
    out = {
        "build_up": {k: str(getattr(b, k)) for k in b.__dataclass_fields__} | {"net_assets": str(b.net_assets)},
        "buckets": {k.value: str(v) for k, v in val.bucket_values().items()},
        "liquid_assets": str(liquid_assets(val)),
        "margin_required": str(margin_required(val, config.liquidity)),
        "stress": {
            "days_25": str(stress.days_25),
            "days_50": str(stress.days_50),
            "excluded_weight": str(stress.excluded_weight),
        },
        "ladder": [jsonable(asdict(r)) for r in ladder],
        "counters": jsonable(asdict(state.counters)),
        "plans": {
            k: {"units": str(p.units), "net_assets": str(p.net_assets), "nav": str(p.nav), "ter": str(p.ter)}
            for k, p in state.plans.items()
        },
        "stale_prices": val.stale_prices,
    }
    if extra:
        out.update(extra)
    return out


def state_digest(state_json: dict[str, Any]) -> str:
    return hashlib.sha256(canonical(state_json).encode()).hexdigest()


def _order_from_row(r: OrderRow) -> Order:
    o = Order(
        id=r.id,
        instrument_id=r.instrument_id,
        side=Side(r.side),
        trade_date=r.trade_date,
        quantity=r.quantity,
        amount=r.amount,
        purpose=DerivativePurpose(r.purpose) if r.purpose else None,
        journal_id=r.journal_id,
        valid_sessions=r.valid_sessions,
        limit_price=r.limit_price,
    )
    o.status = OrderStatus(r.status)
    o.filled_quantity = r.filled_quantity
    o.filled_amount = r.filled_amount
    o.sessions_tried = r.sessions_tried
    return o


def _cash_rate(market: MarketData, on: date, default: Decimal) -> float:
    lvl = market.index_level("TREPS_RATE", on)
    return float(lvl / 100) if lvl is not None else float(default)


# ------------------------------------------------------------------------------------ cohort setup
def start_cohort(
    s: Session, cohort: Cohort, actor: str, market: MarketData | None = None, at: datetime | None = None
) -> None:
    """Create day-zero states for every portfolio of a cohort (shadows and the real-fund baseline)."""
    config = scheme_config(s, cohort.scheme_id)
    start = cohort.start_date
    real = real_fund_day(s, cohort.scheme_id, start)
    if real is None or not real.nav:
        raise CycleError(f"no real fund data (AUM and NAV) for {start}")
    disclosed_on, holdings = real_fund_holdings(s, cohort.scheme_id, start)
    if cohort.start_mode == "copy" and not holdings:
        raise CycleError("start mode 'copy' needs a real fund holdings disclosure on or before the start date")
    market = market or load_market(s, start, start)
    plan_split = config.flows.default_plan_share
    portfolios = list(s.scalars(select(Portfolio).where(Portfolio.cohort_id == cohort.id)))
    for p in portfolios:
        h = holdings if (cohort.start_mode == "copy" or p.kind == "real_fund") else {}
        state = inception_state(config, market, start, real.aum, plan_split, real.nav, h)
        val = value_portfolio(state, market, start)
        ctx = EvalContext(val, market, config.liquidity, config.amc)
        _store_day(
            s,
            p,
            start,
            state,
            val,
            market,
            config,
            config.rule_pack.evaluate(ctx),
            {},
            {"weights": {}, "returns": {}, "holdings_return": 0.0, "actual_return": 0.0},
            {"disclosure": disclosed_on.isoformat() if disclosed_on else None},
        )
    cohort.last_run_date = start
    audit(
        s,
        actor,
        "cohort.started",
        "cohort",
        str(cohort.id),
        {"start": start, "portfolios": len(portfolios), "start_mode": cohort.start_mode},
        at=at,
    )


def _store_day(
    s: Session,
    p: Portfolio,
    on: date,
    state: PortfolioState,
    val: Valuation,
    market: MarketData,
    config: SchemeConfig,
    results: list[RuleResult],
    navs_override: dict[str, Decimal],
    segments: dict[str, Any],
    extra: dict[str, Any],
) -> PortfolioDay:
    sj = state.to_json()
    navs = navs_override or {k: pl.nav for k, pl in state.plans.items()}
    row = PortfolioDay(
        portfolio_id=p.id,
        on=on,
        state=sj,
        net_assets=val.net_assets,
        navs={k: str(v) for k, v in navs.items()},
        primary_nav=navs[config.primary_plan],
        summary=summary_for(config, state, val, market, extra),
        rule_results=rule_rows(results),
        segments=segments,
        holdings=holdings_snapshot(val),
    )
    s.merge(row)
    return row


# ------------------------------------------------------------------------------------ daily run
def run_cohort_day(
    s: Session,
    cohort_id: uuid.UUID,
    on: date,
    actor: str = "system:batch",
    market: MarketData | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Process one trading day for a cohort. ``at`` is the event time for the audit log (default now;
    only the schema owner may set another, e.g. the demo replaying past days)."""
    cohort = s.get(Cohort, cohort_id, with_for_update=True)
    if cohort is None:
        raise CycleError("unknown cohort")
    if cohort.last_run_date is None:
        raise CycleError("cohort has not been started")
    if on <= cohort.last_run_date:
        raise CycleError(f"{on} is already processed (last run {cohort.last_run_date})")
    config = scheme_config(s, cohort.scheme_id)
    market = market or load_market(s, on, on)
    if not market.is_trading_day(on):
        raise CycleError(f"{on} is not a trading day")
    prev_day = market.previous_trading_day(on)
    if prev_day != cohort.last_run_date:
        raise CycleError(f"run {prev_day} first: days must be processed in order (last run {cohort.last_run_date})")
    # Never value a day on yesterday's prices: the day's closing prices, benchmark and the real fund's
    # published NAV and flows must all be loaded first.
    if on not in market.indices.get(config.benchmark, {}) or not any(on in bars for bars in market.bars.values()):
        raise CycleError(f"market data for {on} is not loaded yet")
    real = real_fund_day(s, cohort.scheme_id, on)
    if real is None or not real.nav:
        raise CycleError(f"the real fund's NAV and flows for {on} are not loaded yet")
    portfolios = list(s.scalars(select(Portfolio).where(Portfolio.cohort_id == cohort.id).order_by(Portfolio.code)))
    cash_rate = _cash_rate(market, prev_day, config.treps_default_rate)
    report: dict[str, Any] = {"date": on.isoformat(), "portfolios": {}}

    for p in portfolios:
        prev = s.get(PortfolioDay, (p.id, prev_day))
        if prev is None:
            raise CycleError(f"{p.code}: no state for {prev_day}")
        state = PortfolioState.from_json(prev.state)
        prev_weights = {h["id"]: float(h["w"]) for h in prev.holdings}
        prev_nav = Decimal(prev.primary_nav)

        if p.kind == "real_fund":
            # The baseline follows the published NAV; its weights drift with prices between disclosures.
            disclosed_on, qty = real_fund_holdings(s, cohort.scheme_id, on)
            seg = segment_day(market, prev_weights, prev_day, on, cash_rate)
            # Re-base on any disclosure not yet applied. Disclosures are loaded when the AMC publishes them,
            # usually days after their as-of date, so "newer than yesterday" is not the test: "not the one
            # the baseline was last built from" is.
            applied = (prev.summary or {}).get("disclosure")
            if disclosed_on is not None and disclosed_on.isoformat() != applied:
                state = _rebuild_from_disclosure(config, market, on, qty, state, real.aum if real else None)
                weights = None
            else:
                weights = drift_weights(market, prev_weights, prev_day, on)
            navs = real.nav if real and real.nav else {k: pl.nav for k, pl in state.plans.items()}
            state.as_of = on
            for k, pl in state.plans.items():
                if k in navs:
                    pl.nav = Decimal(navs[k])
            val = value_portfolio(state, market, on)
            ctx = EvalContext(val, market, config.liquidity, config.amc)
            results = config.rule_pack.evaluate(ctx)
            actual = float(Decimal(navs[config.primary_plan]) / prev_nav - 1)
            row = _store_day(
                s,
                p,
                on,
                state,
                val,
                market,
                config,
                results,
                navs,
                _seg_json(seg, actual),
                {
                    "aum": str(real.aum) if real else None,
                    "disclosure": disclosed_on.isoformat() if disclosed_on else applied,
                },
            )
            if weights is not None:  # keep drifted weights rather than recomputed ones between disclosures
                row.holdings = [dict(h, w=weights.get(h["id"], h["w"])) for h in row.holdings]
            published = s.get(RealFundDayRow, (cohort.scheme_id, on))
            if published is not None:
                na = val.net_assets
                published.mix = {
                    "buckets": {k.value: float(safe_div(v, na)) for k, v in val.bucket_values().items()},
                    "disclosure": disclosed_on.isoformat() if disclosed_on else applied,
                }
            report["portfolios"][p.code] = {"nav": str(navs[config.primary_plan])}
            continue

        rows = list(
            s.scalars(
                select(OrderRow).where(
                    OrderRow.portfolio_id == p.id,
                    OrderRow.status.in_(["open", "partially_filled"]),
                    OrderRow.trade_date <= on,
                )
            )
        )
        orders = [_order_from_row(r) for r in rows]
        result: DayResult = run_day(config, state, market, on, orders, real)
        seg = segment_day(market, prev_weights, prev_day, on, cash_rate)
        actual = float(result.navs[config.primary_plan] / prev_nav - 1)
        _store_day(
            s,
            p,
            on,
            result.state,
            result.valuation,
            market,
            config,
            result.rule_results,
            {},
            _seg_json(seg, actual),
            {
                "flows": [jsonable(asdict(f)) for f in result.plan_flows],
                "events": [jsonable(asdict(e)) for e in result.events],
                "expense_accrued": str(result.expense_accrued),
            },
        )
        by_id = {r.id: r for r in rows}
        for o in result.order_updates:
            r = by_id[o.id]
            r.status, r.filled_quantity, r.filled_amount = o.status.value, o.filled_quantity, o.filled_amount
            r.sessions_tried, r.reason = o.sessions_tried, o.reason
        for f in result.fills:
            s.add(
                FillRow(
                    order_id=f.order_id,
                    portfolio_id=p.id,
                    instrument_id=f.instrument_id,
                    trade_date=f.trade_date,
                    settle_date=f.settle_date,
                    side=f.side.value,
                    quantity=f.quantity,
                    reference_price=f.reference_price,
                    price=f.price,
                    fx=f.fx,
                    gross_value=f.gross_value,
                    accrued_interest=f.accrued_interest,
                    costs=f.costs.as_dict(),
                    impact_bps=f.impact_bps,
                    capped_by_volume=f.capped_by_volume,
                )
            )
        _track_breaches(s, p, on, result.rule_results, market)
        audit(
            s,
            actor,
            "portfolio.day_closed",
            "portfolio",
            str(p.id),
            {
                "code": p.code,
                "date": on,
                "navs": result.navs,
                "net_assets": result.valuation.net_assets,
                "fills": len(result.fills),
                "state_sha256": state_digest(result.state.to_json()),
            },
            at=at,
        )
        report["portfolios"][p.code] = {"nav": str(result.navs[config.primary_plan]), "fills": len(result.fills)}

    cohort.last_run_date = on
    return report


def _seg_json(seg: Any, actual: float) -> dict[str, Any]:
    return {
        "weights": seg.weights,
        "returns": seg.returns,
        "holdings_return": seg.holdings_return,
        "actual_return": actual,
    }


def _rebuild_from_disclosure(
    config: SchemeConfig,
    market: MarketData,
    on: date,
    qty: dict[str, Decimal],
    state: PortfolioState,
    aum: Decimal | None,
) -> PortfolioState:
    """Replace the baseline's positions with a new disclosure, keeping plans (units, NAV) as they are."""
    na = aum or state.plan_net_assets
    fresh = inception_state(
        config,
        market,
        on,
        na,
        {k: safe_div(p.net_assets, na) for k, p in state.plans.items()},
        {k: p.nav for k, p in state.plans.items()},
        qty,
    )
    fresh.plans = state.plans
    return fresh


def _track_breaches(s: Session, p: Portfolio, on: date, results: list[RuleResult], market: MarketData) -> None:
    open_rows = {
        b.rule_id: b
        for b in s.scalars(select(BreachRow).where(BreachRow.portfolio_id == p.id, BreachRow.closed_on.is_(None)))
    }
    for r in results:
        existing = open_rows.get(r.rule.id)
        if r.status is Status.BREACH:
            if existing is None:
                s.add(
                    BreachRow(
                        portfolio_id=p.id,
                        rule_id=r.rule.id,
                        rule_name=r.rule.name,
                        severity=r.rule.severity.value,
                        kind="passive",
                        opened_on=on,
                        cure_by=market.next_trading_day(on, r.rule.cure_days),
                        worst_value=r.value,
                        limit=r.rule.limit,
                        subject=r.subject,
                    )
                )
            else:
                worse = (
                    r.value > existing.worst_value
                    if r.rule.direction.value == "max"
                    else r.value < existing.worst_value
                )
                if worse:
                    existing.worst_value = r.value
        elif existing is not None:
            existing.closed_on = on


def latest_state(s: Session, portfolio_id: uuid.UUID) -> PortfolioDay | None:
    return s.scalar(
        select(PortfolioDay).where(PortfolioDay.portfolio_id == portfolio_id).order_by(PortfolioDay.on.desc()).limit(1)
    )
