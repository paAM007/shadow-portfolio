"""Operations: the daily batch and data freshness, for the people who run the platform."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends

from shadowpf.db.session import owner_session
from shadowpf.services import ops

from ..deps import SettingsDep, require

router = APIRouter(prefix="/ops", tags=["operations"])


@router.get("/status", dependencies=[Depends(require("operator", "admin", "compliance", "reviewer"))])
def status(settings: SettingsDep) -> dict[str, Any]:
    """Is every programme up to date, did the last batch run work, and is the data complete?

    Reads only reference data and run records (no results), so it runs as the owner after the role check.
    """
    with owner_session() as s:
        return ops.status(s, datetime.now(UTC), settings.daily_at)
