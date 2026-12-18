from datetime import date
from decimal import Decimal

import pytest

from shadowpf.domain.fixed_income import (
    accrued_interest,
    coupon_amount,
    coupon_dates,
    days_30_360,
    discount_yield,
    market_value,
    yield_and_duration,
)
from shadowpf.domain.instruments import AssetClass, DayCount, Instrument
from shadowpf.domain.money import D

GSEC = Instrument(
    "IN0020230085",
    "GS2033",
    "7.18% GOI 2033",
    AssetClass.GSEC,
    rating="SOV",
    coupon_rate=D("0.0718"),
    coupon_frequency=2,
    day_count=DayCount.THIRTY_360,
    issue_date=date(2023, 8, 14),
    maturity=date(2033, 8, 14),
)
CORP = Instrument(
    "X",
    "PFC",
    "7.55% PFC 2031",
    AssetClass.CORPORATE_BOND,
    rating="AAA",
    coupon_rate=D("0.0755"),
    coupon_frequency=1,
    day_count=DayCount.ACT_365,
    issue_date=date(2021, 7, 15),
    maturity=date(2031, 7, 15),
)


def test_coupon_schedule_rolls_back_from_maturity():
    ds = coupon_dates(GSEC)
    assert ds[0] == date(2024, 2, 14)
    assert ds[-1] == date(2033, 8, 14)
    assert len(ds) == 20  # ten years of semi-annual coupons


def test_30_360_day_count():
    assert days_30_360(date(2025, 8, 14), date(2026, 1, 5)) == 141
    assert days_30_360(date(2026, 1, 31), date(2026, 2, 28)) == 28


def test_gsec_accrued_interest_matches_hand_calculation():
    # 100 x 7.18% x 141/360
    got = accrued_interest(GSEC, D(100), date(2026, 1, 5))
    assert got == D(100) * D("0.0718") * D(141) / D(360)
    assert round(got, 6) == Decimal("2.812167")


def test_no_accrual_on_coupon_date():
    assert accrued_interest(GSEC, D(100), date(2026, 2, 14)) == 0


def test_corporate_bond_act_365():
    # from 15 Jul 2025 to 5 Jan 2026 is 174 days
    got = accrued_interest(CORP, D(1_000_000), date(2026, 1, 5))
    assert got == D(1_000_000) * D("0.0755") * D(174) / D(365)


def test_coupon_amounts():
    assert coupon_amount(GSEC, D(10_000), date(2026, 2, 14)) == D(359)
    # ACT/365 annual coupon over a 365-day year is the full coupon
    assert coupon_amount(CORP, D(100), date(2026, 7, 15)) == D("7.55")


def test_market_value_is_clean_plus_accrued():
    on = date(2026, 1, 5)
    mv = market_value(GSEC, D(1_000_000), D("102.40"), on)
    assert mv == D(1_024_000) + accrued_interest(GSEC, D(1_000_000), on)


def test_yield_of_par_bond_on_coupon_date_equals_coupon():
    yr = yield_and_duration(GSEC, D(100), date(2026, 2, 14))
    assert yr is not None
    assert yr.ytm == pytest.approx(0.0718, abs=1e-6)
    assert 0 < yr.modified_duration < yr.macaulay_duration < 7.6


def test_yield_moves_inversely_with_price():
    on = date(2026, 1, 5)
    hi = yield_and_duration(GSEC, D(98), on)
    lo = yield_and_duration(GSEC, D(104), on)
    assert hi and lo and hi.ytm > lo.ytm


def test_discount_yield_t_bill():
    # 91-day bill at 98.40 -> (1.6 / 98.4) * 365 / 91
    y = discount_yield(D("98.40"), date(2026, 1, 1), date(2026, 4, 2))
    assert y == pytest.approx(1.6 / 98.4 * 365 / 91)
