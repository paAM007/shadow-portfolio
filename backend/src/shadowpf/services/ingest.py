"""Loading a day's market data and the real fund's published numbers into the database.

Safe to re-run: every write is an upsert keyed by (instrument, date). Classification fields an AMC
maintains on an instrument (sector, market-cap category, issuer, group, rating) are never
overwritten by an exchange file, which does not carry them.
"""

from __future__ import annotations

import csv
import json
import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from shadowpf.adapters.base import DayData, RealFundData
from shadowpf.db.models import InstrumentRow, RealFundDayRow, TradingDay
from shadowpf.domain.instruments import Instrument
from shadowpf.domain.money import safe_div

from . import market_store
from .codec import instrument_from_dict, instrument_to_dict

log = logging.getLogger(__name__)

# Fields an exchange or price file may refresh on an instrument that already exists.
REFRESHABLE = ("symbol", "name", "lot_size")


@dataclass
class LoadReport:
    on: date
    source: str
    prices: int = 0
    new_instruments: int = 0
    indices: int = 0
    fx: int = 0
    corporate_actions: int = 0
    unclassified_equities: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def merge_instruments(s: Session, incoming: Iterable[Instrument], source: str) -> tuple[int, list[str]]:
    incoming = list(incoming)
    if not incoming:
        return 0, []
    existing = {r.id: r for r in s.scalars(select(InstrumentRow).where(InstrumentRow.id.in_([i.id for i in incoming])))}
    new, unclassified = [], []
    for inst in incoming:
        row = existing.get(inst.id)
        if row is None:
            new.append(inst)
            if inst.asset_class.value == "equity" and not inst.sector:
                unclassified.append(inst.symbol)
            continue
        fresh = instrument_to_dict(inst)
        changed = {k: fresh[k] for k in REFRESHABLE if fresh.get(k) not in (None, "") and row.data.get(k) != fresh[k]}
        if changed:
            row.data = {**row.data, **changed}
            row.symbol, row.name = row.data["symbol"], row.data["name"]
    market_store.upsert_instruments(s, new, source)
    return len(new), unclassified


def store_day(s: Session, day: DayData) -> LoadReport:
    rep = LoadReport(on=day.on, source=day.source, notes=list(day.notes))
    rep.new_instruments, rep.unclassified_equities = merge_instruments(s, day.instruments, day.source)
    known = set(s.scalars(select(InstrumentRow.id).where(InstrumentRow.id.in_(list(day.prices)))))
    unknown = sorted(set(day.prices) - known)
    if unknown:
        rep.notes.append(f"{len(unknown)} prices for unknown instruments skipped (load the instrument master)")
    rep.prices = market_store.upsert_prices(
        s, ((iid, day.on, bar) for iid, bar in day.prices.items() if iid in known), day.source
    )
    for ix, lv in day.indices.items():
        market_store.upsert_index(s, ix, [(day.on, lv)], day.source)
    rep.indices = len(day.indices)
    for cur, rate in day.fx.items():
        market_store.upsert_fx(s, cur, [(day.on, rate)], day.source)
    rep.fx = len(day.fx)
    if day.corporate_actions:
        market_store.insert_corporate_actions(s, day.corporate_actions, day.source)
    rep.corporate_actions = len(day.corporate_actions)
    if rep.prices:
        market_store.upsert_calendar(s, [day.on])
    return rep


def store_real_fund(s: Session, scheme_id: str, data: RealFundData) -> RealFundDayRow:
    """Upsert the real scheme's day. AUM, when not supplied, is rolled forward from the previous day
    by the NAV change plus that day's net flows (which were transacted at the previous NAV)."""
    aum = data.aum
    if aum is None:
        prev = s.scalar(
            select(RealFundDayRow)
            .where(RealFundDayRow.scheme_id == scheme_id, RealFundDayRow.on < data.on)
            .order_by(RealFundDayRow.on.desc())
            .limit(1)
        )
        if prev is None:
            raise ValueError(f"{scheme_id} {data.on}: AUM missing and no earlier day to roll forward from")
        plan = next(iter(sorted(set(data.navs) & set(prev.navs))), None)
        if plan is None:
            raise ValueError(f"{scheme_id} {data.on}: no common plan NAV with {prev.on}")
        growth = safe_div(Decimal(data.navs[plan]), Decimal(str(prev.navs[plan])))
        net = prev.sip + prev.lumpsum + prev.switch_in - prev.redemptions - prev.switch_out
        aum = ((prev.aum + net) * growth).quantize(Decimal("0.01"))
    sub = data.subscriptions or Decimal(0)
    sip = min(data.sip or Decimal(0), sub) if data.subscriptions is not None else data.sip or Decimal(0)
    row = s.get(RealFundDayRow, (scheme_id, data.on)) or RealFundDayRow(scheme_id=scheme_id, on=data.on)
    row.aum = aum
    row.sip = sip
    row.lumpsum = max(sub - sip, Decimal(0))
    row.switch_in = Decimal(0)
    row.redemptions = data.redemptions or Decimal(0)
    row.switch_out = Decimal(0)
    row.navs = {k: str(v) for k, v in data.navs.items()}
    row.plan_share_of_flows = {k: str(v) for k, v in data.plan_share_of_flows.items()}
    row.source = data.source if data.aum is not None else f"{data.source} (AUM rolled forward)"
    s.merge(row)
    return row


def load_instrument_master(s: Session, path: Path, source: str = "instrument-master") -> int:
    """Create or fully update instruments from the AMC's master file (CSV or JSON list).

    Unlike exchange files, the master is authoritative for classification, so it overwrites.
    """
    if path.suffix.lower() == ".json":
        records: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
    else:
        with path.open(newline="", encoding="utf-8-sig") as f:
            records = [{k: v for k, v in r.items() if v not in ("", None)} for r in csv.DictReader(f)]
    instruments = [instrument_from_dict(r) for r in records]
    market_store.upsert_instruments(s, instruments, source)
    return len(instruments)


def mark_holiday(s: Session, on: date) -> None:
    row = s.get(TradingDay, on)
    if row is not None:
        s.delete(row)
