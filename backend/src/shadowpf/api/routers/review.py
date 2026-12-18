"""Programme review for MF leadership: leaderboard, comparison, breaches and exports."""

from __future__ import annotations

import csv
import io
import uuid
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from shadowpf.db.models import Cohort, Portfolio, User
from shadowpf.services import views

from ..auth import Principal
from ..deps import DbDep, PrincipalDep, require, review_cutoff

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


@router.get("/{cohort_id}/leaderboard")
def leaderboard(
    cohort_id: uuid.UUID, s: DbDep, principal: PrincipalDep, vs: Literal["fund", "benchmark"] = "fund"
) -> dict[str, Any]:
    c, upto = _cohort(s, principal, cohort_id)
    out = views.leaderboard(s, c, upto, vs)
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
    s: DbDep,
    principal: PrincipalDep,
    vs: Annotated[Literal["fund", "benchmark"], Query()] = "fund",
) -> StreamingResponse:
    board = leaderboard(cohort_id, s, principal, vs)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(EXPORT_COLUMNS)
    for r in board["rows"]:
        w.writerow([_cell(r.get(k)) for k in EXPORT_COLUMNS])
    name = f"leaderboard-{board['as_of']}-vs-{vs}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
