"""Leadership's calls on fund managers: who may read and write them, and that they are append-only."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError


@pytest.fixture(scope="module")
def client(seeded: dict[str, uuid.UUID]) -> TestClient:
    from shadowpf.api.app import create_app

    return TestClient(create_app())


def login(client: TestClient, subject: str) -> dict[str, str]:
    r = client.post("/api/v1/dev/token", json={"subject": subject})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_leadership_records_calls_and_only_leadership_sees_them(
    client: TestClient, seeded: dict[str, uuid.UUID]
) -> None:
    cio = login(client, "demo:cio")
    cid = client.get("/api/v1/me", headers=cio).json()["cohorts"][0]["id"]
    url = f"/api/v1/cohorts/{cid}/calls"
    pid = str(seeded["P-04"])

    assert (
        client.post(url, json={"portfolio_id": pid, "call": "hire", "reason": "short"}, headers=cio).status_code == 422
    )
    assert (
        client.post(url, json={"portfolio_id": pid, "call": "fire", "reason": "x" * 20}, headers=cio).status_code == 422
    )
    first = client.post(
        url, json={"portfolio_id": pid, "call": "watch", "reason": "Good process, too early."}, headers=cio
    )
    assert first.status_code == 201 and first.json()["by"] == "you"
    second = client.post(
        url, json={"portfolio_id": pid, "call": "shortlist", "reason": "Lead held for a quarter."}, headers=cio
    )
    assert second.status_code == 201

    hist = client.get(url, headers=cio).json()["calls"][pid]
    assert [h["call"] for h in hist[:2]] == ["shortlist", "watch"]  # newest first; the earlier one stays

    # Leadership's CSV export carries the call; compliance's export does not.
    lines = client.get(f"/api/v1/cohorts/{cid}/export.csv", headers=cio).text.splitlines()
    assert lines[0].endswith("leadership_call,leadership_reason") and any(",shortlist,Lead held" in x for x in lines)
    comp = client.get(f"/api/v1/cohorts/{cid}/export.csv", headers=login(client, "demo:compliance")).text
    assert "leadership_call" not in comp and "Lead held" not in comp

    # Nobody else sees or records hiring calls, the manager least of all.
    for who in ("demo:p-04", "demo:compliance", "demo:admin", "demo:operator"):
        h = login(client, who)
        assert client.get(url, headers=h).status_code == 403, who
        assert (
            client.post(url, json={"portfolio_id": pid, "call": "hire", "reason": "x" * 20}, headers=h).status_code
            == 403
        )
    assert client.get(url).status_code == 401

    # A portfolio that is not a manager in this programme is refused.
    other = {"portfolio_id": str(uuid.uuid4()), "call": "hire", "reason": "x" * 20}
    assert client.post(url, json=other, headers=cio).status_code == 404


def test_calls_cannot_be_changed_or_read_without_the_role(seeded: dict[str, uuid.UUID]) -> None:
    from shadowpf.db.session import app_session

    with app_session(seeded["user:demo:p-04"], ["participant"]) as s:
        assert s.execute(text("SELECT count(*) FROM manager_assessments")).scalar() == 0
    with app_session(seeded["user:demo:cio"], ["reviewer"]) as s:
        assert (s.execute(text("SELECT count(*) FROM manager_assessments")).scalar() or 0) > 0
        with pytest.raises(DBAPIError):
            s.execute(text("UPDATE manager_assessments SET call = 'hire'"))
