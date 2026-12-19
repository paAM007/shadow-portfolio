"""Fill the gaps the exchange's own files leave, from free public sources (see ``adapters.public``).

Runs in the nightly ``load-market`` after the primary adapter and the AMC's own files, and only
adds what is still missing for the day:

* total-return benchmark levels, derived from the price index and its published dividend yield;
* the TREPS rate, carried forward from the last known value;
* USD/INR (ECB reference rate) and the closes of overseas shares the platform knows;
* values for bonds and money-market instruments, rolled forward at their last yield;
* dividends, splits and trust distributions going ex today on shares that anyone holds.

With a licensed vendor plug-in all of these arrive from the vendor and nothing here runs.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from shadowpf.adapters import public as pub
from shadowpf.adapters.base import DayData
from shadowpf.db.models import IndexLevelRow, InstrumentRow, PortfolioDay, PriceRow, RealFundHoldingRow
from shadowpf.domain.fixed_income import price_from_yield, yield_and_duration
from shadowpf.domain.instruments import AssetClass
from shadowpf.domain.market import Bar, CorporateAction, CorporateActionType

from .codec import instrument_from_dict

log = logging.getLogger(__name__)

TRI_OF = {"NIFTY500_TRI": "NIFTY500", "NIFTY50_TRI": "NIFTY50"}
FIXED_INCOME = ("gsec", "sdl", "corporate_bond", "tbill", "cp", "cd")


def _last_level(s: Session, index: str, before: date) -> tuple[date, Decimal] | None:
    row = s.execute(
        select(IndexLevelRow.on, IndexLevelRow.level)
        .where(IndexLevelRow.index == index, IndexLevelRow.on < before)
        .order_by(IndexLevelRow.on.desc())
        .limit(1)
    ).first()
    return (row[0], row[1]) if row else None


def held_instruments(s: Session) -> set[str]:
    """Everything in any portfolio's latest book, plus the real fund's latest disclosure."""
    latest = s.scalar(select(func.max(PortfolioDay.on)))
    ids: set[str] = set()
    if latest is not None:
        for (holdings,) in s.execute(select(PortfolioDay.holdings).where(PortfolioDay.on == latest)):
            ids |= {h["id"] for h in holdings or []}
    as_of = s.scalar(select(func.max(RealFundHoldingRow.as_of)))
    if as_of is not None:
        ids |= set(s.scalars(select(RealFundHoldingRow.instrument_id).where(RealFundHoldingRow.as_of == as_of)))
    return ids


def supplement(s: Session, day: DayData, fetch: pub.Fetcher, today: date | None = None) -> list[str]:
    """Add what is missing for ``day.on``; returns notes for the operator."""
    on, today = day.on, today or date.today()
    notes: list[str] = []

    # --- total-return benchmarks
    for tri, base in TRI_OF.items():
        if tri in day.indices or base not in day.indices:
            continue
        prev = _last_level(s, tri, on)
        prev_base = s.get(IndexLevelRow, (base, prev[0])) if prev else None
        if prev is None or prev_base is None:
            continue
        dy = day.index_yields.get(base, Decimal("1.2"))
        day.indices[tri] = pub.derive_total_return(prev[1], prev_base.level, day.indices[base], dy, (on - prev[0]).days)
        notes.append(f"{tri} derived from {base} and its {dy}% dividend yield")
    if "TREPS_RATE" not in day.indices and (last := _last_level(s, "TREPS_RATE", on)) is not None:
        day.indices["TREPS_RATE"] = last[1]

    rows = {
        r.id: instrument_from_dict(r.data)
        for r in s.scalars(
            select(InstrumentRow).where(InstrumentRow.asset_class.in_(("overseas_equity", *FIXED_INCOME)))
        )
    }

    # --- FX and overseas shares (a US close is booked on the next Indian day, as funds value them)
    overseas = [i for i in rows.values() if i.asset_class is AssetClass.OVERSEAS_EQUITY]
    for cur in sorted({i.currency for i in overseas} - set(day.fx) - {"INR"}):
        try:
            series = pub.ecb_fx(fetch, cur, on - timedelta(days=7), on, today)
            if series:
                day.fx[cur] = series[max(series)]
        except Exception as exc:
            notes.append(f"{cur}/INR not available ({exc})")
    for inst in overseas:
        if inst.id in day.prices:
            continue
        try:
            ch = pub.yahoo_chart(fetch, inst.symbol, on - timedelta(days=7), on - timedelta(days=1), today)
            last_day = max((d for d in ch.closes if d < on), default=None)
            if last_day is not None:
                day.prices[inst.id] = Bar(close=ch.closes[last_day], volume=ch.volumes.get(last_day, Decimal(0)))
        except Exception as exc:
            notes.append(f"{inst.symbol}: no overseas close ({exc})")

    # --- bonds and money market: carry the last value forward at an unchanged yield
    fi = [i for i in rows.values() if i.is_fixed_income and i.id not in day.prices and (i.maturity or on) > on]
    if fi:
        last_px = s.execute(
            select(PriceRow.instrument_id, PriceRow.on, PriceRow.close)
            .where(
                PriceRow.instrument_id.in_([i.id for i in fi]), PriceRow.on < on, PriceRow.on >= on - timedelta(days=15)
            )
            .order_by(PriceRow.instrument_id, PriceRow.on.desc())
            .distinct(PriceRow.instrument_id)
        ).all()
        rolled = 0
        for iid, d, close in last_px:
            inst = rows[iid]
            yr = yield_and_duration(inst, close, d)
            if yr is None:
                continue
            day.prices[iid] = Bar(close=price_from_yield(inst, yr.ytm, on))
            rolled += 1
        if rolled:
            notes.append(f"{rolled} bonds and money-market instruments valued at their last yield (no vendor price)")

    # --- corporate actions on what is held
    if not day.corporate_actions:
        held = held_instruments(s)
        shares = [
            instrument_from_dict(r.data)
            for r in s.scalars(
                select(InstrumentRow).where(
                    InstrumentRow.id.in_(held), InstrumentRow.asset_class.in_(("equity", "reit", "invit"))
                )
            )
        ]

        def one(inst_symbol: tuple[str, str, AssetClass]) -> list[CorporateAction]:
            iid, symbol, ac = inst_symbol
            try:
                ch = pub.yahoo_chart(fetch, pub.nse_yahoo_symbol(symbol), on - timedelta(days=5), on, today)
            except Exception:
                return []
            out = []
            if on in ch.splits:
                out.append(CorporateAction(iid, CorporateActionType.SPLIT, on, ch.splits[on], None, "Split/bonus"))
            if on in ch.dividends:
                kind = CorporateActionType.DIVIDEND if ac is AssetClass.EQUITY else CorporateActionType.DISTRIBUTION
                out.append(
                    CorporateAction(
                        iid,
                        kind,
                        on,
                        ch.dividends[on].quantize(Decimal("0.01")),
                        on + timedelta(days=21),
                        kind.value.title(),
                    )
                )
            return out

        with ThreadPoolExecutor(max_workers=6) as pool:
            for actions in pool.map(one, [(i.id, i.symbol, i.asset_class) for i in shares]):
                day.corporate_actions.extend(actions)
        if day.corporate_actions:
            notes.append(f"{len(day.corporate_actions)} corporate actions going ex today (free source; check them)")
    return notes


def known_fo_symbols(s: Session) -> set[str]:
    """F&O underlyings the platform already carries, so the nightly load keeps to them."""
    return set(
        s.scalars(
            select(InstrumentRow.symbol)
            .where(InstrumentRow.asset_class.in_(("index_future", "stock_future", "index_option", "stock_option")))
            .distinct()
        )
    )


__all__ = ["held_instruments", "known_fo_symbols", "supplement"]
