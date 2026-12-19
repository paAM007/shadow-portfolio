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
# Fields an exchange file may update on a known instrument. The name stays as the instrument master
# set it (exchange files carry upper-case short names); it is filled in only when it is missing.
REFRESHABLE = ("symbol", "lot_size")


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
        if fresh.get("name") and row.data.get("name") in (None, "", row.data.get("symbol")):
            changed["name"] = fresh["name"]
        if changed:
            row.data = {**row.data, **changed}
            row.symbol, row.name = row.data["symbol"], row.data["name"]
    market_store.upsert_instruments(s, new, source)
    return len(new), unclassified


def store_day(s: Session, day: DayData, add_new_equities: bool = True) -> LoadReport:
    """Store a day's market data. ``add_new_equities=False`` keeps shares the instrument master does
    not know out of the database (new listings stay unpriced until they are classified)."""
    rep = LoadReport(on=day.on, source=day.source, notes=list(day.notes))
    incoming = day.instruments
    if not add_new_equities:
        known_eq = set(
            s.scalars(
                select(InstrumentRow.id).where(
                    InstrumentRow.id.in_([i.id for i in incoming if i.asset_class.value == "equity"])
                )
            )
        )
        skipped = [i for i in incoming if i.asset_class.value == "equity" and i.id not in known_eq]
        incoming = [i for i in incoming if i.asset_class.value != "equity" or i.id in known_eq]
        if skipped:
            for i in skipped:
                day.prices.pop(i.id, None)
            rep.notes.append(
                f"{len(skipped)} shares outside the instrument master left out (add them with load-instruments)"
            )
    rep.new_instruments, rep.unclassified_equities = merge_instruments(s, incoming, day.source)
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


class SetupError(ValueError):
    """A scheme or holdings file that cannot be loaded as it is."""


def load_scheme(s: Session, path: Path, *, replace_rules: bool = False) -> tuple[str, bool]:
    """Create or update a scheme from its YAML file, pinning a copy of its rule pack.

    The rule pack is copied into the database so that later edits to the YAML on disk cannot change
    the limits of a programme that is already running. Changing the pinned rules of a scheme with an
    active or closed programme needs ``replace_rules=True`` and is meant to be audited by the caller.
    Returns the scheme id and whether it was newly created.
    """
    import yaml

    from shadowpf.db.models import Cohort, Scheme
    from shadowpf.domain.rules import RulePack
    from shadowpf.domain.scheme import RULEPACK_DIR, scheme_from_mapping

    m = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(m, dict):
        raise SetupError(f"{path.name}: expected a mapping at the top level")
    ref = str(m.get("rule_pack", "flexi_cap"))
    pack_path = Path(ref) if Path(ref).suffix else RULEPACK_DIR / f"{ref}.yaml"
    if not pack_path.is_absolute() and not pack_path.exists():
        pack_path = path.parent / pack_path
    if not pack_path.exists():
        raise SetupError(f"rule pack {ref!r} not found")
    pack = yaml.safe_load(pack_path.read_text(encoding="utf-8"))
    try:
        config = scheme_from_mapping(m, RulePack.from_mapping(pack))
    except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
        raise SetupError(f"{path.name}: {exc}") from None
    if not config.plans:
        raise SetupError(f"{path.name}: a scheme needs at least one plan")
    if config.primary_plan not in {p.name for p in config.plans}:
        raise SetupError(f"{path.name}: primary_plan {config.primary_plan!r} is not one of its plans")

    row = s.get(Scheme, config.scheme_id)
    created = row is None
    if row is None:
        row = Scheme(id=config.scheme_id)
        s.add(row)
    elif row.rule_pack != pack and not replace_rules:
        started = s.scalar(
            select(Cohort.id).where(Cohort.scheme_id == config.scheme_id, Cohort.status != "draft").limit(1)
        )
        if started is not None:
            raise SetupError(
                "this scheme has a running or finished programme; changing its limits mid-way needs --replace-rules"
            )
    row.name = config.name
    row.category = config.category
    row.benchmark = config.benchmark
    row.config = m
    row.rule_pack = pack
    s.flush()
    return config.scheme_id, created


def load_real_fund_holdings(s: Session, scheme_id: str, as_of: date, path: Path, aum: Decimal | None = None) -> int:
    """Load the real scheme's portfolio disclosure for one date (CSV: instrument_id,quantity,market_value).

    Replaces any disclosure already loaded for that date. Weights are market value over ``aum`` when
    given (the disclosed net assets, so cash and receivables count), otherwise over the sum of the
    rows. Every instrument must already be in the instrument master.
    """
    from sqlalchemy import delete

    from shadowpf.db.models import RealFundHoldingRow, Scheme

    if s.get(Scheme, scheme_id) is None:
        raise SetupError(f"unknown scheme {scheme_id!r}; load it with load-scheme first")
    with path.open(newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise SetupError(f"{path.name} has no rows")
    parsed: dict[str, tuple[Decimal, Decimal]] = {}
    for n, r in enumerate(rows, start=2):
        iid = (r.get("instrument_id") or "").strip()
        try:
            qty, mv = Decimal(r["quantity"].strip()), Decimal(r["market_value"].strip())
        except (KeyError, AttributeError, ArithmeticError):
            raise SetupError(f"{path.name} line {n}: needs instrument_id, quantity and market_value") from None
        if not iid or qty <= 0 or mv < 0:
            raise SetupError(f"{path.name} line {n}: instrument, a positive quantity and a market value are required")
        if iid in parsed:
            raise SetupError(f"{path.name} line {n}: {iid} appears twice")
        parsed[iid] = (qty, mv)
    known = set(s.scalars(select(InstrumentRow.id).where(InstrumentRow.id.in_(parsed))))
    missing = sorted(set(parsed) - known)
    if missing:
        shown = ", ".join(missing[:10]) + (" ..." if len(missing) > 10 else "")
        raise SetupError(f"{len(missing)} instruments are not in the instrument master: {shown}")
    base = aum if aum is not None else sum((mv for _, mv in parsed.values()), Decimal(0))
    if base <= 0:
        raise SetupError("total market value must be positive")
    s.execute(
        delete(RealFundHoldingRow).where(RealFundHoldingRow.scheme_id == scheme_id, RealFundHoldingRow.as_of == as_of)
    )
    for iid, (qty, mv) in parsed.items():
        s.add(
            RealFundHoldingRow(
                scheme_id=scheme_id,
                as_of=as_of,
                instrument_id=iid,
                quantity=qty,
                market_value=mv,
                weight=(mv / base).quantize(Decimal("0.00000001")),
            )
        )
    s.flush()
    return len(parsed)
