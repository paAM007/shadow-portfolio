"""Runtime settings.

Plain settings come from environment variables (prefix ``SHADOWPF_``). Secrets (database passwords,
signing keys, webhooks) come from Vault or OpenBao when ``SHADOWPF_VAULT_ADDR`` is set (see
:mod:`shadowpf.core.vault`), else from files in ``SHADOWPF_SECRETS_DIR`` (Docker or Kubernetes secrets,
one file per setting name), and only then from the environment. Nothing secret is committed or baked
into an image.
"""

from __future__ import annotations

import os
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import Field, SecretStr, model_validator
from pydantic.fields import FieldInfo
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SecretsSettingsSource,
    SettingsConfigDict,
)

from .vault import app_secrets


class VaultSource(PydanticBaseSettingsSource):
    """Settings stored in Vault under ``secret/shadowpf/app``, keyed by setting name."""

    def get_field_value(self, field: FieldInfo, field_name: str) -> tuple[Any, str, bool]:
        return None, field_name, False

    def __call__(self) -> dict[str, Any]:
        known = set(self.settings_cls.model_fields)
        return {k: v for k, v in app_secrets().items() if k in known and v != ""}


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    PRODUCTION = "production"


class AuthMode(StrEnum):
    OIDC = "oidc"
    DEV = "dev"  # local demo sign-in with built-in users; refused in production


class Settings(BaseSettings):
    # An empty variable (compose passes `${X:-}` through) means "use the default".
    model_config = SettingsConfigDict(env_prefix="SHADOWPF_", env_file=None, extra="ignore", env_ignore_empty=True)

    environment: Environment = Environment.DEVELOPMENT
    # The application connects as a non-owner role so PostgreSQL row-level security applies.
    database_url: SecretStr = SecretStr("postgresql+psycopg://shadowpf_app:app@localhost:5432/shadowpf")
    # Migrations and the daily batch connect as the schema owner.
    database_owner_url: SecretStr = SecretStr("postgresql+psycopg://shadowpf_owner:owner@localhost:5432/shadowpf")

    auth_mode: AuthMode = AuthMode.OIDC
    oidc_issuer: str = "http://localhost:8080/realms/shadowpf"
    oidc_audience: str = "shadowpf-api"
    oidc_jwks_url: str | None = None  # defaults to the issuer's discovery document
    oidc_roles_claim: str = "realm_access.roles"  # dotted path in the access token
    oidc_role_prefix: str = ""  # eg "shadowpf-" when the IdP's role names are namespaced
    oidc_client_id: str = "shadowpf-web"  # public client the web app signs in with (PKCE)
    dev_secret: SecretStr = SecretStr("")  # HMAC key for dev tokens; must be set when auth_mode=dev
    # Demo sign-in lets anyone sign in as anyone without a password. It must be asked for twice, with
    # auth_mode=dev and demo=true, so it is never switched on by a stray setting.
    demo: bool = False

    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173"])
    data_dir: Path = Path("./data")
    market_data_adapter: str = "files"  # files | nse_eod | <vendor plug-in name>
    market_data_options: dict[str, str] = Field(default_factory=dict)
    cache_dir: str = ""  # keeps downloaded public files (bhavcopies, disclosures); empty: no cache
    risk_free_rate: float = 0.065
    session_max_age_minutes: int = 60
    # Sign the browser out after this long without use (an unattended screen must lock).
    idle_timeout_minutes: int = Field(default=15, ge=1, le=480)
    # House style of the web app, so it looks familiar to the AMC using it: "ink" (navy, the default) or
    # "evergreen" (green and gold, rounded type). Only colours and type change; the product name stays.
    brand: str = Field(default="evergreen", pattern=r"^(ink|evergreen)$")
    # When the daily batch runs (24h, India time); the operations screen expects results after it.
    daily_at: str = Field(default="23:15", pattern=r"^\d{1,2}:\d{2}$")
    # Where to post when a batch run fails: a Teams, Slack or Google Chat incoming webhook (JSON {"text": ...}).
    alert_webhook_url: SecretStr = SecretStr("")
    # Days an override or breach may wait for a compliance decision before it is flagged as late.
    review_sla_days: int = Field(default=5, ge=1, le=60)
    # Optional AI summaries of a manager's decision journal. Off until set up: an administrator picks the
    # provider and key in the app (kept in the vault), or the platform team mounts them as secret files.
    ai_provider: str = Field(default="anthropic", pattern=r"^(anthropic|openai|azure_openai|gemini|openai_compatible)$")
    ai_model: str = ""  # empty: the provider's default (claude-opus-5-5 for Anthropic)
    ai_api_key: SecretStr = SecretStr("")
    ai_base_url: str = ""  # Azure OpenAI resource, or an OpenAI-compatible server such as http://ollama:11434/v1
    ai_api_version: str = ""  # Azure OpenAI only
    ai_requests_per_hour: int = Field(default=20, ge=1, le=500)  # per person

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        # First wins: Vault, then mounted secret files, then the environment.
        sources: list[PydanticBaseSettingsSource] = [init_settings, VaultSource(settings_cls)]
        secrets_dir = os.environ.get("SHADOWPF_SECRETS_DIR", "")
        if secrets_dir and Path(secrets_dir).is_dir():
            sources.append(
                SecretsSettingsSource(settings_cls, secrets_dir=secrets_dir, case_sensitive=False, env_prefix="")
            )
        sources.append(env_settings)
        return tuple(sources)

    @model_validator(mode="after")
    def _safe_defaults(self) -> Settings:
        if self.environment is Environment.PRODUCTION:
            if self.auth_mode is AuthMode.DEV or self.demo:
                raise ValueError("Demo sign-in (SHADOWPF_AUTH_MODE=dev) is not allowed in production; configure OIDC.")
            if "localhost" in self.oidc_issuer:
                raise ValueError("Set SHADOWPF_OIDC_ISSUER to your identity provider in production.")
        hook = self.alert_webhook_url.get_secret_value()
        if hook and not hook.startswith("https://"):
            raise ValueError("SHADOWPF_ALERT_WEBHOOK_URL must be an https:// URL.")
        if self.auth_mode is AuthMode.DEV and not self.demo and self.environment is not Environment.TEST:
            raise ValueError(
                "SHADOWPF_AUTH_MODE=dev signs anyone in without a password. Set SHADOWPF_DEMO=true to confirm "
                "this is a demo, or configure OIDC."
            )
        if self.auth_mode is AuthMode.DEV and len(self.dev_secret.get_secret_value()) < 32:
            raise ValueError("SHADOWPF_DEV_SECRET must be at least 32 characters when auth_mode=dev.")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
