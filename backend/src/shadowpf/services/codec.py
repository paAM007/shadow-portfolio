"""Converting domain objects to and from JSON-safe dictionaries."""

from __future__ import annotations

import re
import uuid
from dataclasses import fields
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Any

from shadowpf.domain.instruments import AssetClass, DayCount, Instrument, MarketCap, OptionType


def jsonable(o: Any) -> Any:
    if isinstance(o, Decimal):
        return str(o)
    if isinstance(o, date):
        return o.isoformat()
    if isinstance(o, StrEnum):
        return o.value
    if isinstance(o, uuid.UUID):
        return str(o)
    if isinstance(o, frozenset | set):
        return sorted(jsonable(x) for x in o)
    if isinstance(o, dict):
        return {str(k): jsonable(v) for k, v in o.items()}
    if isinstance(o, list | tuple):
        return [jsonable(x) for x in o]
    return o


def instrument_to_dict(inst: Instrument) -> dict[str, Any]:
    return {f.name: jsonable(getattr(inst, f.name)) for f in fields(inst)}


def instrument_from_dict(d: dict[str, Any]) -> Instrument:
    def dec(k: str) -> Decimal | None:
        v = d.get(k)
        return Decimal(v) if v is not None else None

    def dt(k: str) -> date | None:
        v = d.get(k)
        return date.fromisoformat(v) if v else None

    def flag(k: str, default: bool) -> bool:
        v = d.get(k)
        if v is None or v == "":
            return default
        if isinstance(v, str):
            return v.strip().lower() in {"1", "true", "yes", "y"}
        return bool(v)

    raw_indices = d.get("indices") or []
    # CSV files list index memberships separated by "|" or ";"; JSON gives a list.
    indices = [x.strip() for x in re.split(r"[|;]", raw_indices)] if isinstance(raw_indices, str) else raw_indices

    return Instrument(
        id=d["id"],
        symbol=d["symbol"],
        name=d["name"],
        asset_class=AssetClass(d["asset_class"]),
        currency=d.get("currency", "INR"),
        sector=d.get("sector"),
        industry=d.get("industry"),
        market_cap=MarketCap(d["market_cap"]) if d.get("market_cap") else None,
        issuer=d.get("issuer"),
        group=d.get("group"),
        rating=d.get("rating"),
        listed=flag("listed", True),
        face_value=dec("face_value") or Decimal(100),
        coupon_rate=dec("coupon_rate"),
        coupon_frequency=int(d.get("coupon_frequency", 2)),
        day_count=DayCount(d.get("day_count", "ACT/365")),
        issue_date=dt("issue_date"),
        maturity=dt("maturity"),
        underlying=d.get("underlying"),
        lot_size=int(d.get("lot_size", 1)),
        expiry=dt("expiry"),
        strike=dec("strike"),
        option_type=OptionType(d["option_type"]) if d.get("option_type") else None,
        indices=frozenset(x for x in indices if x),
    )
