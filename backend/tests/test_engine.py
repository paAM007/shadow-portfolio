import pytest
from conftest import START

from shadowpf.domain.costs import Side
from shadowpf.domain.engine import check_order, run_day
from shadowpf.domain.flows import RealFundDay
from shadowpf.domain.instruments import DerivativePurpose
from shadowpf.domain.money import CRORE, D
from shadowpf.domain.orders import Order, OrderStatus
from shadowpf.domain.portfolio import PortfolioState, SettlementKind
from shadowpf.domain.rules import Status
from shadowpf.domain.valuation import value_portfolio

ALPHA = "INE001A01036"
DELTA = "INE004A01022"


def run(config, market, state, days, orders=(), flows=None):
    results = []
    s = state
    cal = [d for d in market.calendar if d > state.as_of][:days]
    for d in cal:
        r = run_day(config, s, market, d, list(orders), (flows or {}).get(d))
        results.append(r)
        s = r.state
    return results


def test_inception_matches_real_nav_and_aum(state, market):
    val = value_portfolio(state, market, START)
    assert val.net_assets == D(100) * CRORE
    assert state.plans["direct"].nav == D("64.0500")
    assert state.plans["regular"].nav == D("58.9100")
    assert state.plan_net_assets == val.net_assets
    assert state.plans["direct"].net_assets == val.net_assets * D("0.55")


def test_quiet_day_moves_nav_only_by_market_and_ter(config, state, market):
    r = run(config, market, state, 1)[0]
    d1 = r.state.as_of
    days = (d1 - START).days
    pool_return = (r.valuation.net_assets + r.expense_accrued) / D(100 * CRORE) - 1
    # direct NAV = start NAV x (1 + pool return - its TER for the period), within rounding
    expected_direct = D("64.05") * (1 + pool_return) * (1 - D("0.0068") * days / 365)
    assert r.navs["direct"] == pytest.approx(expected_direct, abs=D("0.0002"))
    expected_regular = D("58.91") * (1 + pool_return) * (1 - D("0.0162") * days / 365)
    assert r.navs["regular"] == pytest.approx(expected_regular, abs=D("0.0002"))
    assert r.state.plans["direct"].units == state.plans["direct"].units


def test_regular_plan_lags_direct_by_ter_difference(config, state, market):
    rs = run(config, market, state, 40)
    first, last = rs[0], rs[-1]
    rd = last.navs["direct"] / D("64.05")
    rr = last.navs["regular"] / D("58.91")
    days = (last.state.as_of - START).days
    assert rd - rr == pytest.approx((D("0.0162") - D("0.0068")) * days / 365 * rd, rel=D("0.02"))
    assert first.state.plan_net_assets == pytest.approx(first.valuation.net_assets, abs=D("0.01"))


def test_flows_do_not_change_nav_but_change_units(config, state, market):
    d1 = market.next_trading_day(START)
    flow = {
        d1: RealFundDay(
            on=d1, aum=D(26_000) * CRORE, sip=D(40) * CRORE, redemptions=D(52) * CRORE, exit_load_share=D("0.2")
        )
    }
    with_flows = run(config, market, state, 1, flows=flow)[0]
    without = run(config, market, state, 1)[0]
    assert with_flows.navs == without.navs
    # scaled to a ₹100 Cr shadow of a ₹26,000 Cr fund
    k = with_flows.state.plan_net_assets  # after flows
    assert with_flows.plan_flows[0].subscriptions > 0
    net_units = sum(f.units_issued - f.units_redeemed for f in with_flows.plan_flows)
    assert with_flows.state.total_units == state.total_units + net_units
    assert k < without.state.plan_net_assets  # net outflow


def test_redemptions_paid_on_t_plus_2_and_exit_load_retained(config, state, market):
    d1 = market.next_trading_day(START)
    flow = {d1: RealFundDay(on=d1, aum=D(100) * CRORE, redemptions=D(10) * CRORE, exit_load_share=D(1))}
    rs = run(config, market, state, 3, flows=flow)
    payable = [s for s in rs[0].state.settlements if s.kind is SettlementKind.REDEMPTION]
    assert len(payable) == 2  # one per plan
    assert all(s.due == market.next_trading_day(d1, 2) for s in payable)
    total = -sum(s.amount for s in payable)
    gross = sum(f.redemptions for f in rs[0].plan_flows)
    assert total == pytest.approx(gross * D("0.99"), abs=D("0.02"))  # 1% exit load stays in the scheme
    assert rs[0].state.counters.exit_loads == pytest.approx(gross * D("0.01"), abs=D("0.02"))
    # percent-of-AUM mirroring: a 10% redemption at the real fund is a 10% redemption here
    pre_flow = rs[0].state.plan_net_assets + gross * D("0.99")
    assert gross == pytest.approx(pre_flow * D("0.1"), abs=D("0.05"))
    assert not [s for s in rs[2].state.settlements if s.kind is SettlementKind.REDEMPTION]


def test_order_fills_at_next_close_with_impact_and_costs(config, state, market):
    d1 = market.next_trading_day(START)
    o = Order(id="O1", instrument_id=ALPHA, side=Side.BUY, trade_date=d1, quantity=D(1000), journal_id="J-1")
    r = run(config, market, state, 1, orders=[o])[0]
    assert len(r.fills) == 1
    f = r.fills[0]
    close = market.bar(ALPHA, d1).close
    assert f.reference_price == close
    assert f.price > close  # buyer pays impact
    assert f.costs.stt == (f.gross_value * D("0.001")).quantize(D("0.01"))
    assert o.status is OrderStatus.FILLED
    pay = [s for s in r.state.settlements if s.kind is SettlementKind.PURCHASE]
    assert pay[0].due == market.next_trading_day(d1)  # T+1
    assert "J-1" in r.state.positions[ALPHA].journal_ids


def test_volume_cap_spreads_fill_over_sessions(config, state, market):
    d1 = market.next_trading_day(START)
    o = Order(id="O2", instrument_id=DELTA, side=Side.BUY, trade_date=d1, quantity=D(25_000), valid_sessions=5)
    rs = run(config, market, state, 3, orders=[o])
    fills = [f for r in rs for f in r.fills]
    assert [f.quantity for f in fills] == [D(10_000), D(10_000), D(5_000)]  # 20% of 50,000 a day
    assert fills[0].capped_by_volume and not fills[2].capped_by_volume
    assert o.status is OrderStatus.FILLED


def test_unfilled_order_expires(config, state, market):
    d1 = market.next_trading_day(START)
    o = Order(id="O3", instrument_id=DELTA, side=Side.BUY, trade_date=d1, quantity=D(100_000), valid_sessions=2)
    run(config, market, state, 3, orders=[o])
    assert o.status is OrderStatus.EXPIRED
    assert o.filled_quantity == D(20_000)


def test_cannot_sell_more_than_held(config, state, market):
    d1 = market.next_trading_day(START)
    held = state.quantity(ALPHA)
    o = Order(id="O4", instrument_id=ALPHA, side=Side.SELL, trade_date=d1, quantity=held + 500)
    chk = check_order(config, state, market, o, START)
    assert chk.blocked and any("cannot sell" in p for p in chk.problems)
    r = run(config, market, state, 1, orders=[o])[0]
    assert r.state.quantity(ALPHA) == 0  # filled only what was held


def test_single_company_limit_blocks_order(config, state, market):
    # holding is ~6%; buying another ₹5 Cr takes it to ~11%
    o = Order(id="O5", instrument_id=ALPHA, side=Side.BUY, trade_date=START, amount=D(5) * CRORE)
    chk = check_order(config, state, market, o, START)
    sc = next(c for c in chk.checks if c.after.rule.id == "single-company")
    assert sc.after.status is Status.BREACH and sc.blocks
    assert chk.blocked


def test_house_sector_limit_needs_override_not_block(config, state, market):
    # Financials hold ~12%; ₹4 Cr of Gamma Finance keeps it under 10% per stock but takes Financials over 25%? no:
    # buy ₹3.5 Cr of each financials stock -> each ~9.5%, sector ~19% -> still ok; so use a lower house limit
    from dataclasses import replace

    from shadowpf.domain.rules import RulePack

    pack = config.rule_pack
    rules = tuple(replace(r, limit=D("0.15")) if r.id == "sector-house" else r for r in pack.rules)
    cfg = replace(config, rule_pack=RulePack(pack.id, pack.name, pack.version, rules))
    o = Order(id="O6", instrument_id="INE003A01024", side=Side.BUY, trade_date=START, amount=D("3.5") * CRORE)
    chk = check_order(cfg, state, market, o, START)
    sec = next(c for c in chk.checks if c.after.rule.id == "sector-house")
    assert sec.needs_override and not sec.blocks
    assert not chk.blocked


def test_order_that_reduces_a_breach_is_allowed(config, state, market):
    s = state.copy()
    s.positions[ALPHA].quantity *= 2  # ~12%: an existing (passive) breach
    s.cash -= s.positions[ALPHA].cost
    o = Order(id="O7", instrument_id=ALPHA, side=Side.SELL, trade_date=START, quantity=D(5000))
    chk = check_order(config, s, market, o, START)
    sc = next(c for c in chk.checks if c.after.rule.id == "single-company")
    assert sc.before.status is Status.BREACH and sc.after.status is Status.BREACH
    assert not sc.blocks  # it improves the breach


def test_passive_breach_does_not_block_unrelated_trades(config, state, market):
    s = state.copy()
    s.positions[ALPHA].quantity *= 2  # ~12%: an existing (passive) breach
    s.cash -= s.positions[ALPHA].cost
    # Buying another stock with cash only moves net assets by its costs: not a worsening of ALPHA's breach.
    other = Order(id="O7b", instrument_id=DELTA, side=Side.BUY, trade_date=START, amount=D(1) * CRORE)
    chk = check_order(config, s, market, other, START)
    sc = next(c for c in chk.checks if c.after.rule.id == "single-company")
    assert sc.after.status is Status.BREACH and not sc.blocks
    # Selling another stock to meet redemptions is fine too.
    sell = Order(id="O7c", instrument_id=DELTA, side=Side.SELL, trade_date=START, quantity=D(1000))
    assert not check_order(config, s, market, sell, START).blocked
    # Adding to the breached issuer, however small, is blocked.
    add = Order(id="O7d", instrument_id=ALPHA, side=Side.BUY, trade_date=START, amount=D(100_000))
    chk = check_order(config, s, market, add, START)
    assert next(c for c in chk.checks if c.after.rule.id == "single-company").blocks


def test_not_enough_cash_is_rejected(config, state, market):
    o = Order(id="O8", instrument_id="IN0020230085", side=Side.BUY, trade_date=START, amount=D(40) * CRORE)
    chk = check_order(config, state, market, o, START)
    assert any("Not enough cash" in p for p in chk.problems)


def test_naked_short_futures_rejected_hedge_allowed(config, state, market):
    naked = Order(id="O9", instrument_id="NIFTY-FUT-1", side=Side.SELL, trade_date=START, quantity=D(75))
    assert check_order(config, state, market, naked, START).problems
    hedge = Order(
        id="O10",
        instrument_id="NIFTY-FUT-1",
        side=Side.SELL,
        trade_date=START,
        quantity=D(750),
        purpose=DerivativePurpose.HEDGE,
    )
    chk = check_order(config, state, market, hedge, START)
    assert not chk.blocked
    ge = next(c for c in chk.checks if c.after.rule.id == "gross-exposure")
    assert ge.after.value == pytest.approx(ge.before.value, abs=D("0.0001"))  # hedges add no gross exposure
    cover = next(c for c in chk.checks if c.after.rule.id == "hedge-cover")
    assert D(0) < cover.after.value < D(1)


def test_futures_daily_mtm_moves_cash(config, state, market):
    d1 = market.next_trading_day(START)
    hedge = Order(
        id="O11",
        instrument_id="NIFTY-FUT-1",
        side=Side.SELL,
        trade_date=d1,
        quantity=D(750),
        purpose=DerivativePurpose.HEDGE,
    )
    rs = run(config, market, state, 3, orders=[hedge])
    f = rs[0].fills[0]
    d2, d3 = rs[1].state.as_of, rs[2].state.as_of
    p2, p3 = market.price("NIFTY-FUT-1", d2), market.price("NIFTY-FUT-1", d3)
    pos = rs[2].state.positions["NIFTY-FUT-1"]
    assert pos.quantity == D(-750) and pos.purpose is DerivativePurpose.HEDGE
    assert pos.mtm_price == p3
    cash_move = rs[2].state.cash - rs[1].state.cash
    assert cash_move == pytest.approx(D(-750) * (p3 - p2), abs=D("0.01"))
    assert f.price < f.reference_price  # seller pays impact


def test_covered_call_limits(config, state, market):
    held = state.quantity(ALPHA)  # ~40,000 shares
    ok_qty = (held * D("0.25") / 500).to_integral_value() * 500
    ok = Order(
        id="O12",
        instrument_id="BANKA-C1600",
        side=Side.SELL,
        trade_date=START,
        quantity=ok_qty,
        purpose=DerivativePurpose.COVERED_CALL,
    )
    chk = check_order(config, state, market, ok, START)
    assert not chk.blocked, [c.after for c in chk.checks if c.blocks] + chk.problems
    too_many = Order(
        id="O13",
        instrument_id="BANKA-C1600",
        side=Side.SELL,
        trade_date=START,
        quantity=ok_qty * 2,
        purpose=DerivativePurpose.COVERED_CALL,
    )
    chk2 = check_order(config, state, market, too_many, START)
    assert any(c.blocks and c.after.rule.id == "covered-call-stock" for c in chk2.checks)
    naked_put = Order(id="O14", instrument_id="BANKA-C1600", side=Side.SELL, trade_date=START, quantity=D(500))
    assert check_order(config, state, market, naked_put, START).problems


def test_bond_purchase_pays_accrued_and_receives_coupon(config, state, market):
    d1 = market.next_trading_day(START)
    o = Order(id="O15", instrument_id="IN0020230085", side=Side.BUY, trade_date=d1, quantity=D(1_000_000))
    rs = run(config, market, state, 35, orders=[o])
    f = rs[0].fills[0]
    assert f.accrued_interest > 0
    coupon = [e for r in rs for e in r.events if e.kind == "coupon"]
    assert len(coupon) == 1 and coupon[0].amount == D("35900.00")  # 1,000,000 x 7.18% / 2 on 14 Feb


def test_t_bill_redeems_at_face(config, state, market):
    d1 = market.next_trading_day(START)
    o = Order(id="O16", instrument_id="IN002025X999", side=Side.BUY, trade_date=d1, quantity=D(10_000_000))
    rs = run(config, market, state, 35, orders=[o])
    mat = [e for r in rs for e in r.events if e.kind == "maturity"]
    assert len(mat) == 1 and mat[0].amount == D(10_000_000)
    assert "IN002025X999" not in rs[-1].state.positions


def test_treps_accrues_interest(config, state, market):
    d1 = market.next_trading_day(START)
    o = Order(id="O17", instrument_id="TREPS", side=Side.BUY, trade_date=d1, amount=D(1) * CRORE)
    rs = run(config, market, state, 6, orders=[o])
    principal = rs[-1].state.positions["TREPS"].quantity
    days = (rs[-1].state.as_of - d1).days
    assert principal == pytest.approx(D(1) * CRORE * (1 + D("0.064") * days / 365), rel=D("0.0001"))


def test_expenses_paid_monthly(config, state, market):
    rs = run(config, market, state, 25)
    feb = next(r for r in rs if r.state.as_of.month == 2)
    paid = [e for e in feb.events if e.kind == "expenses_paid"]
    assert len(paid) == 1
    jan_last = [r for r in rs if r.state.as_of.month == 1][-1]
    assert -paid[0].amount == jan_last.state.accrued_expenses.quantize(D("0.01"))


def test_state_json_round_trip(config, state, market):
    d1 = market.next_trading_day(START)
    o = Order(id="O18", instrument_id="IN0020230085", side=Side.BUY, trade_date=d1, quantity=D(1_000_000))
    r = run(config, market, state, 1, orders=[o])[0]
    again = PortfolioState.from_json(r.state.to_json())
    assert again == r.state


def test_plan_net_assets_always_reconcile_to_pool(config, state, market):
    import random

    rnd = random.Random(42)
    s = state
    orders = []
    for i, d in enumerate([d for d in market.calendar if d > START][:45]):
        if i % 3 == 0:
            iid = rnd.choice([k for k in s.positions])
            orders.append(
                Order(
                    id=f"R{i}",
                    instrument_id=iid,
                    side=rnd.choice([Side.BUY, Side.SELL]),
                    trade_date=d,
                    amount=D(rnd.randint(1, 20)) * D(100_000),
                )
            )
        flow = RealFundDay(
            on=d,
            aum=D(26_000) * CRORE,
            sip=D(rnd.randint(20, 60)) * CRORE,
            redemptions=D(rnd.randint(10, 80)) * CRORE,
            exit_load_share=D("0.1"),
        )
        r = run_day(config, s, market, d, orders, flow)
        assert r.state.plan_net_assets == pytest.approx(r.valuation.net_assets, abs=D("0.000001"))
        for p in r.state.plans.values():
            assert p.units > 0
        s = r.state


def test_cash_sweep_keeps_buffer_and_lends_rest_in_treps(config, state, market):
    from dataclasses import replace

    cfg = replace(config, cash_sweep=True)
    d1 = market.next_trading_day(START)
    o = Order(id="S1", instrument_id=ALPHA, side=Side.BUY, trade_date=d1, quantity=D(1000))
    rs = run(cfg, market, state, 3, orders=[o])
    r0 = rs[0]
    payable_tomorrow = -sum(x.amount for x in r0.state.settlements if x.amount < 0)
    assert r0.state.cash == pytest.approx(payable_tomorrow + r0.state.plan_net_assets * D("0.0025"), abs=D(1))
    assert r0.state.positions["TREPS"].quantity > D(20) * CRORE
    # after settlement the bank balance is back to the buffer and the NAV is unaffected by the sweep
    assert rs[1].state.cash == pytest.approx(rs[1].state.plan_net_assets * D("0.0025"), abs=D(1))
    plain = run(
        config,
        market,
        state,
        1,
        orders=[Order(id="S1", instrument_id=ALPHA, side=Side.BUY, trade_date=d1, quantity=D(1000))],
    )[0]
    assert plain.navs == r0.navs


def test_sell_by_amount_cannot_exceed_holding(config, state, market):
    held = state.quantity(ALPHA)
    price = market.last_bar(ALPHA, START)[1].close
    o = Order(id="O9", instrument_id=ALPHA, side=Side.SELL, trade_date=START, amount=held * price * 3)
    chk = check_order(config, state, market, o, START)
    assert chk.blocked and any("cannot sell" in p for p in chk.problems)
    # the impact shows the most that could be sold, never a negative weight
    assert all(line.after >= 0 for line in chk.impact)


def test_shares_in_open_sell_orders_are_not_sold_twice(config, state, market):
    held = state.quantity(ALPHA)
    o = Order(id="O10", instrument_id=ALPHA, side=Side.SELL, trade_date=START, quantity=held / 2 + 100)
    assert not check_order(config, state, market, o, START).blocked
    chk = check_order(config, state, market, o, START, committed_sell=held / 2)
    assert chk.blocked and any("open sell orders" in p for p in chk.problems)


def test_reserved_cash_counts_in_the_cash_check_not_the_weights(config, state, market):
    o = Order(id="O11", instrument_id=DELTA, side=Side.BUY, trade_date=START, amount=D(1) * CRORE)
    free = check_order(config, state, market, o, START)
    tight = check_order(config, state, market, o, START, reserved_cash=state.cash * 2)
    assert not any("Not enough cash" in p for p in free.problems)
    assert any("Not enough cash" in p for p in tight.problems)
    assert free.impact[0].before == tight.impact[0].before
