"""Simulate the 'real' Demo Flexi Cap Fund on the synthetic market.

The real fund in the sample is itself produced by the platform's engine: a disciplined, mostly
buy-and-hold manager who invests inflows across the book and trims to meet redemptions. Its
published NAVs, daily AUM and flows and month-end holdings are exactly what an AMC would upload.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal

import numpy as np

from shadowpf.domain.costs import Side
from shadowpf.domain.engine import SchemeConfig, inception_state, run_day
from shadowpf.domain.flows import FlowMode, RealFundDay
from shadowpf.domain.instruments import AssetClass
from shadowpf.domain.money import CRORE, ZERO, D
from shadowpf.domain.orders import Order
from shadowpf.domain.portfolio import PortfolioState
from shadowpf.domain.valuation import value_portfolio

from .market import SampleMarket

START_AUM = D(25_300) * CRORE
START_NAVS = {"direct": D("57.4120"), "regular": D("53.0650")}
PLAN_SPLIT = {"direct": D("0.55"), "regular": D("0.45")}


@dataclass
class RealFundRun:
    days: list[RealFundDay] = field(default_factory=list)
    disclosures: dict[date, dict[str, Decimal]] = field(default_factory=dict)
    final_state: PortfolioState | None = None


def target_book(sm: SampleMarket, on: date) -> dict[str, float]:
    """Weights the real manager holds: 58 stocks, a little overseas, the rest in money market and cash."""
    m = sm.market
    picks = sm.large[:30] + sm.mid[:18] + sm.small[:10]
    raw = {i: math.sqrt(sm.shares_outstanding[i] * float(m.price(i, on) or 0)) for i in picks}
    tot = sum(raw.values())
    w = {i: 0.921 * v / tot for i, v in raw.items()}
    w[sm.overseas[0]] = 0.008
    w[sm.overseas[2]] = 0.006
    tb = next(t for t in sm.tbills if m.price(t, on) is not None and (m.instruments[t].maturity - on).days > 60)
    w[tb] = 0.014
    return w


def simulate(sm: SampleMarket, config: SchemeConfig, start: date, end: date, seed: int = 11) -> RealFundRun:
    rng = np.random.default_rng(seed)
    m = sm.market
    cfg = replace(config, flows=replace(config.flows, mode=FlowMode.ABSOLUTE))
    weights = target_book(sm, start)
    holdings: dict[str, Decimal] = {}
    for iid, w in weights.items():
        inst = m.instruments[iid]
        px = m.price(iid, start)
        fx = m.fx_rate(inst.currency, start)
        unit = px / 100 if inst.is_fixed_income else px * fx
        holdings[iid] = (START_AUM * D(repr(w)) / unit).to_integral_value()
    state = inception_state(cfg, m, start, START_AUM, PLAN_SPLIT, START_NAVS, holdings)
    run = RealFundRun()
    run.disclosures[start] = {k: p.quantity for k, p in state.positions.items() if k != cfg.treps_id}
    days = [d for d in m.calendar if start < d <= end]
    monthly_sip = 380.0  # ₹ crore a month
    orders: list[Order] = []
    oid = 0
    for i, d in enumerate(days):
        sip_days = [x for x in days if x.year == d.year and x.month == d.month][:8]
        sip = monthly_sip / len(sip_days) * float(rng.uniform(0.85, 1.15)) if d in sip_days else 0.0
        lump = float(rng.lognormal(math.log(9), 0.8))
        red = float(rng.lognormal(math.log(17), 0.6))
        if date(2026, 8, 20) <= d <= date(2026, 9, 18):
            red *= 1.6  # investors redeem more in the correction
        val_prev = value_portfolio(state, m, state.as_of).net_assets
        real = RealFundDay(
            on=d,
            aum=val_prev,
            sip=D(f"{sip:.2f}") * CRORE,
            lumpsum=D(f"{lump:.2f}") * CRORE,
            redemptions=D(f"{red:.2f}") * CRORE,
            exit_load_share=D("0.15"),
            plan_share_of_flows=PLAN_SPLIT,
        )
        res = run_day(cfg, state, m, d, orders, real)
        orders = [o for o in orders if o.is_active]
        state = res.state
        run.days.append(
            replace(
                real,
                aum=res.state.plan_net_assets + sum((f.payout - f.subscriptions for f in res.plan_flows), ZERO),
                nav=dict(res.navs),
            )
        )
        # the manager: keep 2-4.5% liquid, invest the rest pro rata to target, roll T-bills
        val = res.valuation
        na = val.net_assets
        liquid = val.build_up.cash + state.quantity(cfg.treps_id)
        nxt = m.next_trading_day(d)
        pending = any(o.is_active for o in orders)
        if pending:
            pass
        elif liquid > na * D("0.045"):
            budget = liquid - na * D("0.03")
            tw = target_book(sm, d)
            eq = {k: v for k, v in tw.items() if m.instruments[k].asset_class is AssetClass.EQUITY}
            tot = sum(eq.values())
            for k, v in sorted(eq.items(), key=lambda kv: -kv[1])[:20]:
                oid += 1
                orders.append(
                    Order(
                        id=f"RF{oid}",
                        instrument_id=k,
                        side=Side.BUY,
                        trade_date=nxt,
                        amount=(budget * D(repr(v / tot))).quantize(D(1)) * D("0.98"),
                    )
                )
        elif liquid < na * D("0.02"):
            need = na * D("0.03") - liquid
            book = [p for p in val.positions if p.instrument.asset_class is AssetClass.EQUITY]
            tot_eq = sum((p.market_value for p in book), ZERO)
            for p in sorted(book, key=lambda p: -p.market_value)[:15]:
                oid += 1
                orders.append(
                    Order(
                        id=f"RF{oid}",
                        instrument_id=p.instrument.id,
                        side=Side.SELL,
                        trade_date=nxt,
                        amount=(need * p.market_value / tot_eq * D("1.6")).quantize(D(1)),
                    )
                )
        for p in val.positions:
            inst = p.instrument
            if inst.asset_class is AssetClass.TBILL and inst.maturity and d < inst.maturity <= nxt:
                tw = target_book(sm, d)
                tb = next(k for k in tw if m.instruments[k].asset_class is AssetClass.TBILL)
                oid += 1
                orders.append(
                    Order(
                        id=f"RF{oid}",
                        instrument_id=tb,
                        side=Side.BUY,
                        trade_date=nxt,
                        amount=(p.market_value * D("0.99")).quantize(D(1)),
                    )
                )
        if i + 1 == len(days) or days[i + 1].month != d.month:
            run.disclosures[d] = {k: p.quantity for k, p in state.positions.items() if k != cfg.treps_id}
    run.final_state = state
    return run
