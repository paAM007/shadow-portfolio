"""Programme review for MF leadership: leaderboard, comparison, breaches and exports."""

from __future__ import annotations

import csv
import io
import uuid
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from shadowpf.db.models import Cohort, ManagerAssessment, Portfolio, User
from shadowpf.services import views
from shadowpf.services.audit_log import audit

from ..auth import Principal
from ..deps import DbDep, PrincipalDep, client_ip, require, review_cutoff

router = APIRouter(prefix="/cohorts", tags=["review"], dependencies=[Depends(require("reviewer", "compliance"))])


def _cohort(s: Session, principal: Principal, cohort_id: uuid.UUID) -> tuple[Cohort, date]:
    c = s.get(Cohort, cohort_id)
    if c is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Programme not found.")
    upto = review_cutoff(c, principal, date.today())
    if upto is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Results for this programme are not visible yet.")
    return c, upto


def _owners(s: Session, cohort_id: uuid.UUID) -> dict[uuid.UUID, str]:
    rows = s.execute(
        select(Portfolio.id, User.name)
        .join(User, User.id == Portfolio.owner_id)
        .where(Portfolio.cohort_id == cohort_id)
    ).all()
    return {pid: name for pid, name in rows}


# ------------------------------------------------------------------------------- leadership's calls
Call = Literal["hire", "shortlist", "watch", "not_now"]
LeadershipOnly = Annotated[Principal, Depends(require("reviewer"))]


class CallIn(BaseModel):
    portfolio_id: uuid.UUID
    call: Call
    reason: str = Field(min_length=10, max_length=2000)


def _call_out(a: ManagerAssessment, names: dict[uuid.UUID, str], me: uuid.UUID | None) -> dict[str, Any]:
    return {
        "id": a.id,
        "call": a.call,
        "reason": a.reason,
        "as_of": a.as_of,
        "created_at": a.created_at,
        "by": "you" if a.author_id == me else names.get(a.author_id),
    }


@router.get("/{cohort_id}/calls")
def calls(cohort_id: uuid.UUID, s: DbDep, principal: LeadershipOnly) -> dict[str, Any]:
    """Leadership's calls on each manager: the latest one and up to five before it, newest first."""
    c, _ = _cohort(s, principal, cohort_id)
    rows = s.scalars(
        select(ManagerAssessment)
        .join(Portfolio, Portfolio.id == ManagerAssessment.portfolio_id)
        .where(Portfolio.cohort_id == c.id)
        .order_by(ManagerAssessment.created_at.desc(), ManagerAssessment.id.desc())
    ).all()
    names = dict(s.execute(select(User.id, User.name).where(User.id.in_({r.author_id for r in rows}))).all())
    out: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        hist = out.setdefault(str(r.portfolio_id), [])
        if len(hist) < 6:
            hist.append(_call_out(r, names, principal.user_id))
    return {"calls": out}


@router.post("/{cohort_id}/calls", status_code=status.HTTP_201_CREATED)
def record_call(
    cohort_id: uuid.UUID, body: CallIn, request: Request, s: DbDep, principal: LeadershipOnly
) -> dict[str, Any]:
    """Record leadership's call on a manager. Append-only: a new call supersedes, never replaces."""
    c, upto = _cohort(s, principal, cohort_id)
    p = s.get(Portfolio, body.portfolio_id)
    if p is None or p.cohort_id != c.id or p.kind != "shadow":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That manager is not in this programme.")
    a = ManagerAssessment(
        portfolio_id=p.id, call=body.call, reason=body.reason.strip(), as_of=upto, author_id=principal.user_id
    )
    s.add(a)
    s.flush()
    s.refresh(a)
    audit(
        s,
        principal.actor,
        "manager.call",
        "portfolio",
        str(p.id),
        {"code": p.code, "call": a.call, "reason": a.reason, "as_of": upto.isoformat(), "id": a.id},
        client_ip(request),
    )
    return _call_out(a, {}, principal.user_id)


RankBy = Literal["return", "excess", "information_ratio", "sharpe"]


@router.get("/{cohort_id}/leaderboard")
def leaderboard(
    cohort_id: uuid.UUID,
    s: DbDep,
    principal: PrincipalDep,
    vs: Literal["fund", "benchmark"] = "fund",
    rank_by: RankBy = "return",
) -> dict[str, Any]:
    c, upto = _cohort(s, principal, cohort_id)
    out = views.leaderboard(s, c, upto, vs, rank_by)
    owners = _owners(s, c.id)
    for r in out["rows"]:
        r["participant"] = owners.get(r["portfolio_id"])
    return out


@router.get("/{cohort_id}/series")
def series(cohort_id: uuid.UUID, s: DbDep, principal: PrincipalDep) -> dict[str, Any]:
    c, upto = _cohort(s, principal, cohort_id)
    return views.cohort_series(s, c, upto)


@router.get("/{cohort_id}/breaches")
def breaches(cohort_id: uuid.UUID, s: DbDep, principal: PrincipalDep) -> list[dict[str, Any]]:
    c, upto = _cohort(s, principal, cohort_id)
    return views.cohort_breaches(s, c, upto)


EXPORT_COLUMNS = [
    "rank",
    "code",
    "participant",
    "name",
    "verdict",
    "nav",
    "total_return",
    "annualised_return",
    "excess_return",
    "volatility",
    "sharpe",
    "sortino",
    "max_drawdown",
    "tracking_error",
    "information_ratio",
    "beta",
    "alpha",
    "active_t_stat",
    "excess_ci_low",
    "excess_ci_high",
    "turnover",
    "breaches",
    "open_breaches",
    "decisions",
    "hit_rate",
]


def _cell(v: Any) -> str:
    text = "" if v is None else str(v)
    # Neutralise spreadsheet formula injection in free-text cells.
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") and not _is_number(text) else text


def _is_number(t: str) -> bool:
    try:
        float(t)
    except ValueError:
        return False
    return True


@router.get("/{cohort_id}/export.csv")
def export_csv(
    cohort_id: uuid.UUID,
    request: Request,
    s: DbDep,
    principal: PrincipalDep,
    vs: Annotated[Literal["fund", "benchmark"], Query()] = "fund",
    rank_by: RankBy = "return",
) -> StreamingResponse:
    board = leaderboard(cohort_id, s, principal, vs, rank_by)
    # Results leave the platform here: record who took them and which view.
    audit(
        s,
        principal.actor,
        "results.exported",
        "cohort",
        str(cohort_id),
        {"format": "csv", "vs": vs, "rank_by": rank_by, "as_of": board["as_of"], "rows": len(board["rows"])},
        client_ip(request),
    )
    # Leadership's own export carries its calls; compliance never sees them.
    latest: dict[str, ManagerAssessment] = {}
    if principal.has("reviewer"):
        for a in s.scalars(
            select(ManagerAssessment)
            .join(Portfolio, Portfolio.id == ManagerAssessment.portfolio_id)
            .where(Portfolio.cohort_id == cohort_id)
            .order_by(ManagerAssessment.created_at, ManagerAssessment.id)
        ):
            latest[str(a.portfolio_id)] = a
    extra = ["leadership_call", "leadership_reason"] if principal.has("reviewer") else []
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(EXPORT_COLUMNS + extra)
    for r in board["rows"]:
        c = latest.get(str(r["portfolio_id"]))
        tail = [_cell(c.call), _cell(c.reason)] if c else ["", ""]
        w.writerow([_cell(r.get(k)) for k in EXPORT_COLUMNS] + (tail if extra else []))
    name = f"leaderboard-{board['as_of']}-vs-{vs}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
