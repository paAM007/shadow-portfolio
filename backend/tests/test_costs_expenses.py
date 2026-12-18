from decimal import Decimal

import pytest

from shadowpf.domain.costs import CostSchedule, CostSegment, Side
from shadowpf.domain.expenses import accrual_days, daily_expense, max_base_expense_ratio
from shadowpf.domain.instruments import AssetClass, Instrument
from shadowpf.domain.money import CRORE, D

EQ = Instrument("E", "E", "E", AssetClass.EQUITY)
FUT = Instrument("F", "F", "F", AssetClass.INDEX_FUTURE)
GS = Instrument("G", "G", "G", AssetClass.GSEC)


def test_equity_delivery_buy_charges_one_crore():
    c = CostSchedule().charges(EQ, Side.BUY, CRORE)
    assert c.brokerage == D("3000.00")  # 3 bps
    assert c.stt == D("10000.00")  # 0.1%
    assert c.exchange == D("297.00")
    assert c.sebi_fee == D("10.00")
    assert c.stamp_duty == D("1500.00")  # 0.015% on buys only
    assert c.gst == D("595.26")  # 18% of (3000 + 297 + 10)
    assert c.total == D("15402.26")


def test_equity_sell_has_no_stamp_duty():
    c = CostSchedule().charges(EQ, Side.SELL, CRORE)
    assert c.stamp_duty == 0
    assert c.stt == D("10000.00")


def test_futures_stt_only_on_sell():
    s = CostSchedule()
    assert s.charges(FUT, Side.BUY, CRORE).stt == 0
    assert s.charges(FUT, Side.SELL, CRORE).stt == D("5000.00")


def test_debt_has_no_stt():
    assert CostSchedule().charges(GS, Side.BUY, CRORE).stt == 0


def test_overrides_from_config():
    s = CostSchedule.from_mapping({"equity_delivery": {"brokerage": "0.0002"}})
    assert s.rates[CostSegment.EQUITY_DELIVERY].brokerage == D("0.0002")
    assert s.charges(EQ, Side.BUY, CRORE).brokerage == D("2000.00")


def test_ber_first_slab():
    assert max_base_expense_ratio(D(400) * CRORE) == D("0.021")


def test_ber_blended_across_slabs():
    # 500 @ 2.10% + 250 @ 1.90% + 250 @ 1.60% on ₹1,000 Cr
    expected = (D(500) * D("0.021") + D(250) * D("0.019") + D(250) * D("0.016")) / D(1000)
    assert max_base_expense_ratio(D(1000) * CRORE) == expected


def test_ber_very_large_scheme_tends_to_floor():
    r = max_base_expense_ratio(D(200_000) * CRORE)
    assert D("0.0095") < r < D("0.0110")


def test_ber_slab_boundaries_after_ten_thousand_crore():
    # at ₹10,000 Cr the slabs used are 500+250+1250+3000+5000 exactly
    expected = (
        D(500) * D("0.021") + D(250) * D("0.019") + D(1250) * D("0.016") + D(3000) * D("0.015") + D(5000) * D("0.014")
    ) / D(10000)
    assert max_base_expense_ratio(D(10000) * CRORE) == expected


def test_accrual_days_covers_weekends():
    from datetime import date

    assert accrual_days(date(2026, 1, 9), date(2026, 1, 12)) == 3  # Friday -> Monday
    assert accrual_days(None, date(2026, 1, 12)) == 1


def test_daily_expense():
    assert daily_expense(D(365) * CRORE, D("0.01"), 1) == D("0.01") * CRORE
    assert daily_expense(D(100), D("0.0068"), 3) == pytest.approx(Decimal("0.0055890"), abs=Decimal("1e-7"))
