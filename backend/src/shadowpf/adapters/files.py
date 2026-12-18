"""Normalised CSV files in a folder: the offline / air-gapped source, and the way an AMC feeds data
that has no free public source (registrar flows, vendor bond valuations, TRI levels, its instrument
master).

Layout under ``SHADOWPF_DATA_DIR`` (all files optional except prices for the day)::

    prices/YYYY-MM-DD.csv        instrument_id,close,volume[,vwap]
    indices.csv                  index,date,level            (eg NIFTY500_TRI)
    fx.csv                       currency,date,rate          (INR per unit)
    corporate_actions.csv        instrument_id,kind,ex_date,value[,pay_date,note]
    real_fund.csv                scheme_id,date,aum,subscriptions,sip,redemptions,nav_<plan>...
                                 [,share_<plan>...]          (rupees; shares of flows per plan)

Instruments themselves (with sector, market-cap category, issuer, group, rating, maturity...) are
loaded once and kept up to date with ``shadowpf load-instruments <file.csv|json>``.
"""

from __future__ import annotations

import csv
from collections.abc import Iterator, Mapping
from datetime import date
from decimal import Decimal, InvalidOperation
from functools import cache
from pathlib import Path
from typing import Any

from shadowpf.domain.market import Bar, CorporateAction, CorporateActionType

from .base import DataNotAvailable, DayData, RealFundData

SOURCE = "files"


def _d(v: str | None) -> Decimal | None:
    v = (v or "").strip()
    if not v:
        return None
    try:
        return Decimal(v)
    except InvalidOperation as exc:
        raise ValueError(f"not a number: {v!r}") from exc


def _read(path: Path) -> Iterator[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            yield {(k or "").strip(): (v or "").strip() for k, v in row.items()}


class FilesAdapter:
    name = SOURCE

    def __init__(self, root: Path, options: Mapping[str, Any] | None = None) -> None:
        self.root = Path(root)

    @cache  # noqa: B019 - one adapter instance per load run
    def _series(self, filename: str, key: str, value: str) -> dict[tuple[str, date], Decimal]:
        path = self.root / filename
        if not path.exists():
            return {}
        out = {}
        for r in _read(path):
            v = _d(r.get(value))
            if v is not None:
                out[(r[key], date.fromisoformat(r["date"]))] = v
        return out

    def fetch_day(self, on: date) -> DayData:
        path = self.root / "prices" / f"{on.isoformat()}.csv"
        if not path.exists():
            raise DataNotAvailable(str(path))
        day = DayData(on=on, source=SOURCE)
        for r in _read(path):
            close = _d(r.get("close"))
            if close is None or close <= 0:
                day.notes.append(f"{r.get('instrument_id')}: no close")
                continue
            day.prices[r["instrument_id"]] = Bar(
                close=close, volume=_d(r.get("volume")) or Decimal(0), vwap=_d(r.get("vwap"))
            )
        return self.supplement(day)

    def fetch_real_fund(self, scheme_id: str, on: date) -> RealFundData:
        path = self.root / "real_fund.csv"
        if not path.exists():
            raise DataNotAvailable(str(path))
        for r in _read(path):
            if r.get("scheme_id") != scheme_id or date.fromisoformat(r["date"]) != on:
                continue
            navs = {k[4:]: v for k, raw in r.items() if k.startswith("nav_") and (v := _d(raw)) is not None}
            shares = {k[6:]: v for k, raw in r.items() if k.startswith("share_") and (v := _d(raw)) is not None}
            if not navs:
                raise ValueError(f"real_fund.csv: no nav_<plan> columns for {scheme_id} {on}")
            return RealFundData(
                on=on,
                source=SOURCE,
                navs=navs,
                aum=_d(r.get("aum")),
                subscriptions=_d(r.get("subscriptions")),
                sip=_d(r.get("sip")),
                redemptions=_d(r.get("redemptions")),
                plan_share_of_flows=shares,
            )
        raise DataNotAvailable(f"real_fund.csv has no row for {scheme_id} on {on}")

    def supplement(self, day: DayData) -> DayData:
        """Add what this folder holds for ``day.on`` to a day fetched from any source.

        Exchange files carry no total-return index levels, TREPS rates, FX rates, vendor valuations
        of bonds and money market instruments, or (in a usable form) corporate actions, so an AMC
        drops those here and they are merged into whatever the primary adapter fetched. Index and
        FX levels here win over the primary source; prices here fill only instruments it lacks.
        """
        on = day.on
        path = self.root / "prices" / f"{on.isoformat()}.csv"
        if day.source != SOURCE and path.exists():
            for r in _read(path):
                iid, close = r.get("instrument_id", ""), _d(r.get("close"))
                if iid and close is not None and close > 0 and iid not in day.prices:
                    day.prices[iid] = Bar(close=close, volume=_d(r.get("volume")) or Decimal(0), vwap=_d(r.get("vwap")))
        day.indices |= {k: v for (k, d), v in self._series("indices.csv", "index", "level").items() if d == on}
        day.fx |= {k: v for (k, d), v in self._series("fx.csv", "currency", "rate").items() if d == on}
        ca_path = self.root / "corporate_actions.csv"
        if ca_path.exists():
            for r in _read(ca_path):
                ex = date.fromisoformat(r["ex_date"])
                if ex != on:
                    continue
                value = _d(r["value"])
                if value is None:
                    raise ValueError(f"corporate action without value: {r}")
                day.corporate_actions.append(
                    CorporateAction(
                        r["instrument_id"],
                        CorporateActionType(r["kind"]),
                        ex,
                        value,
                        date.fromisoformat(r["pay_date"]) if r.get("pay_date") else None,
                        r.get("note", ""),
                    )
                )
        return day
