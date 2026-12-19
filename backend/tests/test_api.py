"""The HTTP API end to end, against PostgreSQL with row-level security (see ``seeded`` in conftest)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest
from conftest import TEST_DEV_SECRET
from fastapi.testclient import TestClient

pytestmark = pytest.mark.usefixtures("seeded")

THESIS = (
    "Adding on weakness: earnings momentum is intact, the stock trades below its five-year average multiple "
    "and the recent fall was driven by index selling, not fundamentals."
)


@pytest.fixture(scope="module")
def client(seeded: dict[str, uuid.UUID]) -> TestClient:
    from shadowpf.api.app import create_app

    return TestClient(create_app())


def login(client: TestClient, subject: str) -> dict[str, str]:
    r = client.post("/api/v1/dev/token", json={"subject": subject})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope="module")
def p01(client: TestClient) -> dict[str, str]:
    return login(client, "demo:p-01")


@pytest.fixture(scope="module")
def cio(client: TestClient) -> dict[str, str]:
    return login(client, "demo:cio")


@pytest.fixture(scope="module")
def compliance(client: TestClient) -> dict[str, str]:
    return login(client, "demo:compliance")


@pytest.fixture(scope="module")
def admin(client: TestClient) -> dict[str, str]:
    return login(client, "demo:admin")


# ------------------------------------------------------------------------------------ basics
def test_health_and_security_headers(client: TestClient) -> None:
    r = client.get("/healthz")
    assert r.status_code == 200
    for h in ("X-Content-Type-Options", "X-Frame-Options", "Content-Security-Policy", "Referrer-Policy"):
        assert h in r.headers
    assert r.headers["Cache-Control"] == "no-store"
    assert client.get("/readyz").json() == {"status": "ready"}


def test_demo_people_list_is_empty_not_stuck_while_the_demo_loads(client: TestClient) -> None:
    from sqlalchemy import text

    from shadowpf.db.session import owner_session

    assert len(client.get("/api/v1/dev/users").json()) > 10
    with owner_session() as s:  # what the first demo load does: hold the tables until it commits
        s.execute(text("LOCK TABLE users IN ACCESS EXCLUSIVE MODE"))
        r = client.get("/api/v1/dev/users")
    assert r.status_code == 200 and r.json() == []


def test_public_config_says_how_to_sign_in(client: TestClient) -> None:
    cfg = client.get("/api/v1/config").json()
    assert cfg["auth_mode"] == "dev"
    assert cfg["brand"] in ("ink", "evergreen")


@pytest.mark.parametrize(
    "header",
    [
        None,
        "Bearer",
        "Basic dXNlcjpwYXNz",
        "Bearer not-a-token",
        "Bearer " + jwt.encode({"sub": "demo:cio"}, "wrong-secret-wrong-secret-wrong-secret", algorithm="HS256"),
    ],
)
def test_requests_without_a_valid_token_are_rejected(client: TestClient, header: str | None) -> None:
    headers = {"Authorization": header} if header else {}
    r = client.get("/api/v1/me", headers=headers)
    assert r.status_code == 401
    assert "WWW-Authenticate" in r.headers


def _token(claims: dict[str, Any]) -> dict[str, str]:
    return {"Authorization": "Bearer " + jwt.encode(claims, TEST_DEV_SECRET, algorithm="HS256")}


def test_expired_wrong_audience_and_unsigned_tokens_are_rejected(client: TestClient) -> None:
    now = datetime.now(UTC)
    base = {"iss": "shadowpf-dev", "aud": "shadowpf-api", "sub": "demo:cio", "iat": now}
    assert client.get("/api/v1/me", headers=_token(base | {"exp": now - timedelta(minutes=1)})).status_code == 401
    assert (
        client.get("/api/v1/me", headers=_token(base | {"aud": "x", "exp": now + timedelta(minutes=5)})).status_code
        == 401
    )
    unsigned = jwt.encode(base | {"exp": now + timedelta(minutes=5)}, None, algorithm="none")
    assert client.get("/api/v1/me", headers={"Authorization": f"Bearer {unsigned}"}).status_code == 401
    assert client.get("/api/v1/me", headers=_token(base | {"exp": now + timedelta(minutes=5)})).status_code == 200


def test_demo_sign_in_lists_the_demo_people(client: TestClient) -> None:
    r = client.get("/api/v1/dev/users")
    assert r.status_code == 200
    people = {u["subject"]: u for u in r.json()}
    assert people["demo:cio"]["roles"] == ["reviewer"]
    assert people["demo:p-01"]["style"]
    assert people["demo:cio"]["style"] is None


def test_unknown_demo_user_cannot_get_a_token(client: TestClient) -> None:
    assert client.post("/api/v1/dev/token", json={"subject": "someone-else"}).status_code == 404


def test_me_lists_only_own_portfolio(client: TestClient, p01: dict[str, str], seeded: dict[str, uuid.UUID]) -> None:
    me = client.get("/api/v1/me", headers=p01).json()
    assert me["roles"] == ["participant"]
    assert [p["code"] for p in me["portfolios"]] == ["P-01"]
    assert len(me["cohorts"]) == 1


# ------------------------------------------------------------------------------------ participant screens
def test_participant_screens(client: TestClient, p01: dict[str, str], seeded: dict[str, uuid.UUID]) -> None:
    pid = seeded["P-01"]
    ov = client.get(f"/api/v1/portfolios/{pid}/overview", headers=p01).json()
    assert ov["portfolio"]["code"] == "P-01" and ov["viewer"] == {"owner": True, "can_trade": True}
    assert ov["returns"]["you"]["Start"] is not None and ov["returns"]["fund"]["Start"] is not None
    assert ov["fund_mix"] and abs(sum(ov["fund_mix"]["buckets"].values()) - 1) < 0.02
    assert ov["limits"]["total"] == 20
    se = client.get(f"/api/v1/portfolios/{pid}/series", headers=p01).json()
    assert len(se["dates"]) == len(se["you"]) == len(se["fund"]) == len(se["benchmark"]) > 10
    ho = client.get(f"/api/v1/portfolios/{pid}/holdings", headers=p01).json()
    assert ho["compared"] is False and all(r["fund_weight"] is None for r in ho["rows"])
    assert (
        abs(
            sum(
                r["weight"]
                for r in ho["rows"]
                if r["asset_class"] not in ("index_future", "stock_future", "index_option", "stock_option")
            )
            - 1
        )
        < 0.05
    )
    li = client.get(f"/api/v1/portfolios/{pid}/liquidity", headers=p01).json()
    assert li["flows"] and li["stress"]
    assert client.get(f"/api/v1/portfolios/{pid}/limits", headers=p01).json()["rules"]
    jo = client.get(f"/api/v1/portfolios/{pid}/journal", headers=p01).json()
    assert jo["total"] >= 1 and jo["entries"][0]["hash"]


def test_participant_cannot_open_other_portfolios(
    client: TestClient, p01: dict[str, str], seeded: dict[str, uuid.UUID]
) -> None:
    for code in ("P-02", "FUND"):
        for path in ("overview", "holdings", "journal", "orders"):
            assert client.get(f"/api/v1/portfolios/{seeded[code]}/{path}", headers=p01).status_code == 404
    assert client.get(f"/api/v1/portfolios/{uuid.uuid4()}/overview", headers=p01).status_code == 404
    # Attribution against the real fund would reveal its weights.
    assert client.get(f"/api/v1/portfolios/{seeded['P-01']}/attribution", headers=p01).status_code == 403


def test_participant_cannot_use_review_compliance_or_admin(
    client: TestClient, p01: dict[str, str], seeded: dict[str, uuid.UUID]
) -> None:
    me = client.get("/api/v1/me", headers=p01).json()
    cid = me["cohorts"][0]["id"]
    for path in (
        f"/cohorts/{cid}/leaderboard",
        f"/cohorts/{cid}/export.csv",
        "/audit",
        "/audit/verify",
        "/admin/users",
    ):
        assert client.get("/api/v1" + path, headers=p01).status_code == 403, path


# ------------------------------------------------------------------------------------ order ticket
@pytest.fixture(scope="module")
def stock(client: TestClient, p01: dict[str, str]) -> dict[str, Any]:
    rows = client.get("/api/v1/instruments", params={"asset_class": "equity", "limit": 50}, headers=p01).json()
    large = [r for r in rows if r["market_cap"] == "large" and r["last_price"]]
    assert large
    return large[0]


def test_instrument_search_escapes_wildcards(client: TestClient, p01: dict[str, str]) -> None:
    # "%" is matched literally (bond names contain it), not as "match everything".
    rows = client.get("/api/v1/instruments", params={"q": "%", "limit": 50}, headers=p01).json()
    assert rows and all("%" in r["name"] or "%" in r["symbol"] for r in rows)
    assert client.get("/api/v1/instruments", params={"q": "_"}, headers=p01).json() == []
    assert client.get("/api/v1/instruments", params={"q": "treps"}, headers=p01).json()[0]["id"] == "TREPS"


def test_instrument_search_puts_the_exact_symbol_first(
    client: TestClient, p01: dict[str, str], stock: dict[str, Any]
) -> None:
    rows = client.get("/api/v1/instruments", params={"q": stock["symbol"].lower()}, headers=p01).json()
    assert rows[0]["id"] == stock["id"]


def test_preview_shows_costs_and_limit_checks(
    client: TestClient, p01: dict[str, str], seeded: dict[str, uuid.UUID], stock: dict[str, Any]
) -> None:
    pid = seeded["P-01"]
    r = client.post(
        f"/api/v1/portfolios/{pid}/orders/preview",
        headers=p01,
        json={"instrument_id": stock["id"], "side": "buy", "amount": "10000000"},
    )
    assert r.status_code == 200, r.text
    check = r.json()["check"]
    assert len(check["checks"]) == 20
    assert float(check["estimated_costs"]["total"]) > 0
    bad = client.post(
        f"/api/v1/portfolios/{pid}/orders/preview",
        headers=p01,
        json={"instrument_id": stock["id"], "side": "buy", "amount": "1", "quantity": "1"},
    )
    assert bad.status_code == 422


def test_place_requires_a_complete_journal_then_cancel(
    client: TestClient, p01: dict[str, str], seeded: dict[str, uuid.UUID], stock: dict[str, Any]
) -> None:
    pid = seeded["P-01"]
    order = {"instrument_id": stock["id"], "side": "buy", "amount": "10000000"}
    weak = order | {
        "journal": {"thesis": "looks cheap", "conviction": 3, "horizon": "1_to_3y", "exit_trigger": "falls"}
    }
    r = client.post(f"/api/v1/portfolios/{pid}/orders", headers=p01, json=weak)
    assert r.status_code == 422
    assert len(r.json()["detail"]["problems"]) == 2
    good = order | {
        "journal": {
            "thesis": THESIS,
            "conviction": 4,
            "horizon": "1_to_3y",
            "exit_trigger": "Two quarters of margin decline",
        }
    }
    r = client.post(f"/api/v1/portfolios/{pid}/orders", headers=p01, json=good)
    assert r.status_code == 201, r.text
    placed = r.json()
    assert len(placed["journal_hash"]) == 64
    active = client.get(f"/api/v1/portfolios/{pid}/orders", params={"status": "active"}, headers=p01).json()
    assert placed["order_id"] in {o["id"] for o in active}
    v = client.get(f"/api/v1/portfolios/{pid}/journal/verify", headers=p01).json()
    assert v["ok"]
    r = client.post(f"/api/v1/portfolios/{pid}/orders/{placed['order_id']}/cancel", headers=p01)
    assert r.json()["status"] == "cancelled"
    assert client.post(f"/api/v1/portfolios/{pid}/orders/{placed['order_id']}/cancel", headers=p01).status_code == 422
    note = client.post(
        f"/api/v1/portfolios/{pid}/journal/{placed['journal_id']}/notes",
        headers=p01,
        json={"text": "Cancelled: waiting for results next week instead."},
    )
    assert note.status_code == 201


def test_reviewer_cannot_trade_or_annotate(
    client: TestClient, cio: dict[str, str], seeded: dict[str, uuid.UUID], stock: dict[str, Any]
) -> None:
    pid = seeded["P-01"]
    r = client.post(
        f"/api/v1/portfolios/{pid}/orders/preview",
        headers=cio,
        json={"instrument_id": stock["id"], "side": "buy", "amount": "10000000"},
    )
    assert r.status_code == 403


# ------------------------------------------------------------------------------------ leadership
def test_leaderboard_and_attribution_for_reviewer(
    client: TestClient, cio: dict[str, str], seeded: dict[str, uuid.UUID]
) -> None:
    me = client.get("/api/v1/me", headers=cio).json()
    cid = me["cohorts"][0]["id"]
    board = client.get(f"/api/v1/cohorts/{cid}/leaderboard", headers=cio).json()
    shadow = [r for r in board["rows"] if r["kind"] == "shadow"]
    assert len(shadow) == 12 and sorted(r["rank"] for r in shadow) == list(range(1, 13))
    assert all(r["participant"] for r in shadow)
    fund = next(r for r in board["rows"] if r["kind"] == "real_fund")
    assert abs(fund["excess_return"]) < 1e-9  # the real fund against itself
    vs_b = client.get(f"/api/v1/cohorts/{cid}/leaderboard", params={"vs": "benchmark"}, headers=cio).json()
    assert vs_b["comparison_label"] == "Nifty 500 TRI"
    attr = client.get(f"/api/v1/portfolios/{seeded['P-07']}/attribution", headers=cio).json()
    # Linked Brinson effects plus the cost/fee term explain the whole excess return.
    assert attr["explained"] == pytest.approx(attr["excess"], abs=1e-6)
    csv_r = client.get(f"/api/v1/cohorts/{cid}/export.csv", headers=cio)
    assert csv_r.status_code == 200 and csv_r.text.splitlines()[0].startswith("rank,code,participant")
    assert len(csv_r.text.splitlines()) == 14
    assert client.get(f"/api/v1/cohorts/{cid}/series", headers=cio).json()["series"]
    assert isinstance(client.get(f"/api/v1/cohorts/{cid}/breaches", headers=cio).json(), list)
    holdings = client.get(f"/api/v1/portfolios/{seeded['P-07']}/holdings", headers=cio).json()
    assert holdings["compared"] is True


def test_reviewer_visibility_end_of_programme_hides_results(
    client: TestClient, cio: dict[str, str], compliance: dict[str, str], seeded: dict[str, uuid.UUID]
) -> None:
    from sqlalchemy import select

    from shadowpf.db.models import Cohort
    from shadowpf.db.session import owner_session

    with owner_session() as s:
        c = s.scalars(select(Cohort)).one()
        cid = c.id
        c.reviewer_visibility = "end"
    try:
        assert client.get(f"/api/v1/cohorts/{cid}/leaderboard", headers=cio).status_code == 403
        assert client.get(f"/api/v1/portfolios/{seeded['P-03']}/overview", headers=cio).status_code == 403
        # Compliance can always investigate.
        assert client.get(f"/api/v1/cohorts/{cid}/leaderboard", headers=compliance).status_code == 200
    finally:
        with owner_session() as s:
            s.get(Cohort, cid).reviewer_visibility = "live"  # type: ignore[union-attr]


# ------------------------------------------------------------------------------------ compliance and admin
def test_compliance_audit_trail(client: TestClient, compliance: dict[str, str]) -> None:
    page = client.get("/api/v1/audit", params={"limit": 5}, headers=compliance).json()
    assert len(page["events"]) == 5 and page["next_before_seq"]
    assert client.get("/api/v1/audit/verify", headers=compliance).json()["ok"] is True
    lines = client.get("/api/v1/audit/export.jsonl", headers=compliance).text.splitlines()
    assert len(lines) > 50


def test_admin_creates_programme_and_adds_participant(client: TestClient, admin: dict[str, str]) -> None:
    from shadowpf.db.models import Cohort
    from shadowpf.db.session import owner_session

    r = client.post(
        "/api/v1/admin/users",
        headers=admin,
        json={"subject": f"test:{uuid.uuid4()}", "name": "Test Analyst", "roles": []},
    )
    assert r.status_code == 201
    uid = r.json()["id"]
    too_short = {
        "scheme_id": "demo-flexi-cap",
        "name": "Too short",
        "start_date": "2027-01-01",
        "end_date": "2027-06-01",
    }
    assert client.post("/api/v1/admin/cohorts", headers=admin, json=too_short).status_code == 422
    r = client.post("/api/v1/admin/cohorts", headers=admin, json=too_short | {"end_date": "2028-01-01"})
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    try:
        r = client.post(
            f"/api/v1/admin/cohorts/{cid}/participants",
            headers=admin,
            json={"user_id": uid, "display_name": "Test style"},
        )
        assert r.status_code == 201 and r.json()["code"] == "P-01"
        assert (
            client.post(
                f"/api/v1/admin/cohorts/{cid}/participants",
                headers=admin,
                json={"user_id": uid, "display_name": "Again", "code": "P-01"},
            ).status_code
            == 409
        )
        assert (
            client.patch(
                f"/api/v1/admin/cohorts/{cid}", headers=admin, json={"reviewer_visibility": "monthly"}
            ).status_code
            == 200
        )
        users = client.get("/api/v1/admin/users", headers=admin).json()
        assert any(u["id"] == uid and u["roles"] == ["participant"] for u in users)
    finally:
        with owner_session() as s:
            c = s.get(Cohort, uuid.UUID(cid))
            if c is not None:
                s.delete(c)
