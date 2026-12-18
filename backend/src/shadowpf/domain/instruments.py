"""Instrument reference data.

A mutual fund portfolio holds far more than equities. Every instrument a flexi cap scheme may
legally hold is modelled here, together with the attributes the rules engine, the valuation
engine and the cost model need.

Quantity conventions (one place, so nobody has to guess):

==========================  ==========================  ==========================================
Asset class                 ``quantity`` means           ``price`` means
==========================  ==========================  ==========================================
equity, REIT, InvIT          shares or units              price per share in ``currency``
overseas equity              shares                       price per share in ``currency`` (eg USD)
G-sec, SDL, bonds            face value in rupees         clean price per 100 of face value
T-bill, CP, CD               face value in rupees         price per 100 of face value
TREPS                        principal in rupees          always 100 (interest accrues separately)
futures                      underlying units (signed)    futures settlement price
options                      underlying units (signed)    option premium per underlying unit
==========================  ==========================  ==========================================
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum


class AssetClass(StrEnum):
    EQUITY = "equity"  # domestic listed equity
    OVERSEAS_EQUITY = "overseas_equity"
    REIT = "reit"
    INVIT = "invit"
    GSEC = "gsec"  # central government securities
    SDL = "sdl"  # state development loans
    CORPORATE_BOND = "corporate_bond"  # PSU and corporate bonds, NCDs
    TBILL = "tbill"
    CP = "cp"  # commercial paper
    CD = "cd"  # certificate of deposit
    TREPS = "treps"  # tri-party repo on CCIL
    INDEX_FUTURE = "index_future"
    STOCK_FUTURE = "stock_future"
    INDEX_OPTION = "index_option"
    STOCK_OPTION = "stock_option"


class Bucket(StrEnum):
    """Asset-mix buckets used across the UI, the NAV build-up and attribution."""

    DOMESTIC_EQUITY = "domestic_equity"
    OVERSEAS_EQUITY = "overseas_equity"
    DEBT = "debt"
    MONEY_MARKET = "money_market"
    REITS_INVITS = "reits_invits"
    DERIVATIVES = "derivatives"
    CASH = "cash"


BUCKET_OF: dict[AssetClass, Bucket] = {
    AssetClass.EQUITY: Bucket.DOMESTIC_EQUITY,
    AssetClass.OVERSEAS_EQUITY: Bucket.OVERSEAS_EQUITY,
    AssetClass.REIT: Bucket.REITS_INVITS,
    AssetClass.INVIT: Bucket.REITS_INVITS,
    AssetClass.GSEC: Bucket.DEBT,
    AssetClass.SDL: Bucket.DEBT,
    AssetClass.CORPORATE_BOND: Bucket.DEBT,
    AssetClass.TBILL: Bucket.MONEY_MARKET,
    AssetClass.CP: Bucket.MONEY_MARKET,
    AssetClass.CD: Bucket.MONEY_MARKET,
    AssetClass.TREPS: Bucket.MONEY_MARKET,
    AssetClass.INDEX_FUTURE: Bucket.DERIVATIVES,
    AssetClass.STOCK_FUTURE: Bucket.DERIVATIVES,
    AssetClass.INDEX_OPTION: Bucket.DERIVATIVES,
    AssetClass.STOCK_OPTION: Bucket.DERIVATIVES,
}

EXCHANGE_TRADED_CASH = frozenset({AssetClass.EQUITY, AssetClass.OVERSEAS_EQUITY, AssetClass.REIT, AssetClass.INVIT})
FIXED_INCOME = frozenset(
    {AssetClass.GSEC, AssetClass.SDL, AssetClass.CORPORATE_BOND, AssetClass.TBILL, AssetClass.CP, AssetClass.CD}
)
COUPON_BEARING = frozenset({AssetClass.GSEC, AssetClass.SDL, AssetClass.CORPORATE_BOND})
DISCOUNTED = frozenset({AssetClass.TBILL, AssetClass.CP, AssetClass.CD})
SOVEREIGN = frozenset({AssetClass.GSEC, AssetClass.SDL, AssetClass.TBILL})
FUTURES = frozenset({AssetClass.INDEX_FUTURE, AssetClass.STOCK_FUTURE})
OPTIONS = frozenset({AssetClass.INDEX_OPTION, AssetClass.STOCK_OPTION})
DERIVATIVES = FUTURES | OPTIONS
#: Under SEBI's 2026 treatment, REITs count as equity for mutual funds; InvITs stay hybrid.
EQUITY_RELATED = frozenset({AssetClass.EQUITY, AssetClass.OVERSEAS_EQUITY, AssetClass.REIT})


class MarketCap(StrEnum):
    LARGE = "large"  # AMFI ranks 1-100
    MID = "mid"  # AMFI ranks 101-250
    SMALL = "small"  # AMFI ranks 251+


class DayCount(StrEnum):
    THIRTY_360 = "30/360"  # Government securities in India
    ACT_365 = "ACT/365"  # Corporate bonds in India


class OptionType(StrEnum):
    CALL = "call"
    PUT = "put"


class DerivativePurpose(StrEnum):
    HEDGE = "hedge"
    COVERED_CALL = "covered_call"
    EXPOSURE = "exposure"  # portfolio rebalancing / directional; counts towards gross exposure


@dataclass(frozen=True, slots=True)
class Instrument:
    id: str  # ISIN where one exists, otherwise a stable internal symbol
    symbol: str
    name: str
    asset_class: AssetClass
    currency: str = "INR"
    sector: str | None = None
    industry: str | None = None
    market_cap: MarketCap | None = None
    issuer: str | None = None  # legal issuer used for single-issuer limits
    group: str | None = None  # business group used for group-exposure limits
    rating: str | None = None  # long-term rating (AAA, AA+, ...) or short-term (A1+)
    listed: bool = True
    # fixed income
    face_value: Decimal = Decimal("100")
    coupon_rate: Decimal | None = None  # annual, as a fraction (0.0718 for 7.18%)
    coupon_frequency: int = 2  # payments per year
    day_count: DayCount = DayCount.ACT_365
    issue_date: date | None = None
    maturity: date | None = None
    # derivatives
    underlying: str | None = None  # instrument id (stock) or index symbol
    lot_size: int = 1
    expiry: date | None = None
    strike: Decimal | None = None
    option_type: OptionType | None = None
    # index membership used by eligibility rules (eg covered calls on Nifty 50 / Sensex stocks)
    indices: frozenset[str] = field(default_factory=frozenset)

    @property
    def bucket(self) -> Bucket:
        return BUCKET_OF[self.asset_class]

    @property
    def is_derivative(self) -> bool:
        return self.asset_class in DERIVATIVES

    @property
    def is_fixed_income(self) -> bool:
        return self.asset_class in FIXED_INCOME

    @property
    def is_sovereign(self) -> bool:
        return self.asset_class in SOVEREIGN

    @property
    def is_equity_related(self) -> bool:
        return self.asset_class in EQUITY_RELATED

    def days_to_maturity(self, on: date) -> int | None:
        return (self.maturity - on).days if self.maturity else None

    def is_cash_equivalent(self, on: date) -> bool:
        """SEBI treats TREPS, T-bills and G-secs with residual maturity under 91 days as cash equivalents.

        They are excluded when computing a scheme's gross exposure.
        """
        if self.asset_class is AssetClass.TREPS:
            return True
        if self.asset_class in {AssetClass.TBILL, AssetClass.GSEC}:
            dtm = self.days_to_maturity(on)
            return dtm is not None and dtm < 91
        return False

    def is_rated_long_term(self) -> bool:
        return self.rating is not None and not self.rating.startswith("A1")


#: Long-term rating ladder from best to worst, used to group issuers for rating-based limits.
RATING_ORDER: tuple[str, ...] = (
    "SOV",
    "AAA",
    "AA+",
    "AA",
    "AA-",
    "A+",
    "A",
    "A-",
    "BBB+",
    "BBB",
    "BBB-",
)


def rating_band(rating: str | None) -> str:
    """Collapse a rating to the band SEBI uses for issuer limits: AAA, AA, A_AND_BELOW, UNRATED or SOV."""
    if rating is None:
        return "UNRATED"
    r = rating.upper().replace("(CE)", "").replace("(SO)", "").strip()
    if r in {"SOV", "SOVEREIGN"}:
        return "SOV"
    if r.startswith("A1"):
        # Short-term A1+ is mapped to AAA-equivalent for issuer limits, as industry practice does.
        return "AAA"
    if r == "AAA":
        return "AAA"
    if r.startswith("AA"):
        return "AA"
    if r in RATING_ORDER or r.startswith(("A", "BBB")):
        return "A_AND_BELOW"
    return "UNRATED"
