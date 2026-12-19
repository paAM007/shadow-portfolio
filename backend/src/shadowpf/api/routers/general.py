"""The signed-in user, their programmes, and instrument search."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query
from sqlalchemy import case, func, or_, select

from shadowpf.db.models import Cohort, InstrumentRow, Portfolio
from shadowpf.services import views

from ..deps import DbDep, PrincipalDep

router = APIRouter(tags=["general"])


@router.get("/me")
def me(s: DbDep, principal: PrincipalDep) -> dict[str, Any]:
    mine = s.scalars(select(Portfolio).where(Portfolio.owner_id == principal.user_id, Portfolio.kind == "shadow")).all()
    cohorts = {c.id: c for c in s.scalars(select(Cohort))}
    return {
        "id": principal.user_id,
        "name": principal.name,
        "subject": principal.subject,
        "roles": sorted(principal.roles),
        "portfolios": [
            {
                "id": p.id,
                "code": p.code,
                "display_name": p.display_name,
                "cohort_id": p.cohort_id,
                "cohort": cohorts[p.cohort_id].name if p.cohort_id in cohorts else None,
            }
            for p in mine
        ],
        "cohorts": [
            {
                "id": c.id,
                "name": c.name,
                "scheme_id": c.scheme_id,
                "status": c.status,
                "start_date": c.start_date,
                "end_date": c.end_date,
                "last_run_date": c.last_run_date,
                "real_fund_visibility": c.real_fund_visibility,
                "reviewer_visibility": c.reviewer_visibility,
            }
            for c in cohorts.values()
            if principal.has("reviewer", "compliance", "admin", "operator") or any(p.cohort_id == c.id for p in mine)
        ],
    }


def _like(q: str) -> str:
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


DERIVATIVE_CLASSES = ("index_future", "stock_future", "index_option", "stock_option")


@router.get("/instruments")
def search_instruments(
    s: DbDep,
    principal: PrincipalDep,
    q: Annotated[str, Query(max_length=60)] = "",
    asset_class: Annotated[str | None, Query(max_length=30)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> list[dict[str, Any]]:
    stmt = select(InstrumentRow).where(InstrumentRow.active.is_(True))
    if q.strip():
        pat = _like(q.strip())
        stmt = stmt.where(
            or_(
                InstrumentRow.name.ilike(pat, escape="\\"),
                InstrumentRow.symbol.ilike(pat, escape="\\"),
                InstrumentRow.id.ilike(pat, escape="\\"),
            )
        )
    if asset_class:
        stmt = stmt.where(InstrumentRow.asset_class == asset_class)
    # Best match first: the exact symbol, then symbols and names that start with the text; cash
    # instruments before their futures and options; then shorter names.
    text_ = q.strip()
    prefix = _like(text_)[1:]
    relevance = case(
        (func.upper(InstrumentRow.symbol) == text_.upper(), 0),
        (InstrumentRow.symbol.ilike(prefix, escape="\\"), 1),
        (InstrumentRow.name.ilike(prefix, escape="\\"), 2),
        else_=3,
    )
    derivative = case((InstrumentRow.asset_class.in_(DERIVATIVE_CLASSES), 1), else_=0)
    rows = s.scalars(
        stmt.order_by(relevance, derivative, func.length(InstrumentRow.name), InstrumentRow.name).limit(limit)
    ).all()
    last = s.scalar(select(func.max(Cohort.last_run_date)))
    prices = views._latest_prices(s, {r.id for r in rows}, last) if last else {}
    info = views.instrument_names(s, {r.id for r in rows})
    return [{"id": r.id, **info.get(r.id, {}), "last_price": prices.get(r.id)} for r in rows]
