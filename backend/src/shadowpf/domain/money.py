"""Exact decimal arithmetic for money, units and NAV.

Every amount that ends up in a ledger is a ``Decimal``. Floats are only used in analytics
(returns, volatility, attribution) where the inputs are already rounded ledger values.

Rounding conventions follow Indian mutual fund practice:

* rupee amounts in the ledger: 2 decimal places (paise)
* units: 3 decimal places (AMFI / RTA convention)
* NAV per unit: 4 decimal places
"""

from __future__ import annotations

from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal, getcontext
from typing import Final

getcontext().prec = 34  # IEEE 754 decimal128 precision; far beyond any rupee amount we handle

ZERO: Final = Decimal("0")
ONE: Final = Decimal("1")
HUNDRED: Final = Decimal("100")
CRORE: Final = Decimal("10000000")
BPS: Final = Decimal("0.0001")

_PAISE: Final = Decimal("0.01")
_UNITS: Final = Decimal("0.001")
_NAV: Final = Decimal("0.0001")


def D(value: object) -> Decimal:
    """Build a Decimal from int, str, Decimal or float (floats go through ``repr`` to avoid binary noise)."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, float):
        return Decimal(repr(value))
    if isinstance(value, int | str):
        return Decimal(value)
    raise TypeError(f"cannot convert {type(value).__name__} to Decimal")


def rupees(value: Decimal) -> Decimal:
    """Round to paise using banker's rounding, which avoids drift when many amounts are summed."""
    return value.quantize(_PAISE, rounding=ROUND_HALF_EVEN)


def units(value: Decimal) -> Decimal:
    """Round a unit count to 3 decimals, rounding half down-to-even as RTAs do."""
    return value.quantize(_UNITS, rounding=ROUND_HALF_EVEN)


def nav(value: Decimal) -> Decimal:
    """Round NAV per unit to 4 decimals (published NAVs are rounded half up)."""
    return value.quantize(_NAV, rounding=ROUND_HALF_UP)


def to_crore(value: Decimal) -> Decimal:
    return value / CRORE


def from_crore(value: Decimal | int | str) -> Decimal:
    return D(value) * CRORE


def safe_div(num: Decimal, den: Decimal, default: Decimal = ZERO) -> Decimal:
    return num / den if den != ZERO else default
