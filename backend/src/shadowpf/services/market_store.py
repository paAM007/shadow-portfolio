"""Reading and writing market data in PostgreSQL."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from shadowpf.db.models import (
    CorporateActionRow,
    FxRow,
    IndexLevelRow,
    InstrumentRow,
    PriceRow,
    TradingDay,
)
from shadowpf.domain.instruments import Instrument
from shadowpf.domain.market import Bar, CorporateAction, CorporateActionType, MarketData

from .codec import instrument_from_dict, instrument_to_dict

HISTORY_DAYS = 120  # calendar days of history loaded for volume and volatility estimates


def upsert_instruments(s: Session, instruments: Iterable[Instrument], source: str) -> int:
    rows = [
        {
            "id": i.id,
            "symbol": i.symbol,
            "name": i.name,
            "asset_class": i.asset_class.value,
            "data": instrument_to_dict(i),
            "source": source,
        }
        for i in instruments
    ]
    if not rows:
        return 0
    stmt = insert(InstrumentRow).values(rows)
    stmt = stmt.on_conflict_do_update(
        index_elements=[InstrumentRow.id],
        set_={
            "symbol": stmt.excluded.symbol,
            "name": stmt.excluded.name,
            "data": stmt.excluded.data,
            "asset_class": stmt.excluded.asset_class,
            "source": stmt.excluded.source,
        },
    )
    s.execute(stmt)
    return len(rows)


def _chunked_upsert(
    s: Session, model: type, rows: Sequence[Mapping[str, object]], keys: list[str], update: list[str]
) -> None:
    for i in range(0, len(rows), 5000):
        chunk = rows[i : i + 5000]
        stmt = insert(model).values(chunk)
        stmt = stmt.on_conflict_do_update(index_elements=keys, set_={c: getattr(stmt.excluded, c) for c in update})
        s.execute(stmt)


def upsert_prices(s: Session, rows: Iterable[tuple[str, date, Bar]], source: str) -> int:
    data = [
        {"instrument_id": i, "on": d, "close": b.close, "volume": b.volume, "vwap": b.vwap, "source": source}
        for i, d, b in rows
    ]
    _chunked_upsert(s, PriceRow, data, ["instrument_id", "on"], ["close", "volume", "vwap", "source"])
    return len(data)


def upsert_calendar(s: Session, days: Iterable[date]) -> None:
    data = [{"on": d} for d in days]
    for i in range(0, len(data), 5000):
        s.execute(insert(TradingDay).values(data[i : i + 5000]).on_conflict_do_nothing())


def upsert_fx(s: Session, currency: str, series: Iterable[tuple[date, object]], source: str) -> None:
    data = [{"currency": currency, "on": d, "rate": r, "source": source} for d, r in series]
    _chunked_upsert(s, FxRow, data, ["currency", "on"], ["rate", "source"])


def upsert_index(s: Session, index: str, series: Iterable[tuple[date, object]], source: str) -> None:
    data = [{"index": index, "on": d, "level": v, "source": source} for d, v in series]
    _chunked_upsert(s, IndexLevelRow, data, ["index", "on"], ["level", "source"])


def insert_corporate_actions(s: Session, actions: Iterable[CorporateAction], source: str) -> None:
    data = [
        {
            "instrument_id": a.instrument_id,
            "kind": a.kind.value,
            "ex_date": a.ex_date,
            "pay_date": a.pay_date,
            "value": a.value,
            "note": a.note,
            "source": source,
        }
        for a in actions
    ]
    if data:
        _chunked_upsert(
            s, CorporateActionRow, data, ["instrument_id", "kind", "ex_date"], ["value", "pay_date", "note"]
        )


def load_market(s: Session, start: date, end: date, instrument_ids: Iterable[str] | None = None) -> MarketData:
    """Market data from ``start - HISTORY_DAYS`` to ``end`` (all instruments unless a set is given)."""
    m = MarketData()
    q = select(InstrumentRow)
    ids = set(instrument_ids) if instrument_ids is not None else None
    for row in s.scalars(q):
        if ids is None or row.id in ids:
            m.add_instrument(instrument_from_dict(row.data))
    # include underlyings of derivatives so physical settlement and covered-call checks work
    if ids is not None:
        missing = {i.underlying for i in m.instruments.values() if i.underlying} - set(m.instruments)
        for row in s.scalars(select(InstrumentRow).where(InstrumentRow.id.in_(missing))):
            m.add_instrument(instrument_from_dict(row.data))
    lo = start - timedelta(days=HISTORY_DAYS)
    pq = select(PriceRow.instrument_id, PriceRow.on, PriceRow.close, PriceRow.volume, PriceRow.vwap).where(
        PriceRow.on >= lo, PriceRow.on <= end
    )
    if ids is not None:
        pq = pq.where(PriceRow.instrument_id.in_(set(m.instruments)))
    series: dict[str, list[tuple[date, Bar]]] = {}
    for iid, d, c, v, w in s.execute(pq):
        series.setdefault(iid, []).append((d, Bar(close=c, volume=v, vwap=w)))
    for iid, rows in series.items():
        m.add_bars(iid, rows)
    m.set_calendar(
        s.scalars(select(TradingDay.on).where(TradingDay.on >= lo, TradingDay.on <= end + timedelta(days=40)))
    )
    for cur, d, r in s.execute(select(FxRow.currency, FxRow.on, FxRow.rate).where(FxRow.on >= lo, FxRow.on <= end)):
        m.fx.setdefault(cur, {})[d] = r
    for ix, d, lv in s.execute(
        select(IndexLevelRow.index, IndexLevelRow.on, IndexLevelRow.level).where(
            IndexLevelRow.on >= lo, IndexLevelRow.on <= end
        )
    ):
        m.indices.setdefault(ix, {})[d] = lv
    caq = select(CorporateActionRow).where(CorporateActionRow.ex_date >= lo, CorporateActionRow.ex_date <= end)
    for ca in s.scalars(caq):
        if ca.instrument_id in m.instruments:
            m.corporate_actions.append(
                CorporateAction(
                    ca.instrument_id, CorporateActionType(ca.kind), ca.ex_date, ca.value, ca.pay_date, ca.note
                )
            )
    return m
