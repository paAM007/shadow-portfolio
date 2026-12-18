"""Orders and fills."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum

from .costs import CostBreakdown, Side
from .instruments import DerivativePurpose
from .money import ZERO


class OrderStatus(StrEnum):
    OPEN = "open"
    PARTIALLY_FILLED = "partially_filled"
    FILLED = "filled"
    EXPIRED = "expired"
    CANCELLED = "cancelled"
    REJECTED = "rejected"


ACTIVE = frozenset({OrderStatus.OPEN, OrderStatus.PARTIALLY_FILLED})


@dataclass
class Order:
    id: str
    instrument_id: str
    side: Side
    trade_date: date  # first session whose close the order may fill at (never one already seen)
    quantity: Decimal | None = None  # shares / face value / underlying units
    amount: Decimal | None = None  # rupees, for value orders; converted to quantity at fill
    purpose: DerivativePurpose | None = None
    journal_id: str | None = None
    valid_sessions: int = 5  # unfilled remainder expires after this many sessions
    limit_price: Decimal | None = None  # optional: buy no higher / sell no lower than this
    status: OrderStatus = OrderStatus.OPEN
    filled_quantity: Decimal = ZERO
    filled_amount: Decimal = ZERO  # rupees spent or received, before costs
    sessions_tried: int = 0
    reason: str = ""  # why rejected / expired

    def __post_init__(self) -> None:
        if (self.quantity is None) == (self.amount is None):
            raise ValueError("an order needs exactly one of quantity or amount")
        if self.quantity is not None and self.quantity <= 0:
            raise ValueError("quantity must be positive; use side to indicate direction")
        if self.amount is not None and self.amount <= 0:
            raise ValueError("amount must be positive")

    @property
    def is_active(self) -> bool:
        return self.status in ACTIVE

    @property
    def remaining_quantity(self) -> Decimal | None:
        return None if self.quantity is None else self.quantity - self.filled_quantity

    @property
    def remaining_amount(self) -> Decimal | None:
        return None if self.amount is None else self.amount - self.filled_amount


@dataclass(frozen=True)
class Fill:
    order_id: str
    instrument_id: str
    trade_date: date
    settle_date: date
    side: Side
    quantity: Decimal
    reference_price: Decimal  # official close / VWAP / valuation price
    price: Decimal  # execution price after impact or spread, instrument currency
    fx: Decimal
    gross_value: Decimal  # INR: quantity x price (premium for options, notional for futures)
    accrued_interest: Decimal  # INR paid (buy) or received (sell) for coupon bonds
    costs: CostBreakdown
    impact_bps: Decimal
    capped_by_volume: bool = False
    journal_id: str | None = None
    notes: list[str] = field(default_factory=list)
