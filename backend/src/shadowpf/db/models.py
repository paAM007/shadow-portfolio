"""Database schema.

Design notes:

* Anything that records a decision or an event (orders, fills, journal entries, audit events) is
  append-only. Orders change status, but every change is an audit event.
* ``portfolio_days`` stores the full engine state for each portfolio and day as JSON, so any day
  can be inspected and the next day replayed. Summary columns (NAV, net assets) are copied out
  for fast queries.
* Row-level security (see the first migration) restricts participant-owned tables to the owner,
  reviewers and compliance, enforced by PostgreSQL itself.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, ClassVar

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

MONEY = Numeric(28, 8)
PRICE = Numeric(24, 8)


class Base(DeclarativeBase):
    type_annotation_map: ClassVar = {dict[str, Any]: JSONB, list[Any]: JSONB}


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


# ------------------------------------------------------------------------- people and setup
class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    subject: Mapped[str] = mapped_column(String(255), unique=True)  # OIDC "sub"
    email: Mapped[str | None] = mapped_column(String(320))
    name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The identity provider's session (``sid``, else ``auth_time``, else the token's ``iat``) last seen,
    # so each new sign-in is written to the audit log once rather than on every request.
    last_session: Mapped[str | None] = mapped_column(String(128))


class RoleAssignment(Base):
    """Roles granted inside the platform (in addition to any mapped from the identity provider)."""

    __tablename__ = "role_assignments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(40))  # participant | admin | reviewer | compliance | operator
    cohort_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("cohorts.id", ondelete="CASCADE"))
    __table_args__ = (UniqueConstraint("user_id", "role", "cohort_id"),)


class Scheme(Base):
    __tablename__ = "schemes"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(60))
    benchmark: Mapped[str] = mapped_column(String(80))
    config: Mapped[dict[str, Any]] = mapped_column(JSONB)  # scheme YAML as parsed
    rule_pack: Mapped[dict[str, Any]] = mapped_column(JSONB)  # pinned copy of the rule pack
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Cohort(Base):
    """One run of the programme: a scheme, a start date and a set of participants."""

    __tablename__ = "cohorts"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    scheme_id: Mapped[str] = mapped_column(ForeignKey("schemes.id"))
    name: Mapped[str] = mapped_column(String(200))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="active")  # draft | active | closed
    start_mode: Mapped[str] = mapped_column(String(20), default="copy")  # copy | cash
    real_fund_visibility: Mapped[str] = mapped_column(String(20), default="mix")  # none | mix | holdings
    reviewer_visibility: Mapped[str] = mapped_column(String(20), default="live")  # live | monthly | end
    last_run_date: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Portfolio(Base):
    __tablename__ = "portfolios"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    cohort_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cohorts.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(20))  # shadow | real_fund
    code: Mapped[str] = mapped_column(String(20))  # P-07, or FUND
    owner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    display_name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    journal_seq: Mapped[int] = mapped_column(Integer, default=0)
    __table_args__ = (UniqueConstraint("cohort_id", "code"),)


# ------------------------------------------------------------------------- market and reference
class InstrumentRow(Base):
    __tablename__ = "instruments"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(60), index=True)
    name: Mapped[str] = mapped_column(String(200))
    asset_class: Mapped[str] = mapped_column(String(30), index=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)  # the full Instrument
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    source: Mapped[str] = mapped_column(String(60))
    loaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PriceRow(Base):
    __tablename__ = "prices"
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id"), primary_key=True)
    on: Mapped[date] = mapped_column(Date, primary_key=True)
    close: Mapped[Decimal] = mapped_column(PRICE)
    volume: Mapped[Decimal] = mapped_column(Numeric(24, 2), default=0)
    vwap: Mapped[Decimal | None] = mapped_column(PRICE)
    source: Mapped[str] = mapped_column(String(60))
    __table_args__ = (Index("ix_prices_on", "on"),)


class FxRow(Base):
    __tablename__ = "fx_rates"
    currency: Mapped[str] = mapped_column(String(3), primary_key=True)
    on: Mapped[date] = mapped_column(Date, primary_key=True)
    rate: Mapped[Decimal] = mapped_column(PRICE)
    source: Mapped[str] = mapped_column(String(60))


class IndexLevelRow(Base):
    __tablename__ = "index_levels"
    index: Mapped[str] = mapped_column(String(60), primary_key=True)
    on: Mapped[date] = mapped_column(Date, primary_key=True)
    level: Mapped[Decimal] = mapped_column(PRICE)
    source: Mapped[str] = mapped_column(String(60))


class CorporateActionRow(Base):
    __tablename__ = "corporate_actions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    ex_date: Mapped[date] = mapped_column(Date, index=True)
    pay_date: Mapped[date | None] = mapped_column(Date)
    value: Mapped[Decimal] = mapped_column(PRICE)
    note: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(60))
    __table_args__ = (UniqueConstraint("instrument_id", "kind", "ex_date"),)


class TradingDay(Base):
    __tablename__ = "trading_calendar"
    on: Mapped[date] = mapped_column(Date, primary_key=True)


# ------------------------------------------------------------------------- the real fund
class RealFundDayRow(Base):
    __tablename__ = "real_fund_days"
    scheme_id: Mapped[str] = mapped_column(ForeignKey("schemes.id"), primary_key=True)
    on: Mapped[date] = mapped_column(Date, primary_key=True)
    aum: Mapped[Decimal] = mapped_column(MONEY)
    sip: Mapped[Decimal] = mapped_column(MONEY, default=0)
    lumpsum: Mapped[Decimal] = mapped_column(MONEY, default=0)
    switch_in: Mapped[Decimal] = mapped_column(MONEY, default=0)
    redemptions: Mapped[Decimal] = mapped_column(MONEY, default=0)
    switch_out: Mapped[Decimal] = mapped_column(MONEY, default=0)
    exit_load_share: Mapped[Decimal] = mapped_column(Numeric(10, 6), default=0)
    navs: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    plan_share_of_flows: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    prenotified_redemptions: Mapped[list[Any]] = mapped_column(JSONB, default=list)  # [{"due": d, "amount": x}]
    # Asset mix (bucket -> share of net assets), as a factsheet would publish it. Filled by the daily
    # cycle from the baseline; participants with real_fund_visibility = "mix" see only this.
    mix: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    source: Mapped[str] = mapped_column(String(60))


class RealFundHoldingRow(Base):
    """Monthly portfolio disclosure of the real scheme."""

    __tablename__ = "real_fund_holdings"
    scheme_id: Mapped[str] = mapped_column(ForeignKey("schemes.id"), primary_key=True)
    as_of: Mapped[date] = mapped_column(Date, primary_key=True)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id"), primary_key=True)
    quantity: Mapped[Decimal] = mapped_column(MONEY)
    market_value: Mapped[Decimal] = mapped_column(MONEY)
    weight: Mapped[Decimal] = mapped_column(Numeric(12, 8))


# ------------------------------------------------------------------------- trading and judgement
class OrderRow(Base):
    __tablename__ = "orders"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    portfolio_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("portfolios.id"), index=True)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id"))
    side: Mapped[str] = mapped_column(String(4))
    quantity: Mapped[Decimal | None] = mapped_column(MONEY)
    amount: Mapped[Decimal | None] = mapped_column(MONEY)
    purpose: Mapped[str | None] = mapped_column(String(20))
    limit_price: Mapped[Decimal | None] = mapped_column(PRICE)
    trade_date: Mapped[date] = mapped_column(Date, index=True)
    valid_sessions: Mapped[int] = mapped_column(Integer, default=5)
    status: Mapped[str] = mapped_column(String(20), index=True)
    filled_quantity: Mapped[Decimal] = mapped_column(MONEY, default=0)
    filled_amount: Mapped[Decimal] = mapped_column(MONEY, default=0)
    sessions_tried: Mapped[int] = mapped_column(Integer, default=0)
    reason: Mapped[str] = mapped_column(Text, default="")
    journal_id: Mapped[str] = mapped_column(String(40))
    pre_trade: Mapped[dict[str, Any]] = mapped_column(JSONB)  # the checks shown when the order was placed
    placed_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    placed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FillRow(Base):
    __tablename__ = "fills"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    portfolio_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("portfolios.id"), index=True)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id"))
    trade_date: Mapped[date] = mapped_column(Date)
    settle_date: Mapped[date] = mapped_column(Date)
    side: Mapped[str] = mapped_column(String(4))
    quantity: Mapped[Decimal] = mapped_column(MONEY)
    reference_price: Mapped[Decimal] = mapped_column(PRICE)
    price: Mapped[Decimal] = mapped_column(PRICE)
    fx: Mapped[Decimal] = mapped_column(PRICE)
    gross_value: Mapped[Decimal] = mapped_column(MONEY)
    accrued_interest: Mapped[Decimal] = mapped_column(MONEY)
    costs: Mapped[dict[str, Any]] = mapped_column(JSONB)
    impact_bps: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    capped_by_volume: Mapped[bool] = mapped_column(Boolean)


class JournalEntryRow(Base):
    """A locked decision record. Hash-chained per portfolio; never updated."""

    __tablename__ = "journal_entries"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # "<portfolio code>-J-0413"
    portfolio_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("portfolios.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    order_id: Mapped[str | None] = mapped_column(String(40))
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id"))
    side: Mapped[str] = mapped_column(String(4))
    summary: Mapped[str] = mapped_column(String(300))  # "Buy ₹120 Cr of Bharti Airtel"
    thesis: Mapped[str] = mapped_column(Text)
    conviction: Mapped[int] = mapped_column(Integer)
    horizon: Mapped[str] = mapped_column(String(20))
    exit_trigger: Mapped[str] = mapped_column(Text)
    override_reason: Mapped[str | None] = mapped_column(Text)
    benchmark_level: Mapped[Decimal | None] = mapped_column(PRICE)  # at entry, to score the decision later
    reference_price: Mapped[Decimal | None] = mapped_column(PRICE)
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))
    __table_args__ = (UniqueConstraint("portfolio_id", "seq"),)


class JournalNoteRow(Base):
    __tablename__ = "journal_notes"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    entry_id: Mapped[str] = mapped_column(ForeignKey("journal_entries.id"), index=True)
    portfolio_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("portfolios.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # note | outcome
    text: Mapped[str] = mapped_column(Text)
    outcome: Mapped[str | None] = mapped_column(String(20))
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ------------------------------------------------------------------------- daily results
class PortfolioDay(Base):
    __tablename__ = "portfolio_days"
    portfolio_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("portfolios.id"), primary_key=True)
    on: Mapped[date] = mapped_column(Date, primary_key=True)
    state: Mapped[dict[str, Any]] = mapped_column(JSONB)
    net_assets: Mapped[Decimal] = mapped_column(MONEY)
    navs: Mapped[dict[str, Any]] = mapped_column(JSONB)  # plan -> NAV
    primary_nav: Mapped[Decimal] = mapped_column(PRICE)
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB)  # build-up, buckets, flows, events
    rule_results: Mapped[list[Any]] = mapped_column(JSONB)
    segments: Mapped[dict[str, Any]] = mapped_column(JSONB)  # attribution inputs for the day
    holdings: Mapped[list[Any]] = mapped_column(JSONB)  # compact holdings with weights


class BreachRow(Base):
    __tablename__ = "breaches"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    portfolio_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("portfolios.id"), index=True)
    rule_id: Mapped[str] = mapped_column(String(60))
    rule_name: Mapped[str] = mapped_column(String(200))
    severity: Mapped[str] = mapped_column(String(10))
    kind: Mapped[str] = mapped_column(String(20))  # passive | override
    opened_on: Mapped[date] = mapped_column(Date)
    cure_by: Mapped[date] = mapped_column(Date)
    closed_on: Mapped[date | None] = mapped_column(Date)
    worst_value: Mapped[Decimal] = mapped_column(Numeric(18, 10))
    limit: Mapped[Decimal] = mapped_column(Numeric(18, 10))
    subject: Mapped[str] = mapped_column(String(200), default="")
    note: Mapped[str] = mapped_column(Text, default="")


class ComplianceReview(Base):
    """Compliance's recorded decision on a limit override or a breach. Append-only: a later review of
    the same item supersedes an earlier one, and both stay on record."""

    __tablename__ = "compliance_reviews"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    portfolio_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("portfolios.id"), index=True)
    subject_kind: Mapped[str] = mapped_column(String(20))  # override | breach
    subject_id: Mapped[str] = mapped_column(String(40))  # journal entry id | breach id
    decision: Mapped[str] = mapped_column(String(20))  # accepted | action_required | escalated
    comment: Mapped[str] = mapped_column(Text)
    reviewer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (Index("ix_compliance_reviews_subject", "subject_kind", "subject_id"),)


class ManagerAssessment(Base):
    """Leadership's call on a fund manager: hire, shortlist, watch or not now, with the reason. Append-only;
    the latest call stands and earlier ones stay on record. Only leadership may read or write them."""

    __tablename__ = "manager_assessments"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    portfolio_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("portfolios.id"), index=True)
    call: Mapped[str] = mapped_column(String(20))  # hire | shortlist | watch | not_now
    reason: Mapped[str] = mapped_column(Text)
    as_of: Mapped[date] = mapped_column(Date)  # the results the call was made on
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AiSummaryRecord(Base):
    """An AI summary of a manager's decision journal, kept so the next reader sees it without asking (and
    paying) again. Append-only; a newer summary supersedes an older one and both stay on record."""

    __tablename__ = "ai_summaries"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    portfolio_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("portfolios.id"), index=True)
    as_of: Mapped[date] = mapped_column(Date)  # the last day of results the summary was written from
    entries: Mapped[int] = mapped_column(Integer)
    total_entries: Mapped[int] = mapped_column(Integer)
    model: Mapped[str] = mapped_column(String(200))
    text: Mapped[str] = mapped_column(Text)
    requested_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ------------------------------------------------------------------------- audit and jobs
class AuditEvent(Base):
    """Append-only, hash-chained. The application role may INSERT and SELECT, never UPDATE or DELETE."""

    __tablename__ = "audit_log"
    seq: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    actor: Mapped[str] = mapped_column(String(320))
    action: Mapped[str] = mapped_column(String(80), index=True)
    entity: Mapped[str] = mapped_column(String(60))
    entity_id: Mapped[str] = mapped_column(String(80))
    ip: Mapped[str | None] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    payload_text: Mapped[str] = mapped_column(Text)  # the exact canonical text that was hashed
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64), unique=True)


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
