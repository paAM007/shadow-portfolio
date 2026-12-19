"""The contract every market-data source implements.

The platform needs, for each trading day: closing prices and volumes, index levels (including the
scheme's total-return benchmark), FX rates for overseas holdings, corporate actions, and the real
fund's published NAV and flows. Where it comes from is a deployment choice:

* ``files``   normalised CSV files dropped in a folder (works offline / air-gapped, and is how an AMC
              feeds its own RTA flow data and vendor prices),
* ``nse_eod`` free end-of-day files published by NSE and AMFI,
* any vendor plug-in (a licensed real-time or EOD feed) registered under the Python entry point
  group ``shadowpf.market_data``.

Switching source is one setting, ``SHADOWPF_MARKET_DATA_ADAPTER``, with source-specific options in
``SHADOWPF_MARKET_DATA_OPTIONS`` (JSON). Nothing else in the platform changes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Protocol, runtime_checkable

from shadowpf.domain.instruments import Instrument
from shadowpf.domain.market import Bar, CorporateAction


class DataNotAvailable(Exception):
    """The source has nothing for that date yet (not published, or a market holiday)."""


@dataclass
class DayData:
    on: date
    source: str
    instruments: list[Instrument] = field(default_factory=list)  # contracts seen today (new or updated)
    prices: dict[str, Bar] = field(default_factory=dict)  # instrument id -> bar
    indices: dict[str, Decimal] = field(default_factory=dict)  # index id -> level
    index_yields: dict[str, Decimal] = field(default_factory=dict)  # index id -> dividend yield, percent
    fx: dict[str, Decimal] = field(default_factory=dict)  # currency -> INR per unit
    corporate_actions: list[CorporateAction] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # anything skipped or suspicious, for the operator


@dataclass
class RealFundData:
    """What the real scheme published for a day: NAV per plan, AUM and (from the AMC's RTA) flows."""

    on: date
    source: str
    navs: dict[str, Decimal]  # plan -> NAV
    aum: Decimal | None = None
    subscriptions: Decimal | None = None  # SIP + lump sum + switch-ins, rupees
    sip: Decimal | None = None
    redemptions: Decimal | None = None  # incl. switch-outs, rupees
    plan_share_of_flows: dict[str, Decimal] = field(default_factory=dict)


@runtime_checkable
class MarketDataAdapter(Protocol):
    name: str

    def fetch_day(self, on: date) -> DayData:
        """Everything for one trading day, or raise ``DataNotAvailable``."""
        ...


@runtime_checkable
class RealFundAdapter(Protocol):
    name: str

    def fetch_real_fund(self, scheme_id: str, on: date) -> RealFundData: ...
