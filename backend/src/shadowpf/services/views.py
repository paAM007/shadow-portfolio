"""Read models for the web app: what each screen shows, computed from stored daily results.

Every function takes a session that is already scoped by row-level security, plus an ``upto`` date
so the reviewer's visibility rules (live / monthly / end of programme) are applied by the caller in
one place. Ratios and returns are floats (fractions); money and NAVs are decimal strings.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from shadowpf.db.models import (
    BreachRow,
    Cohort,
    CorporateActionRow,
    IndexLevelRow,
    InstrumentRow,
    JournalEntryRow,
    JournalNoteRow,
    OrderRow,
    Portfolio,
    PortfolioDay,
    PriceRow,
    RealFundDayRow,
    Scheme,
    User,
)
from shadowpf.domain.analytics import compute_metrics, turnover_ratio
from shadowpf.domain.attribution import AttributionResult, DaySegments, link
from shadowpf.domain.journal import DecisionOutcome, conviction_is_informative, hit_rate_by_conviction
from shadowpf.domain.scheme import index_label

from .compliance import reviews_for_portfolio


# ------------------------------------------------------------------------------------ helpers
def _f(x: Any) -> float:
    return float(x) if x is not None else 0.0


def scheme_of(s: Session, cohort: Cohort) -> Scheme:
    sc = s.get(Scheme, cohort.scheme_id)
    assert sc is not None
    return sc


def primary_plan(scheme: Scheme) -> str:
    return str(scheme.config.get("primary_plan", "direct"))


def nav_series(s: Session, portfolio_id: uuid.UUID, upto: date) -> tuple[list[date], list[float]]:
    rows = s.execute(
        select(PortfolioDay.on, PortfolioDay.primary_nav)
        .where(PortfolioDay.portfolio_id == portfolio_id, PortfolioDay.on <= upto)
        .order_by(PortfolioDay.on)
    ).all()
    return [r[0] for r in rows], [float(r[1]) for r in rows]


def index_series(s: Session, index: str, dates: list[date]) -> list[float]:
    if not dates:
        return []
    rows = dict(
        s.execute(
            select(IndexLevelRow.on, IndexLevelRow.level).where(
                IndexLevelRow.index == index, IndexLevelRow.on >= dates[0], IndexLevelRow.on <= dates[-1]
            )
        ).all()
    )
    out, last = [], None
    for d in dates:
        last = rows.get(d, last)
        out.append(float(last) if last is not None else float("nan"))
    return out


def real_nav_series(s: Session, scheme_id: str, plan: str, dates: list[date]) -> list[float]:
    if not dates:
        return []
    rows = dict(
        s.execute(
            select(RealFundDayRow.on, RealFundDayRow.navs).where(
                RealFundDayRow.scheme_id == scheme_id, RealFundDayRow.on >= dates[0], RealFundDayRow.on <= dates[-1]
            )
        ).all()
    )
    out, last = [], None
    for d in dates:
        navs = rows.get(d)
        if navs and plan in navs:
            last = float(navs[plan])
        out.append(last if last is not None else float("nan"))
    return out


def _period_return(levels: list[float], dates: list[date], days: int | None) -> float | None:
    if len(levels) < 2:
        return None
    if days is None:
        base = levels[0]
    else:
        target = dates[-1] - timedelta(days=days)
        idx = max((i for i, d in enumerate(dates) if d <= target), default=None)
        if idx is None:
            return None
        base = levels[idx]
    return levels[-1] / base - 1 if base else None


PERIODS: list[tuple[str, int | None]] = [("1D", 1), ("1W", 7), ("1M", 30), ("3M", 91), ("Start", None)]


def _returns(levels: list[float], dates: list[date]) -> dict[str, float | None]:
    out: dict[str, float | None] = {}
    for label, days in PERIODS:
        if label == "1D":
            out[label] = levels[-1] / levels[-2] - 1 if len(levels) >= 2 and levels[-2] else None
        else:
            out[label] = _period_return(levels, dates, days)
    return out


def instrument_names(s: Session, ids: set[str]) -> dict[str, dict[str, Any]]:
    if not ids:
        return {}
    rows = s.scalars(select(InstrumentRow).where(InstrumentRow.id.in_(ids)))
    out = {}
    for r in rows:
        d = r.data
        out[r.id] = {
            "name": r.name,
            "symbol": r.symbol,
            "asset_class": r.asset_class,
            "sector": d.get("sector"),
            "market_cap": d.get("market_cap"),
            "rating": d.get("rating"),
            "issuer": d.get("issuer"),
            "currency": d.get("currency", "INR"),
            "maturity": d.get("maturity"),
            "expiry": d.get("expiry"),
            "lot_size": d.get("lot_size", 1),
        }
    return out


def _day(s: Session, portfolio_id: uuid.UUID, upto: date) -> PortfolioDay | None:
    return s.scalar(
        select(PortfolioDay)
        .where(PortfolioDay.portfolio_id == portfolio_id, PortfolioDay.on <= upto)
        .order_by(PortfolioDay.on.desc())
        .limit(1)
    )


def real_fund_portfolio(s: Session, cohort_id: uuid.UUID) -> Portfolio | None:
    """The cohort's real-fund baseline, if the caller may see it (row-level security decides)."""
    return s.scalar(select(Portfolio).where(Portfolio.cohort_id == cohort_id, Portfolio.kind == "real_fund"))


# ------------------------------------------------------------------------------------ portfolio screens
def overview(s: Session, p: Portfolio, cohort: Cohort, upto: date) -> dict[str, Any]:
    scheme = scheme_of(s, cohort)
    plan = primary_plan(scheme)
    day = _day(s, p.id, upto)
    if day is None:
        return {"portfolio": _portfolio_head(p, cohort, scheme), "as_of": None}
    dates, navs = nav_series(s, p.id, day.on)
    fund = real_nav_series(s, scheme.id, plan, dates)
    bench = index_series(s, scheme.benchmark, dates)
    metrics_fund = compute_metrics(dates, np.array(navs), np.array(fund)) if len(dates) > 2 else None
    metrics_bench = compute_metrics(dates, np.array(navs), np.array(bench)) if len(dates) > 2 else None
    summary = day.summary
    rules = day.rule_results
    open_breaches = s.scalars(
        select(BreachRow).where(BreachRow.portfolio_id == p.id, BreachRow.closed_on.is_(None))
    ).all()
    return {
        "portfolio": _portfolio_head(p, cohort, scheme),
        "manager": owner.name if p.owner_id and (owner := s.get(User, p.owner_id)) else None,
        "as_of": day.on,
        "navs": day.navs,
        "primary_plan": plan,
        "net_assets": str(day.net_assets),
        "plans": summary.get("plans", {}),
        "returns": {
            "you": _returns(navs, dates),
            "fund": _returns(fund, dates),
            "benchmark": _returns(bench, dates),
        },
        "risk": {
            "vs_fund": _metric_subset(metrics_fund),
            "vs_benchmark": _metric_subset(metrics_bench),
        },
        "buckets": summary.get("buckets", {}),
        "build_up": summary.get("build_up", {}),
        "liquid_assets": summary.get("liquid_assets"),
        "limits": {
            "total": len(rules),
            "breach": sum(1 for r in rules if r["status"] == "breach"),
            "warn": sum(1 for r in rules if r["status"] == "warn"),
            "open_breaches": [_breach_json(b) for b in open_breaches],
        },
        "stale_prices": summary.get("stale_prices", []),
        "compliance": _compliance_asks(s, p),
    }


def _compliance_asks(s: Session, p: Portfolio) -> dict[str, Any]:
    """What compliance has asked this fund manager to act on, newest first."""
    asks = []
    escalated = 0
    for key, r in reviews_for_portfolio(s, p.id).items():
        if r["decision"] == "escalated":
            escalated += 1
        if r["decision"] != "action_required":
            continue
        kind, _, sid = key.partition(":")
        if kind == "override":
            e = s.get(JournalEntryRow, sid)
            title = e.summary if e else sid
        else:
            b = s.get(BreachRow, int(sid)) if sid.isdigit() else None
            title = f"{b.rule_name} breach{f', {b.subject}' if b and b.subject else ''}" if b else sid
        asks.append({"kind": kind, "id": sid, "title": title, "comment": r["comment"], "at": r["at"]})
    asks.sort(key=lambda a: a["at"], reverse=True)
    return {"action_required": asks, "escalated": escalated}


def _portfolio_head(p: Portfolio, cohort: Cohort, scheme: Scheme) -> dict[str, Any]:
    return {
        "id": p.id,
        "code": p.code,
        "kind": p.kind,
        "display_name": p.display_name,
        "cohort": {"id": cohort.id, "name": cohort.name, "start_date": cohort.start_date, "end_date": cohort.end_date},
        "scheme": {"id": scheme.id, "name": scheme.name, "category": scheme.category, "benchmark": scheme.benchmark},
    }


def _metric_subset(m: Any) -> dict[str, float] | None:
    if m is None:
        return None
    return {
        k: getattr(m, k)
        for k in (
            "annualised_return",
            "volatility",
            "sharpe",
            "sortino",
            "max_drawdown",
            "excess_return",
            "tracking_error",
            "information_ratio",
            "beta",
            "alpha",
        )
    }


def series(s: Session, p: Portfolio, cohort: Cohort, upto: date) -> dict[str, Any]:
    scheme = scheme_of(s, cohort)
    dates, navs = nav_series(s, p.id, upto)
    return {
        "dates": dates,
        "you": navs,
        "fund": real_nav_series(s, scheme.id, primary_plan(scheme), dates),
        "benchmark": index_series(s, scheme.benchmark, dates),
        "labels": {"fund": scheme.name, "benchmark": index_label(scheme.benchmark)},
    }


def holdings(s: Session, p: Portfolio, cohort: Cohort, upto: date, compare: bool) -> dict[str, Any]:
    day = _day(s, p.id, upto)
    if day is None:
        return {"as_of": None, "rows": []}
    fund_w: dict[str, float] = {}
    if compare:
        fp = real_fund_portfolio(s, cohort.id)
        fday = _day(s, fp.id, day.on) if fp else None
        if fday is not None:
            fund_w = {h["id"]: float(h["w"]) for h in fday.holdings}
    names = instrument_names(s, {h["id"] for h in day.holdings} | set(fund_w))
    rows = []
    for h in day.holdings:
        info = names.get(h["id"], {})
        rows.append(
            {
                **info,
                "id": h["id"],
                "quantity": h["q"],
                "price": h["px"],
                "market_value": h["mv"],
                "accrued": h["acc"],
                "exposure": h["exp"],
                "weight": float(h["w"]),
                "fund_weight": fund_w.get(h["id"]) if compare else None,
                "unrealised": h["unreal"],
                "purpose": h.get("purpose"),
                "stale": h.get("stale", False),
            }
        )
    if compare:
        held = {h["id"] for h in day.holdings}
        for iid, w in fund_w.items():
            if iid not in held:
                rows.append({**names.get(iid, {}), "id": iid, "weight": 0.0, "fund_weight": w, "quantity": "0"})
    rows.sort(key=lambda r: -abs(r["weight"]))
    return {"as_of": day.on, "net_assets": str(day.net_assets), "rows": rows, "compared": compare}


def fund_mix(s: Session, cohort: Cohort, upto: date) -> dict[str, Any] | None:
    """The real fund's asset mix (no stock names): what ``real_fund_visibility = mix`` allows.

    Between monthly disclosures the mix is an estimate: the last disclosed book moved with market prices.
    ``disclosure`` says which disclosure it starts from, so the screen can say so.
    """
    row = s.execute(
        select(RealFundDayRow.on, RealFundDayRow.mix)
        .where(RealFundDayRow.scheme_id == cohort.scheme_id, RealFundDayRow.on <= upto)
        .order_by(RealFundDayRow.on.desc())
        .limit(1)
    ).first()
    if row is None or not row[1]:
        return None
    mix = row[1]
    if "buckets" in mix:  # {"buckets": {...}, "disclosure": "YYYY-MM-DD"}
        return {"as_of": row[0], "buckets": mix["buckets"], "disclosure": mix.get("disclosure")}
    return {"as_of": row[0], "buckets": mix, "disclosure": None}


def limits(s: Session, p: Portfolio, upto: date) -> dict[str, Any]:
    day = _day(s, p.id, upto)
    breaches = s.scalars(
        select(BreachRow)
        .where(BreachRow.portfolio_id == p.id, BreachRow.opened_on <= upto)
        .order_by(BreachRow.opened_on.desc())
    ).all()
    reviews = reviews_for_portfolio(s, p.id)
    return {
        "as_of": day.on if day else None,
        "rules": day.rule_results if day else [],
        "breaches": [_breach_json(b) | {"compliance": _review_brief(reviews.get(f"breach:{b.id}"))} for b in breaches],
    }


def _review_brief(r: dict[str, Any] | None) -> dict[str, Any] | None:
    """Compliance's latest decision on an item, without its history."""
    if r is None:
        return {"decision": "pending"}
    return {"decision": r["decision"], "comment": r["comment"], "at": r["at"], "reviewer": r["reviewer"]}


def _breach_json(b: BreachRow) -> dict[str, Any]:
    return {
        "id": b.id,
        "rule_id": b.rule_id,
        "rule_name": b.rule_name,
        "severity": b.severity,
        "kind": b.kind,
        "opened_on": b.opened_on,
        "cure_by": b.cure_by,
        "closed_on": b.closed_on,
        "worst_value": float(b.worst_value),
        "limit": float(b.limit),
        "subject": b.subject,
    }


def liquidity(s: Session, p: Portfolio, cohort: Cohort, upto: date) -> dict[str, Any]:
    day = _day(s, p.id, upto)
    if day is None:
        return {"as_of": None}
    sm = day.summary
    # 30 sessions of the flows this portfolio received (mirrored from the real fund).
    recent = s.execute(
        select(PortfolioDay.on, PortfolioDay.summary["flows"], PortfolioDay.net_assets)
        .where(PortfolioDay.portfolio_id == p.id, PortfolioDay.on <= day.on)
        .order_by(PortfolioDay.on.desc())
        .limit(30)
    ).all()
    flows = []
    for on, fl, na in reversed(recent):
        inflow = outflow = Decimal(0)
        for f in fl or []:
            inflow += Decimal(f.get("subscriptions") or 0)
            outflow += Decimal(f.get("redemptions") or 0)
        flows.append({"date": on, "inflow": str(inflow), "outflow": str(outflow), "net_assets": str(na)})
    held = {h["id"] for h in day.holdings}
    actions = s.scalars(
        select(CorporateActionRow)
        .where(
            CorporateActionRow.instrument_id.in_(held),
            CorporateActionRow.ex_date > day.on - timedelta(days=30),
            CorporateActionRow.ex_date <= day.on + timedelta(days=60),
        )
        .order_by(CorporateActionRow.ex_date)
    ).all()
    names = instrument_names(s, {a.instrument_id for a in actions})
    return {
        "as_of": day.on,
        "net_assets": str(day.net_assets),
        "build_up": sm.get("build_up", {}),
        "liquid_assets": sm.get("liquid_assets"),
        "margin_required": sm.get("margin_required"),
        "stress": sm.get("stress", {}),
        "ladder": sm.get("ladder", []),
        "counters": sm.get("counters", {}),
        "flows": flows,
        "corporate_actions": [
            {
                "instrument_id": a.instrument_id,
                "name": names.get(a.instrument_id, {}).get("name", a.instrument_id),
                "kind": a.kind,
                "ex_date": a.ex_date,
                "pay_date": a.pay_date,
                "value": str(a.value),
                "note": a.note,
            }
            for a in actions
        ],
    }


def orders(s: Session, p: Portfolio, status: str | None, limit: int) -> list[dict[str, Any]]:
    q = select(OrderRow).where(OrderRow.portfolio_id == p.id)
    if status == "active":
        q = q.where(OrderRow.status.in_(["open", "partially_filled"]))
    elif status:
        q = q.where(OrderRow.status == status)
    rows = s.scalars(q.order_by(OrderRow.placed_at.desc()).limit(limit)).all()
    names = instrument_names(s, {r.instrument_id for r in rows})
    return [
        {
            "id": r.id,
            "instrument_id": r.instrument_id,
            "instrument": names.get(r.instrument_id, {}).get("name", r.instrument_id),
            "side": r.side,
            "quantity": str(r.quantity) if r.quantity is not None else None,
            "amount": str(r.amount) if r.amount is not None else None,
            "purpose": r.purpose,
            "trade_date": r.trade_date,
            "status": r.status,
            "filled_quantity": str(r.filled_quantity),
            "filled_amount": str(r.filled_amount),
            "sessions_tried": r.sessions_tried,
            "valid_sessions": r.valid_sessions,
            "reason": r.reason,
            "journal_id": r.journal_id,
            "placed_at": r.placed_at,
        }
        for r in rows
    ]


def journal(s: Session, p: Portfolio, upto: date, limit: int, offset: int = 0) -> dict[str, Any]:
    q = (
        select(JournalEntryRow)
        .where(JournalEntryRow.portfolio_id == p.id, func.date(JournalEntryRow.created_at) <= upto)
        .order_by(JournalEntryRow.seq.desc())
    )
    total = s.scalar(select(func.count()).select_from(q.subquery())) or 0
    entries = s.scalars(q.limit(limit).offset(offset)).all()
    notes: dict[str, list[dict[str, Any]]] = defaultdict(list)
    if entries:
        for n in s.scalars(
            select(JournalNoteRow)
            .where(JournalNoteRow.entry_id.in_([e.id for e in entries]))
            .order_by(JournalNoteRow.created_at)
        ):
            notes[n.entry_id].append(
                {"id": n.id, "kind": n.kind, "text": n.text, "outcome": n.outcome, "created_at": n.created_at}
            )
    scores = decision_scores(s, p, upto, entries)
    reviews = reviews_for_portfolio(s, p.id)
    status = (
        dict(
            s.execute(select(OrderRow.id, OrderRow.status).where(OrderRow.id.in_([e.order_id for e in entries]))).all()
        )
        if entries
        else {}
    )
    return {
        "total": total,
        "entries": [
            {
                "id": e.id,
                "seq": e.seq,
                "order_id": e.order_id,
                "order_status": status.get(e.order_id) if e.order_id else None,
                "instrument_id": e.instrument_id,
                "side": e.side,
                "summary": e.summary,
                "thesis": e.thesis,
                "conviction": e.conviction,
                "horizon": e.horizon,
                "exit_trigger": e.exit_trigger,
                "override_reason": e.override_reason,
                "created_at": e.created_at,
                "hash": e.hash,
                "since_entry": scores.get(e.id),
                "notes": notes.get(e.id, []),
                "compliance": _review_brief(reviews.get(f"override:{e.id}")) if e.override_reason else None,
            }
            for e in entries
        ],
    }


def _latest_prices(s: Session, ids: set[str], upto: date) -> dict[str, float]:
    if not ids:
        return {}
    sub = (
        select(PriceRow.instrument_id, func.max(PriceRow.on).label("on"))
        .where(PriceRow.instrument_id.in_(ids), PriceRow.on <= upto)
        .group_by(PriceRow.instrument_id)
        .subquery()
    )
    rows = s.execute(
        select(PriceRow.instrument_id, PriceRow.close).join(
            sub, (PriceRow.instrument_id == sub.c.instrument_id) & (PriceRow.on == sub.c.on)
        )
    ).all()
    return {i: float(c) for i, c in rows}


def decision_scores(
    s: Session, p: Portfolio, upto: date, entries: Sequence[JournalEntryRow] | None = None
) -> dict[str, dict[str, float]]:
    """Each decision's price move since entry against the benchmark's, signed by direction.

    A buy scores if the instrument beat the benchmark afterwards; a sell scores if it lagged. Price
    based (dividends and coupons ignored), which is the usual convention for decision review.
    Derivative orders are hedges or overlays and are not scored this way.
    """
    cohort = s.get(Cohort, p.cohort_id)
    assert cohort is not None
    scheme = scheme_of(s, cohort)
    if entries is None:
        entries = list(
            s.scalars(
                select(JournalEntryRow).where(
                    JournalEntryRow.portfolio_id == p.id, func.date(JournalEntryRow.created_at) <= upto
                )
            )
        )
    entries = [e for e in entries if e.reference_price and e.benchmark_level]
    if not entries:
        return {}
    classes = dict(
        s.execute(
            select(InstrumentRow.id, InstrumentRow.asset_class).where(
                InstrumentRow.id.in_({e.instrument_id for e in entries})
            )
        ).all()
    )
    px = _latest_prices(s, {e.instrument_id for e in entries}, upto)
    bench = s.scalar(
        select(IndexLevelRow.level)
        .where(IndexLevelRow.index == scheme.benchmark, IndexLevelRow.on <= upto)
        .order_by(IndexLevelRow.on.desc())
        .limit(1)
    )
    out = {}
    for e in entries:
        if "future" in classes.get(e.instrument_id, "") or "option" in classes.get(e.instrument_id, ""):
            continue
        now = px.get(e.instrument_id)
        if now is None or bench is None:
            continue
        r = now / float(e.reference_price or 1) - 1
        b = float(bench) / float(e.benchmark_level or 1) - 1
        sign = 1 if e.side == "buy" else -1
        out[e.id] = {"instrument": r, "benchmark": b, "excess": sign * (r - b)}
    return out


# ------------------------------------------------------------------------------------ programme review
RANK_KEYS = {
    "return": "total_return",
    "excess": "excess_return",
    "information_ratio": "information_ratio",
    "sharpe": "sharpe",
}


def active_share(holdings: list[dict[str, Any]], fund_w: dict[str, float]) -> float:
    """How much of the portfolio differs from the real fund: half the sum of absolute weight differences.

    0 is an exact copy, 1 shares nothing. Derivatives count at their exposure weight, as in the holdings view.
    """
    mine = {h["id"]: float(h["w"]) for h in holdings}
    ids = set(mine) | set(fund_w)
    return 0.5 * sum(abs(mine.get(i, 0.0) - fund_w.get(i, 0.0)) for i in ids)


def verdict(ci_low: float | None, ci_high: float | None) -> str:
    """What the 90% range says about skill: clearly ahead, clearly behind, or not yet distinguishable from luck."""
    if ci_low is None or ci_high is None:
        return "too_early"
    if ci_low > 0:
        return "ahead"
    if ci_high < 0:
        return "behind"
    return "inconclusive"


def leaderboard(s: Session, cohort: Cohort, upto: date, vs: str, rank_by: str = "return") -> dict[str, Any]:
    scheme = scheme_of(s, cohort)
    plan = primary_plan(scheme)
    portfolios = s.scalars(select(Portfolio).where(Portfolio.cohort_id == cohort.id).order_by(Portfolio.code)).all()
    rows: list[dict[str, Any]] = []
    common_dates: list[date] | None = None
    fund_p = next((p for p in portfolios if p.kind == "real_fund"), None)
    fund_day = _day(s, fund_p.id, upto) if fund_p else None
    fund_w = {h["id"]: float(h["w"]) for h in fund_day.holdings} if fund_day else None
    for p in portfolios:
        dates, navs = nav_series(s, p.id, upto)
        if len(dates) < 3:
            continue
        common_dates = dates if common_dates is None or len(dates) > len(common_dates) else common_dates
        comp = (
            index_series(s, scheme.benchmark, dates)
            if vs == "benchmark"
            else real_nav_series(s, scheme.id, plan, dates)
        )
        m = compute_metrics(dates, np.array(navs), np.array(comp))
        day = _day(s, p.id, upto)
        counters = (day.summary.get("counters", {}) if day else {}) or {}
        avg_na = s.scalar(
            select(func.avg(PortfolioDay.net_assets)).where(PortfolioDay.portfolio_id == p.id, PortfolioDay.on <= upto)
        )
        turnover = (
            turnover_ratio(
                _f(counters.get("purchases")), _f(counters.get("sales")), _f(avg_na), (dates[-1] - dates[0]).days
            )
            if p.kind == "shadow"
            else None
        )
        breaches = s.execute(
            select(func.count(), func.count().filter(BreachRow.closed_on.is_(None))).where(
                BreachRow.portfolio_id == p.id, BreachRow.opened_on <= upto
            )
        ).one()
        decisions = s.scalar(
            select(func.count()).where(
                JournalEntryRow.portfolio_id == p.id, func.date(JournalEntryRow.created_at) <= upto
            )
        )
        scores = decision_scores(s, p, upto) if p.kind == "shadow" else {}
        rows.append(
            {
                "portfolio_id": p.id,
                "code": p.code,
                "kind": p.kind,
                "name": p.display_name,
                "nav": navs[-1],
                "net_assets": str(day.net_assets) if day else None,
                "returns": _returns(navs, dates),
                **m.as_dict(),
                "turnover": turnover,
                "active_share": active_share(day.holdings, fund_w) if day and fund_w and p.kind == "shadow" else None,
                "breaches": breaches[0],
                "open_breaches": breaches[1],
                "decisions": decisions,
                "hit_rate": (sum(1 for x in scores.values() if x["excess"] > 0) / len(scores)) if scores else None,
                "trading_costs": counters.get("trading_costs"),
                "expenses": counters.get("expenses"),
            }
        )
    for r in rows:
        r["verdict"] = verdict(r.get("excess_ci_low"), r.get("excess_ci_high")) if r["kind"] == "shadow" else None
    shadow = [r for r in rows if r["kind"] == "shadow"]
    key = RANK_KEYS.get(rank_by, "total_return")

    def score(r: dict[str, Any]) -> float:
        v = r.get(key)
        return float(v) if v is not None else float("-inf")

    ranked = sorted(shadow, key=score, reverse=True)
    for i, r in enumerate(ranked, 1):
        r["rank"] = i
    return {
        "as_of": common_dates[-1] if common_dates else None,
        "vs": vs,
        "rank_by": rank_by if rank_by in RANK_KEYS else "return",
        "clearly_ahead": sum(1 for r in shadow if r["verdict"] == "ahead"),
        "clearly_behind": sum(1 for r in shadow if r["verdict"] == "behind"),
        "comparison_label": index_label(scheme.benchmark) if vs == "benchmark" else scheme.name,
        "rows": rows,
        "participants": len(shadow),
        "beating_comparison": sum(1 for r in shadow if r["excess_return"] > 0),
    }


def cohort_series(s: Session, cohort: Cohort, upto: date) -> dict[str, Any]:
    scheme = scheme_of(s, cohort)
    portfolios = s.scalars(select(Portfolio).where(Portfolio.cohort_id == cohort.id).order_by(Portfolio.code)).all()
    out: dict[str, Any] = {"series": []}
    dates_all: list[date] = []
    for p in portfolios:
        dates, navs = nav_series(s, p.id, upto)
        if len(dates) > len(dates_all):
            dates_all = dates
        out["series"].append({"portfolio_id": p.id, "code": p.code, "kind": p.kind, "dates": dates, "nav": navs})
    out["benchmark"] = {"dates": dates_all, "level": index_series(s, scheme.benchmark, dates_all)}
    out["labels"] = {"fund": scheme.name, "benchmark": index_label(scheme.benchmark)}
    return out


def attribution(s: Session, p: Portfolio, cohort: Cohort, upto: date) -> dict[str, Any] | None:
    """Brinson-Fachler attribution of this portfolio against the real fund, linked over the period."""
    fp = real_fund_portfolio(s, cohort.id)
    if fp is None:
        return None

    def segs(pid: uuid.UUID) -> dict[date, dict[str, Any]]:
        return dict(
            s.execute(
                select(PortfolioDay.on, PortfolioDay.segments).where(
                    PortfolioDay.portfolio_id == pid, PortfolioDay.on <= upto
                )
            ).all()
        )

    mine, theirs = segs(p.id), segs(fp.id)
    dates = sorted(d for d in mine if d in theirs and mine[d] and theirs[d])
    if len(dates) < 2:
        return None
    all_days = sorted(mine)
    start = all_days[0]
    day_list = [start, *[d for d in dates if d > start]]

    def ds(j: dict[str, Any]) -> DaySegments:
        return DaySegments(j["weights"], j["returns"], j["holdings_return"])

    pdays = [ds(mine[d]) for d in day_list[1:]]
    cdays = [ds(theirs[d]) for d in day_list[1:]]
    pa = [float(mine[d]["actual_return"]) for d in day_list[1:]]
    ca = [float(theirs[d]["actual_return"]) for d in day_list[1:]]
    res: AttributionResult = link(day_list, pdays, cdays, pa, ca)
    return {
        "start": res.start,
        "end": res.end,
        "portfolio_return": res.portfolio_return,
        "comparison_return": res.comparison_return,
        "excess": res.excess,
        "explained": res.explained,
        "trading_costs_fees": res.trading_costs_fees,
        "segments": [
            {
                "segment": e.segment,
                "allocation": e.allocation,
                "selection": e.selection,
                "total": e.total,
                "avg_weight": e.avg_weight_portfolio,
                "avg_weight_fund": e.avg_weight_comparison,
            }
            for e in res.segments
        ],
        "by_bucket": res.by_bucket(),
    }


def decision_quality(s: Session, p: Portfolio, upto: date) -> dict[str, Any]:
    entries = list(
        s.scalars(
            select(JournalEntryRow).where(
                JournalEntryRow.portfolio_id == p.id, func.date(JournalEntryRow.created_at) <= upto
            )
        )
    )
    scores = decision_scores(s, p, upto, entries)
    outcomes = [DecisionOutcome(e.conviction, scores[e.id]["excess"], None) for e in entries if e.id in scores]
    return {
        "decisions": len(entries),
        "scored": len(outcomes),
        "by_conviction": {str(k): v for k, v in hit_rate_by_conviction(outcomes).items()},
        "conviction_correlation": conviction_is_informative(outcomes),
        "overrides": sum(1 for e in entries if e.override_reason),
    }


def cohort_breaches(s: Session, cohort: Cohort, upto: date) -> list[dict[str, Any]]:
    rows = s.execute(
        select(BreachRow, Portfolio.code)
        .join(Portfolio, Portfolio.id == BreachRow.portfolio_id)
        .where(Portfolio.cohort_id == cohort.id, BreachRow.opened_on <= upto)
        .order_by(BreachRow.opened_on.desc())
    ).all()
    return [_breach_json(b) | {"code": code, "portfolio_id": b.portfolio_id} for b, code in rows]
