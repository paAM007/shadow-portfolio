"""Governance controls added after the leadership review: compliance reviews of overrides and breaches,
an audit chain that seals who/what/when, sign-in and export logging, operations status, risk-adjusted
rankings and re-basing the real fund on disclosures that arrive late."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, ProgrammingError

pytestmark = pytest.mark.usefixtures("seeded")


class Rollback(Exception):
    pass


@pytest.fixture(scope="module")
def client(seeded: dict[str, uuid.UUID]) -> TestClient:
    from shadowpf.api.app import create_app

    return TestClient(create_app())


def login(client: TestClient, subject: str) -> dict[str, str]:
    r = client.post("/api/v1/dev/token", json={"subject": subject})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _cohort_id(client: TestClient, headers: dict[str, str]) -> str:
    return str(client.get("/api/v1/me", headers=headers).json()["cohorts"][0]["id"])


def _audit_count(action: str) -> int:
    from shadowpf.db.models import AuditEvent
    from shadowpf.db.session import owner_session

    with owner_session() as s:
        return int(s.scalar(select(func.count()).where(AuditEvent.action == action)) or 0)


# ------------------------------------------------------------------------------------ audit chain v2
def test_audit_chain_detects_a_changed_actor_or_time(seeded: dict[str, uuid.UUID]) -> None:
    from shadowpf.db.session import owner_session
    from shadowpf.services.audit_log import verify

    for stmt in (
        "UPDATE audit_log SET actor = 'someone-else' WHERE seq = 3",
        "UPDATE audit_log SET at = at - interval '1 day' WHERE seq = 3",
        "UPDATE audit_log SET action = 'order.cancelled' WHERE seq = 3",
    ):
        result = None
        with pytest.raises(Rollback), owner_session() as s:
            s.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_append_only"))
            s.execute(text(stmt))
            result = verify(s)
            raise Rollback
        assert result is not None and not result.ok and result.first_bad_seq == 3, stmt
    with owner_session() as s:
        assert verify(s).ok


def test_application_role_cannot_backdate_or_use_the_old_append(seeded: dict[str, uuid.UUID]) -> None:
    from shadowpf.db.session import app_session
    from shadowpf.services.audit_log import audit

    cio = seeded["user:demo:cio"]
    with pytest.raises(DBAPIError, match="current time"), app_session(cio, ["reviewer"]) as s:
        audit(s, "demo:cio", "test.backdated", "x", "1", {}, at=datetime.now(UTC) - timedelta(days=3))
    with pytest.raises(ProgrammingError, match="permission denied"), app_session(cio, ["reviewer"]) as s:
        s.execute(text("SELECT audit_append('a', 'b', 'c', 'd', NULL, '{}')"))


# ------------------------------------------------------------------------------------ sign-in and exports
def test_each_sign_in_is_logged_once(client: TestClient) -> None:
    before = _audit_count("user.signed_in")
    h = login(client, "demo:p-03")
    for _ in range(3):
        assert client.get("/api/v1/me", headers=h).status_code == 200
    assert _audit_count("user.signed_in") == before + 1


def test_result_and_audit_exports_are_logged(client: TestClient) -> None:
    cio = login(client, "demo:cio")
    comp = login(client, "demo:compliance")
    cid = _cohort_id(client, cio)
    before = _audit_count("results.exported"), _audit_count("audit.exported")
    assert client.get(f"/api/v1/cohorts/{cid}/export.csv", headers=cio).status_code == 200
    assert client.get("/api/v1/audit/export.jsonl", headers=comp).status_code == 200
    assert (_audit_count("results.exported"), _audit_count("audit.exported")) == (before[0] + 1, before[1] + 1)


def test_audit_page_names_people_and_portfolios_and_filters(client: TestClient) -> None:
    comp = login(client, "demo:compliance")
    r = client.get("/api/v1/audit", params={"portfolio": "P-02", "limit": 50}, headers=comp).json()
    assert r["events"], "P-02 has orders and day closes"
    assert all(e["portfolio_code"] == "P-02" or e["entity_id"].startswith("P-02-") for e in r["events"])
    by_name = client.get("/api/v1/audit", params={"actor": "Vikram", "limit": 20}, headers=comp).json()
    assert by_name["events"] and all(e["actor"] == "demo:p-02" for e in by_name["events"])
    assert all(e["actor_name"] == "Vikram Mehta" for e in by_name["events"])
    first = by_name["events"][-1]["at"][:10]
    one_day = client.get("/api/v1/audit", params={"since": first, "until": first}, headers=comp).json()
    assert one_day["events"]
    assert "order.placed" in client.get("/api/v1/audit/actions", headers=comp).json()


# ------------------------------------------------------------------------------------ compliance reviews
def _open_breach(portfolio_id: uuid.UUID) -> None:
    from datetime import date
    from decimal import Decimal

    from shadowpf.db.models import BreachRow
    from shadowpf.db.session import owner_session

    with owner_session() as s:
        s.add(
            BreachRow(
                portfolio_id=portfolio_id,
                rule_id="sector-house",
                rule_name="Largest equity sector",
                severity="soft",
                kind="passive",
                opened_on=date(2026, 6, 5),
                cure_by=date(2026, 7, 17),
                worst_value=Decimal("0.36"),
                limit=Decimal("0.35"),
                subject="Financials",
            )
        )


def test_compliance_queue_and_review(client: TestClient, seeded: dict[str, uuid.UUID]) -> None:
    comp = login(client, "demo:compliance")
    cio = login(client, "demo:cio")
    p = login(client, "demo:p-01")
    cid = _cohort_id(client, cio)
    q = client.get(f"/api/v1/cohorts/{cid}/compliance", headers=comp).json()
    if not q["items"]:  # a short seed may not drift over any limit: open one breach to review
        _open_breach(seeded["P-01"])
        q = client.get(f"/api/v1/cohorts/{cid}/compliance", headers=comp).json()
    assert q["counts"]["total"] == len(q["items"]) > 0
    for i in q["items"]:  # unreviewed items count their days waiting, and are late past the deadline
        assert (i["waiting_days"] is None) == (i["review"] is not None)
        assert i["late"] == (i["waiting_days"] is not None and i["waiting_days"] > q["sla_days"])
    assert q["counts"]["late"] == sum(1 for i in q["items"] if i["late"])
    item = next(i for i in q["items"] if i["review"] is None) if q["counts"]["pending"] else q["items"][0]

    body = {"kind": item["kind"], "subject_id": item["id"], "decision": "action_required", "comment": "Too short"}
    assert client.post("/api/v1/compliance/reviews", json=body, headers=comp).status_code == 422  # under 10 chars?
    body["comment"] = "Reduce the position back inside the limit within the cure period."
    for who in (cio, p):
        assert client.post("/api/v1/compliance/reviews", json=body, headers=who).status_code == 403
    r = client.post("/api/v1/compliance/reviews", json=body, headers=comp)
    assert r.status_code == 201, r.text

    after = client.get(f"/api/v1/cohorts/{cid}/compliance", headers=cio).json()  # leadership can read it
    reviewed = next(i for i in after["items"] if i["id"] == item["id"] and i["kind"] == item["kind"])
    assert reviewed["review"]["decision"] == "action_required"
    assert reviewed["review"]["reviewer"] == "Sunita Pillai"
    assert client.get(f"/api/v1/cohorts/{cid}/compliance", headers=p).status_code == 403
    unknown = body | {"subject_id": "P-99-J-0001", "kind": "override"}
    assert client.post("/api/v1/compliance/reviews", json=unknown, headers=comp).status_code == 422


def test_only_compliance_may_insert_reviews_and_they_are_append_only(seeded: dict[str, uuid.UUID]) -> None:
    from shadowpf.db.models import ComplianceReview
    from shadowpf.db.session import app_session, owner_session

    cio = seeded["user:demo:cio"]
    with pytest.raises(ProgrammingError, match="row-level security"), app_session(cio, ["reviewer"]) as s:
        s.add(
            ComplianceReview(
                portfolio_id=seeded["P-01"],
                subject_kind="breach",
                subject_id="1",
                decision="accepted",
                comment="Not mine to accept, but trying anyway.",
                reviewer_id=cio,
            )
        )
        s.flush()
    with pytest.raises(DBAPIError, match="append-only"), owner_session() as s:
        s.execute(text("UPDATE compliance_reviews SET decision = 'accepted'"))


def test_participant_sees_compliance_decisions_on_own_journal(client: TestClient) -> None:
    from shadowpf.db.models import Portfolio
    from shadowpf.db.session import owner_session

    h = login(client, "demo:p-01")
    me = client.get("/api/v1/me", headers=h).json()
    pid = me["portfolios"][0]["id"]
    j = client.get(f"/api/v1/portfolios/{pid}/journal", params={"limit": 200}, headers=h).json()
    with owner_session() as s:
        assert s.get(Portfolio, uuid.UUID(pid)) is not None
    for e in j["entries"]:
        if e["override_reason"]:
            assert e["compliance"]["decision"] in ("pending", "accepted", "action_required", "escalated")
        else:
            assert e["compliance"] is None
    limits = client.get(f"/api/v1/portfolios/{pid}/limits", headers=h).json()
    assert all("compliance" in b for b in limits["breaches"])


def test_fund_manager_is_told_what_compliance_wants_fixed(client: TestClient) -> None:
    comp = login(client, "demo:compliance")
    cid = _cohort_id(client, comp)
    items = client.get(f"/api/v1/cohorts/{cid}/compliance", headers=comp).json()["items"]
    item = next((i for i in items if i["kind"] == "override"), items[0])  # an override, else a breach
    h = login(client, f"demo:{item['code'].lower()}")
    pid = item["portfolio_id"]
    ask = "Bring liquid assets back above 3% by Friday and note how."
    r = client.post(
        "/api/v1/compliance/reviews",
        json={"kind": item["kind"], "subject_id": item["id"], "decision": "action_required", "comment": ask},
        headers=comp,
    )
    assert r.status_code == 201
    o = client.get(f"/api/v1/portfolios/{pid}/overview", headers=h).json()
    mine = [a for a in o["compliance"]["action_required"] if a["id"] == item["id"]]
    assert mine and mine[0]["comment"] == ask
    assert mine[0]["title"] == item["title"] if item["kind"] == "override" else item["title"].startswith("Largest")
    # ...and no one else is.
    other = login(client, "demo:p-12" if item["code"] != "P-12" else "demo:p-11")
    opid = client.get("/api/v1/me", headers=other).json()["portfolios"][0]["id"]
    asks = client.get(f"/api/v1/portfolios/{opid}/overview", headers=other).json()["compliance"]["action_required"]
    assert all(a["id"] != item["id"] for a in asks)


# ------------------------------------------------------------------------------------ operations
def test_operations_status(client: TestClient) -> None:
    from shadowpf.db.session import owner_session
    from shadowpf.services.ops import record_run

    op = login(client, "demo:operator")
    st = client.get("/api/v1/ops/status", headers=op).json()
    assert st["level"] in ("ok", "warning", "error")
    assert st["cohorts"] and st["schemes"] and st["runs"]
    assert client.get("/api/v1/ops/status", headers=login(client, "demo:p-01")).status_code == 403

    record_run(owner_session, "run-days", "failed", datetime.now(UTC), {}, "Flexi: stopped: prices not loaded")
    st = client.get("/api/v1/ops/status", headers=op).json()
    assert st["level"] == "error"
    assert any("last daily close failed" in p["text"] for p in st["problems"])
    record_run(owner_session, "run-days", "succeeded", datetime.now(UTC), {"processed": 0})


# ------------------------------------------------------------------------------------ rankings
def test_leaderboard_can_rank_by_risk_adjusted_return(client: TestClient) -> None:
    cio = login(client, "demo:cio")
    cid = _cohort_id(client, cio)
    board = client.get(
        f"/api/v1/cohorts/{cid}/leaderboard", params={"rank_by": "information_ratio"}, headers=cio
    ).json()
    shadow = sorted((r for r in board["rows"] if r["kind"] == "shadow"), key=lambda r: r["rank"])
    irs = [r["information_ratio"] for r in shadow]
    assert irs == sorted(irs, reverse=True)
    assert board["rank_by"] == "information_ratio"
    assert all(r["verdict"] in ("ahead", "behind", "inconclusive", "too_early") for r in shadow)
    assert board["clearly_ahead"] == sum(1 for r in shadow if r["verdict"] == "ahead")
    # Active share against the real fund: every manager has moved away from the copy they started with.
    assert all(0 < r["active_share"] < 1 for r in shadow)
    assert next(r for r in board["rows"] if r["kind"] == "real_fund")["active_share"] is None
    assert board["comparison_label"] == "Demo Flexi Cap Fund"
    bench = client.get(f"/api/v1/cohorts/{cid}/leaderboard", params={"vs": "benchmark"}, headers=cio).json()
    assert bench["comparison_label"] == "Nifty 500 TRI"


def test_active_share_is_half_the_absolute_weight_difference() -> None:
    from shadowpf.services.views import active_share

    fund = {"A": 0.5, "B": 0.5}
    assert active_share([{"id": "A", "w": "0.5"}, {"id": "B", "w": "0.5"}], fund) == 0
    assert active_share([{"id": "C", "w": "1"}], fund) == 1
    assert abs(active_share([{"id": "A", "w": "0.7"}, {"id": "C", "w": "0.3"}], fund) - 0.5) < 1e-12


def test_failed_runs_post_an_alert_and_never_raise() -> None:
    from shadowpf.services.ops import send_alert

    sent: list[dict[str, object]] = []

    class Ok:
        status_code = 200

    def post(url: str, json: dict[str, object], timeout: float) -> Ok:
        sent.append({"url": url, **json})
        return Ok()

    def broken(*_: object, **__: object) -> Ok:
        raise OSError("network down")

    assert send_alert("https://chat.example/hook", "the daily close failed", post) is True
    assert sent == [{"url": "https://chat.example/hook", "text": "the daily close failed"}]
    assert send_alert("", "nothing configured", post) is False and len(sent) == 1
    assert send_alert("https://chat.example/hook", "x", broken) is False


def test_alert_webhook_must_be_https() -> None:
    from shadowpf.core.settings import Settings

    with pytest.raises(ValueError, match="https"):
        Settings(alert_webhook_url="http://chat.example/hook", dev_secret="x" * 32)


# ------------------------------------------------------------------------------------ admin
def test_admin_lists_programmes_and_people_but_not_results(client: TestClient) -> None:
    adm = login(client, "demo:admin")
    cohorts = client.get("/api/v1/admin/cohorts", headers=adm).json()
    assert cohorts and cohorts[0]["participants"] >= 12
    detail = client.get(f"/api/v1/admin/cohorts/{cohorts[0]['id']}", headers=adm).json()
    assert len(detail["portfolios"]) == detail["participants"]
    assert "nav" not in detail["portfolios"][0]
    assert client.get("/api/v1/admin/schemes", headers=adm).json()[0]["id"] == "demo-flexi-cap"
    bad = {"subject": "x@y", "name": "X", "email": "not-an-email"}
    assert client.post("/api/v1/admin/users", json=bad, headers=adm).status_code == 422
    assert client.get("/api/v1/admin/cohorts", headers=login(client, "demo:cio")).status_code == 403


# ------------------------------------------------------------------------------------ late disclosures
def test_real_fund_rebases_on_a_disclosure_loaded_after_its_date(seeded: dict[str, uuid.UUID]) -> None:
    """Disclosures arrive about ten days after month end. One loaded late must still re-base the baseline."""
    from shadowpf.db.models import Cohort, Portfolio, PortfolioDay, RealFundDayRow, RealFundHoldingRow, TradingDay
    from shadowpf.db.session import owner_session
    from shadowpf.services.cycle import load_market, run_cohort_day

    seen: dict[str, object] = {}
    with pytest.raises(Rollback), owner_session() as s:
        c = s.scalars(select(Cohort).where(Cohort.status == "active")).one()
        last = c.last_run_date
        assert last is not None
        prev = s.scalar(select(TradingDay.on).where(TradingDay.on < last).order_by(TradingDay.on.desc()).limit(1))
        earlier = s.scalar(select(TradingDay.on).where(TradingDay.on < prev).order_by(TradingDay.on.desc()).limit(1))
        assert prev is not None and earlier is not None
        fund = s.scalars(select(Portfolio).where(Portfolio.cohort_id == c.id, Portfolio.kind == "real_fund")).one()
        applied_before = s.get(PortfolioDay, (fund.id, prev)).summary.get("disclosure")  # type: ignore[union-attr]
        assert applied_before is not None and applied_before < earlier.isoformat()

        # Undo the last day, then publish a disclosure dated before yesterday, as happens in real life.
        ids = list(s.scalars(select(Portfolio.id).where(Portfolio.cohort_id == c.id)))
        s.execute(
            text('DELETE FROM portfolio_days WHERE portfolio_id = ANY(:ids) AND "on" = :d'), {"ids": ids, "d": last}
        )
        s.execute(
            text("DELETE FROM breaches WHERE portfolio_id = ANY(:ids) AND opened_on = :d"), {"ids": ids, "d": last}
        )
        c.last_run_date = prev
        latest_as_of = s.scalar(select(func.max(RealFundHoldingRow.as_of)).where(RealFundHoldingRow.as_of < earlier))
        rows = s.scalars(select(RealFundHoldingRow).where(RealFundHoldingRow.as_of == latest_as_of)).all()
        s.execute(text("DELETE FROM real_fund_holdings WHERE as_of >= :d"), {"d": earlier})
        for h in rows:
            s.add(
                RealFundHoldingRow(
                    scheme_id=h.scheme_id,
                    as_of=earlier,
                    instrument_id=h.instrument_id,
                    quantity=h.quantity,
                    market_value=h.market_value,
                    weight=h.weight,
                )
            )
        s.flush()
        run_cohort_day(s, c.id, last, market=load_market(s, last, last))
        day = s.get(PortfolioDay, (fund.id, last))
        published = s.get(RealFundDayRow, (c.scheme_id, last))
        seen = {
            "applied": day.summary.get("disclosure") if day else None,  # type: ignore[union-attr]
            "mix": (published.mix or {}).get("disclosure") if published else None,
            "earlier": earlier.isoformat(),
        }
        raise Rollback
    assert seen["applied"] == seen["earlier"]
    assert seen["mix"] == seen["earlier"]
