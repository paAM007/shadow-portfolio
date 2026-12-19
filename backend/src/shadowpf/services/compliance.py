"""Compliance review of limit overrides and breaches.

Every soft-limit override (an order placed past a house limit with a written reason) and every
breach is an item compliance must look at. A review records a decision and a comment; reviews are
append-only, so a later review of the same item supersedes an earlier one and both stay on record.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from shadowpf.db.models import BreachRow, ComplianceReview, JournalEntryRow, OrderRow, Portfolio, User

from .audit_log import audit

Decision = Literal["accepted", "action_required", "escalated"]
SubjectKind = Literal["override", "breach"]
DECISIONS: tuple[str, ...] = ("accepted", "action_required", "escalated")


class ReviewError(Exception):
    pass


def _latest_reviews(s: Session, portfolio_ids: list[uuid.UUID]) -> dict[tuple[str, str], dict[str, Any]]:
    if not portfolio_ids:
        return {}
    rows = s.execute(
        select(ComplianceReview, User.name)
        .outerjoin(User, User.id == ComplianceReview.reviewer_id)  # a participant cannot see staff names
        .where(ComplianceReview.portfolio_id.in_(portfolio_ids))
        .order_by(ComplianceReview.id)
    ).all()
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for r, name in rows:
        key = (r.subject_kind, r.subject_id)
        history = out.get(key, {}).get("history", [])
        item = {
            "id": r.id,
            "decision": r.decision,
            "comment": r.comment,
            "reviewer": name or "Compliance",
            "at": r.created_at,
        }
        out[key] = item | {"history": [*history, item]}
    return out


def _overridden_rules(pre_trade: dict[str, Any] | None) -> list[dict[str, Any]]:
    checks = (pre_trade or {}).get("checks") or []
    return [
        {
            "name": c.get("name"),
            "limit": c.get("limit"),
            "direction": c.get("direction"),
            "before": (c.get("before") or {}).get("value"),
            "after": (c.get("after") or {}).get("value"),
            "subject": (c.get("after") or {}).get("subject"),
        }
        for c in checks
        if c.get("needs_override")
    ]


def queue(s: Session, cohort_id: uuid.UUID, upto: date, sla_days: int = 5) -> dict[str, Any]:
    """Everything compliance should look at in a cohort, newest first, with the latest review of each.

    An item still without a decision ``sla_days`` after it happened is flagged as late.
    """
    portfolios = {
        p.id: p
        for p in s.scalars(select(Portfolio).where(Portfolio.cohort_id == cohort_id, Portfolio.kind == "shadow"))
    }
    ids = list(portfolios)
    owners: dict[uuid.UUID | None, str] = dict(
        s.execute(select(User.id, User.name).where(User.id.in_([p.owner_id for p in portfolios.values()]))).all()
    )
    reviews = _latest_reviews(s, ids)
    items: list[dict[str, Any]] = []

    overrides = s.execute(
        select(JournalEntryRow, OrderRow.status, OrderRow.pre_trade)
        .outerjoin(OrderRow, OrderRow.id == JournalEntryRow.order_id)
        .where(JournalEntryRow.portfolio_id.in_(ids), JournalEntryRow.override_reason.is_not(None))
        .order_by(JournalEntryRow.created_at.desc())
    ).all()
    for e, status, pre_trade in overrides:
        if e.created_at.date() > upto:
            continue
        p = portfolios[e.portfolio_id]
        rev = reviews.get(("override", e.id))
        items.append(
            {
                "kind": "override",
                "id": e.id,
                "portfolio_id": p.id,
                "code": p.code,
                "participant": owners.get(p.owner_id),
                "on": e.created_at.date(),
                "title": e.summary,
                "detail": e.override_reason,
                "thesis": e.thesis,
                "order_status": status,
                "rules": _overridden_rules(pre_trade),
                "overdue": False,
                "open": True,
                "review": rev,
            }
        )

    breaches = s.scalars(
        select(BreachRow)
        .where(BreachRow.portfolio_id.in_(ids), BreachRow.opened_on <= upto)
        .order_by(BreachRow.opened_on.desc())
    ).all()
    for b in breaches:
        p = portfolios[b.portfolio_id]
        still_open = b.closed_on is None or b.closed_on > upto
        rev = reviews.get(("breach", str(b.id)))
        items.append(
            {
                "kind": "breach",
                "id": str(b.id),
                "portfolio_id": p.id,
                "code": p.code,
                "participant": owners.get(p.owner_id),
                "on": b.opened_on,
                "title": f"{b.rule_name} ({'SEBI' if b.severity == 'hard' else 'house'} limit)",
                "detail": b.subject,
                "worst_value": float(b.worst_value),
                "limit": float(b.limit),
                "severity": b.severity,
                "cure_by": b.cure_by,
                "closed_on": b.closed_on if not still_open else None,
                "overdue": still_open and b.cure_by < upto,
                "open": still_open,
                "review": rev,
            }
        )
    for i in items:
        i["waiting_days"] = (upto - i["on"]).days if i["review"] is None else None
        i["late"] = i["waiting_days"] is not None and i["waiting_days"] > sla_days
    items.sort(key=lambda i: (i["on"], i["kind"]), reverse=True)
    pending = [i for i in items if i["review"] is None]
    return {
        "as_of": upto,
        "sla_days": sla_days,
        "items": items,
        "counts": {
            "pending": len(pending),
            "pending_overrides": sum(1 for i in pending if i["kind"] == "override"),
            "pending_breaches": sum(1 for i in pending if i["kind"] == "breach"),
            "late": sum(1 for i in pending if i["late"]),
            "action_required": sum(1 for i in items if i["review"] and i["review"]["decision"] == "action_required"),
            "escalated": sum(1 for i in items if i["review"] and i["review"]["decision"] == "escalated"),
            "overdue_breaches": sum(1 for i in items if i["kind"] == "breach" and i["overdue"]),
            "total": len(items),
        },
    }


def record(
    s: Session,
    reviewer_id: uuid.UUID,
    actor: str,
    kind: SubjectKind,
    subject_id: str,
    decision: Decision,
    comment: str,
    ip: str | None = None,
) -> ComplianceReview:
    """Record compliance's decision on one override or breach and write it to the audit log."""
    if kind == "override":
        e = s.get(JournalEntryRow, subject_id)
        if e is None or not e.override_reason:
            raise ReviewError("No such override.")
        portfolio_id = e.portfolio_id
    else:
        try:
            b = s.get(BreachRow, int(subject_id))
        except ValueError:
            b = None
        if b is None:
            raise ReviewError("No such breach.")
        portfolio_id = b.portfolio_id
    if decision not in DECISIONS:
        raise ReviewError("Unknown decision.")
    text = comment.strip()
    if len(text) < 10:
        raise ReviewError("Write at least a sentence on why.")
    row = ComplianceReview(
        portfolio_id=portfolio_id,
        subject_kind=kind,
        subject_id=subject_id,
        decision=decision,
        comment=text,
        reviewer_id=reviewer_id,
    )
    s.add(row)
    s.flush()
    audit(
        s,
        actor,
        "compliance.reviewed",
        kind,
        subject_id,
        {"decision": decision, "comment": text, "portfolio": str(portfolio_id), "review_id": row.id},
        ip,
    )
    return row


def reviews_for_portfolio(s: Session, portfolio_id: uuid.UUID) -> dict[str, dict[str, Any]]:
    """Latest review per item of one portfolio, keyed ``"<kind>:<id>"``, for the participant's own screens."""
    return {f"{k}:{i}": v for (k, i), v in _latest_reviews(s, [portfolio_id]).items()}
