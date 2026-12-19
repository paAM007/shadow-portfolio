"""Placing and cancelling orders, with the mandatory decision journal."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from shadowpf.db.models import JournalEntryRow, JournalNoteRow, OrderRow, Portfolio, PortfolioDay
from shadowpf.domain.audit import GENESIS, ChainRecord, ChainVerification, link_hash, verify_chain
from shadowpf.domain.costs import Side
from shadowpf.domain.engine import OrderCheck, SchemeConfig, check_order
from shadowpf.domain.instruments import DerivativePurpose
from shadowpf.domain.journal import Horizon, JournalDraft, Outcome, validate_draft
from shadowpf.domain.market import MarketData
from shadowpf.domain.money import CRORE, rupees
from shadowpf.domain.orders import ACTIVE, Order, OrderStatus
from shadowpf.domain.portfolio import PortfolioState

from .audit_log import audit
from .market_store import load_market


class OrderError(ValueError):
    def __init__(self, message: str, check: OrderCheck | None = None, problems: list[str] | None = None) -> None:
        super().__init__(message)
        self.check = check
        self.problems = problems or []


@dataclass(frozen=True)
class OrderRequest:
    instrument_id: str
    side: Side
    quantity: Decimal | None = None
    amount: Decimal | None = None
    purpose: DerivativePurpose | None = None
    limit_price: Decimal | None = None
    valid_sessions: int = 5


def _journal_payload(
    journal_id: str,
    portfolio_id: uuid.UUID,
    seq: int,
    order_id: str | None,
    instrument_id: str,
    side: str,
    summary: str,
    thesis: str,
    conviction: int,
    horizon: str,
    exit_trigger: str,
    override_reason: str | None,
    created_at: datetime,
    author: uuid.UUID,
) -> dict[str, Any]:
    """The exact content the journal hash covers. ``verify_journal`` rebuilds it from the stored row."""
    return {
        "id": journal_id,
        "portfolio": str(portfolio_id),
        "seq": seq,
        "order_id": order_id,
        "instrument_id": instrument_id,
        "side": side,
        "summary": summary,
        "thesis": thesis,
        "conviction": conviction,
        "horizon": horizon,
        "exit_trigger": exit_trigger,
        "override_reason": override_reason,
        "created_at": created_at.astimezone(UTC).isoformat(),
        "author": str(author),
    }


def verify_journal(s: Session, portfolio_id: uuid.UUID) -> ChainVerification:
    """Recompute a portfolio's decision-journal hash chain from the stored entries."""

    def records() -> Iterator[ChainRecord]:
        q = select(JournalEntryRow).where(JournalEntryRow.portfolio_id == portfolio_id).order_by(JournalEntryRow.seq)
        for e in s.scalars(q):
            yield ChainRecord(
                seq=e.seq,
                prev_hash=e.prev_hash,
                hash=e.hash,
                payload=_journal_payload(
                    e.id,
                    e.portfolio_id,
                    e.seq,
                    e.order_id,
                    e.instrument_id,
                    e.side,
                    e.summary,
                    e.thesis,
                    e.conviction,
                    e.horizon,
                    e.exit_trigger,
                    e.override_reason,
                    e.created_at,
                    e.author_id,
                ),
            )

    return verify_chain(records())


def reserved_cash(s: Session, portfolio_id: uuid.UUID) -> Decimal:
    """Cash still earmarked by working buy orders that were sized by amount."""
    pending = s.scalars(
        select(OrderRow).where(
            OrderRow.portfolio_id == portfolio_id,
            OrderRow.status.in_([st.value for st in ACTIVE]),
            OrderRow.side == "buy",
            OrderRow.amount.is_not(None),
        )
    )
    return sum(((r.amount or Decimal(0)) - r.filled_amount for r in pending), Decimal(0))


def committed_sell(s: Session, portfolio_id: uuid.UUID, instrument_id: str, price: Decimal) -> Decimal:
    """Units of this instrument still to be sold by working sell orders (amount orders at today's price)."""
    pending = s.scalars(
        select(OrderRow).where(
            OrderRow.portfolio_id == portfolio_id,
            OrderRow.status.in_([st.value for st in ACTIVE]),
            OrderRow.side == "sell",
            OrderRow.instrument_id == instrument_id,
        )
    )
    total = Decimal(0)
    for r in pending:
        if r.quantity is not None:
            total += max(r.quantity - r.filled_quantity, Decimal(0))
        elif price > 0:
            total += max((r.amount or Decimal(0)) - r.filled_amount, Decimal(0)) / price
    return total


@dataclass(frozen=True)
class Placed:
    order: OrderRow
    journal: JournalEntryRow
    check: OrderCheck


def _latest_day(s: Session, portfolio_id: uuid.UUID) -> PortfolioDay:
    row = s.scalar(
        select(PortfolioDay).where(PortfolioDay.portfolio_id == portfolio_id).order_by(PortfolioDay.on.desc()).limit(1)
    )
    if row is None:
        raise OrderError("This portfolio has not started yet.")
    return row


def market_for(s: Session, state: PortfolioState, instrument_ids: set[str], on: date) -> MarketData:
    return load_market(s, on, on, set(state.positions) | instrument_ids)


def preview(
    s: Session, config: SchemeConfig, portfolio: Portfolio, req: OrderRequest, market: MarketData | None = None
) -> tuple[OrderCheck, date, PortfolioState, MarketData]:
    day = _latest_day(s, portfolio.id)
    state = PortfolioState.from_json(day.state)
    m = market or market_for(s, state, {req.instrument_id}, day.on)
    if req.instrument_id not in m.instruments:
        raise OrderError("Unknown instrument.")
    trade_date = m.next_trading_day(day.on)
    try:
        order = Order(
            id="preview",
            instrument_id=req.instrument_id,
            side=req.side,
            trade_date=trade_date,
            quantity=req.quantity,
            amount=req.amount,
            purpose=req.purpose,
            limit_price=req.limit_price,
            valid_sessions=req.valid_sessions,
        )
    except ValueError as exc:
        raise OrderError(str(exc)) from exc
    # Working orders already reserve cash and shares, so two orders cannot spend the same rupee or
    # sell the same share. They count in the checks, not in today's weights.
    lb = m.last_bar(req.instrument_id, day.on)
    price = lb[1].close if lb else Decimal(0)
    check = check_order(
        config,
        state,
        m,
        order,
        day.on,
        reserved_cash=reserved_cash(s, portfolio.id),
        committed_sell=committed_sell(s, portfolio.id, req.instrument_id, price),
    )
    return check, trade_date, state, m


def _summary(check: OrderCheck) -> str:
    verb = "Buy" if check.order.side is Side.BUY else "Sell"
    value = check.estimated_value
    amount = f"₹{rupees(value / CRORE):,} Cr" if abs(value) >= CRORE else f"₹{rupees(value):,}"
    return f"{verb} {amount} of {check.instrument.name}"


def place(
    s: Session,
    config: SchemeConfig,
    portfolio_id: uuid.UUID,
    user_id: uuid.UUID,
    actor: str,
    req: OrderRequest,
    draft: JournalDraft,
    market: MarketData | None = None,
    now: datetime | None = None,
    ip: str | None = None,
) -> Placed:
    portfolio = s.scalar(select(Portfolio).where(Portfolio.id == portfolio_id).with_for_update())
    if portfolio is None or portfolio.kind != "shadow":
        raise OrderError("Portfolio not found.")
    if portfolio.owner_id != user_id:
        raise OrderError("Only the participant who runs this portfolio can trade in it.")
    check, trade_date, state, m = preview(s, config, portfolio, req, market)
    if check.blocked:
        raise OrderError("The order breaks a limit or a trading rule.", check, check.problems)
    problems = validate_draft(draft, needs_override=bool(check.needs_override))
    if problems:
        raise OrderError("The decision journal is incomplete.", check, problems)

    now = (now or datetime.now(UTC)).astimezone(UTC)
    portfolio.journal_seq += 1
    seq = portfolio.journal_seq
    journal_id = f"{portfolio.code}-J-{seq:04d}"
    order_id = f"{portfolio.code}-O-{seq:04d}"
    prev = (
        s.scalar(
            select(JournalEntryRow.hash)
            .where(JournalEntryRow.portfolio_id == portfolio.id)
            .order_by(JournalEntryRow.seq.desc())
            .limit(1)
        )
        or GENESIS
    )
    bench = m.index_level(config.benchmark, state.as_of)
    payload = _journal_payload(
        journal_id,
        portfolio.id,
        seq,
        order_id,
        req.instrument_id,
        req.side.value,
        _summary(check),
        draft.thesis.strip(),
        draft.conviction,
        draft.horizon.value,
        draft.exit_trigger.strip(),
        (draft.override_reason or "").strip() or None,
        now,
        user_id,
    )
    entry = JournalEntryRow(
        id=journal_id,
        portfolio_id=portfolio.id,
        seq=seq,
        order_id=order_id,
        instrument_id=req.instrument_id,
        side=req.side.value,
        summary=payload["summary"],
        thesis=payload["thesis"],
        conviction=draft.conviction,
        horizon=draft.horizon.value,
        exit_trigger=payload["exit_trigger"],
        override_reason=payload["override_reason"],
        benchmark_level=bench,
        reference_price=check.estimated_price,
        author_id=user_id,
        created_at=now,
        prev_hash=prev,
        hash=link_hash(prev, seq, payload),
    )
    s.add(entry)
    s.flush()
    order = OrderRow(
        id=order_id,
        portfolio_id=portfolio.id,
        instrument_id=req.instrument_id,
        side=req.side.value,
        quantity=req.quantity,
        amount=req.amount,
        purpose=req.purpose.value if req.purpose else None,
        limit_price=req.limit_price,
        trade_date=trade_date,
        valid_sessions=req.valid_sessions,
        status=OrderStatus.OPEN.value,
        journal_id=journal_id,
        pre_trade=check_to_json(check),
        placed_by=user_id,
        placed_at=now,
    )
    s.add(order)
    s.flush()
    audit(
        s,
        actor,
        "order.placed",
        "order",
        order_id,
        {
            "portfolio": portfolio.code,
            "journal": journal_id,
            "journal_hash": entry.hash,
            "instrument": req.instrument_id,
            "side": req.side.value,
            "quantity": req.quantity,
            "amount": req.amount,
            "trade_date": trade_date,
            "overrides": [c.after.rule.id for c in check.needs_override],
        },
        ip,
        at=now,
    )
    return Placed(order, entry, check)


def cancel(
    s: Session, portfolio_id: uuid.UUID, order_id: str, user_id: uuid.UUID, actor: str, ip: str | None = None
) -> OrderRow:
    row = s.get(OrderRow, order_id)
    if row is None or row.portfolio_id != portfolio_id:
        raise OrderError("Order not found.")
    portfolio = s.get(Portfolio, portfolio_id)
    if portfolio is None or portfolio.owner_id != user_id:
        raise OrderError("Only the participant who placed the order can cancel it.")
    if row.status not in {st.value for st in ACTIVE}:
        raise OrderError(f"The order is already {row.status.replace('_', ' ')}.")
    row.status = OrderStatus.CANCELLED.value
    row.reason = "cancelled by participant"
    audit(s, actor, "order.cancelled", "order", order_id, {"portfolio": portfolio.code}, ip)
    return row


def add_note(
    s: Session,
    portfolio_id: uuid.UUID,
    entry_id: str,
    user_id: uuid.UUID,
    actor: str,
    text: str,
    outcome: Outcome | None = None,
    ip: str | None = None,
) -> JournalNoteRow:
    entry = s.get(JournalEntryRow, entry_id)
    if entry is None or entry.portfolio_id != portfolio_id:
        raise OrderError("Journal entry not found.")
    portfolio = s.get(Portfolio, portfolio_id)
    if portfolio is None or portfolio.owner_id != user_id:
        raise OrderError("Only the author can add notes.")
    if len(text.strip()) < 10:
        raise OrderError("Write at least a sentence.")
    note = JournalNoteRow(
        entry_id=entry_id,
        portfolio_id=portfolio_id,
        kind="outcome" if outcome else "note",
        text=text.strip(),
        outcome=outcome.value if outcome else None,
        author_id=user_id,
    )
    s.add(note)
    s.flush()
    audit(s, actor, "journal.note_added", "journal", entry_id, {"outcome": outcome, "note_id": note.id}, ip)
    return note


def check_to_json(c: OrderCheck) -> dict[str, Any]:
    def rr(x: Any) -> dict[str, Any]:
        return {"value": str(x.value), "status": x.status.value, "subject": x.subject}

    return {
        "instrument": c.instrument.id,
        "estimated_quantity": str(c.estimated_quantity),
        "estimated_price": str(c.estimated_price),
        "estimated_value": str(c.estimated_value),
        "estimated_costs": c.estimated_costs.as_dict(),
        "estimated_impact_bps": str(c.estimated_impact_bps),
        "days_of_volume": str(c.days_of_volume),
        "problems": c.problems,
        "checks": [
            {
                "id": k.after.rule.id,
                "name": k.after.rule.name,
                "source": k.after.rule.source,
                "severity": k.after.rule.severity.value,
                "limit": str(k.after.rule.limit),
                "direction": k.after.rule.direction.value,
                "before": rr(k.before),
                "after": rr(k.after),
                "blocks": k.blocks,
                "needs_override": k.needs_override,
            }
            for k in c.checks
        ],
        "impact": [{"label": i.label, "before": str(i.before), "after": str(i.after)} for i in c.impact],
        "blocked": c.blocked,
    }


__all__ = ["Horizon", "OrderError", "OrderRequest", "Placed", "add_note", "cancel", "check_to_json", "place", "preview"]
