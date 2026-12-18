"""Multi-asset Brinson-Fachler attribution, linked over time with Carino's method.

Question answered: *why did this participant's NAV differ from the real fund's (or the
benchmark's)?* Excess return is split by segment into

* **allocation**: being over- or under-weight a segment that did better or worse than the
  comparison as a whole, ``(wp - wb) * (rb_seg - rb_total)``;
* **selection**: picking instruments inside a segment that beat the comparison's picks,
  ``wp * (rp_seg - rb_seg)`` (Brinson-Fachler with interaction folded into selection, the usual
  presentation for portfolio managers);
* **trading, costs and fees**: the gap between the holdings-based return and the actual NAV
  return, which captures intraday trading, transaction charges, TER and cash drag.

Segments are asset buckets, with domestic equity split by sector, so a CIO can read
"overweight financials" and "debt picks" in one view. Daily effects are linked with Carino
smoothing so they add up exactly to the cumulative excess return.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date

from .fixed_income import accrued_interest, coupon_amount, coupon_dates
from .instruments import COUPON_BEARING, FUTURES, OPTIONS, AssetClass, Bucket, Instrument
from .market import CorporateActionType, MarketData
from .money import HUNDRED


def segment_of(inst: Instrument) -> str:
    if inst.bucket is Bucket.DOMESTIC_EQUITY:
        return f"Equity: {inst.sector or 'Other'}"
    return {
        Bucket.OVERSEAS_EQUITY: "Overseas equity",
        Bucket.DEBT: "Debt",
        Bucket.MONEY_MARKET: "Money market",
        Bucket.REITS_INVITS: "REITs and InvITs",
        Bucket.DERIVATIVES: "Derivatives",
        Bucket.CASH: "Cash",
    }[inst.bucket]


def instrument_return(market: MarketData, inst: Instrument, prev: date, on: date) -> float | None:
    """Total return of one unit from ``prev`` close to ``on`` close, in INR, including income."""
    if inst.asset_class is AssetClass.TREPS:
        level = market.index_level("TREPS_RATE", prev)
        rate = float(level) / 100 if level is not None else 0.065
        return rate * (on - prev).days / 365
    p0 = market.price(inst.id, prev)
    p1 = market.price(inst.id, on)
    if p0 is None or p1 is None or p0 == 0:
        return None
    fx0 = float(market.fx_rate(inst.currency, prev))
    fx1 = float(market.fx_rate(inst.currency, on))
    if inst.asset_class in COUPON_BEARING:
        v0 = float(p0) + float(accrued_interest(inst, HUNDRED, prev))
        income = sum(float(coupon_amount(inst, HUNDRED, d)) for d in coupon_dates(inst, until=on) if d > prev)
        if inst.maturity is not None and prev < inst.maturity <= on:
            return (100.0 + income) / v0 - 1
        v1 = float(p1) + float(accrued_interest(inst, HUNDRED, on)) + income
        return v1 / v0 - 1
    if inst.maturity is not None and prev < inst.maturity <= on:
        return 100.0 / float(p0) - 1
    factor, income = 1.0, 0.0
    for ca in market.corporate_actions:
        if ca.instrument_id != inst.id or not (prev < ca.ex_date <= on):
            continue
        if ca.kind is CorporateActionType.SPLIT:
            factor *= float(ca.value)
        elif ca.kind is CorporateActionType.BONUS:
            factor *= 1 + float(ca.value)
        else:
            income += float(ca.value)
    return (float(p1) * factor + income) * fx1 / (float(p0) * fx0) - 1


@dataclass(frozen=True)
class DaySegments:
    """Beginning-of-day weights and the day's returns, by segment, for one portfolio."""

    weights: dict[str, float]
    returns: dict[str, float]
    holdings_return: float  # sum of weight x return over all segments (cash included)


def segment_day(
    market: MarketData, weights: Mapping[str, float], prev: date, on: date, cash_rate: float = 0.0
) -> DaySegments:
    """``weights`` are instrument id -> exposure / net assets at the previous close.

    Derivatives contribute exposure-weighted price returns; the remainder of the portfolio not
    in any instrument is treated as cash earning ``cash_rate``.
    """
    seg_w: dict[str, float] = defaultdict(float)
    seg_c: dict[str, float] = defaultdict(float)  # contribution = weight x return
    invested = 0.0
    for iid, w in weights.items():
        inst = market.instruments[iid]
        r = instrument_return(market, inst, prev, on)
        if r is None:
            r = 0.0
        seg = segment_of(inst)
        seg_w[seg] += w
        seg_c[seg] += w * r
        if inst.asset_class not in FUTURES and inst.asset_class not in OPTIONS:
            invested += w
    cash_w = 1.0 - invested
    cash_r = cash_rate * (on - prev).days / 365
    seg_w["Cash"] += cash_w
    seg_c["Cash"] += cash_w * cash_r
    returns = {s: (seg_c[s] / seg_w[s] if abs(seg_w[s]) > 1e-12 else 0.0) for s in seg_w}
    return DaySegments(weights=dict(seg_w), returns=returns, holdings_return=sum(seg_c.values()))


@dataclass
class SegmentEffect:
    segment: str
    allocation: float = 0.0
    selection: float = 0.0
    avg_weight_portfolio: float = 0.0
    avg_weight_comparison: float = 0.0

    @property
    def total(self) -> float:
        return self.allocation + self.selection


@dataclass
class AttributionResult:
    start: date
    end: date
    portfolio_return: float
    comparison_return: float
    segments: list[SegmentEffect] = field(default_factory=list)
    trading_costs_fees: float = 0.0  # portfolio's (actual - holdings-based) minus comparison's

    @property
    def excess(self) -> float:
        return self.portfolio_return - self.comparison_return

    @property
    def explained(self) -> float:
        return sum(s.total for s in self.segments) + self.trading_costs_fees

    def by_bucket(self) -> dict[str, dict[str, float]]:
        """Roll sector segments up into 'Equity' for the summary waterfall."""
        out: dict[str, dict[str, float]] = defaultdict(lambda: {"allocation": 0.0, "selection": 0.0})
        for s in self.segments:
            key = "Domestic equity" if s.segment.startswith("Equity: ") else s.segment
            out[key]["allocation"] += s.allocation
            out[key]["selection"] += s.selection
        return dict(out)


def _carino_k(r: float, b: float) -> float:
    if abs(r - b) < 1e-12:
        return 1.0 / (1.0 + r)
    return (math.log1p(r) - math.log1p(b)) / (r - b)


def link(
    dates: list[date],
    portfolio_days: list[DaySegments],
    comparison_days: list[DaySegments],
    portfolio_actual: list[float],
    comparison_actual: list[float],
) -> AttributionResult:
    """Link daily Brinson-Fachler effects. Lists are aligned: element i covers dates[i] -> dates[i+1]."""
    n = len(portfolio_days)
    if not (n == len(comparison_days) == len(portfolio_actual) == len(comparison_actual) == len(dates) - 1):
        raise ValueError("attribution inputs must be aligned")
    R = math.prod(1 + x for x in portfolio_actual) - 1
    B = math.prod(1 + x for x in comparison_actual) - 1
    K = _carino_k(R, B)
    effects: dict[str, SegmentEffect] = {}
    trading = 0.0
    for i in range(n):
        p, c = portfolio_days[i], comparison_days[i]
        r_t, b_t = portfolio_actual[i], comparison_actual[i]
        scale = _carino_k(r_t, b_t) / K
        deriv_b = c.weights.get("Derivatives", 0.0) * c.returns.get("Derivatives", 0.0)
        rb_total = c.holdings_return - deriv_b  # return of the fully-invested (non-overlay) book
        for seg in set(p.weights) | set(c.weights):
            wp, wb = p.weights.get(seg, 0.0), c.weights.get(seg, 0.0)
            rp = p.returns.get(seg, 0.0)
            rb = c.returns.get(seg, 0.0)
            if wb == 0:
                rb = rp  # comparison absent: being in the segment at all is an allocation decision
            if wp == 0:
                rp = rb  # no position: no selection effect
            e = effects.setdefault(seg, SegmentEffect(seg))
            if seg == "Derivatives":
                # an overlay on top of fully-invested weights: its whole contribution is allocation
                e.allocation += (wp * rp - wb * rb) * scale
            else:
                e.allocation += (wp - wb) * (rb - rb_total) * scale
                e.selection += wp * (rp - rb) * scale
            e.avg_weight_portfolio += wp / n
            e.avg_weight_comparison += wb / n
        trading += ((r_t - p.holdings_return) - (b_t - c.holdings_return)) * scale
    segs = sorted(effects.values(), key=lambda e: -abs(e.total))
    return AttributionResult(dates[0], dates[-1], R, B, segs, trading)


def drift_weights(market: MarketData, weights: Mapping[str, float], prev: date, on: date) -> dict[str, float]:
    """Let a set of weights drift with one day's returns (used for monthly real-fund holdings)."""
    grown = {}
    total = 0.0
    invested = 0.0
    for iid, w in weights.items():
        r = instrument_return(market, market.instruments[iid], prev, on) or 0.0
        grown[iid] = w * (1 + r)
        inst = market.instruments[iid]
        if inst.asset_class not in FUTURES and inst.asset_class not in OPTIONS:
            total += grown[iid]
            invested += w
    total += 1.0 - invested  # cash, assumed flat over a day
    return {k: v / total for k, v in grown.items()} if total > 0 else dict(weights)
