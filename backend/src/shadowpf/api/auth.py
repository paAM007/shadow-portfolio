"""Who is calling: bearer-token verification and the platform's view of the user.

Production deployments sign users in through the AMC's identity provider (Keycloak, Entra ID,
Okta, ADFS...) with OpenID Connect. The browser obtains an access token from the provider; the API
verifies its signature against the provider's published keys, its issuer, audience and expiry, and
reads the user's roles from a configurable claim.

``auth_mode=dev`` replaces the provider with short-lived HMAC tokens for the bundled demo users. It
is refused when ``environment=production`` (see ``Settings``).
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import jwt
from sqlalchemy import select

from shadowpf.core.settings import AuthMode, Settings
from shadowpf.db.models import Portfolio, RoleAssignment, User
from shadowpf.db.session import owner_session
from shadowpf.services.audit_log import audit

ROLES = frozenset({"participant", "admin", "reviewer", "compliance", "operator"})
DEV_ISSUER = "shadowpf-dev"
ASYMMETRIC = ["RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA"]


class AuthError(Exception):
    """The request carries no valid identity. Always surfaces as HTTP 401 without detail."""


@dataclass(frozen=True)
class Principal:
    user_id: uuid.UUID
    subject: str
    name: str
    roles: frozenset[str]

    def has(self, *roles: str) -> bool:
        return any(r in self.roles for r in roles)

    @property
    def actor(self) -> str:
        """How the audit log names this user: the identity provider's stable subject."""
        return self.subject


# ------------------------------------------------------------------------------------ verification
class _JwksCache:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._client: jwt.PyJWKClient | None = None
        self._url: str | None = None

    def client(self, settings: Settings) -> jwt.PyJWKClient:
        with self._lock:
            url = settings.oidc_jwks_url or _discover_jwks(settings.oidc_issuer)
            if self._client is None or self._url != url:
                self._client = jwt.PyJWKClient(url, cache_keys=True, lifespan=3600, timeout=5)
                self._url = url
            return self._client


@dataclass
class _Discovery:
    url: str = ""
    at: float = 0.0


_discovery = _Discovery()
_jwks = _JwksCache()


def _discover_jwks(issuer: str) -> str:
    if _discovery.url and time.monotonic() - _discovery.at < 3600:
        return _discovery.url
    r = httpx.get(issuer.rstrip("/") + "/.well-known/openid-configuration", timeout=5)
    r.raise_for_status()
    url = r.json()["jwks_uri"]
    if not isinstance(url, str) or not url.startswith(("https://", "http://")):
        raise AuthError("identity provider published no usable jwks_uri")
    _discovery.url, _discovery.at = url, time.monotonic()
    return url


def _claim(claims: dict[str, Any], path: str) -> Any:
    cur: Any = claims
    for part in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def verify_token(token: str, settings: Settings) -> dict[str, Any]:
    """Return the verified claims, or raise ``AuthError``."""
    try:
        if settings.auth_mode is AuthMode.DEV:
            return jwt.decode(
                token,
                settings.dev_secret.get_secret_value(),
                algorithms=["HS256"],
                audience=settings.oidc_audience,
                issuer=DEV_ISSUER,
                options={"require": ["exp", "iat", "sub", "aud", "iss"]},
            )
        key = _jwks.client(settings).get_signing_key_from_jwt(token)
        return jwt.decode(
            token,
            key.key,
            algorithms=ASYMMETRIC,  # never "none" or HMAC: the key is the provider's public key
            audience=settings.oidc_audience,
            issuer=settings.oidc_issuer,
            leeway=30,
            options={"require": ["exp", "iat", "sub", "iss"]},
        )
    except (jwt.PyJWTError, httpx.HTTPError, KeyError, ValueError) as exc:
        raise AuthError(str(exc)) from exc


def token_roles(claims: dict[str, Any], settings: Settings) -> set[str]:
    raw = _claim(claims, settings.oidc_roles_claim) or []
    if isinstance(raw, str):
        raw = raw.split()
    prefix = settings.oidc_role_prefix
    out = set()
    for r in raw:
        if isinstance(r, str) and r.startswith(prefix):
            name = r[len(prefix) :]
            if name in ROLES:
                out.add(name)
    return out


def issue_dev_token(subject: str, settings: Settings, minutes: int | None = None) -> str:
    if settings.auth_mode is not AuthMode.DEV:
        raise AuthError("dev tokens are disabled")
    now = datetime.now(UTC)
    claims = {
        "iss": DEV_ISSUER,
        "aud": settings.oidc_audience,
        "sub": subject,
        "iat": now,
        "exp": now + timedelta(minutes=minutes or settings.session_max_age_minutes),
    }
    return jwt.encode(claims, settings.dev_secret.get_secret_value(), algorithm="HS256")


# ------------------------------------------------------------------------------------ the user
_seen: dict[uuid.UUID, float] = {}


def session_key(claims: dict[str, Any]) -> str:
    """One value per sign-in: the provider's session id, else the time the user authenticated, else
    the token's issue time. Silent token renewal keeps ``sid`` and ``auth_time``, so it is not a new sign-in."""
    for k in ("sid", "auth_time", "iat"):
        v = claims.get(k)
        if v not in (None, ""):
            return f"{k}:{v}"[:128]
    return "unknown"


def resolve_principal(claims: dict[str, Any], settings: Settings, ip: str | None = None) -> Principal:
    """Find or create the platform user for a verified token and work out their roles.

    Roles are the union of what the identity provider asserts and what a programme admin granted
    in the platform. Anyone who runs a portfolio is a participant.
    """
    subject = str(claims["sub"])
    name = str(claims.get("name") or claims.get("preferred_username") or subject)[:200]
    email = claims.get("email")
    with owner_session() as s:
        user = s.scalar(select(User).where(User.subject == subject))
        if user is None:
            if settings.auth_mode is AuthMode.DEV:
                raise AuthError("unknown demo user")
            user = User(subject=subject, name=name, email=email if isinstance(email, str) else None)
            s.add(user)
            s.flush()
        key = session_key(claims)
        if user.last_session != key:
            s.refresh(user, with_for_update=True)  # parallel first requests of one sign-in record it once
            if user.last_session != key:
                # A new sign-in: logged once (SEBI CSCRF expects access to confidential systems to be logged).
                user.last_session = key
                audit(s, subject, "user.signed_in", "user", str(user.id), {"mode": settings.auth_mode.value}, ip)
        if settings.auth_mode is AuthMode.OIDC and (user.name != name or (email and user.email != email)):
            user.name = name
            user.email = email if isinstance(email, str) else user.email
        now = time.monotonic()
        if now - _seen.get(user.id, 0.0) > 300:
            user.last_seen_at = datetime.now(UTC)
            _seen[user.id] = now
        roles = token_roles(claims, settings) if settings.auth_mode is AuthMode.OIDC else set()
        roles |= {r for r in s.scalars(select(RoleAssignment.role).where(RoleAssignment.user_id == user.id))}
        owns = s.scalar(select(Portfolio.id).where(Portfolio.owner_id == user.id, Portfolio.kind == "shadow").limit(1))
        if owns is not None:
            roles.add("participant")
        return Principal(user.id, user.subject, user.name, frozenset(roles & ROLES))
