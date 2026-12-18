"""Writing to and verifying the tamper-evident audit log."""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from shadowpf.db.models import AuditEvent
from shadowpf.domain.audit import ChainRecord, ChainVerification, canonical, verify_chain

from .codec import jsonable


def audit(
    s: Session,
    actor: str,
    action: str,
    entity: str,
    entity_id: str,
    payload: Mapping[str, Any] | None = None,
    ip: str | None = None,
) -> int:
    """Append one event. The database computes the chained hash under a lock (``audit_append``)."""
    body = canonical(jsonable(dict(payload or {})))
    seq = s.execute(
        text("SELECT audit_append(:a, :act, :e, :eid, :ip, :p)"),
        {"a": actor, "act": action, "e": entity, "eid": entity_id, "ip": ip, "p": body},
    ).scalar_one()
    return int(seq)


def verify(s: Session) -> ChainVerification:
    """Re-verify the whole chain from the stored canonical text, as an auditor would.

    The stored text was produced by ``canonical``; parsing it and re-serialising it reproduces the
    same bytes, so ``verify_chain`` recomputes exactly the hash the database stored.
    """

    def records() -> Iterator[ChainRecord]:
        q = select(AuditEvent.seq, AuditEvent.prev_hash, AuditEvent.hash, AuditEvent.payload_text).order_by(
            AuditEvent.seq
        )
        for seq, prev, h, body in s.execute(q.execution_options(yield_per=2000)):
            yield ChainRecord(seq=seq, prev_hash=prev, hash=h, payload=json.loads(body))

    return verify_chain(records())
