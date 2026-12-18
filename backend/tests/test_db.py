"""Database guarantees: row-level security, append-only records and both hash chains.

These run against a real PostgreSQL (the guarantees live in the database, so a mock would prove
nothing). Point them at a disposable database with::

    SHADOWPF_TEST_OWNER_URL=postgresql+psycopg://shadowpf_owner:owner@localhost:5432/shadowpf_test
    SHADOWPF_TEST_APP_URL=postgresql+psycopg://shadowpf_app:app@localhost:5432/shadowpf_test

The module seeds three weeks of the demo programme into it. Without the variables it is skipped.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, ProgrammingError

OWNER_URL = os.environ.get("SHADOWPF_TEST_OWNER_URL")
APP_URL = os.environ.get("SHADOWPF_TEST_APP_URL")
pytestmark = pytest.mark.skipif(not (OWNER_URL and APP_URL), reason="needs SHADOWPF_TEST_OWNER_URL and _APP_URL")


@pytest.fixture(scope="module")
def db() -> Iterator[dict[str, uuid.UUID]]:
    from alembic import command
    from alembic.config import Config

    from shadowpf.core.settings import get_settings
    from shadowpf.db.models import Portfolio, User
    from shadowpf.db.session import owner_session, reset_engines
    from shadowpf.sample.seed import seed

    os.environ["SHADOWPF_DATABASE_OWNER_URL"] = OWNER_URL or ""
    os.environ["SHADOWPF_DATABASE_URL"] = APP_URL or ""
    get_settings.cache_clear()
    reset_engines()
    cfg = Config(str(os.path.join(os.path.dirname(__file__), "..", "alembic.ini")))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "migrations"))
    command.upgrade(cfg, "head")
    seed(owner_session, end=date(2026, 6, 8))
    with owner_session() as s:
        ids = {p.code: p.id for p in s.scalars(select(Portfolio))}
        ids |= {f"user:{u.subject}": u.id for u in s.scalars(select(User))}
    yield ids
    reset_engines()
    get_settings.cache_clear()


def _owner_of(db: dict[str, uuid.UUID], code: str) -> uuid.UUID:
    from shadowpf.db.models import Portfolio
    from shadowpf.db.session import owner_session

    with owner_session() as s:
        p = s.get(Portfolio, db[code])
        assert p is not None and p.owner_id is not None
        return p.owner_id


def _codes(user: uuid.UUID | None, roles: list[str]) -> set[str]:
    from shadowpf.db.models import Portfolio
    from shadowpf.db.session import app_session

    with app_session(user, roles) as s:
        return {p.code for p in s.scalars(select(Portfolio))}


def test_participant_sees_only_own_portfolio_and_the_real_fund(db):
    me = _owner_of(db, "P-01")
    assert _codes(me, ["participant"]) == {"P-01", "FUND"}  # cohort real_fund_visibility = "mix"


def test_participants_cannot_see_each_others_data_or_names(db):
    from shadowpf.db.models import JournalEntryRow, OrderRow, PortfolioDay, User
    from shadowpf.db.session import app_session

    me = _owner_of(db, "P-01")
    other = db["P-02"]
    with app_session(me, ["participant"]) as s:
        assert s.scalar(select(text("count(*)")).select_from(OrderRow).where(OrderRow.portfolio_id == other)) == 0
        assert s.scalars(select(JournalEntryRow).where(JournalEntryRow.portfolio_id == other)).first() is None
        assert s.scalars(select(PortfolioDay).where(PortfolioDay.portfolio_id == other)).first() is None
        assert {u.id for u in s.scalars(select(User))} == {me}


def test_reviewer_sees_every_portfolio(db):
    cio = db["user:demo:cio"]
    assert len(_codes(cio, ["reviewer"])) == 13


def test_no_identity_sees_nothing(db):
    assert _codes(None, []) == set()
    assert _codes(None, ["participant"]) == set()


def test_real_fund_holdings_follow_cohort_visibility(db):
    from shadowpf.db.models import Cohort, RealFundHoldingRow
    from shadowpf.db.session import app_session, owner_session

    me = _owner_of(db, "P-01")

    def visible() -> int:
        with app_session(me, ["participant"]) as s:
            return len(s.scalars(select(RealFundHoldingRow)).all())

    def set_visibility(v: str) -> None:
        with owner_session() as s:
            for c in s.scalars(select(Cohort)):
                c.real_fund_visibility = v

    try:
        assert visible() == 0  # "mix": the bucket mix only, never the stock list
        set_visibility("holdings")
        assert visible() > 0
        set_visibility("none")
        assert visible() == 0
        assert _codes(me, ["participant"]) == {"P-01"}
    finally:
        set_visibility("mix")
    with app_session(db["user:demo:cio"], ["reviewer"]) as s:
        assert len(s.scalars(select(RealFundHoldingRow)).all()) > 0


def test_participant_cannot_write_into_another_portfolio(db):
    from shadowpf.db.models import OrderRow
    from shadowpf.db.session import app_session

    me = _owner_of(db, "P-01")
    with pytest.raises(ProgrammingError, match="row-level security"), app_session(me, ["participant"]) as s:
        s.add(
            OrderRow(
                id="X-1", portfolio_id=db["P-02"], instrument_id="TREPS", side="buy", amount=1, trade_date=date.today(),
                valid_sessions=1, status="open", filled_quantity=0, filled_amount=0, sessions_tried=0, reason="",
                journal_id="X", pre_trade={}, placed_by=me, placed_at=datetime.now(UTC),
            )
        )
        s.flush()


def test_app_role_cannot_rewrite_history(db):
    from shadowpf.db.session import app_session

    cio = db["user:demo:cio"]
    for stmt in (
        "UPDATE portfolio_days SET primary_nav = 1",
        "DELETE FROM fills",
        "UPDATE journal_entries SET thesis = 'x'",
        "DELETE FROM audit_log",
    ):
        with pytest.raises(ProgrammingError, match="permission denied"), app_session(cio, ["reviewer", "compliance"]) as s:
            s.execute(text(stmt))


@pytest.mark.parametrize(
    "stmt",
    [
        "UPDATE audit_log SET actor = 'someone-else' WHERE seq = 1",
        "DELETE FROM audit_log WHERE seq = 1",
        "TRUNCATE audit_log",
        "UPDATE journal_entries SET thesis = 'rewritten with hindsight'",
        "DELETE FROM fills",
    ],
)
def test_even_the_owner_cannot_edit_append_only_tables(db, stmt):
    from shadowpf.db.session import owner_session

    with pytest.raises(DBAPIError, match="append-only"), owner_session() as s:
        s.execute(text(stmt))


def test_audit_chain_verifies_and_detects_tampering(db):
    from shadowpf.db.session import owner_session
    from shadowpf.services.audit_log import verify

    with owner_session() as s:
        result = verify(s)
        assert result.ok and result.checked > 50
    # Simulate a DBA who disables the guard and edits a record: verification must catch it.
    class Rollback(Exception):
        pass

    tampered = None
    with pytest.raises(Rollback), owner_session() as s:
        s.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_append_only"))
        s.execute(text("""UPDATE audit_log SET payload_text = (payload || '{"edited": true}')::text WHERE seq = 5"""))
        tampered = verify(s)
        raise Rollback
    assert tampered is not None and not tampered.ok and tampered.first_bad_seq == 5
    with owner_session() as s:
        assert verify(s).ok  # the edit was rolled back


def test_every_decision_journal_chain_verifies(db):
    from shadowpf.db.models import Portfolio
    from shadowpf.db.session import owner_session
    from shadowpf.services.orders import verify_journal

    with owner_session() as s:
        portfolios = s.scalars(select(Portfolio).where(Portfolio.kind == "shadow")).all()
        checked = 0
        for p in portfolios:
            r = verify_journal(s, p.id)
            assert r.ok, (p.code, r)
            checked += r.checked
        assert checked > 20
