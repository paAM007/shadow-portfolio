"""Compliance and audit: override and breach reviews, the tamper-evident audit log, journal verification."""

from __future__ import annotations

import contextlib
import json
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from shadowpf.core.settings import get_settings
from shadowpf.db.models import AuditEvent, Cohort, Portfolio, User
from shadowpf.services import compliance as review_service
from shadowpf.services.audit_log import audit, verify
from shadowpf.services.orders import verify_journal

from ..auth import Principal
from ..deps import DbDep, PrincipalDep, client_ip, require, review_cutoff, visible_portfolio

router = APIRouter(tags=["compliance"])
auditors = [Depends(require("compliance", "operator"))]


def _labels(s: Session, rows: list[AuditEvent]) -> tuple[dict[str, str], dict[str, str]]:
    """Readable names for the people and portfolios an audit page mentions."""
    subjects = {e.actor for e in rows}
    actors = dict(s.execute(select(User.subject, User.name).where(User.subject.in_(subjects))).all())
    pids: set[uuid.UUID] = set()
    for e in rows:
        candidates = [e.entity_id] if e.entity == "portfolio" else []
        if isinstance(e.payload, dict) and isinstance(e.payload.get("portfolio"), str):
            candidates.append(e.payload["portfolio"])
        for c in candidates:
            with contextlib.suppress(ValueError):
                pids.add(uuid.UUID(c))
    codes = {str(i): c for i, c in s.execute(select(Portfolio.id, Portfolio.code).where(Portfolio.id.in_(pids))).all()}
    return actors, codes


def _event(e: AuditEvent, actors: dict[str, str], codes: dict[str, str]) -> dict[str, Any]:
    label = codes.get(e.entity_id)
    if label is None and isinstance(e.payload, dict) and isinstance(e.payload.get("portfolio"), str):
        label = codes.get(e.payload["portfolio"])
    return {
        "seq": e.seq,
        "at": e.at,
        "actor": e.actor,
        "actor_name": actors.get(e.actor),
        "action": e.action,
        "entity": e.entity,
        "entity_id": e.entity_id,
        "portfolio_code": label,
        "ip": e.ip,
        "payload": e.payload,
        "hash": e.hash,
        "prev_hash": e.prev_hash,
    }


@router.get("/audit", dependencies=auditors)
def audit_events(
    s: DbDep,
    before_seq: Annotated[int | None, Query(ge=1)] = None,
    action: Annotated[str | None, Query(max_length=80)] = None,
    entity_id: Annotated[str | None, Query(max_length=80)] = None,
    actor: Annotated[str | None, Query(max_length=320, description="a subject, or part of a person's name")] = None,
    portfolio: Annotated[str | None, Query(max_length=20, description="a portfolio code, e.g. P-02")] = None,
    since: Annotated[date | None, Query(description="first day, India time")] = None,
    until: Annotated[date | None, Query(description="last day, India time")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> dict[str, Any]:
    q = select(AuditEvent)
    if before_seq:
        q = q.where(AuditEvent.seq < before_seq)
    if action:
        q = q.where(AuditEvent.action == action)
    if entity_id:
        q = q.where(AuditEvent.entity_id == entity_id)
    if actor:
        needle = actor.strip()
        names = s.scalars(select(User.subject).where(or_(User.subject == needle, User.name.ilike(f"%{needle}%"))))
        q = q.where(AuditEvent.actor.in_([needle, *names]))
    if portfolio:
        ids = [str(i) for i in s.scalars(select(Portfolio.id).where(Portfolio.code == portfolio.strip().upper()))]
        prefixes = [f"{portfolio.strip().upper()}-%"]  # order and journal ids start with the code
        q = q.where(
            or_(
                AuditEvent.entity_id.in_(ids),
                AuditEvent.payload["portfolio"].astext.in_(ids),
                *[AuditEvent.entity_id.like(p) for p in prefixes],
            )
        )
    # Days are India days: the audit page and the people reading it work in IST.
    ist = timedelta(hours=5, minutes=30)
    if since:
        q = q.where(AuditEvent.at >= datetime.combine(since, time.min, UTC) - ist)
    if until:
        q = q.where(AuditEvent.at < datetime.combine(until + timedelta(days=1), time.min, UTC) - ist)
    rows = list(s.scalars(q.order_by(AuditEvent.seq.desc()).limit(limit)).all())
    actors, codes = _labels(s, rows)
    return {
        "events": [_event(e, actors, codes) for e in rows],
        "next_before_seq": rows[-1].seq if len(rows) == limit else None,
    }


@router.get("/audit/actions", dependencies=auditors)
def audit_actions(s: DbDep) -> list[str]:
    """Every action that appears in the log, for the filter."""
    return sorted(s.scalars(select(AuditEvent.action).distinct()))


@router.get("/audit/verify", dependencies=auditors)
def audit_verify(s: DbDep) -> dict[str, Any]:
    r = verify(s)
    return {"ok": r.ok, "checked": r.checked, "first_bad_seq": r.first_bad_seq, "reason": r.reason}


@router.get("/audit/export.jsonl", dependencies=auditors)
def audit_export(s: DbDep, request: Request, principal: PrincipalDep) -> StreamingResponse:
    """The whole chain, one record per line, for verification outside the platform.

    Each line carries ``seq``, ``prev_hash``, ``hash`` and the exact ``payload_text`` that was hashed:
    sha256(prev_hash + "|" + seq + "|" + payload_text) must equal ``hash`` and chain from 64 zeros.
    """
    rows = s.execute(
        select(AuditEvent.seq, AuditEvent.prev_hash, AuditEvent.hash, AuditEvent.payload_text).order_by(AuditEvent.seq)
    ).all()
    # Recorded after the rows are read, so the export is exactly the chain as it stood when asked for.
    audit(s, principal.actor, "audit.exported", "audit_log", "chain", {"records": len(rows)}, client_ip(request))

    def lines() -> Iterator[str]:
        for seq, prev, h, text in rows:
            yield (
                json.dumps({"seq": seq, "prev_hash": prev, "hash": h, "payload_text": text}, ensure_ascii=False) + "\n"
            )

    return StreamingResponse(
        lines(),
        media_type="application/x-ndjson",
        headers={"Content-Disposition": 'attachment; filename="audit-chain.jsonl"'},
    )


@router.get("/portfolios/{portfolio_id}/journal/verify")
def journal_verify(portfolio_id: uuid.UUID, s: DbDep, principal: PrincipalDep) -> dict[str, Any]:
    p = visible_portfolio(s, portfolio_id)
    if not (principal.has("compliance", "reviewer") or p.owner_id == principal.user_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your role does not allow this.")
    r = verify_journal(s, p.id)
    return {"ok": r.ok, "checked": r.checked, "first_bad_seq": r.first_bad_seq, "reason": r.reason}


# ------------------------------------------------------------------------------------ reviews
@router.get("/cohorts/{cohort_id}/compliance", dependencies=[Depends(require("compliance", "reviewer"))])
def compliance_queue(cohort_id: uuid.UUID, s: DbDep, principal: PrincipalDep) -> dict[str, Any]:
    """Every override and breach in the programme with compliance's latest decision on it."""
    c = s.get(Cohort, cohort_id)
    if c is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Programme not found.")
    upto = review_cutoff(c, principal, date.today())
    if upto is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Results for this programme are not visible yet.")
    return review_service.queue(s, c.id, upto, get_settings().review_sla_days)


class ReviewIn(BaseModel):
    kind: Literal["override", "breach"]
    subject_id: str = Field(min_length=1, max_length=40)
    decision: Literal["accepted", "action_required", "escalated"]
    comment: str = Field(min_length=10, max_length=2000)


@router.post("/compliance/reviews", status_code=status.HTTP_201_CREATED)
def record_review(
    body: ReviewIn, request: Request, s: DbDep, principal: Annotated[Principal, Depends(require("compliance"))]
) -> dict[str, Any]:
    try:
        row = review_service.record(
            s,
            principal.user_id,
            principal.actor,
            body.kind,
            body.subject_id,
            body.decision,
            body.comment,
            client_ip(request),
        )
    except review_service.ReviewError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    return {"id": row.id, "decision": row.decision}
