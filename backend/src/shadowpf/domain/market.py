"""Market data as seen by the engine: end-of-day bars, FX rates, index levels and corporate actions.

The engine never talks to a data vendor. Adapters (``shadowpf.adapters``) load vendor files or
feeds into a :class:`MarketData` object, so swapping the free end-of-day source for a licensed
live feed changes nothing here.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum

from .instruments import Instrument
from .money import ONE


@dataclass(frozen=True, slots=True)
class Bar:
    close: Decimal  # official close / settlement / valuation price
    volume: Decimal = Decimal(0)  # shares (or face value for debt) traded that day
    vwap: Decimal | None = None


class CorporateActionType(StrEnum):
    DIVIDEND = "dividend"  # cash per share
    SPLIT = "split"  # ratio new:old, eg 5 for a 1:5 split (one share becomes five)
    BONUS = "bonus"  # ratio of bonus shares per share held, eg 1 for 1:1
    DISTRIBUTION = "distribution"  # REIT / InvIT distribution per unit


@dataclass(frozen=True, slots=True)
class CorporateAction:
    instrument_id: str
    kind: CorporateActionType
    ex_date: date
    value: Decimal  # per share amount, or ratio for split / bonus
    pay_date: date | None = None
    note: str = ""


@dataclass
class MarketData:
    """In-memory, date-indexed market data with the lookups the engine needs."""

    instruments: dict[str, Instrument] = field(default_factory=dict)
    bars: dict[str, dict[date, Bar]] = field(default_factory=dict)
    fx: dict[str, dict[date, Decimal]] = field(default_factory=dict)  # currency -> INR per unit
    indices: dict[str, dict[date, Decimal]] = field(default_factory=dict)  # eg "NIFTY500_TRI"
    corporate_actions: list[CorporateAction] = field(default_factory=list)
    calendar: list[date] = field(default_factory=list)  # trading days, ascending
    _sorted_dates: dict[str, list[date]] = field(default_factory=dict, repr=False)

    # ---- loading -------------------------------------------------------------------------
    def add_instrument(self, inst: Instrument) -> None:
        self.instruments[inst.id] = inst

    def add_bar(self, instrument_id: str, on: date, bar: Bar) -> None:
        self.bars.setdefault(instrument_id, {})[on] = bar
        self._sorted_dates.pop(instrument_id, None)

    def add_bars(self, instrument_id: str, rows: Iterable[tuple[date, Bar]]) -> None:
        series = self.bars.setdefault(instrument_id, {})
        for on, bar in rows:
            series[on] = bar
        self._sorted_dates.pop(instrument_id, None)

    def set_calendar(self, days: Iterable[date]) -> None:
        self.calendar = sorted(set(days))

    # ---- calendar ------------------------------------------------------------------------
    def is_trading_day(self, on: date) -> bool:
        i = bisect.bisect_left(self.calendar, on)
        return i < len(self.calendar) and self.calendar[i] == on

    def next_trading_day(self, on: date, n: int = 1) -> date:
        """The trading day ``n`` sessions after ``on``. Beyond loaded data, weekdays are assumed."""
        i = bisect.bisect_right(self.calendar, on)
        target = i + n - 1
        if target < len(self.calendar):
            return self.calendar[target]
        if self.calendar and self.calendar[-1] > on:
            d, remaining = self.calendar[-1], target - (len(self.calendar) - 1)
        else:
            d, remaining = on, n
        while remaining > 0:
            d += timedelta(days=1)
            if d.weekday() < 5:
                remaining -= 1
        return d

    def previous_trading_day(self, on: date) -> date | None:
        i = bisect.bisect_left(self.calendar, on)
        return self.calendar[i - 1] if i > 0 else None

    def business_days_between(self, start: date, end: date) -> int:
        """Number of trading days strictly after ``start`` up to and including ``end``."""
        return bisect.bisect_right(self.calendar, end) - bisect.bisect_right(self.calendar, start)

    # ---- prices --------------------------------------------------------------------------
    def _dates(self, instrument_id: str) -> list[date]:
        ds = self._sorted_dates.get(instrument_id)
        if ds is None:
            ds = sorted(self.bars.get(instrument_id, {}))
            self._sorted_dates[instrument_id] = ds
        return ds

    def bar(self, instrument_id: str, on: date) -> Bar | None:
        return self.bars.get(instrument_id, {}).get(on)

    def last_bar(self, instrument_id: str, on: date) -> tuple[date, Bar] | None:
        """Most recent bar on or before ``on`` (valuation uses the last available price)."""
        ds = self._dates(instrument_id)
        i = bisect.bisect_right(ds, on)
        if i == 0:
            return None
        d = ds[i - 1]
        return d, self.bars[instrument_id][d]

    def price(self, instrument_id: str, on: date) -> Decimal | None:
        lb = self.last_bar(instrument_id, on)
        return lb[1].close if lb else None

    def _asof(self, key: str, series: dict[date, Decimal], on: date) -> Decimal | None:
        ds = self._sorted_dates.get(key)
        if ds is None or len(ds) != len(series):
            ds = sorted(series)
            self._sorted_dates[key] = ds
        i = bisect.bisect_right(ds, on)
        return series[ds[i - 1]] if i else None

    def fx_rate(self, currency: str, on: date) -> Decimal:
        if currency == "INR":
            return ONE
        series = self.fx.get(currency)
        rate = self._asof(f"fx:{currency}", series, on) if series else None
        if rate is None:
            raise KeyError(f"no FX rate for {currency} on or before {on}")
        return rate

    def index_level(self, index: str, on: date) -> Decimal | None:
        series = self.indices.get(index)
        return self._asof(f"ix:{index}", series, on) if series else None

    def average_daily_volume(self, instrument_id: str, on: date, window: int = 20, inclusive: bool = False) -> Decimal:
        """Mean volume over the last ``window`` bars before ``on``.

        Execution uses bars strictly before the trade date (no look-ahead). Liquidity analytics,
        which run after the close, may include ``on`` itself (``inclusive=True``).
        """
        ds = self._dates(instrument_id)
        i = bisect.bisect_right(ds, on) if inclusive else bisect.bisect_left(ds, on)
        sel = ds[max(0, i - window) : i]
        if not sel:
            return Decimal(0)
        series = self.bars[instrument_id]
        return sum((series[d].volume for d in sel), Decimal(0)) / Decimal(len(sel))

    def daily_volatility(self, instrument_id: str, on: date, window: int = 20) -> float:
        """Standard deviation of daily log returns over the last ``window`` bars before ``on``."""
        ds = self._dates(instrument_id)
        i = bisect.bisect_left(ds, on)
        sel = ds[max(0, i - window - 1) : i]
        series = self.bars[instrument_id] if sel else {}
        closes = [float(series[d].close) for d in sel]
        rets = [math.log(b / a) for a, b in zip(closes, closes[1:], strict=False) if a > 0 and b > 0]
        if len(rets) < 2:
            return 0.02  # conservative default for thinly-observed instruments
        mean = sum(rets) / len(rets)
        return math.sqrt(sum((r - mean) ** 2 for r in rets) / (len(rets) - 1))

    def actions_on(self, ex_date: date) -> list[CorporateAction]:
        return [a for a in self.corporate_actions if a.ex_date == ex_date]

    def actions_paying_on(self, pay_date: date) -> list[CorporateAction]:
        return [a for a in self.corporate_actions if a.pay_date == pay_date]
