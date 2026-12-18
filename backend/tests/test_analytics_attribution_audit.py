import math
from datetime import date, timedelta

import numpy as np
import pytest

from shadowpf.domain.analytics import compute_metrics, max_drawdown, turnover_ratio
from shadowpf.domain.attribution import DaySegments, drift_weights, link, segment_day
from shadowpf.domain.audit import append, verify_chain
from shadowpf.domain.journal import (
    DecisionOutcome,
    Horizon,
    JournalDraft,
    conviction_is_informative,
    hit_rate_by_conviction,
    validate_draft,
)


# ---------------------------------------------------------------- analytics
def test_max_drawdown():
    assert max_drawdown(np.array([100, 120, 90, 130, 104.0])) == pytest.approx(-0.25)


def test_metrics_against_direct_formulas():
    rng = np.random.default_rng(1)
    n = 260
    m = rng.normal(0.0004, 0.01, n)
    r = m + rng.normal(0.0002, 0.004, n)
    lv = np.concatenate([[100.0], 100 * np.cumprod(1 + r)])
    bv = np.concatenate([[100.0], 100 * np.cumprod(1 + m)])
    dates = [date(2026, 1, 1) + timedelta(days=int(i * 365 / n)) for i in range(n + 1)]
    met = compute_metrics(dates, lv, bv, risk_free=0.065)
    rf = (1.065) ** (1 / 252) - 1
    assert met.volatility == pytest.approx(np.std(r, ddof=1) * math.sqrt(252))
    assert met.sharpe == pytest.approx(np.mean(r - rf) * 252 / (np.std(r, ddof=1) * math.sqrt(252)))
    te = np.std(r - m, ddof=1) * math.sqrt(252)
    assert met.tracking_error == pytest.approx(te)
    assert met.information_ratio == pytest.approx(np.mean(r - m) * 252 / te)
    assert met.beta == pytest.approx(1.0, abs=0.1)
    assert met.excess_ci_low < np.mean(r - m) * 252 < met.excess_ci_high
    assert met.total_return == pytest.approx(lv[-1] / 100 - 1)


def test_turnover():
    assert turnover_ratio(500, 300, 1000, 365) == pytest.approx(0.3)


# ---------------------------------------------------------------- attribution
def test_single_period_brinson_fachler_textbook():
    # Two segments; comparison 50/50 returning 10% and 0% (total 5%).
    # Portfolio 70/30 returning 12% and 1%.
    p = DaySegments({"A": 0.7, "B": 0.3}, {"A": 0.12, "B": 0.01}, 0.7 * 0.12 + 0.3 * 0.01)
    c = DaySegments({"A": 0.5, "B": 0.5}, {"A": 0.10, "B": 0.0}, 0.05)
    res = link([date(2026, 1, 1), date(2026, 1, 2)], [p], [c], [p.holdings_return], [c.holdings_return])
    seg = {s.segment: s for s in res.segments}
    assert seg["A"].allocation == pytest.approx((0.7 - 0.5) * (0.10 - 0.05))
    assert seg["B"].allocation == pytest.approx((0.3 - 0.5) * (0.0 - 0.05))
    assert seg["A"].selection == pytest.approx(0.7 * (0.12 - 0.10))
    assert seg["B"].selection == pytest.approx(0.3 * (0.01 - 0.0))
    assert res.explained == pytest.approx(res.excess)


def test_multi_period_linking_adds_up_exactly(market):
    days = [d for d in market.calendar][:30]
    eq = [i for i, x in market.instruments.items() if x.asset_class.value == "equity"]
    wp = {eq[0]: 0.3, eq[1]: 0.2, eq[2]: 0.2, "IN0020230085": 0.1, "NIFTY-FUT-1": -0.05}
    wb = {eq[0]: 0.2, eq[1]: 0.3, eq[3]: 0.25, eq[4]: 0.15}
    pdays, cdays, pact, cact = [], [], [], []
    for prev, on in zip(days, days[1:]):
        p = segment_day(market, wp, prev, on, 0.065)
        c = segment_day(market, wb, prev, on, 0.065)
        pdays.append(p)
        cdays.append(c)
        pact.append(p.holdings_return - 0.00003)  # costs and fees
        cact.append(c.holdings_return - 0.00002)
        wp = drift_weights(market, wp, prev, on)
        wb = drift_weights(market, wb, prev, on)
    res = link(days, pdays, cdays, pact, cact)
    assert res.explained == pytest.approx(res.excess, abs=1e-12)
    assert res.trading_costs_fees < 0
    buckets = res.by_bucket()
    assert "Domestic equity" in buckets and "Derivatives" in buckets and "Debt" in buckets


# ---------------------------------------------------------------- audit chain
def test_hash_chain_detects_tampering():
    recs = []
    prev = None
    for i in range(5):
        prev = append(prev, {"i": i, "action": "order.placed"})
        recs.append(prev)
    assert verify_chain(recs).ok
    from dataclasses import replace

    tampered = recs[:2] + [replace(recs[2], payload={"i": 2, "action": "order.cancelled"})] + recs[3:]
    v = verify_chain(tampered)
    assert not v.ok and v.first_bad_seq == 3
    deleted = recs[:2] + recs[3:]
    assert not verify_chain(deleted).ok


# ---------------------------------------------------------------- journal
def test_journal_validation():
    good = JournalDraft(
        "Bank credit growth re-accelerating; valuation at 10-year low vs peers.",
        4,
        Horizon.Y1_TO_3,
        "NIM falls below 3.2% for two quarters",
    )
    assert validate_draft(good, needs_override=False) == []
    assert validate_draft(good, needs_override=True)  # override reason missing
    bad = JournalDraft("cheap", 7, Horizon.UNDER_3M, "")
    assert len(validate_draft(bad, needs_override=False)) == 3


def test_conviction_analytics():
    outs = [DecisionOutcome(c, ex, None) for c, ex in [(1, -0.02), (2, 0.0), (3, 0.01), (4, 0.03), (5, 0.06)]]
    assert conviction_is_informative(outs) == pytest.approx(1.0)
    hr = hit_rate_by_conviction(outs)
    assert hr[5]["hit_rate"] == 1.0 and hr[1]["hit_rate"] == 0.0
