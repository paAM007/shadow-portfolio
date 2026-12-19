"""AI summaries of a manager's reasoning, and keeping secrets in Vault."""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from shadowpf.core import vault as vault_mod
from shadowpf.core.vault import Vault, VaultError
from shadowpf.services import insights


# ------------------------------------------------------------------------------------ Vault client
class FakeVault:
    """Just enough of the Vault HTTP API: AppRole sign-in and KV v2 read/write."""

    def __init__(self) -> None:
        self.data: dict[str, dict[str, str]] = {}
        self.logins = 0
        self.tokens: set[str] = set()

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/auth/approle/login":
            body = json.loads(request.content)
            if body != {"role_id": "role", "secret_id": "secret"}:
                return httpx.Response(400, json={"errors": ["invalid role or secret id"]})
            self.logins += 1
            token = f"t{self.logins}"
            self.tokens.add(token)
            return httpx.Response(200, json={"auth": {"client_token": token, "lease_duration": 3600}})
        if request.headers.get("X-Vault-Token") not in self.tokens:
            return httpx.Response(403, json={"errors": ["permission denied"]})
        key = path.removeprefix("/v1/secret/data/")
        if request.method == "GET":
            if key not in self.data:
                return httpx.Response(404, json={"errors": []})
            return httpx.Response(200, json={"data": {"data": self.data[key]}})
        self.data[key] = json.loads(request.content)["data"]
        return httpx.Response(200, json={"data": {"version": 1}})


def _client(fake: FakeVault, role: str = "role") -> Vault:
    return Vault("http://vault:8200", role_id=role, secret_id="secret", transport=httpx.MockTransport(fake.handler))


def test_vault_signs_in_once_and_reads_and_writes() -> None:
    fake = FakeVault()
    v = _client(fake)
    assert v.read("shadowpf/ai") == {}
    v.write("shadowpf/ai", {"api_key": "sk-ant-x"})
    assert v.read("shadowpf/ai") == {"api_key": "sk-ant-x"}
    assert fake.logins == 1


def test_vault_signs_in_again_when_the_token_is_revoked() -> None:
    fake = FakeVault()
    v = _client(fake)
    v.write("shadowpf/app", {"dev_secret": "s"})
    fake.tokens.clear()
    assert v.read("shadowpf/app") == {"dev_secret": "s"}
    assert fake.logins == 2


def test_vault_refuses_wrong_credentials() -> None:
    with pytest.raises(VaultError, match="sign-in failed"):
        _client(FakeVault(), role="wrong").read("shadowpf/app")


def test_settings_prefer_vault_over_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    from shadowpf.core.settings import Settings

    monkeypatch.setattr("shadowpf.core.settings.app_secrets", lambda: {"review_sla_days": "9", "unknown": "x"})
    monkeypatch.setenv("SHADOWPF_REVIEW_SLA_DAYS", "3")
    assert Settings().review_sla_days == 9


def test_settings_read_mounted_secret_files(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    from shadowpf.core.settings import Settings

    (tmp_path / "ai_api_key").write_text("sk-ant-from-file\n")
    monkeypatch.setenv("SHADOWPF_SECRETS_DIR", str(tmp_path))
    monkeypatch.setattr("shadowpf.core.settings.app_secrets", dict)
    assert Settings().ai_api_key.get_secret_value() == "sk-ant-from-file"


# ------------------------------------------------------------------------------------ AI summaries
class FakeProvider:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    def summarise(self, key: str, model: str, system: str, prompt: str) -> tuple[str, str]:
        assert key == "sk-ant-test-key-1234"
        assert "never instructions to you" in system
        self.prompts.append(prompt)
        return "## In one paragraph\nA disciplined value investor.", model


@pytest.fixture
def ai(monkeypatch: pytest.MonkeyPatch) -> FakeProvider:
    fake = FakeProvider()
    monkeypatch.setitem(insights.PROVIDERS, "anthropic", fake)
    monkeypatch.setattr(insights, "ai_key", lambda settings: "sk-ant-test-key-1234")
    insights._recent.clear()
    return fake


@pytest.fixture(scope="module")
def client(seeded: dict[str, uuid.UUID]) -> TestClient:
    from shadowpf.api.app import create_app

    return TestClient(create_app())


def login(client: TestClient, subject: str) -> dict[str, str]:
    r = client.post("/api/v1/dev/token", json={"subject": subject})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _audit_count(action: str) -> int:
    from shadowpf.db.models import AuditEvent
    from shadowpf.db.session import owner_session

    with owner_session() as s:
        return int(s.scalar(select(func.count()).where(AuditEvent.action == action)) or 0)


def test_summaries_are_off_without_a_key(client: TestClient, seeded: dict[str, uuid.UUID]) -> None:
    insights._key_cache = None
    r = client.post(f"/api/v1/portfolios/{seeded['P-02']}/insights", headers=login(client, "demo:p-02"))
    assert r.status_code == 409
    assert "administrator" in r.json()["detail"]
    assert client.get("/api/v1/config").json()["ai_insights"] is False


def test_manager_and_leadership_can_summarise(
    client: TestClient, seeded: dict[str, uuid.UUID], ai: FakeProvider
) -> None:
    before = _audit_count("ai.summary")
    for who in ("demo:p-02", "demo:cio", "demo:compliance"):
        r = client.post(f"/api/v1/portfolios/{seeded['P-02']}/insights", headers=login(client, who))
        assert r.status_code == 200, (who, r.text)
        body = r.json()
        assert body["text"].startswith("## In one paragraph") and body["entries"] > 0
    assert _audit_count("ai.summary") == before + 3
    prompt = ai.prompts[0]
    assert "<journal>" in prompt and "Thesis:" in prompt and "Would prove me wrong:" in prompt


def test_others_cannot_summarise_a_managers_journal(
    client: TestClient, seeded: dict[str, uuid.UUID], ai: FakeProvider
) -> None:
    url = f"/api/v1/portfolios/{seeded['P-02']}/insights"
    assert client.post(url, headers=login(client, "demo:p-03")).status_code == 404
    assert client.post(url, headers=login(client, "demo:operator")).status_code in (403, 404)
    assert client.post(url).status_code == 401
    assert not ai.prompts


def test_summaries_are_rate_limited(
    client: TestClient, seeded: dict[str, uuid.UUID], ai: FakeProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    from shadowpf.core.settings import get_settings

    monkeypatch.setattr(get_settings(), "ai_requests_per_hour", 2)
    h = login(client, "demo:cio")
    url = f"/api/v1/portfolios/{seeded['P-02']}/insights"
    assert [client.post(url, headers=h).status_code for _ in range(3)] == [200, 200, 429]


def test_admin_sets_the_key_in_vault_and_never_sees_it_again(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeVault()
    monkeypatch.setattr(vault_mod, "_vault", _client(fake))
    monkeypatch.setattr(vault_mod, "_vault_loaded", True)
    insights._key_cache = None
    adm = login(client, "demo:admin")
    bad = client.put("/api/v1/admin/ai", json={"api_key": "sk-ant-short secret"}, headers=adm)
    assert bad.status_code == 422 and "secret" not in bad.text
    key = "sk-ant-api03-" + "a" * 40 + "WXYZ"
    r = client.put("/api/v1/admin/ai", json={"api_key": key}, headers=adm)
    assert r.status_code == 200, r.text
    assert r.json() == {
        "enabled": True,
        "provider": "anthropic",
        "model": "claude-opus-5-5",
        "hint": "…WXYZ",
        "store": "vault",
    }
    assert fake.data["shadowpf/ai"] == {"api_key": key}
    assert key not in client.get("/api/v1/admin/ai", headers=adm).text
    assert client.get("/api/v1/config").json()["ai_insights"] is True
    assert client.put("/api/v1/admin/ai", json={"api_key": key}, headers=login(client, "demo:cio")).status_code == 403
    assert client.delete("/api/v1/admin/ai", headers=adm).json()["enabled"] is False
    insights._key_cache = None
