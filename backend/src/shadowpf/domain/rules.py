"""The investment limits engine.

Rules are data, not code: a rule pack (YAML) lists each limit with its type, parameters, source
(SEBI or house) and citation. This module knows how to *measure* each rule type; the pack says
which ones apply and at what level. New SEBI limits usually need only a YAML change.

Each evaluation returns one :class:`RuleResult` per rule (and per subject, eg per issuer, for the
worst subject). Pre-trade checks compare the portfolio before and after the proposed order:

* an order that creates or worsens a breach of a **hard** rule is blocked;
* an order that creates or worsens a breach of a **soft** rule needs an explicit override reason;
* an order that reduces an existing breach is always allowed (it is how breaches get fixed).

Breaches caused by price movement (passive breaches) are flagged after the close and start a
rebalancing clock (30 business days for SEBI asset-allocation breaches by default).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Any

from .instruments import (
    FUTURES,
    OPTIONS,
    AssetClass,
    DerivativePurpose,
    OptionType,
    rating_band,
)
from .liquidity import LiquidityParams, liquid_assets, sellable_within
from .market import MarketData
from .money import ZERO, D, safe_div
from .valuation import PositionValue, Valuation


class Severity(StrEnum):
    HARD = "hard"  # regulatory: orders that breach are rejected
    SOFT = "soft"  # house rule: orders that breach need a written override


class Direction(StrEnum):
    MAX = "max"
    MIN = "min"


class Status(StrEnum):
    OK = "ok"
    WARN = "warn"  # within the warning band of the limit
    BREACH = "breach"


@dataclass(frozen=True)
class RuleSpec:
    id: str
    type: str
    name: str
    limit: Decimal
    direction: Direction
    severity: Severity = Severity.HARD
    source: str = "SEBI"
    citation: str = ""
    params: Mapping[str, Any] = field(default_factory=dict)
    warn_band: Decimal = D("0.15")  # warn when within 15% of the limit
    cure_days: int = 30  # business days allowed to fix a passive breach

    @classmethod
    def from_mapping(cls, m: Mapping[str, Any]) -> RuleSpec:
        known = {"id", "type", "name", "limit", "direction", "severity", "source", "citation", "warn_band", "cure_days"}
        return cls(
            id=str(m["id"]),
            type=str(m["type"]),
            name=str(m["name"]),
            limit=D(str(m["limit"])),
            direction=Direction(m.get("direction", "max")),
            severity=Severity(m.get("severity", "hard")),
            source=str(m.get("source", "SEBI")),
            citation=str(m.get("citation", "")),
            params={k: v for k, v in m.items() if k not in known},
            warn_band=D(str(m.get("warn_band", "0.15"))),
            cure_days=int(m.get("cure_days", 30)),
        )


@dataclass(frozen=True)
class RuleResult:
    rule: RuleSpec
    value: Decimal  # measured value, as a fraction of net assets unless the rule says otherwise
    subject: str = ""  # eg the issuer or sector that sets the value
    detail: str = ""
    amount: Decimal | None = None  # rupee exposure of ``subject``, for per-subject concentration rules

    @property
    def status(self) -> Status:
        lim, v, band = self.rule.limit, self.value, self.rule.warn_band
        if self.rule.direction is Direction.MAX:
            if v > lim:
                return Status.BREACH
            return Status.WARN if lim > 0 and v >= lim * (1 - band) else Status.OK
        if v < lim:
            return Status.BREACH
        return Status.WARN if v <= lim * (1 + band) else Status.OK

    @property
    def headroom(self) -> Decimal:
        """Distance to the limit in the rule's unit; negative when breached."""
        return self.rule.limit - self.value if self.rule.direction is Direction.MAX else self.value - self.rule.limit

    def worse_than(self, other: RuleResult) -> bool:
        """Does this result make the rule's position worse than ``other``?

        For per-subject concentration limits the test is the rupee exposure to the same subject, as in a
        passive breach: the scheme may not add to an over-limit issuer, but trading anything else (which
        moves net assets by a few rupees of costs, or sells other stocks to meet redemptions) does not
        count as worsening it.
        """
        if self.amount is not None and other.amount is not None and self.subject == other.subject:
            return self.amount > other.amount
        if self.rule.direction is Direction.MAX:
            return self.value > other.value
        return self.value < other.value


@dataclass(frozen=True)
class EvalContext:
    val: Valuation
    market: MarketData
    liquidity: LiquidityParams
    amc: Mapping[str, Any]  # AMC-wide facts: overseas headroom, MF-wide holdings, etc.

    @property
    def na(self) -> Decimal:
        return self.val.net_assets

    def frac(self, x: Decimal) -> Decimal:
        return safe_div(x, self.na)


Measure = Callable[[RuleSpec, EvalContext], RuleResult]
_MEASURES: dict[str, Measure] = {}


def measure(name: str) -> Callable[[Measure], Measure]:
    def deco(fn: Measure) -> Measure:
        _MEASURES[name] = fn
        return fn

    return deco


def _classes(spec: RuleSpec, key: str = "asset_classes") -> set[AssetClass]:
    return {AssetClass(c) for c in spec.params.get(key, [])}


def _hedge_notional(ctx: EvalContext) -> Decimal:
    """Short equity futures held as hedges (a positive number)."""
    return -sum(
        (
            p.exposure
            for p in ctx.val.positions
            if p.instrument.asset_class in FUTURES and p.exposure < 0 and p.purpose is DerivativePurpose.HEDGE
        ),
        ZERO,
    )


def _non_hedge_derivative_exposure(p: PositionValue) -> bool:
    return p.instrument.is_derivative and p.purpose not in {DerivativePurpose.HEDGE, DerivativePurpose.COVERED_CALL}


@measure("asset_class_share")
def _asset_class_share(spec: RuleSpec, ctx: EvalContext) -> RuleResult:
    """Share of net assets in the listed asset classes (plus long non-hedge derivatives on them).

    ``basis: net`` subtracts hedge positions, which is how equity exposure is reported after a hedge.
    """
    classes = _classes(spec)
    total = sum((p.total_value for p in ctx.val.positions if p.instrument.asset_class in classes), ZERO)
    if spec.params.get("include_derivatives", True):
        total += sum(
            (
                p.exposure
                for p in ctx.val.positions
                if _non_hedge_derivative_exposure(p)
                and p.instrument.asset_class in FUTURES | OPTIONS
                and p.exposure > 0
            ),
            ZERO,
        )
    if spec.params.get("basis", "gross") == "net":
        total -= _hedge_notional(ctx)
    return RuleResult(spec, ctx.frac(total))


def _group_max(
    spec: RuleSpec,
    ctx: EvalContext,
    key: Callable[[PositionValue], str | None],
    include: Callable[[PositionValue], bool],
) -> RuleResult:
    agg: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for p in ctx.val.positions:
        if not include(p):
            continue
        k = key(p)
        if k is None:
            continue
        agg[k] += p.exposure if p.instrument.is_derivative else p.total_value
    if not agg:
        return RuleResult(spec, ZERO, detail="no positions in scope")
    subject, worst = max(agg.items(), key=lambda kv: kv[1])
    return RuleResult(spec, ctx.frac(worst), subject=subject, amount=worst)


def _issuer_key(ctx: EvalContext) -> Callable[[PositionValue], str | None]:
    def key(p: PositionValue) -> str | None:
        inst = p.instrument
        if inst.is_derivative and inst.underlying in ctx.market.instruments:
            u = ctx.market.instruments[inst.underlying]
            return u.issuer or u.name
        if inst.is_derivative:
            return None  # index derivatives have no single issuer
        return inst.issuer or inst.name

    return key


@measure("single_issuer")
def _single_issuer(spec: RuleSpec, ctx: EvalContext) -> RuleResult:
    """Largest exposure to one issuer within the asset classes in scope (long stock derivatives included)."""
    classes = _classes(spec)

    def include(p: PositionValue) -> bool:
        if p.instrument.asset_class in classes:
            return True
        if p.instrument.is_derivative and _non_hedge_derivative_exposure(p) and p.exposure > 0:
            u = ctx.market.instruments.get(p.instrument.underlying or "")
            return u is not None and u.asset_class in classes
        return False

    return _group_max(spec, ctx, _issuer_key(ctx), include)


@measure("sector")
def _sector(spec: RuleSpec, ctx: EvalContext) -> RuleResult:
    classes = _classes(spec)
    return _group_max(spec, ctx, lambda p: p.instrument.sector, lambda p: p.instrument.asset_class in classes)


@measure("debt_issuer_by_rating")
def _debt_issuer_by_rating(spec: RuleSpec, ctx: EvalContext) -> RuleResult:
    """Single-issuer debt limits that depend on rating: the rule ``limit`` applies to ``rating_band``."""
    band = str(spec.params["rating_band"])
    classes = _classes(spec) or {AssetClass.CORPORATE_BOND, AssetClass.CP, AssetClass.CD}
    return _group_max(
        spec,
        ctx,
        lambda p: p.instrument.issuer or p.instrument.name,
        lambda p: p.instrument.asset_class in classes and rating_band(p.instrument.rating) == band,
    )


@measure("debt_group")
def _debt_group(spec: RuleSpec, ctx: EvalContext) -> RuleResult:
    classes = _classes(spec) or {AssetClass.CORPORATE_BOND, AssetClass.CP, AssetClass.CD}
    return _group_max(spec, ctx, lambda p: p.instrument.group, lambda p: p.instrument.asset_class in classes)


@measure("debt_sector")
def _debt_sector(spec: RuleSpec, ctx: EvalContext) -> RuleResult:
    classes = _classes(spec) or {AssetClass.CORPORATE_BOND, AssetClass.CP, AssetClass.CD}
    return _group_max(spec, ctx, lambda p: p.instrument.sector, lambda p: p.instrument.asset_class in classes)


@measure("unrated_debt")
def _unrated_debt(spec: RuleSpec, ctx: EvalContext) -> RuleResult:
    classes = {AssetClass.CORPORATE_BOND, AssetClass.CP, AssetClass.CD}
    total = sum(
        (
            p.total_value
            for p in ctx.val.positions
            if p.instrument.asset_class in classes and rating_band(p.instrument.rating) == "UNRATED"
        ),
        ZERO,
    )
    return RuleResult(spec, ctx.frac(total))


@measure("gross_exposure")
def _gross_exposure(spec: RuleSpec, ctx: EvalContext) -> RuleResult:
    """Equity + debt + non-hedge derivative notional, excluding cash equivalents (SEBI derivatives norms).

    Hedges and covered calls are excluded, as SEBI permits, as long as they do not exceed the
    underlying positions; that condition is policed by the ``hedge_cover`` and ``covered_call`` rules.
    """
    total = ZERO
    for p in ctx.val.positions:
        inst = p.instrument
        if inst.is_derivative:
            if _non_hedge_derivative_exposure(p):
                total += abs(p.exposure)
        elif not inst.is_cash_equivalent(ctx.val.on):
            total += p.total_value
    return RuleResult(spec, ctx.frac(total))


@measure("hedge_cover")
def _hedge_cover(spec: RuleSpec, ctx: EvalContext) -> RuleResult:
    """Hedge notional as a share of the equity it hedges (must not exceed 100%)."""
    equity = sum((p.total_value for p in ctx.val.positions if p.instrument.is_equity_related), ZERO)
    return RuleResult(spec, safe_div(_hedge_notional(ctx), equity), detail="hedge notional / equity held")


@measure("covered_call_total")
def _covered_call_total(spec: RuleSpec, ctx: EvalContext) -> RuleResult:
    """Notional of written calls (strike plus premium) as a share of equity market value."""
    equity = sum((p.market_value for p in ctx.val.positions if p.instrument.asset_class is AssetClass.EQUITY), ZERO)
    notional = ZERO
    for p in ctx.val.positions:
        inst = p.instrument
        if inst.asset_class in OPTIONS and inst.option_type is OptionType.CALL and p.quantity < 0:
            notional += abs(p.quantity) * ((inst.strike or ZERO) + p.price) * p.fx
    return RuleResult(spec, safe_div(notional, equity), detail="written call notional / equity held")


@measure("covered_call_per_stock")
def _covered_call_per_stock(spec: RuleSpec, ctx: EvalContext) -> RuleResult:
    """Largest share of a stock's holding that is written against (SEBI: at most 30% of unencumbered shares)."""
    held = {p.instrument.id: p.quantity for p in ctx.val.positions if p.instrument.asset_class is AssetClass.EQUITY}
    written: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for p in ctx.val.positions:
        inst = p.instrument
        if inst.asset_class is AssetClass.STOCK_OPTION and inst.option_type is OptionType.CALL and p.quantity < 0:
            written[inst.underlying or ""] += -p.quantity
    worst, subject = ZERO, ""
    for uid, q in written.items():
        ratio = safe_div(q, held.get(uid, ZERO), D(999))
        if ratio > worst:
            worst, subject = ratio, ctx.market.instruments[uid].name if uid in ctx.market.instruments else uid
    return RuleResult(spec, worst, subject=subject, detail="calls written / shares held")


@measure("liquid_assets")
def _liquid_assets(spec: RuleSpec, ctx: EvalContext) -> RuleResult:
    return RuleResult(spec, ctx.frac(liquid_assets(ctx.val)))


@measure("sellable_within")
def _sellable(spec: RuleSpec, ctx: EvalContext) -> RuleResult:
    days = int(spec.params.get("days", 5))
    return RuleResult(spec, sellable_within(ctx.val, ctx.market, days, ctx.liquidity), detail=f"within {days} days")


@measure("overseas_headroom")
def _overseas_headroom(spec: RuleSpec, ctx: EvalContext) -> RuleResult:
    """Overseas holdings as a share of the headroom the AMC has allotted to this scheme (in rupees)."""
    allotted = D(str(ctx.amc.get("overseas_headroom_inr", "0")))
    used = sum(
        (p.total_value for p in ctx.val.positions if p.instrument.asset_class is AssetClass.OVERSEAS_EQUITY), ZERO
    )
    if allotted == ZERO:
        return RuleResult(spec, ZERO if used == ZERO else D(999), detail="no overseas headroom allotted")
    return RuleResult(spec, used / allotted, detail="share of allotted overseas headroom")


@measure("issuer_class_total")
def _issuer_class_total(spec: RuleSpec, ctx: EvalContext) -> RuleResult:
    """Total in the listed classes (eg InvITs, 10% of NAV)."""
    classes = _classes(spec)
    total = sum((p.total_value for p in ctx.val.positions if p.instrument.asset_class in classes), ZERO)
    return RuleResult(spec, ctx.frac(total))


@measure("ownership")
def _ownership(spec: RuleSpec, ctx: EvalContext) -> RuleResult:
    """Share of a company's shares held by all of the AMC's schemes (needs ``shares_outstanding`` and
    ``amc_other_holdings`` from the AMC context; skipped otherwise)."""
    outstanding: Mapping[str, Any] = ctx.amc.get("shares_outstanding", {})
    others: Mapping[str, Any] = ctx.amc.get("amc_other_holdings", {})
    worst, subject = ZERO, ""
    for p in ctx.val.positions:
        if p.instrument.asset_class is not AssetClass.EQUITY:
            continue
        so = outstanding.get(p.instrument.id)
        if not so:
            continue
        ratio = (p.quantity + D(str(others.get(p.instrument.id, 0)))) / D(str(so))
        if ratio > worst:
            worst, subject = ratio, p.instrument.name
    return RuleResult(spec, worst, subject=subject, detail="AMC-wide share of paid-up capital")


# --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class RulePack:
    id: str
    name: str
    version: str
    rules: tuple[RuleSpec, ...]

    @classmethod
    def from_mapping(cls, m: Mapping[str, Any]) -> RulePack:
        rules = tuple(RuleSpec.from_mapping(r) for r in m["rules"])
        unknown = [r.type for r in rules if r.type not in _MEASURES]
        if unknown:
            raise ValueError(f"unknown rule types in pack {m.get('id')}: {unknown}")
        ids = [r.id for r in rules]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate rule ids in rule pack")
        return cls(id=str(m["id"]), name=str(m["name"]), version=str(m["version"]), rules=rules)

    def evaluate(self, ctx: EvalContext) -> list[RuleResult]:
        return [_MEASURES[r.type](r, ctx) for r in self.rules]


@dataclass(frozen=True)
class PreTradeCheck:
    before: RuleResult
    after: RuleResult

    @property
    def introduces_or_worsens_breach(self) -> bool:
        return self.after.status is Status.BREACH and (
            self.before.status is not Status.BREACH or self.after.worse_than(self.before)
        )

    @property
    def blocks(self) -> bool:
        return self.introduces_or_worsens_breach and self.after.rule.severity is Severity.HARD

    @property
    def needs_override(self) -> bool:
        return self.introduces_or_worsens_breach and self.after.rule.severity is Severity.SOFT


def pre_trade(pack: RulePack, before: EvalContext, after: EvalContext) -> list[PreTradeCheck]:
    return [PreTradeCheck(b, a) for b, a in zip(pack.evaluate(before), pack.evaluate(after), strict=True)]


def breaches(results: Iterable[RuleResult]) -> list[RuleResult]:
    return [r for r in results if r.status is Status.BREACH]


def registered_rule_types() -> list[str]:
    return sorted(_MEASURES)
