from datetime import date

import pytest
from conftest import START

from shadowpf.domain.instruments import AssetClass, DerivativePurpose, Instrument, rating_band
from shadowpf.domain.liquidity import LiquidityParams, amfi_stress_test, liquid_assets, settlement_ladder
from shadowpf.domain.market import Bar
from shadowpf.domain.money import CRORE, D
from shadowpf.domain.portfolio import Position, Settlement, SettlementKind
from shadowpf.domain.rules import EvalContext, RulePack, RuleResult, RuleSpec, Status, registered_rule_types
from shadowpf.domain.valuation import value_portfolio


def results(config, state, market):
    val = value_portfolio(state, market, START)
    ctx = EvalContext(val, market, config.liquidity, config.amc)
    return {r.rule.id: r for r in config.rule_pack.evaluate(ctx)}, val


def test_baseline_portfolio_is_compliant_except_house_liquidity(config, state, market):
    res, _ = results(config, state, market)
    breached = {k for k, r in res.items() if r.status is Status.BREACH}
    assert breached == set(), {k: res[k].value for k in breached}
    assert res["equity-min"].value == pytest.approx(D("0.72"), abs=D("0.001"))
    assert res["single-company"].value == pytest.approx(D("0.06"), abs=D("0.001"))
    assert res["sector-house"].subject == "Financials"


def test_every_rule_type_in_pack_is_registered(config):
    types = {r.type for r in config.rule_pack.rules}
    assert types <= set(registered_rule_types())


def test_status_bands():
    spec = RuleSpec(
        "x",
        "sector",
        "x",
        D("0.25"),
        direction=__import__("shadowpf.domain.rules", fromlist=["Direction"]).Direction.MAX,
    )
    assert RuleResult(spec, D("0.20")).status is Status.OK
    assert RuleResult(spec, D("0.22")).status is Status.WARN  # within 15% of the limit
    assert RuleResult(spec, D("0.2501")).status is Status.BREACH
    assert RuleResult(spec, D("0.20")).headroom == D("0.05")


def test_min_direction():
    from shadowpf.domain.rules import Direction

    spec = RuleSpec("m", "liquid_assets", "m", D("0.03"), direction=Direction.MIN)
    assert RuleResult(spec, D("0.02")).status is Status.BREACH
    assert RuleResult(spec, D("0.034")).status is Status.WARN
    assert RuleResult(spec, D("0.05")).status is Status.OK


def test_pack_rejects_unknown_type_and_duplicates():
    with pytest.raises(ValueError, match="unknown rule types"):
        RulePack.from_mapping(
            {"id": "p", "name": "p", "version": "1", "rules": [{"id": "a", "type": "nope", "name": "a", "limit": 1}]}
        )
    with pytest.raises(ValueError, match="duplicate"):
        RulePack.from_mapping(
            {
                "id": "p",
                "name": "p",
                "version": "1",
                "rules": [
                    {"id": "a", "type": "sector", "name": "a", "limit": 1},
                    {"id": "a", "type": "sector", "name": "a", "limit": 1},
                ],
            }
        )


def _add(state, market, inst, qty, price):
    market.add_instrument(inst)
    market.add_bar(inst.id, START, Bar(close=D(price), volume=D(1_000_000)))
    value = D(qty) * D(price) / (100 if inst.is_fixed_income else 1)
    state.positions[inst.id] = Position(inst.id, D(qty), value, START)
    state.cash -= value


def test_debt_issuer_rating_group_and_sector_limits(config, state, market):
    for i, (issuer, rating) in enumerate([("NBFC One", "AA"), ("NBFC One", "AA")]):
        _add(
            state,
            market,
            Instrument(
                f"B{i}",
                f"B{i}",
                f"Bond {i}",
                AssetClass.CORPORATE_BOND,
                issuer=issuer,
                group="Group Z",
                sector="NBFC",
                rating=rating,
                maturity=date(2030, 1, 1),
            ),
            D(4_500_000) * 10,
            "100",
        )
    res, _ = results(config, state, market)
    assert res["debt-issuer-aa"].value == pytest.approx(D("0.09"), abs=D("0.0001"))
    assert res["debt-issuer-aa"].status is Status.BREACH  # 8% limit for AA
    assert res["debt-group"].subject == "Group Z" and res["debt-group"].status is Status.WARN
    assert res["debt-issuer-aaa"].value == 0


def test_unrated_and_invit_limits(config, state, market):
    _add(
        state,
        market,
        Instrument("U1", "U1", "Unrated NCD", AssetClass.CORPORATE_BOND, issuer="X", maturity=date(2029, 1, 1)),
        D(6) * CRORE,
        "100",
    )
    _add(state, market, Instrument("I1", "I1", "Road InvIT", AssetClass.INVIT, issuer="Road InvIT"), 600_000, "100")
    res, _ = results(config, state, market)
    assert res["unrated-debt"].status is Status.BREACH
    assert res["invit-issuer"].status is Status.BREACH  # 6% > 5%
    assert res["invit-total"].status is Status.OK


def test_overseas_headroom(config, state, market):
    _add(state, market, Instrument("US1", "US1", "US Co", AssetClass.OVERSEAS_EQUITY, currency="USD"), 30_000, "180")
    market.fx["USD"][START] = D("88.50")
    state.positions["US1"].cost = D(30_000) * D(180) * D("88.50")
    res, _ = results(config, state, market)
    used = D(30_000) * D(180) * D("88.50")
    assert res["overseas-headroom"].value == pytest.approx(used / (D(50) * CRORE))
    assert res["equity-min"].value > D("0.72")  # overseas equity counts as equity


def test_long_index_futures_add_gross_exposure(config, state, market):
    state.positions["NIFTY-FUT-1"] = Position(
        "NIFTY-FUT-1",
        D(75 * 200),
        D(0),
        START,
        purpose=DerivativePurpose.EXPOSURE,
        mtm_price=market.price("NIFTY-FUT-1", START),
    )
    res, _ = results(config, state, market)
    notional = D(75 * 200) * market.price("NIFTY-FUT-1", START)
    assert res["gross-exposure"].value == pytest.approx(D("0.72") + notional / (D(100) * CRORE), abs=D("0.001"))


def test_liquidity_measures(config, state, market):
    _, val = results(config, state, market)
    assert liquid_assets(val) == state.cash
    state.settlements.append(Settlement(market.next_trading_day(START, 2), D(-2) * CRORE, SettlementKind.REDEMPTION))
    val2 = value_portfolio(state, market, START)
    assert liquid_assets(val2) == state.cash - D(2) * CRORE
    ladder = settlement_ladder(state, val2, market, days=4)
    assert ladder[2].unit_flows == D(-2) * CRORE
    assert ladder[-1].closing == state.cash - D(2) * CRORE


def test_amfi_stress_test_excludes_least_liquid_tail(config, state, market):
    _, val = results(config, state, market)
    st = amfi_stress_test(val, market, LiquidityParams())
    assert st.days_50 == st.days_25 * 2
    assert D("0") < st.excluded_weight <= D("0.20")


def test_rating_bands():
    assert rating_band("AAA") == "AAA"
    assert rating_band("A1+") == "AAA"
    assert rating_band("AA-") == "AA"
    assert rating_band("A+(CE)") == "A_AND_BELOW"
    assert rating_band("SOV") == "SOV"
    assert rating_band(None) == "UNRATED"
