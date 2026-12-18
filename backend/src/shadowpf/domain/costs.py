"""Transaction costs charged to the scheme.

Since 1 April 2026 (SEBI Mutual Funds Regulations, 2026) statutory levies such as STT, stamp
duty, exchange and SEBI fees, and GST sit outside the base expense ratio, and brokerage is
disclosed separately. So every one of these is charged to the portfolio on each fill, exactly as
a real scheme pays them, and appears in the cost drag analytics.

All rates are configurable per programme (``CostSchedule.from_mapping``) because they change
with budgets and exchange circulars. Defaults below are the rates in force in December 2026.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, fields, replace
from decimal import Decimal
from enum import StrEnum
from typing import Any

from .instruments import AssetClass, Instrument
from .money import ZERO, D, rupees


class Side(StrEnum):
    BUY = "buy"
    SELL = "sell"


class CostSegment(StrEnum):
    EQUITY_DELIVERY = "equity_delivery"
    REIT_INVIT = "reit_invit"
    FUTURES = "futures"
    OPTIONS = "options"
    GOVERNMENT_DEBT = "government_debt"
    CORPORATE_DEBT = "corporate_debt"
    MONEY_MARKET = "money_market"
    TREPS = "treps"
    OVERSEAS_EQUITY = "overseas_equity"


SEGMENT_OF: dict[AssetClass, CostSegment] = {
    AssetClass.EQUITY: CostSegment.EQUITY_DELIVERY,
    AssetClass.REIT: CostSegment.REIT_INVIT,
    AssetClass.INVIT: CostSegment.REIT_INVIT,
    AssetClass.INDEX_FUTURE: CostSegment.FUTURES,
    AssetClass.STOCK_FUTURE: CostSegment.FUTURES,
    AssetClass.INDEX_OPTION: CostSegment.OPTIONS,
    AssetClass.STOCK_OPTION: CostSegment.OPTIONS,
    AssetClass.GSEC: CostSegment.GOVERNMENT_DEBT,
    AssetClass.SDL: CostSegment.GOVERNMENT_DEBT,
    AssetClass.TBILL: CostSegment.MONEY_MARKET,
    AssetClass.CORPORATE_BOND: CostSegment.CORPORATE_DEBT,
    AssetClass.CP: CostSegment.MONEY_MARKET,
    AssetClass.CD: CostSegment.MONEY_MARKET,
    AssetClass.TREPS: CostSegment.TREPS,
    AssetClass.OVERSEAS_EQUITY: CostSegment.OVERSEAS_EQUITY,
}


@dataclass(frozen=True, slots=True)
class SegmentRates:
    """Rates as fractions of traded value (premium value for options)."""

    brokerage: Decimal = ZERO
    stt_buy: Decimal = ZERO
    stt_sell: Decimal = ZERO
    exchange: Decimal = ZERO
    sebi_fee: Decimal = ZERO
    stamp_buy: Decimal = ZERO
    gst: Decimal = Decimal("0.18")  # on brokerage + exchange + SEBI fee
    half_spread: Decimal = ZERO  # bid-ask cost for dealer (OTC) markets, applied to price
    fx_spread: Decimal = ZERO  # currency conversion cost for overseas trades


def _r(s: str) -> Decimal:
    return Decimal(s)


DEFAULT_RATES: dict[CostSegment, SegmentRates] = {
    # Brokerage: institutional execution-only rates are a few basis points; SEBI caps what a
    # scheme may pay. STT 0.1% both sides on delivery; stamp duty 0.015% on buys.
    CostSegment.EQUITY_DELIVERY: SegmentRates(
        brokerage=_r("0.0003"),
        stt_buy=_r("0.001"),
        stt_sell=_r("0.001"),
        exchange=_r("0.0000297"),
        sebi_fee=_r("0.000001"),
        stamp_buy=_r("0.00015"),
    ),
    CostSegment.REIT_INVIT: SegmentRates(
        brokerage=_r("0.0003"),
        stt_buy=_r("0.001"),
        stt_sell=_r("0.001"),
        exchange=_r("0.0000297"),
        sebi_fee=_r("0.000001"),
        stamp_buy=_r("0.00015"),
    ),
    # Futures: STT 0.05% on sells (Union Budget 2026 rate), stamp 0.002% on buys.
    CostSegment.FUTURES: SegmentRates(
        brokerage=_r("0.0001"),
        stt_sell=_r("0.0005"),
        exchange=_r("0.0000173"),
        sebi_fee=_r("0.000001"),
        stamp_buy=_r("0.00002"),
    ),
    # Options: charged on premium. STT 0.15% on sells, exchange 0.03503%, stamp 0.003% on buys.
    CostSegment.OPTIONS: SegmentRates(
        brokerage=_r("0.0005"),
        stt_sell=_r("0.0015"),
        exchange=_r("0.0003503"),
        sebi_fee=_r("0.000001"),
        stamp_buy=_r("0.00003"),
    ),
    CostSegment.GOVERNMENT_DEBT: SegmentRates(half_spread=_r("0.0003"), stamp_buy=_r("0.000001")),
    CostSegment.CORPORATE_DEBT: SegmentRates(half_spread=_r("0.0010"), stamp_buy=_r("0.000001")),
    CostSegment.MONEY_MARKET: SegmentRates(half_spread=_r("0.0001"), stamp_buy=_r("0.000001")),
    CostSegment.TREPS: SegmentRates(),
    CostSegment.OVERSEAS_EQUITY: SegmentRates(brokerage=_r("0.0005"), fx_spread=_r("0.0005")),
}


@dataclass(frozen=True, slots=True)
class CostBreakdown:
    brokerage: Decimal = ZERO
    stt: Decimal = ZERO
    exchange: Decimal = ZERO
    sebi_fee: Decimal = ZERO
    stamp_duty: Decimal = ZERO
    gst: Decimal = ZERO
    fx: Decimal = ZERO

    @property
    def total(self) -> Decimal:
        return self.brokerage + self.stt + self.exchange + self.sebi_fee + self.stamp_duty + self.gst + self.fx

    def as_dict(self) -> dict[str, str]:
        out = {f.name: str(getattr(self, f.name)) for f in fields(self)}
        out["total"] = str(self.total)
        return out


@dataclass(frozen=True)
class CostSchedule:
    rates: dict[CostSegment, SegmentRates] = field(default_factory=lambda: dict(DEFAULT_RATES))

    def for_instrument(self, inst: Instrument) -> SegmentRates:
        return self.rates[SEGMENT_OF[inst.asset_class]]

    def charges(self, inst: Instrument, side: Side, traded_value_inr: Decimal) -> CostBreakdown:
        """Explicit charges on a fill of ``traded_value_inr`` (premium value for options)."""
        r = self.for_instrument(inst)
        v = abs(traded_value_inr)
        brokerage = v * r.brokerage
        stt = v * (r.stt_buy if side is Side.BUY else r.stt_sell)
        exchange = v * r.exchange
        sebi = v * r.sebi_fee
        stamp = v * r.stamp_buy if side is Side.BUY else ZERO
        gst = (brokerage + exchange + sebi) * r.gst
        fx = v * r.fx_spread
        return CostBreakdown(
            brokerage=rupees(brokerage),
            stt=rupees(stt),
            exchange=rupees(exchange),
            sebi_fee=rupees(sebi),
            stamp_duty=rupees(stamp),
            gst=rupees(gst),
            fx=rupees(fx),
        )

    @classmethod
    def from_mapping(cls, overrides: Mapping[str, Mapping[str, Any]] | None) -> CostSchedule:
        """Override default rates from config, eg ``{"equity_delivery": {"brokerage": "0.0002"}}``."""
        rates = dict(DEFAULT_RATES)
        for seg_name, values in (overrides or {}).items():
            seg = CostSegment(seg_name)
            rates[seg] = replace(rates[seg], **{k: D(str(v)) for k, v in values.items()})
        return cls(rates=rates)
