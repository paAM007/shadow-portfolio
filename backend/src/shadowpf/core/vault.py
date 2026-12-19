"""Secrets from HashiCorp Vault or OpenBao (KV version 2), signed in with AppRole.

Nothing secret lives in environment files, images or the repository. At start-up each process reads
its role id and secret id from files mounted read-only (``/run/vault``), signs in, and reads:

- ``secret/shadowpf/app``: database URLs, the dev sign-in key, the alert webhook and similar settings,
  keyed by setting name (``database_url``, ``dev_secret`` ...). They become :class:`Settings` values.
- ``secret/shadowpf/ai``: the AI provider key, which an administrator sets from the app. The app may
  write it but never returns it; it is read when a summary is asked for, so a new key needs no restart.

The token is short-lived and kept in memory only. Without ``SHADOWPF_VAULT_ADDR`` (tests, a laptop) the
app falls back to environment variables and files in ``SHADOWPF_SECRETS_DIR`` (Docker or Kubernetes
secrets), so another secret manager can be plugged in by mounting its secrets as files.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any

import httpx

APP_PATH = "shadowpf/app"
AI_PATH = "shadowpf/ai"


class VaultError(RuntimeError):
    pass


def _read_file(path: str | None) -> str:
    if not path:
        return ""
    p = Path(path)
    return p.read_text(encoding="utf-8").strip() if p.is_file() else ""


class Vault:
    """A minimal KV v2 client: AppRole sign-in, read and write. Thread-safe; renews the token as needed."""

    def __init__(
        self,
        addr: str,
        role_id: str = "",
        secret_id: str = "",
        token: str = "",
        role_id_file: str = "",
        secret_id_file: str = "",
        mount: str = "secret",
        timeout: float = 5.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.addr = addr.rstrip("/")
        self.mount = mount
        self._role_id, self._secret_id = role_id, secret_id
        # Read again at each sign-in, so a secret id rotated by the init job is picked up without a restart.
        self._files = (role_id_file, secret_id_file)
        self._token, self._expires = token, (float("inf") if token else 0.0)
        self._lock = threading.Lock()
        self._http = httpx.Client(timeout=timeout, transport=transport)

    @classmethod
    def from_env(cls) -> Vault | None:
        addr = os.environ.get("SHADOWPF_VAULT_ADDR", "")
        if not addr:
            return None
        return cls(
            addr,
            role_id_file=os.environ.get("SHADOWPF_VAULT_ROLE_ID_FILE", "/run/vault/role_id"),
            secret_id_file=os.environ.get("SHADOWPF_VAULT_SECRET_ID_FILE", "/run/vault/secret_id"),
            token=_read_file(os.environ.get("SHADOWPF_VAULT_TOKEN_FILE")),
            mount=os.environ.get("SHADOWPF_VAULT_MOUNT", "secret"),
        )

    def _login(self) -> str:
        with self._lock:
            if self._token and time.monotonic() < self._expires:
                return self._token
            if self._files[0]:
                self._role_id, self._secret_id = _read_file(self._files[0]), _read_file(self._files[1])
            if not (self._role_id and self._secret_id):
                raise VaultError("No Vault credentials: mount role_id and secret_id, or a token file.")
            r = self._http.post(
                f"{self.addr}/v1/auth/approle/login", json={"role_id": self._role_id, "secret_id": self._secret_id}
            )
            if r.status_code != 200:
                raise VaultError(f"Vault sign-in failed ({r.status_code}).")
            auth = r.json()["auth"]
            self._token = str(auth["client_token"])
            # renew a minute early
            self._expires = time.monotonic() + max(int(auth.get("lease_duration") or 300) - 60, 30)
            return self._token

    def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> httpx.Response:
        for attempt in range(2):
            r = self._http.request(
                method, f"{self.addr}/v1/{self.mount}/data/{path}", json=body, headers={"X-Vault-Token": self._login()}
            )
            if r.status_code == 403 and attempt == 0 and (self._role_id or self._files[0]):
                self._expires = 0.0  # token revoked or expired early: sign in again once
                continue
            return r
        return r

    def read(self, path: str) -> dict[str, str]:
        try:
            r = self._call("GET", path)
        except httpx.HTTPError as exc:
            raise VaultError(f"Vault is not reachable at {self.addr}.") from exc
        if r.status_code == 404:
            return {}
        if r.status_code != 200:
            raise VaultError(f"Could not read {path} from Vault ({r.status_code}).")
        data = (r.json().get("data") or {}).get("data") or {}
        return {k: str(v) for k, v in data.items()}

    def write(self, path: str, data: dict[str, str]) -> None:
        try:
            r = self._call("POST", path, {"data": data})
        except httpx.HTTPError as exc:
            raise VaultError(f"Vault is not reachable at {self.addr}.") from exc
        if r.status_code not in (200, 204):
            raise VaultError(f"Could not write {path} to Vault ({r.status_code}).")


_vault: Vault | None = None
_vault_loaded = False


def get_vault() -> Vault | None:
    """The process-wide Vault client, or None when the app is not configured to use one."""
    global _vault, _vault_loaded
    if not _vault_loaded:
        _vault, _vault_loaded = Vault.from_env(), True
    return _vault


def reset_vault() -> None:
    global _vault, _vault_loaded
    _vault, _vault_loaded = None, False


def app_secrets() -> dict[str, str]:
    """Settings held in Vault, by setting name. Empty when Vault is not configured."""
    v = get_vault()
    return v.read(APP_PATH) if v else {}
