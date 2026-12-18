"""Bond and money-market maths: coupon schedules, accrued interest, yields and duration.

Conventions follow the Indian market:

* Government securities (G-sec, SDL): semi-annual coupons, 30/360 day count, yields quoted
  with semi-annual compounding.
* Corporate and PSU bonds: usually annual coupons, ACT/365 day count, annual compounding.
* T-bills, CP and CD are issued at a discount; yield = (100 - P) / P * 365 / days.

Coupon dates roll backwards from maturity in whole months. Accrued interest is computed on the
valuation date (no settlement lag), which is how fund accounting values the book each day.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from .instruments import COUPON_BEARING, DISCOUNTED, DayCount, Instrument
from .money import HUNDRED, ZERO


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def coupon_dates(inst: Instrument, until: date | None = None) -> list[date]:
    """All coupon dates from (and excluding) issue up to and including maturity, ascending."""
    if inst.maturity is None or inst.coupon_rate is None:
        return []
    step = 12 // inst.coupon_frequency
    start = inst.issue_date or add_months(inst.maturity, -12 * 40)
    out: list[date] = []
    k = 0
    while True:
        d = add_months(inst.maturity, -step * k)
        if d <= start:
            break
        out.append(d)
        k += 1
    out.reverse()
    if until is not None:
        out = [d for d in out if d <= until]
    return out


def previous_and_next_coupon(inst: Instrument, on: date) -> tuple[date, date | None]:
    """The last coupon date on or before ``on`` (or issue date) and the next one after it."""
    dates = coupon_dates(inst)
    prev = inst.issue_date or (add_months(dates[0], -12 // inst.coupon_frequency) if dates else on)
    nxt: date | None = None
    for d in dates:
        if d <= on:
            prev = d
        else:
            nxt = d
            break
    return prev, nxt


def days_30_360(d1: date, d2: date) -> int:
    """30E/360 (Eurobond basis), used for Indian G-sec accrued interest."""
    day1 = min(d1.day, 30)
    day2 = min(d2.day, 30)
    return (d2.year - d1.year) * 360 + (d2.month - d1.month) * 30 + (day2 - day1)


def year_fraction(d1: date, d2: date, basis: DayCount) -> Decimal:
    if basis is DayCount.THIRTY_360:
        return Decimal(days_30_360(d1, d2)) / Decimal(360)
    return Decimal((d2 - d1).days) / Decimal(365)


def accrued_interest(inst: Instrument, face: Decimal, on: date) -> Decimal:
    """Interest accrued since the last coupon on ``face`` rupees of a coupon bond, on ``on``."""
    if inst.asset_class not in COUPON_BEARING or inst.coupon_rate is None or inst.maturity is None:
        return ZERO
    if on >= inst.maturity:
        return ZERO
    prev, _ = previous_and_next_coupon(inst, on)
    if on <= prev:
        return ZERO
    return face * inst.coupon_rate * year_fraction(prev, on, inst.day_count)


def coupon_amount(inst: Instrument, face: Decimal, payment_date: date) -> Decimal:
    """Coupon paid on ``payment_date`` for ``face`` rupees."""
    if inst.coupon_rate is None:
        return ZERO
    if inst.day_count is DayCount.THIRTY_360:
        return face * inst.coupon_rate / Decimal(inst.coupon_frequency)
    prev, _ = previous_and_next_coupon(inst, payment_date - timedelta(days=1))
    return face * inst.coupon_rate * year_fraction(prev, payment_date, DayCount.ACT_365)


def market_value(inst: Instrument, face: Decimal, clean_price: Decimal, on: date) -> Decimal:
    """Clean value plus accrued interest for coupon bonds; price value for discount paper."""
    value = face * clean_price / HUNDRED
    if inst.asset_class in COUPON_BEARING:
        value += accrued_interest(inst, face, on)
    return value


@dataclass(frozen=True, slots=True)
class YieldRisk:
    ytm: float  # annualised, as a fraction
    macaulay_duration: float  # years
    modified_duration: float  # years


def discount_yield(price: Decimal, on: date, maturity: date) -> float:
    days = (maturity - on).days
    if days <= 0 or price <= 0:
        return 0.0
    return float((HUNDRED - price) / price) * 365.0 / days


def yield_and_duration(inst: Instrument, clean_price: Decimal, on: date) -> YieldRisk | None:
    """Yield to maturity and duration from a clean price (per 100 face)."""
    if inst.maturity is None or on >= inst.maturity:
        return None
    if inst.asset_class in DISCOUNTED:
        y = discount_yield(clean_price, on, inst.maturity)
        t = (inst.maturity - on).days / 365.0
        return YieldRisk(ytm=y, macaulay_duration=t, modified_duration=t / (1 + y * t) if y > -1 else t)
    if inst.asset_class not in COUPON_BEARING or inst.coupon_rate is None:
        return None

    freq = inst.coupon_frequency
    dirty = float(clean_price) + float(accrued_interest(inst, HUNDRED, on))
    prev, nxt = previous_and_next_coupon(inst, on)
    if nxt is None:
        return None
    if inst.day_count is DayCount.THIRTY_360:
        w = days_30_360(on, nxt) / max(1, days_30_360(prev, nxt))
    else:
        w = (nxt - on).days / max(1, (nxt - prev).days)
    flows: list[tuple[float, float]] = []  # (time in coupon periods, cash flow per 100 face)
    k = 0
    for cd in coupon_dates(inst):
        if cd <= on:
            continue
        cf = float(coupon_amount(inst, HUNDRED, cd))
        if cd == inst.maturity:
            cf += 100.0
        flows.append((k + w, cf))
        k += 1

    def price_at(y: float) -> float:
        return sum(cf / (1 + y / freq) ** t for t, cf in flows)

    lo, hi = -0.5, 1.0
    for _ in range(200):  # bisection is robust and plenty fast for a handful of bonds
        mid = (lo + hi) / 2
        if price_at(mid) > dirty:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-10:
            break
    y = (lo + hi) / 2
    pv = price_at(y)
    mac = sum(t / freq * cf / (1 + y / freq) ** t for t, cf in flows) / pv
    return YieldRisk(ytm=y, macaulay_duration=mac, modified_duration=mac / (1 + y / freq))


def price_from_yield(inst: Instrument, ytm: float, on: date) -> Decimal:
    """Clean price per 100 face for a yield (inverse of ``yield_and_duration``), rounded to 4 decimals."""
    if inst.maturity is None or on >= inst.maturity:
        return HUNDRED
    if inst.asset_class in DISCOUNTED:
        days = (inst.maturity - on).days
        return Decimal(f"{100 / (1 + ytm * days / 365):.4f}")
    freq = inst.coupon_frequency
    prev, nxt = previous_and_next_coupon(inst, on)
    if nxt is None:
        return HUNDRED
    if inst.day_count is DayCount.THIRTY_360:
        w = days_30_360(on, nxt) / max(1, days_30_360(prev, nxt))
    else:
        w = (nxt - on).days / max(1, (nxt - prev).days)
    dirty = 0.0
    k = 0
    for cd in coupon_dates(inst):
        if cd <= on:
            continue
        cf = float(coupon_amount(inst, HUNDRED, cd)) + (100.0 if cd == inst.maturity else 0.0)
        dirty += cf / (1 + ytm / freq) ** (k + w)
        k += 1
    clean = dirty - float(accrued_interest(inst, HUNDRED, on))
    return Decimal(f"{clean:.4f}")
