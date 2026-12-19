"""Writing to and verifying the tamper-evident audit log."""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from shadowpf.db.models import AuditEvent
from shadowpf.domain.audit import ChainRecord, ChainVerification, canonical, verify_chain

from .codec import jsonable

ENVELOPE_FIELDS = ("actor", "action", "entity", "entity_id", "ip")


def envelope(
    at: datetime,
    actor: str,
    action: str,
    entity: str,
    entity_id: str,
    payload: Mapping[str, Any] | None,
    ip: str | None,
) -> str:
    """The canonical text an audit event is sealed with: who, what, which record, from where, when, and the detail."""
    return canonical(
        {
            "v": 2,
            "at": at.astimezone(UTC).isoformat(),
            "actor": actor,
            "action": action,
            "entity": entity,
            "entity_id": entity_id,
            "ip": ip,
            "payload": jsonable(dict(payload or {})),
        }
    )


def audit(
    s: Session,
    actor: str,
    action: str,
    entity: str,
    entity_id: str,
    payload: Mapping[str, Any] | None = None,
    ip: str | None = None,
    at: datetime | None = None,
) -> int:
    """Append one event. The database chains its hash under a lock (``audit_seal``).

    ``at`` defaults to now. Only jobs running as the schema owner may give another time (the database
    refuses it from the application role).
    """
    body = envelope(at or datetime.now(UTC), actor, action, entity, entity_id, payload, ip)
    seq = s.execute(text("SELECT audit_seal(:p)"), {"p": body}).scalar_one()
    return int(seq)


def verify(s: Session) -> ChainVerification:
    """Re-verify the whole chain from the stored canonical text, as an auditor would.

    The stored text was produced by ``canonical``; parsing it and re-serialising it reproduces the
    same bytes, so ``verify_chain`` recomputes exactly the hash the database stored.
    """

    mismatch: list[int] = []

    def records() -> Iterator[ChainRecord]:
        q = select(AuditEvent).order_by(AuditEvent.seq)
        for e in s.scalars(q.execution_options(yield_per=2000)):
            sealed = json.loads(e.payload_text)
            if not mismatch and not _columns_match(e, sealed):
                mismatch.append(e.seq)
            yield ChainRecord(seq=e.seq, prev_hash=e.prev_hash, hash=e.hash, payload=sealed)

    r = verify_chain(records())
    if r.ok and mismatch:
        return ChainVerification(
            False,
            r.checked,
            mismatch[0],
            "the record's who, what or when differs from what was sealed (altered)",
        )
    return r


def _columns_match(e: AuditEvent, sealed: Any) -> bool:
    """A v2 record's columns must say exactly what its sealed envelope says."""
    if not isinstance(sealed, dict) or sealed.get("v") != 2:
        return True  # v1 records sealed only their payload; the hash check covers that
    try:
        at = datetime.fromisoformat(sealed["at"])
    except (KeyError, TypeError, ValueError):
        return False
    return (
        all((getattr(e, f) or None) == (sealed.get(f) or None) for f in ENVELOPE_FIELDS)
        and e.at == at
        and canonical(e.payload) == canonical(sealed.get("payload") or {})
    )
