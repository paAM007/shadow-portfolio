"""Runtime settings, read from environment variables (prefix ``SHADOWPF_``).

Secrets are never read from files committed to the repository. In production they come from the
environment, which the AMC fills from its vault or Kubernetes secrets.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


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
    brand: str = Field(default="ink", pattern=r"^(ink|evergreen)$")
    # When the daily batch runs (24h, India time); the operations screen expects results after it.
    daily_at: str = Field(default="23:15", pattern=r"^\d{1,2}:\d{2}$")
    # Where to post when a batch run fails: a Teams, Slack or Google Chat incoming webhook (JSON {"text": ...}).
    alert_webhook_url: SecretStr = SecretStr("")
    # Days an override or breach may wait for a compliance decision before it is flagged as late.
    review_sla_days: int = Field(default=5, ge=1, le=60)

    @model_validator(mode="after")
    def _safe_defaults(self) -> Settings:
        if self.environment is Environment.PRODUCTION:
            if self.auth_mode is AuthMode.DEV:
                raise ValueError("SHADOWPF_AUTH_MODE=dev is not allowed in production; configure OIDC.")
            if "localhost" in self.oidc_issuer:
                raise ValueError("Set SHADOWPF_OIDC_ISSUER to your identity provider in production.")
        hook = self.alert_webhook_url.get_secret_value()
        if hook and not hook.startswith("https://"):
            raise ValueError("SHADOWPF_ALERT_WEBHOOK_URL must be an https:// URL.")
        if self.auth_mode is AuthMode.DEV and len(self.dev_secret.get_secret_value()) < 32:
            raise ValueError("SHADOWPF_DEV_SECRET must be at least 32 characters when auth_mode=dev.")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
