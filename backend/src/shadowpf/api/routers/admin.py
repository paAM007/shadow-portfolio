"""Programme administration: people, roles and cohorts.

Writes here run as the schema owner after the API has checked the caller's role, and every change
is written to the audit log with the admin's identity.
"""

from __future__ import annotations

import re
import uuid
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, SecretStr, model_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from shadowpf.core.settings import get_settings
from shadowpf.core.vault import VaultError
from shadowpf.db.models import Cohort, Portfolio, RoleAssignment, Scheme, User
from shadowpf.db.session import owner_session
from shadowpf.domain.scheme import index_label
from shadowpf.services import insights
from shadowpf.services.audit_log import audit
from shadowpf.services.cycle import CycleError, start_cohort

from ..auth import ROLES, Principal
from ..deps import client_ip, require

router = APIRouter(prefix="/admin", tags=["admin"])
AdminDep = Annotated[Principal, Depends(require("admin"))]
Role = Literal["participant", "admin", "reviewer", "compliance", "operator"]


@router.get("/users")
def users(_: AdminDep) -> list[dict[str, Any]]:
    with owner_session() as s:
        roles: dict[uuid.UUID, list[str]] = {}
        for ra in s.scalars(select(RoleAssignment)):
            roles.setdefault(ra.user_id, []).append(ra.role)
        return [
            {
                "id": u.id,
                "subject": u.subject,
                "name": u.name,
                "email": u.email,
                "roles": sorted(set(roles.get(u.id, []))),
                "last_seen_at": u.last_seen_at,
            }
            for u in s.scalars(select(User).order_by(User.name))
        ]


class UserIn(BaseModel):
    subject: str = Field(min_length=1, max_length=255, description="The identity provider's subject (sub) claim")
    name: str = Field(min_length=1, max_length=200)
    email: str | None = Field(default=None, max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    roles: list[Role] = Field(default_factory=list)


@router.post("/users", status_code=status.HTTP_201_CREATED)
def create_user(body: UserIn, request: Request, admin: AdminDep) -> dict[str, Any]:
    with owner_session() as s:
        if s.scalar(select(User).where(User.subject == body.subject)):
            raise HTTPException(status.HTTP_409_CONFLICT, "A user with this subject already exists.")
        u = User(subject=body.subject, name=body.name, email=body.email)
        s.add(u)
        s.flush()
        for r in sorted(set(body.roles)):
            s.add(RoleAssignment(user_id=u.id, role=r, cohort_id=None))
        audit(
            s,
            admin.actor,
            "user.created",
            "user",
            str(u.id),
            {"subject": body.subject, "roles": body.roles},
            client_ip(request),
        )
        return {"id": u.id}


class RoleIn(BaseModel):
    role: Role


@router.post("/users/{user_id}/roles", status_code=status.HTTP_201_CREATED)
def grant_role(user_id: uuid.UUID, body: RoleIn, request: Request, admin: AdminDep) -> dict[str, str]:
    with owner_session() as s:
        if s.get(User, user_id) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found.")
        exists = s.scalar(
            select(RoleAssignment).where(
                RoleAssignment.user_id == user_id, RoleAssignment.role == body.role, RoleAssignment.cohort_id.is_(None)
            )
        )
        if exists is None:
            s.add(RoleAssignment(user_id=user_id, role=body.role, cohort_id=None))
            audit(s, admin.actor, "role.granted", "user", str(user_id), {"role": body.role}, client_ip(request))
    return {"status": "granted"}


@router.delete("/users/{user_id}/roles/{role}")
def revoke_role(user_id: uuid.UUID, role: str, request: Request, admin: AdminDep) -> dict[str, str]:
    if role not in ROLES:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown role.")
    if user_id == admin.user_id and role == "admin":
        raise HTTPException(status.HTTP_409_CONFLICT, "You cannot remove your own admin role.")
    with owner_session() as s:
        rows = s.scalars(
            select(RoleAssignment).where(RoleAssignment.user_id == user_id, RoleAssignment.role == role)
        ).all()
        for r in rows:
            s.delete(r)
        if rows:
            audit(s, admin.actor, "role.revoked", "user", str(user_id), {"role": role}, client_ip(request))
    return {"status": "revoked"}


@router.get("/schemes")
def schemes(_: AdminDep) -> list[dict[str, Any]]:
    """Schemes loaded by the operator, that a programme can shadow."""
    with owner_session() as s:
        return [
            {"id": sc.id, "name": sc.name, "benchmark": index_label(sc.benchmark)}
            for sc in s.scalars(select(Scheme).order_by(Scheme.name))
        ]


def _cohort_json(c: Cohort, participants: int) -> dict[str, Any]:
    return {
        "id": c.id,
        "name": c.name,
        "scheme_id": c.scheme_id,
        "status": c.status,
        "start_date": c.start_date,
        "end_date": c.end_date,
        "start_mode": c.start_mode,
        "last_run_date": c.last_run_date,
        "real_fund_visibility": c.real_fund_visibility,
        "reviewer_visibility": c.reviewer_visibility,
        "participants": participants,
    }


@router.get("/cohorts")
def cohorts(_: AdminDep) -> list[dict[str, Any]]:
    with owner_session() as s:
        counts = dict(
            s.execute(
                select(Portfolio.cohort_id, func.count())
                .where(Portfolio.kind == "shadow")
                .group_by(Portfolio.cohort_id)
            ).all()
        )
        return [
            _cohort_json(c, counts.get(c.id, 0)) for c in s.scalars(select(Cohort).order_by(Cohort.start_date.desc()))
        ]


@router.get("/cohorts/{cohort_id}")
def cohort_detail(cohort_id: uuid.UUID, _: AdminDep) -> dict[str, Any]:
    """A programme and who is in it. Admins see people and set-up, never results."""
    with owner_session() as s:
        c = s.get(Cohort, cohort_id)
        if c is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Programme not found.")
        rows = s.execute(
            select(Portfolio, User)
            .join(User, User.id == Portfolio.owner_id)
            .where(Portfolio.cohort_id == c.id, Portfolio.kind == "shadow")
            .order_by(Portfolio.code)
        ).all()
        return _cohort_json(c, len(rows)) | {
            "portfolios": [
                {
                    "id": p.id,
                    "code": p.code,
                    "display_name": p.display_name,
                    "user_id": u.id,
                    "name": u.name,
                    "email": u.email,
                    "last_seen_at": u.last_seen_at,
                }
                for p, u in rows
            ]
        }


class CohortIn(BaseModel):
    scheme_id: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=3, max_length=200)
    start_date: date
    end_date: date
    start_mode: Literal["copy", "cash"] = "copy"
    real_fund_visibility: Literal["none", "mix", "holdings"] = "mix"
    reviewer_visibility: Literal["live", "monthly", "end"] = "live"

    @model_validator(mode="after")
    def _dates(self) -> CohortIn:
        if (self.end_date - self.start_date).days < 365:
            raise ValueError("A programme runs for at least a year so results mean something.")
        return self


@router.post("/cohorts", status_code=status.HTTP_201_CREATED)
def create_cohort(body: CohortIn, request: Request, admin: AdminDep) -> dict[str, Any]:
    with owner_session() as s:
        scheme = s.get(Scheme, body.scheme_id)
        if scheme is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Scheme not found. Load it with the CLI first.")
        c = Cohort(**body.model_dump(), status="draft")
        s.add(c)
        s.flush()
        s.add(Portfolio(cohort_id=c.id, kind="real_fund", code="FUND", owner_id=None, display_name=scheme.name))
        audit(s, admin.actor, "cohort.created", "cohort", str(c.id), body.model_dump(), client_ip(request))
        return {"id": c.id}


class CohortPatch(BaseModel):
    real_fund_visibility: Literal["none", "mix", "holdings"] | None = None
    reviewer_visibility: Literal["live", "monthly", "end"] | None = None
    status: Literal["closed"] | None = None


@router.patch("/cohorts/{cohort_id}")
def update_cohort(cohort_id: uuid.UUID, body: CohortPatch, request: Request, admin: AdminDep) -> dict[str, str]:
    changes = body.model_dump(exclude_none=True)
    with owner_session() as s:
        c = s.get(Cohort, cohort_id)
        if c is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Programme not found.")
        if c.status == "closed":
            raise HTTPException(status.HTTP_409_CONFLICT, "This programme is closed; its settings are final.")
        before = {k: getattr(c, k) for k in changes}
        for k, v in changes.items():
            setattr(c, k, v)
        audit(
            s,
            admin.actor,
            "cohort.updated",
            "cohort",
            str(c.id),
            {"before": before, "after": changes},
            client_ip(request),
        )
    return {"status": "updated"}


class ParticipantIn(BaseModel):
    user_id: uuid.UUID
    display_name: str = Field(min_length=1, max_length=200)
    code: str | None = Field(default=None, pattern=r"^P-\d{2,3}$")


@router.post("/cohorts/{cohort_id}/participants", status_code=status.HTTP_201_CREATED)
def add_participant(cohort_id: uuid.UUID, body: ParticipantIn, request: Request, admin: AdminDep) -> dict[str, Any]:
    with owner_session() as s:
        c = s.get(Cohort, cohort_id, with_for_update=True)
        if c is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Programme not found.")
        if c.status != "draft":
            raise HTTPException(status.HTTP_409_CONFLICT, "Participants are added before the programme starts.")
        if s.get(User, body.user_id) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found.")
        n = len(s.scalars(select(Portfolio).where(Portfolio.cohort_id == c.id, Portfolio.kind == "shadow")).all())
        code = body.code or f"P-{n + 1:02d}"
        p = Portfolio(cohort_id=c.id, kind="shadow", code=code, owner_id=body.user_id, display_name=body.display_name)
        s.add(p)
        s.add(RoleAssignment(user_id=body.user_id, role="participant", cohort_id=c.id))
        try:
            s.flush()
        except IntegrityError:
            raise HTTPException(status.HTTP_409_CONFLICT, "That code or person is already in this programme.") from None
        audit(
            s,
            admin.actor,
            "cohort.participant_added",
            "cohort",
            str(c.id),
            {"user_id": body.user_id, "code": code},
            client_ip(request),
        )
        return {"portfolio_id": p.id, "code": code}


@router.post("/cohorts/{cohort_id}/start")
def start(cohort_id: uuid.UUID, request: Request, admin: AdminDep) -> dict[str, Any]:
    with owner_session() as s:
        c = s.get(Cohort, cohort_id, with_for_update=True)
        if c is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Programme not found.")
        if c.status != "draft":
            raise HTTPException(status.HTTP_409_CONFLICT, "This programme has already started.")
        try:
            start_cohort(s, c, admin.actor)
        except CycleError as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
        c.status = "active"
        return {"status": "active", "start_date": c.start_date}


# ------------------------------------------------------------------------------------ AI provider
class AiSettingsIn(BaseModel):
    provider: str = Field(max_length=40)
    model: str = Field(default="", max_length=200)
    # Checked in the endpoint, not by the model: a validation error would echo the submitted key back.
    # Leave it out to keep the stored key (same provider only).
    api_key: SecretStr | None = None
    base_url: str = Field(default="", max_length=300)
    api_version: str = Field(default="", max_length=40, pattern=r"^[0-9A-Za-z.\-]*$")


KEY_SHAPE = re.compile(r"^[\x21-\x7e]{8,400}$")  # printable, no spaces


def _ai_error(exc: Exception) -> HTTPException:
    return HTTPException(getattr(exc, "status", status.HTTP_503_SERVICE_UNAVAILABLE), str(exc))


@router.get("/ai")
def ai_status(_: AdminDep) -> dict[str, Any]:
    """The AI provider set up for summaries. The key itself is never returned, only its last four characters."""
    try:
        return insights.key_status(get_settings())
    except VaultError as exc:
        raise _ai_error(exc) from None


@router.put("/ai")
def ai_save(body: AiSettingsIn, request: Request, admin: AdminDep) -> dict[str, Any]:
    """Choose the provider, model and endpoint and store the key. All of it goes to the vault only."""
    key = body.api_key.get_secret_value().strip() if body.api_key is not None else None
    if key == "":
        key = None
    if key is not None and not KEY_SHAPE.match(key):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "That does not look like an API key.")
    try:
        insights.save_config(get_settings(), body.provider, body.model, key, body.base_url, body.api_version)
        out = insights.key_status(get_settings())
    except (insights.InsightsError, VaultError) as exc:
        raise _ai_error(exc) from None
    with owner_session() as s:
        audit(
            s,
            admin.actor,
            "ai.settings.changed",
            "setting",
            "ai",
            {
                "provider": out["provider"],
                "model": out["model"],
                "base_url": out["base_url"],
                "key_changed": key is not None,
                "hint": out["hint"],
            },
            client_ip(request),
        )
    return out


@router.post("/ai/test")
def ai_test(request: Request, admin: AdminDep) -> dict[str, Any]:
    """Send one short request to the provider to check the key, model and endpoint."""
    try:
        out = insights.test_connection(get_settings())
    except (insights.InsightsError, VaultError) as exc:
        raise _ai_error(exc) from None
    with owner_session() as s:
        audit(s, admin.actor, "ai.settings.tested", "setting", "ai", {"model": out["model"]}, client_ip(request))
    return out


@router.delete("/ai")
def ai_turn_off(request: Request, admin: AdminDep) -> dict[str, Any]:
    """Turn AI summaries off and delete the stored key."""
    try:
        insights.turn_off()
        out = insights.key_status(get_settings())
    except (insights.InsightsError, VaultError) as exc:
        raise _ai_error(exc) from None
    with owner_session() as s:
        audit(s, admin.actor, "ai.settings.removed", "setting", "ai", {}, client_ip(request))
    return out
