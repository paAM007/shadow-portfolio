"""Operations: the record of each batch run and the platform's health as the business sees it.

The daily batch (``load-market`` then ``run-days``) records every run in ``jobs``, succeeded or
not, so a failure shows up in the app the next morning instead of only in a container log.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from shadowpf.db.models import (
    Cohort,
    FxRow,
    IndexLevelRow,
    InstrumentRow,
    Job,
    PriceRow,
    RealFundDayRow,
    Scheme,
    TradingDay,
)
from shadowpf.domain.scheme import index_label

IST = ZoneInfo("Asia/Kolkata")
BATCH_KINDS = ("load-market", "run-days")
RUN_LABELS = {"load-market": "market data load", "run-days": "daily close"}


def send_alert(url: str, text: str, post: Callable[..., Any] | None = None) -> bool:
    """Post a one-line alert to a chat webhook. Never raises; returns whether it was accepted."""
    if not url:
        return False
    try:
        import httpx

        r = (post or httpx.post)(url, json={"text": text}, timeout=10)
        return 200 <= int(r.status_code) < 300
    except Exception:
        import logging

        logging.getLogger("shadowpf.ops").exception("could not send the alert")
        return False


def record_run(
    session_factory: Callable[[], Any],
    kind: str,
    status: str,
    started: datetime,
    detail: dict[str, Any],
    error: str | None = None,
    alert_url: str = "",
) -> None:
    """Write one finished batch run, and alert on failure. Never raises: the batch's own outcome matters more."""
    if status == "failed":
        label = RUN_LABELS.get(kind, kind)
        when = started.astimezone(IST).strftime("%d %b %Y %H:%M IST")
        send_alert(alert_url, f"Shadow Portfolio: the {label} started {when} failed. {(error or '')[:500]}".strip())
    try:
        with session_factory() as s:
            s.add(
                Job(
                    kind=kind,
                    payload=detail,
                    status=status,
                    run_after=started,
                    attempts=1,
                    last_error=(error or None) and error[:4000],
                    finished_at=datetime.now(UTC),
                )
            )
    except Exception:  # pragma: no cover - the database being down is reported by the batch itself
        import logging

        logging.getLogger("shadowpf.ops").exception("could not record the %s run", kind)


def _hhmm(text: str) -> tuple[int, int]:
    try:
        h, m = text.split(":", 1)
        return max(0, min(23, int(h))), max(0, min(59, int(m)))
    except ValueError:
        return 19, 30


def expected_through(s: Session, now: datetime, daily_at: str) -> date | None:
    """The last trading day whose results should exist by now: today once the batch time has passed
    (plus an hour's grace), otherwise the trading day before."""
    local = now.astimezone(IST)
    h, m = _hhmm(daily_at)
    cutoff = local.replace(hour=h, minute=m, second=0, microsecond=0) + timedelta(hours=1)
    last = local.date() if local >= cutoff else local.date() - timedelta(days=1)
    return s.scalar(select(TradingDay.on).where(TradingDay.on <= last).order_by(TradingDay.on.desc()).limit(1))


def status(s: Session, now: datetime, daily_at: str) -> dict[str, Any]:
    expected = expected_through(s, now, daily_at)
    problems: list[dict[str, str]] = []

    cohorts = []
    for c in s.scalars(select(Cohort).where(Cohort.status != "closed").order_by(Cohort.start_date)):
        behind = 0
        if c.status == "active" and c.last_run_date and expected and expected > c.last_run_date:
            behind = (
                s.scalar(select(func.count()).where(TradingDay.on > c.last_run_date, TradingDay.on <= expected)) or 0
            )
        if behind:
            problems.append(
                {
                    "severity": "error" if behind > 1 else "warning",
                    "text": f"{c.name}: results are {behind} session{'s' if behind != 1 else ''} behind "
                    f"(last NAV {c.last_run_date.isoformat() if c.last_run_date else 'none'}).",
                }
            )
        if c.status == "active" and c.end_date < (now.astimezone(IST).date()):
            problems.append({"severity": "warning", "text": f"{c.name} passed its end date; close it when reviewed."})
        cohorts.append(
            {
                "id": c.id,
                "name": c.name,
                "status": c.status,
                "last_run_date": c.last_run_date,
                "end_date": c.end_date,
                "sessions_behind": behind,
            }
        )

    schemes = []
    for sc in s.scalars(select(Scheme).order_by(Scheme.name)):
        last_nav = s.scalar(select(func.max(RealFundDayRow.on)).where(RealFundDayRow.scheme_id == sc.id))
        last_bench = s.scalar(select(func.max(IndexLevelRow.on)).where(IndexLevelRow.index == sc.benchmark))
        schemes.append(
            {
                "id": sc.id,
                "name": sc.name,
                "benchmark": index_label(sc.benchmark),
                "last_nav": last_nav,
                "last_benchmark": last_bench,
            }
        )
        if expected and (last_nav is None or last_nav < expected):
            problems.append({"severity": "warning", "text": f"{sc.name}: real fund NAV loaded only to {last_nav}."})
        if expected and (last_bench is None or last_bench < expected):
            problems.append(
                {
                    "severity": "warning",
                    "text": f"{sc.name}: benchmark {index_label(sc.benchmark)} loaded only to {last_bench}.",
                }
            )

    last_prices = s.scalar(select(func.max(PriceRow.on)))
    last_fx = s.scalar(select(func.max(FxRow.on)))
    if expected and (last_prices is None or last_prices < expected):
        problems.append({"severity": "warning", "text": f"Market prices loaded only to {last_prices}."})

    calendar_end = s.scalar(select(func.max(TradingDay.on)))
    today = now.astimezone(IST).date()
    if calendar_end is None or calendar_end < today + timedelta(days=30):
        problems.append(
            {
                "severity": "warning",
                "text": f"The trading calendar ends {calendar_end}. Extend it with shadowpf extend-calendar.",
            }
        )

    unclassified = (
        s.scalar(
            select(func.count()).where(
                InstrumentRow.asset_class == "equity",
                InstrumentRow.active.is_(True),
                func.coalesce(InstrumentRow.data["sector"].astext, "") == "",
            )
        )
        or 0
    )
    if unclassified:
        problems.append(
            {
                "severity": "warning",
                "text": f"{unclassified} listed equities have no sector or size; load the instrument master.",
            }
        )

    runs: list[dict[str, Any]] = [
        {
            "id": j.id,
            "kind": j.kind,
            "status": j.status,
            "started_at": j.run_after,
            "finished_at": j.finished_at,
            "detail": j.payload,
            "error": j.last_error,
        }
        for j in s.scalars(select(Job).where(Job.kind.in_(BATCH_KINDS)).order_by(Job.id.desc()).limit(30))
    ]
    last_by_kind: dict[str, dict[str, Any]] = {}
    for r in runs:
        last_by_kind.setdefault(r["kind"], r)
    for kind, r in last_by_kind.items():
        if r["status"] == "failed":
            label = RUN_LABELS.get(kind, kind)
            problems.append({"severity": "error", "text": f"The last {label} failed: {(r['error'] or '')[:200]}"})

    level = "ok"
    if any(p["severity"] == "warning" for p in problems):
        level = "warning"
    if any(p["severity"] == "error" for p in problems):
        level = "error"
    return {
        "checked_at": now,
        "level": level,
        "expected_through": expected,
        "daily_at": daily_at,
        "problems": problems,
        "cohorts": cohorts,
        "schemes": schemes,
        "data": {"last_prices": last_prices, "last_fx": last_fx, "calendar_end": calendar_end},
        "unclassified_equities": unclassified,
        "runs": runs,
    }
