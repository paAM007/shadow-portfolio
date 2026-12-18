"""Expense ratio limits and daily accrual.

SEBI (Mutual Funds) Regulations, 2026 replaced the old TER slabs with a *base expense ratio*
(BER) from 1 April 2026. Statutory levies and brokerage are charged on top, at actual cost,
which this platform does on each fill (see ``costs.py``).

The slab tables are data so a programme can update them when SEBI does.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from .money import CRORE, ZERO, D


@dataclass(frozen=True)
class Slab:
    upto_crore: Decimal | None  # size of this slab in ₹ crore; None = the balance
    rate: Decimal  # annual, fraction


#: Open-ended equity-oriented schemes, maximum BER (SEBI MF Regulations 2026, effective 1 Apr 2026).
EQUITY_BER_SLABS: tuple[Slab, ...] = (
    Slab(D(500), D("0.0210")),
    Slab(D(250), D("0.0190")),
    Slab(D(1250), D("0.0160")),
    Slab(D(3000), D("0.0150")),
    Slab(D(5000), D("0.0140")),
    # next ₹40,000 crore: reduce by 0.05% for every ₹5,000 crore (or part) of daily net assets
    *(Slab(D(5000), D("0.0140") - D("0.0005") * (i + 1)) for i in range(8)),
    Slab(None, D("0.0095")),
)


def max_base_expense_ratio(net_assets_inr: Decimal, slabs: tuple[Slab, ...] = EQUITY_BER_SLABS) -> Decimal:
    """The weighted maximum BER for a scheme of ``net_assets_inr`` (as a blended annual fraction)."""
    remaining = net_assets_inr / CRORE
    if remaining <= ZERO:
        return slabs[0].rate
    charge = ZERO
    total = remaining
    for slab in slabs:
        take = remaining if slab.upto_crore is None else min(remaining, slab.upto_crore)
        charge += take * slab.rate
        remaining -= take
        if remaining <= ZERO:
            break
    return charge / total


def accrual_days(previous_nav_date: date | None, today: date) -> int:
    """Calendar days of expense to accrue today: weekends and holidays are accrued on the next NAV day."""
    if previous_nav_date is None:
        return 1
    return max(1, (today - previous_nav_date).days)


def daily_expense(net_assets_before_expense: Decimal, ter: Decimal, days: int) -> Decimal:
    return net_assets_before_expense * ter * Decimal(days) / Decimal(365)
