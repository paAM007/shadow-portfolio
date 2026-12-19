"""A portfolio's screens and its order ticket."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from shadowpf.core.settings import get_settings
from shadowpf.db.models import AiSummaryRecord, Cohort, Portfolio, User
from shadowpf.domain.costs import Side
from shadowpf.domain.instruments import DerivativePurpose
from shadowpf.domain.journal import Horizon, JournalDraft, Outcome
from shadowpf.services import insights, views
from shadowpf.services import orders as order_service
from shadowpf.services.audit_log import audit
from shadowpf.services.cycle import scheme_config
from shadowpf.services.orders import OrderError, OrderRequest, check_to_json

from ..auth import Principal
from ..deps import DbDep, PrincipalDep, client_ip, review_cutoff, visible_portfolio

router = APIRouter(prefix="/portfolios", tags=["portfolios"])


class Access:
    def __init__(self, p: Portfolio, cohort: Cohort, upto: date, owner: bool) -> None:
        self.p, self.cohort, self.upto, self.owner = p, cohort, upto, owner


def access(s: Session, principal: Principal, portfolio_id: uuid.UUID) -> Access:
    p = visible_portfolio(s, portfolio_id)
    cohort = s.get(Cohort, p.cohort_id)
    if cohort is None or cohort.last_run_date is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "This programme has not started yet.")
    owner = p.kind == "shadow" and p.owner_id == principal.user_id
    if owner or (p.kind == "real_fund" and not principal.has("reviewer", "compliance")):
        upto: date | None = cohort.last_run_date
    elif principal.has("reviewer", "compliance"):
        upto = review_cutoff(cohort, principal, date.today())
    else:  # pragma: no cover - row-level security already hid it
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Portfolio not found.")
    if upto is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Results for this programme are not visible yet.")
    return Access(p, cohort, upto, owner)


@router.get("/{portfolio_id}/overview")
def overview(portfolio_id: uuid.UUID, s: DbDep, principal: PrincipalDep) -> dict[str, Any]:
    a = access(s, principal, portfolio_id)
    out = views.overview(s, a.p, a.cohort, a.upto)
    out["fund_mix"] = views.fund_mix(s, a.cohort, a.upto) if a.cohort.real_fund_visibility != "none" else None
    out["viewer"] = {"owner": a.owner, "can_trade": a.owner and a.cohort.status == "active"}
    return out


@router.get("/{portfolio_id}/series")
def series(portfolio_id: uuid.UUID, s: DbDep, principal: PrincipalDep) -> dict[str, Any]:
    a = access(s, principal, portfolio_id)
    return views.series(s, a.p, a.cohort, a.upto)


@router.get("/{portfolio_id}/holdings")
def holdings(portfolio_id: uuid.UUID, s: DbDep, principal: PrincipalDep) -> dict[str, Any]:
    a = access(s, principal, portfolio_id)
    # Side-by-side real fund weights only where the caller may see the real fund's holdings.
    compare = principal.has("reviewer", "compliance") or a.cohort.real_fund_visibility == "holdings"
    return views.holdings(s, a.p, a.cohort, a.upto, compare and a.p.kind == "shadow")


@router.get("/{portfolio_id}/limits")
def limits(portfolio_id: uuid.UUID, s: DbDep, principal: PrincipalDep) -> dict[str, Any]:
    a = access(s, principal, portfolio_id)
    return views.limits(s, a.p, a.upto)


@router.get("/{portfolio_id}/liquidity")
def liquidity(portfolio_id: uuid.UUID, s: DbDep, principal: PrincipalDep) -> dict[str, Any]:
    a = access(s, principal, portfolio_id)
    return views.liquidity(s, a.p, a.cohort, a.upto)


@router.get("/{portfolio_id}/attribution")
def attribution(portfolio_id: uuid.UUID, s: DbDep, principal: PrincipalDep) -> dict[str, Any]:
    a = access(s, principal, portfolio_id)
    if not principal.has("reviewer", "compliance") and a.cohort.real_fund_visibility != "holdings":
        # Attribution against the real fund reveals its sector weights.
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Attribution is shown to reviewers in this programme.")
    result = views.attribution(s, a.p, a.cohort, a.upto)
    if result is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not enough history yet.")
    return result


@router.get("/{portfolio_id}/decision-quality")
def decision_quality(portfolio_id: uuid.UUID, s: DbDep, principal: PrincipalDep) -> dict[str, Any]:
    a = access(s, principal, portfolio_id)
    return views.decision_quality(s, a.p, a.upto)


@router.get("/{portfolio_id}/orders")
def list_orders(
    portfolio_id: uuid.UUID,
    s: DbDep,
    principal: PrincipalDep,
    status_: Annotated[
        str | None, Query(alias="status", pattern="^(active|open|partially_filled|filled|expired|cancelled|rejected)$")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[dict[str, Any]]:
    a = access(s, principal, portfolio_id)
    return views.orders(s, a.p, status_, limit)


@router.get("/{portfolio_id}/journal")
def journal(
    portfolio_id: uuid.UUID,
    s: DbDep,
    principal: PrincipalDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    a = access(s, principal, portfolio_id)
    return views.journal(s, a.p, a.upto, limit, offset)


# ------------------------------------------------------------------------------------ order ticket
class JournalIn(BaseModel):
    thesis: str = Field(max_length=4000)
    conviction: int = Field(ge=1, le=5)
    horizon: Horizon
    exit_trigger: str = Field(max_length=2000)
    override_reason: str | None = Field(default=None, max_length=2000)


class OrderIn(BaseModel):
    instrument_id: str = Field(min_length=1, max_length=40)
    side: Literal["buy", "sell"]
    quantity: Decimal | None = Field(default=None, gt=0, max_digits=20, decimal_places=3)
    amount: Decimal | None = Field(default=None, gt=0, max_digits=20, decimal_places=2)  # rupees
    purpose: DerivativePurpose | None = None
    limit_price: Decimal | None = Field(default=None, gt=0, max_digits=20, decimal_places=4)
    valid_sessions: int = Field(default=5, ge=1, le=20)

    @model_validator(mode="after")
    def _one_size(self) -> OrderIn:
        if (self.quantity is None) == (self.amount is None):
            raise ValueError("Give either a quantity or an amount, not both.")
        return self

    def request(self) -> OrderRequest:
        return OrderRequest(
            instrument_id=self.instrument_id,
            side=Side(self.side),
            quantity=self.quantity,
            amount=self.amount,
            purpose=self.purpose,
            limit_price=self.limit_price,
            valid_sessions=self.valid_sessions,
        )


class PlaceIn(OrderIn):
    journal: JournalIn


def _owned(s: Session, principal: Principal, portfolio_id: uuid.UUID) -> Access:
    a = access(s, principal, portfolio_id)
    if not a.owner:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the participant who runs this portfolio can trade in it.")
    if a.cohort.status != "active":
        raise HTTPException(status.HTTP_409_CONFLICT, "This programme is closed for trading.")
    return a


def _order_error(exc: OrderError) -> HTTPException:
    detail: dict[str, Any] = {"message": str(exc), "problems": exc.problems}
    if exc.check is not None:
        detail["check"] = check_to_json(exc.check)
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail)


@router.post("/{portfolio_id}/orders/preview")
def preview(portfolio_id: uuid.UUID, body: OrderIn, s: DbDep, principal: PrincipalDep) -> dict[str, Any]:
    a = _owned(s, principal, portfolio_id)
    config = scheme_config(s, a.cohort.scheme_id)
    try:
        check, trade_date, _, _ = order_service.preview(s, config, a.p, body.request())
    except OrderError as exc:
        raise _order_error(exc) from None
    return {"trade_date": trade_date, "check": check_to_json(check)}


@router.post("/{portfolio_id}/orders", status_code=status.HTTP_201_CREATED)
def place(
    portfolio_id: uuid.UUID, body: PlaceIn, request: Request, s: DbDep, principal: PrincipalDep
) -> dict[str, Any]:
    a = _owned(s, principal, portfolio_id)
    config = scheme_config(s, a.cohort.scheme_id)
    j = body.journal
    draft = JournalDraft(j.thesis, j.conviction, j.horizon, j.exit_trigger, j.override_reason)
    try:
        placed = order_service.place(
            s, config, a.p.id, principal.user_id, principal.actor, body.request(), draft, ip=client_ip(request)
        )
    except OrderError as exc:
        raise _order_error(exc) from None
    return {
        "order_id": placed.order.id,
        "journal_id": placed.journal.id,
        "trade_date": placed.order.trade_date,
        "journal_hash": placed.journal.hash,
        "check": check_to_json(placed.check),
    }


@router.post("/{portfolio_id}/orders/{order_id}/cancel")
def cancel(
    portfolio_id: uuid.UUID, order_id: str, request: Request, s: DbDep, principal: PrincipalDep
) -> dict[str, Any]:
    a = _owned(s, principal, portfolio_id)
    try:
        row = order_service.cancel(s, a.p.id, order_id, principal.user_id, principal.actor, client_ip(request))
    except OrderError as exc:
        raise _order_error(exc) from None
    return {"order_id": row.id, "status": row.status}


class NoteIn(BaseModel):
    text: str = Field(min_length=10, max_length=4000)
    outcome: Outcome | None = None


@router.post("/{portfolio_id}/journal/{entry_id}/notes", status_code=status.HTTP_201_CREATED)
def add_note(
    portfolio_id: uuid.UUID, entry_id: str, body: NoteIn, request: Request, s: DbDep, principal: PrincipalDep
) -> dict[str, Any]:
    a = access(s, principal, portfolio_id)
    if not a.owner:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the author can add notes.")
    try:
        note = order_service.add_note(
            s, a.p.id, entry_id, principal.user_id, principal.actor, body.text, body.outcome, client_ip(request)
        )
    except OrderError as exc:
        raise _order_error(exc) from None
    return {"id": note.id}


# ------------------------------------------------------------------------------------ AI summary
def _summary_reader(s: Session, principal: Principal, portfolio_id: uuid.UUID) -> Access:
    a = access(s, principal, portfolio_id)
    if a.p.kind != "shadow":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only a manager's portfolio has a decision journal.")
    if not (a.owner or principal.has("reviewer", "compliance")):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your role does not allow this.")
    return a


def _summary_out(s: Session, principal: Principal, r: AiSummaryRecord) -> dict[str, Any]:
    by = s.get(User, r.requested_by)  # row-level security hides other people from a manager
    return {
        "text": r.text,
        "model": r.model,
        "entries": r.entries,
        "total_entries": r.total_entries,
        "as_of": r.as_of,
        "created_at": r.created_at,
        "by": "you" if r.requested_by == principal.user_id else (by.name if by else None),
    }


@router.get("/{portfolio_id}/insights")
def latest_ai_summary(portfolio_id: uuid.UUID, s: DbDep, principal: PrincipalDep) -> dict[str, Any] | None:
    """The latest kept summary this person may read, or null.

    Leadership sees nothing written from results past their cut-off; a manager sees only summaries they
    asked for, so they do not learn when leadership looked at them.
    """
    a = _summary_reader(s, principal, portfolio_id)
    q = select(AiSummaryRecord).where(AiSummaryRecord.portfolio_id == a.p.id, AiSummaryRecord.as_of <= a.upto)
    if not principal.has("reviewer", "compliance"):
        q = q.where(AiSummaryRecord.requested_by == principal.user_id)
    r = s.scalars(q.order_by(AiSummaryRecord.created_at.desc(), AiSummaryRecord.id.desc()).limit(1)).first()
    return _summary_out(s, principal, r) if r else None


@router.post("/{portfolio_id}/insights")
def ai_summary(portfolio_id: uuid.UUID, request: Request, s: DbDep, principal: PrincipalDep) -> dict[str, Any]:
    """An AI summary of the manager's reasoning, from their journal. For the manager, leadership and compliance."""
    a = _summary_reader(s, principal, portfolio_id)
    owner = s.get(User, a.p.owner_id) if a.p.owner_id else None
    try:
        out = insights.summarise(
            s, get_settings(), a.p, a.cohort, owner.name if owner else a.p.code, a.upto, principal.actor
        )
    except insights.InsightsError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    rec = AiSummaryRecord(
        portfolio_id=a.p.id,
        as_of=out.as_of,
        entries=out.entries,
        total_entries=out.total_entries,
        model=out.model[:200],
        text=out.text,
        requested_by=principal.user_id,
    )
    s.add(rec)
    s.flush()
    s.refresh(rec)
    audit(
        s,
        principal.actor,
        "ai.summary",
        "portfolio",
        str(a.p.id),
        {"code": a.p.code, "entries": out.entries, "model": out.model, "as_of": out.as_of.isoformat(), "id": rec.id},
        client_ip(request),
    )
    return _summary_out(s, principal, rec)
