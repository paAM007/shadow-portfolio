"""Compliance and audit: the tamper-evident audit log and decision-journal verification."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from shadowpf.db.models import AuditEvent
from shadowpf.services.audit_log import verify
from shadowpf.services.orders import verify_journal

from ..deps import DbDep, PrincipalDep, require, visible_portfolio

router = APIRouter(tags=["compliance"])
auditors = [Depends(require("compliance", "operator"))]


def _event(e: AuditEvent) -> dict[str, Any]:
    return {
        "seq": e.seq,
        "at": e.at,
        "actor": e.actor,
        "action": e.action,
        "entity": e.entity,
        "entity_id": e.entity_id,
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
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> dict[str, Any]:
    q = select(AuditEvent)
    if before_seq:
        q = q.where(AuditEvent.seq < before_seq)
    if action:
        q = q.where(AuditEvent.action == action)
    if entity_id:
        q = q.where(AuditEvent.entity_id == entity_id)
    rows = s.scalars(q.order_by(AuditEvent.seq.desc()).limit(limit)).all()
    return {"events": [_event(e) for e in rows], "next_before_seq": rows[-1].seq if len(rows) == limit else None}


@router.get("/audit/verify", dependencies=auditors)
def audit_verify(s: DbDep) -> dict[str, Any]:
    r = verify(s)
    return {"ok": r.ok, "checked": r.checked, "first_bad_seq": r.first_bad_seq, "reason": r.reason}


@router.get("/audit/export.jsonl", dependencies=auditors)
def audit_export(s: DbDep) -> StreamingResponse:
    """The whole chain, one record per line, for verification outside the platform.

    Each line carries ``seq``, ``prev_hash``, ``hash`` and the exact ``payload_text`` that was hashed:
    sha256(prev_hash + "|" + seq + "|" + payload_text) must equal ``hash`` and chain from 64 zeros.
    """
    rows = s.execute(
        select(AuditEvent.seq, AuditEvent.prev_hash, AuditEvent.hash, AuditEvent.payload_text).order_by(AuditEvent.seq)
    ).all()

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
