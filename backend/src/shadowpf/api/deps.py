"""Request dependencies: the caller, their database session and role checks."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from shadowpf.core.settings import Settings, get_settings
from shadowpf.db.models import Cohort, Portfolio
from shadowpf.db.session import app_session

from .auth import AuthError, Principal, resolve_principal, verify_token

SettingsDep = Annotated[Settings, Depends(get_settings)]


def _bearer(request: Request) -> str:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in required.", {"WWW-Authenticate": "Bearer"})
    return token.strip()


def current_principal(request: Request, settings: SettingsDep) -> Principal:
    try:
        claims = verify_token(_bearer(request), settings)
        principal = resolve_principal(claims, settings, client_ip(request))
    except AuthError:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Your session is not valid. Sign in again.", {"WWW-Authenticate": "Bearer"}
        ) from None
    request.state.actor = principal.actor
    return principal


PrincipalDep = Annotated[Principal, Depends(current_principal)]


def db(principal: PrincipalDep) -> Iterator[Session]:
    """A transaction as the application role, scoped by row-level security to this caller."""
    with app_session(principal.user_id, sorted(principal.roles)) as s:
        yield s


DbDep = Annotated[Session, Depends(db)]


def require(*roles: str) -> Callable[[Principal], Principal]:
    def check(principal: PrincipalDep) -> Principal:
        if not principal.has(*roles):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Your role does not allow this.")
        return principal

    return check


def client_ip(request: Request) -> str | None:
    # Behind a reverse proxy configure uvicorn --proxy-headers --forwarded-allow-ips so this is the client.
    return request.client.host if request.client else None


def visible_portfolio(s: Session, portfolio_id: uuid.UUID) -> Portfolio:
    """Load a portfolio the caller may see. Row-level security has already filtered the query, so a
    portfolio that exists but belongs to someone else is indistinguishable from one that does not."""
    p = s.get(Portfolio, portfolio_id)
    if p is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Portfolio not found.")
    return p


def review_cutoff(cohort: Cohort, principal: Principal, today: date) -> date | None:
    """The last date a reviewer may see for this cohort, per the cohort's reviewer_visibility.

    ``live``: everything. ``monthly``: up to the last completed month end. ``end``: nothing until the
    programme ends. Compliance always sees everything (it must be able to investigate). Returns None
    when nothing may be shown yet.
    """
    last = cohort.last_run_date
    if last is None:
        return None
    if principal.has("compliance") or cohort.reviewer_visibility == "live":
        return last
    if cohort.reviewer_visibility == "monthly":
        month_end = last if (last + timedelta(days=1)).month != last.month else last.replace(day=1) - timedelta(days=1)
        return month_end if month_end >= cohort.start_date else None
    return last if today >= cohort.end_date else None
