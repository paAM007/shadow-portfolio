"""Portfolio state: positions, the cash ledger, pending settlements, accrued expenses and plans.

The state is a plain value object. The engine produces a new state for each business day; the
database stores it as a snapshot so any day can be inspected, replayed and verified.

Accounting is trade-date: a purchase appears in holdings on the trade date, with a payable that
settles on T+1 (equity) or the instrument's settlement day. That is how mutual fund books are
kept, and it is what makes the NAV build-up (receivables, payables) meaningful.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Any

from .instruments import DerivativePurpose
from .money import ZERO


class SettlementKind(StrEnum):
    PURCHASE = "purchase"  # payable for securities bought
    SALE = "sale"  # receivable for securities sold
    REDEMPTION = "redemption"  # payable to redeeming investors
    SUBSCRIPTION = "subscription"  # receivable from investors (when not realised same day)
    DIVIDEND = "dividend"  # receivable between ex-date and pay date
    DISTRIBUTION = "distribution"
    COUPON = "coupon"
    MATURITY = "maturity"


@dataclass(slots=True)
class Settlement:
    due: date
    amount: Decimal  # positive = cash comes in (receivable), negative = cash goes out (payable)
    kind: SettlementKind
    ref: str = ""  # order id, instrument id, flow id


@dataclass(slots=True)
class Position:
    instrument_id: str
    quantity: Decimal
    cost: Decimal  # book cost in INR including charges (average cost method); signed for shorts
    opened: date
    purpose: DerivativePurpose | None = None
    mtm_price: Decimal | None = None  # last settlement price for futures (daily MTM)
    journal_ids: list[str] = field(default_factory=list)

    @property
    def average_cost(self) -> Decimal:
        return self.cost / self.quantity if self.quantity else ZERO


@dataclass(slots=True)
class PlanState:
    """One plan (Direct or Regular) of the scheme. Plans share the pool and differ only in TER."""

    name: str
    units: Decimal
    net_assets: Decimal
    ter: Decimal  # total expense ratio, annual, as a fraction
    nav: Decimal = ZERO


@dataclass(slots=True)
class Counters:
    """Running totals used by analytics (turnover, cost drag) and the leaderboard."""

    purchases: Decimal = ZERO
    sales: Decimal = ZERO
    trading_costs: Decimal = ZERO
    expenses: Decimal = ZERO
    income: Decimal = ZERO
    exit_loads: Decimal = ZERO
    realised_pnl: Decimal = ZERO


@dataclass(slots=True)
class PortfolioState:
    as_of: date
    cash: Decimal
    positions: dict[str, Position] = field(default_factory=dict)
    settlements: list[Settlement] = field(default_factory=list)
    accrued_expenses: Decimal = ZERO
    plans: dict[str, PlanState] = field(default_factory=dict)
    counters: Counters = field(default_factory=Counters)
    last_expense_payment: date | None = None

    # ---- derived ledger figures -------------------------------------------------------------
    @property
    def receivables(self) -> Decimal:
        return sum((s.amount for s in self.settlements if s.amount > 0), ZERO)

    @property
    def payables(self) -> Decimal:
        return -sum((s.amount for s in self.settlements if s.amount < 0), ZERO)

    def receivables_of(self, *kinds: SettlementKind) -> Decimal:
        return sum((s.amount for s in self.settlements if s.amount > 0 and s.kind in kinds), ZERO)

    def payables_of(self, *kinds: SettlementKind) -> Decimal:
        return -sum((s.amount for s in self.settlements if s.amount < 0 and s.kind in kinds), ZERO)

    @property
    def total_units(self) -> Decimal:
        return sum((p.units for p in self.plans.values()), ZERO)

    @property
    def plan_net_assets(self) -> Decimal:
        return sum((p.net_assets for p in self.plans.values()), ZERO)

    def quantity(self, instrument_id: str) -> Decimal:
        pos = self.positions.get(instrument_id)
        return pos.quantity if pos else ZERO

    # ---- serialisation ----------------------------------------------------------------------
    def to_json(self) -> dict[str, Any]:
        def enc(o: Any) -> Any:
            if isinstance(o, Decimal):
                return str(o)
            if isinstance(o, date):
                return o.isoformat()
            if isinstance(o, StrEnum):
                return o.value
            if isinstance(o, dict):
                return {k: enc(v) for k, v in o.items()}
            if isinstance(o, list | tuple):
                return [enc(v) for v in o]
            return o

        return enc(asdict(self))  # type: ignore[no-any-return]

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> PortfolioState:
        dec = Decimal
        d = date.fromisoformat
        positions = {
            k: Position(
                instrument_id=v["instrument_id"],
                quantity=dec(v["quantity"]),
                cost=dec(v["cost"]),
                opened=d(v["opened"]),
                purpose=DerivativePurpose(v["purpose"]) if v.get("purpose") else None,
                mtm_price=dec(v["mtm_price"]) if v.get("mtm_price") is not None else None,
                journal_ids=list(v.get("journal_ids", [])),
            )
            for k, v in data["positions"].items()
        }
        return cls(
            as_of=d(data["as_of"]),
            cash=dec(data["cash"]),
            positions=positions,
            settlements=[
                Settlement(due=d(s["due"]), amount=dec(s["amount"]), kind=SettlementKind(s["kind"]), ref=s["ref"])
                for s in data["settlements"]
            ],
            accrued_expenses=dec(data["accrued_expenses"]),
            plans={
                k: PlanState(
                    name=v["name"],
                    units=dec(v["units"]),
                    net_assets=dec(v["net_assets"]),
                    ter=dec(v["ter"]),
                    nav=dec(v["nav"]),
                )
                for k, v in data["plans"].items()
            },
            counters=Counters(**{k: dec(v) for k, v in data["counters"].items()}),
            last_expense_payment=d(data["last_expense_payment"]) if data.get("last_expense_payment") else None,
        )

    def copy(self) -> PortfolioState:
        return PortfolioState.from_json(self.to_json())
