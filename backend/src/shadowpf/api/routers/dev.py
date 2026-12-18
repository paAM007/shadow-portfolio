"""Demo sign-in, mounted only when ``auth_mode=dev`` (never in production)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from shadowpf.db.models import Portfolio, RoleAssignment, User
from shadowpf.db.session import owner_session

from ..auth import issue_dev_token
from ..deps import SettingsDep

router = APIRouter(prefix="/dev", tags=["dev sign-in"])


@router.get("/users")
def demo_users() -> list[dict[str, Any]]:
    """The people a demo visitor can sign in as."""
    with owner_session() as s:
        roles: dict[Any, set[str]] = {}
        for ra in s.scalars(select(RoleAssignment)):
            roles.setdefault(ra.user_id, set()).add(ra.role)
        q = select(Portfolio.owner_id, Portfolio.display_name).where(Portfolio.kind == "shadow")
        styles = {owner: name for owner, name in s.execute(q)}
        return [
            {"subject": u.subject, "name": u.name, "roles": sorted(roles.get(u.id, set())), "style": styles.get(u.id)}
            for u in s.scalars(select(User).where(User.subject.like("demo:%")).order_by(User.subject))
        ]


class TokenIn(BaseModel):
    subject: str = Field(min_length=1, max_length=255)


@router.post("/token")
def token(body: TokenIn, settings: SettingsDep) -> dict[str, Any]:
    with owner_session() as s:
        if s.scalar(select(User.id).where(User.subject == body.subject)) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such demo user.")
    return {
        "access_token": issue_dev_token(body.subject, settings),
        "token_type": "bearer",
        "expires_in": settings.session_max_age_minutes * 60,
    }
