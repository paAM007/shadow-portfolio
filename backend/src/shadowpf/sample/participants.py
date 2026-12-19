"""Twelve sample participants with different, recognisable investment styles.

Each style looks at the market and its own portfolio after the close and decides whether to place
orders for the next session, writing a journal entry for every one, as a real participant must.
They make the demo cohort look like a real programme: some beat the fund, some lag it, some take
more risk, and the attribution and journal analytics have something meaningful to explain.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import numpy as np

from shadowpf.domain.costs import Side
from shadowpf.domain.fixed_income import yield_and_duration
from shadowpf.domain.instruments import AssetClass, DerivativePurpose, MarketCap
from shadowpf.domain.journal import Horizon, JournalDraft
from shadowpf.domain.market import MarketData
from shadowpf.domain.money import CRORE, ZERO, D
from shadowpf.domain.portfolio import PortfolioState
from shadowpf.domain.valuation import Valuation
from shadowpf.services.orders import OrderRequest

from .market import SampleMarket


@dataclass(frozen=True)
class Decision:
    req: OrderRequest
    draft: JournalDraft


@dataclass
class Ctx:
    sm: SampleMarket
    m: MarketData
    day: date
    state: PortfolioState
    val: Valuation
    rng: np.random.Generator
    session: int  # sessions since the cohort started

    @property
    def na(self) -> Decimal:
        return self.val.net_assets

    def price(self, iid: str) -> float:
        return float(self.m.price(iid, self.day) or 0)

    def ret(self, iid: str, lookback: int) -> float:
        cal = [d for d in self.m.calendar if d <= self.day]
        if len(cal) <= lookback:
            return 0.0
        p0 = self.m.price(iid, cal[-1 - lookback])
        p1 = self.m.price(iid, self.day)
        return float(p1 / p0 - 1) if p0 and p1 else 0.0

    def weight(self, iid: str) -> float:
        pv = self.val.by_id().get(iid)
        return float(pv.total_value / self.na) if pv else 0.0

    def held_equities(self) -> list[str]:
        return [p.instrument.id for p in self.val.positions if p.instrument.asset_class is AssetClass.EQUITY]

    def liquid(self) -> float:
        # Cash the scheme can actually spend: cash and overnight TREPS, net of trades and redemptions
        # still waiting to settle (redemption payouts are T+2 debits).
        due = sum((x.amount for x in self.state.settlements), ZERO)
        return float((self.state.cash + self.state.quantity("TREPS") + due) / self.na)

    def name(self, iid: str) -> str:
        return self.m.instruments[iid].name.replace(" Ltd", "")

    def ytm(self, iid: str) -> float:
        px = self.m.price(iid, self.day)
        yr = yield_and_duration(self.m.instruments[iid], px, self.day) if px is not None else None
        return yr.ytm if yr else 0.0

    def lot(self, iid: str) -> int:
        return max(1, self.m.instruments[iid].lot_size)

    def nifty_vs_dma(self, n: int = 50) -> float:
        cal = [d for d in self.m.calendar if d <= self.day][-n:]
        lv = [float(self.m.index_level("NIFTY50", d) or 0) for d in cal]
        return lv[-1] / (sum(lv) / len(lv)) - 1 if lv else 0.0


def cr(x: float) -> Decimal:
    return (D(repr(round(x, 2))) * CRORE).quantize(D(1))


def buy(
    iid: str,
    amount_cr: float,
    thesis: str,
    conv: int,
    horizon: Horizon,
    exit_: str,
    purpose: DerivativePurpose | None = None,
    override: str | None = None,
) -> Decision:
    return Decision(
        OrderRequest(iid, Side.BUY, amount=cr(amount_cr), purpose=purpose),
        JournalDraft(thesis, conv, horizon, exit_, override),
    )


def sell(
    iid: str,
    amount_cr: float,
    thesis: str,
    conv: int,
    horizon: Horizon,
    exit_: str,
    quantity: Decimal | None = None,
    purpose: DerivativePurpose | None = None,
) -> Decision:
    if quantity is not None:
        return Decision(
            OrderRequest(iid, Side.SELL, quantity=quantity, purpose=purpose), JournalDraft(thesis, conv, horizon, exit_)
        )
    return Decision(
        OrderRequest(iid, Side.SELL, amount=cr(amount_cr), purpose=purpose), JournalDraft(thesis, conv, horizon, exit_)
    )


def _na_cr(c: Ctx) -> float:
    return float(c.na / CRORE)


# ------------------------------------------------------------------------- shared behaviour
def _deploy_reason(c: Ctx, iid: str, keep: float) -> str:
    """Why new money goes into a holding, from what the stock has actually done lately."""
    m1, m3 = c.ret(iid, 21), c.ret(iid, 63)
    name, w = c.name(iid), c.weight(iid)
    if m1 <= -0.04:
        why = f"{name} is down {-m1:.0%} in a month with no change to the business case; adding at the lower price"
    elif m3 >= 0.10:
        why = f"{name} is up {m3:.0%} in three months, so adding only a measured amount and not chasing it"
    elif w < 0.02:
        why = f"{name} is only {w:.1%} of the fund, below where our conviction says it should be; building it up"
    else:
        why = f"{name} stays a core holding at {w:.1%} of the fund; topping it up with new investor money"
    return f"{why}. Keeping about {keep:.0%} in cash and money market for redemptions."


def deploy_cash(c: Ctx, favourites: list[str], keep: float = 0.035) -> list[Decision]:
    """Invest surplus liquidity (from SIP inflows) into favourite names, keeping ``keep`` liquid."""
    surplus = c.liquid() - keep
    if surplus < 0.012:
        return []
    out = []
    picks = [f for f in favourites if c.weight(f) < 0.075][:3]
    for iid in picks:
        amt = _na_cr(c) * min(surplus / max(1, len(picks)) * 0.95, 0.088 - c.weight(iid))
        if amt < _na_cr(c) * 0.001:
            continue
        out.append(
            buy(
                iid,
                amt,
                _deploy_reason(c, iid, keep),
                3,
                Horizon.Y1_TO_3,
                "Thesis on the business changes or the position passes 8% of NAV",
            )
        )
    return out


def raise_cash(c: Ctx, floor: float = 0.022) -> list[Decision]:
    if c.liquid() >= floor:
        return []
    need = (0.035 - c.liquid()) * _na_cr(c)
    held = sorted(c.held_equities(), key=lambda i: -c.weight(i))[:3]
    return [
        sell(
            i,
            need / len(held),
            f"Raising cash for redemptions: liquid assets are down to {c.liquid():.1%}. "
            f"Trimming {c.name(i)}, a large liquid holding, to avoid forced selling later.",
            2,
            Horizon.UNDER_3M,
            "Liquidity back above 3% of net assets",
        )
        for i in held
    ]


def within_budget(c: Ctx, decisions: list[Decision], reserved_cr: float = 0.0, floor: float = 0.029) -> list[Decision]:
    """Sells first, then only the cash-market buys that the day's liquidity can fund.

    A real manager does not send buy tickets that the dealing desk will bounce for want of cash; the
    engine would reject them anyway, this just keeps the demo journal tidy. Derivative orders are
    margin-funded and pass through.
    """
    sells = [d for d in decisions if d.req.side is Side.SELL]
    buys = [d for d in decisions if d.req.side is Side.BUY]
    budget = (c.liquid() - floor) * _na_cr(c) - reserved_cr + sum(float((d.req.amount or 0) / CRORE) for d in sells)
    out = list(sells)
    for d in buys:
        if d.req.purpose is not None or d.req.amount is None:
            out.append(d)
            continue
        need = float(d.req.amount / CRORE) * 1.003
        if need <= budget:
            out.append(d)
            budget -= need
    return out


# ------------------------------------------------------------------------- styles
def quality(c: Ctx) -> list[Decision]:
    out = raise_cash(c)
    # Blue chips only: Nifty 50 members where the market carries that membership.
    blue = [i for i in c.sm.large if "NIFTY50" in c.m.instruments[i].indices][:30] or c.sm.large[:30]
    favourites = sorted(blue, key=lambda i: -c.ret(i, 120))
    if c.session % 15 == 3:
        cand = [i for i in favourites if c.ret(i, 120) > 0.05 and c.ret(i, 10) < -0.02 and c.weight(i) < 0.06]
        if cand:
            iid = cand[0]
            dd = c.ret(iid, 10)
            out.append(
                buy(
                    iid,
                    _na_cr(c) * 0.012,
                    f"{c.name(iid)} is one of the best {c.m.instruments[iid].sector.lower()} franchises in our "
                    f"universe and up {c.ret(iid, 120):.0%} in six months; a {abs(dd):.0%} pullback in two weeks "
                    "is a better entry point.",
                    4,
                    Horizon.OVER_3Y,
                    "Two quarters of ROE below 15% or loss of market share in the core segment",
                )
            )
    out += deploy_cash(c, favourites[:8])
    return out


def contrarian(c: Ctx) -> list[Decision]:
    out = raise_cash(c)
    pool = c.sm.large[:40] + c.sm.mid[:20]
    if c.session % 10 == 5:
        losers = sorted(pool, key=lambda i: c.ret(i, 60))[:2]
        for iid in losers:
            if c.weight(iid) < 0.05:
                out.append(
                    buy(
                        iid,
                        _na_cr(c) * 0.01,
                        f"{c.name(iid)} has fallen {abs(c.ret(iid, 60)):.0%} in three months. In my view the "
                        "market is extrapolating a temporary problem; buying while sentiment is poor.",
                        3,
                        Horizon.M3_TO_12,
                        "Another earnings miss or a downgrade in guidance",
                    )
                )
        for iid in c.held_equities():
            if c.ret(iid, 60) > 0.18 and c.weight(iid) > 0.01:
                out.append(
                    sell(
                        iid,
                        c.weight(iid) * _na_cr(c) * 0.5,
                        f"Taking profits in {c.name(iid)} after a {c.ret(iid, 60):+.0%} rebound; the discount "
                        "that made it attractive has closed.",
                        3,
                        Horizon.UNDER_3M,
                        "Fresh weakness takes it back to our entry valuation",
                    )
                )
                break
    out += deploy_cash(c, sorted(pool, key=lambda i: c.ret(i, 60))[:6])
    return out


def momentum(c: Ctx) -> list[Decision]:
    out = raise_cash(c, 0.02)
    pool = c.sm.large + c.sm.mid
    if c.session % 21 == 2:
        ranked = sorted(pool, key=lambda i: -c.ret(i, 63))
        for iid in ranked[:3]:
            if c.weight(iid) < 0.06:
                out.append(
                    buy(
                        iid,
                        _na_cr(c) * 0.015,
                        f"{c.name(iid)} is in the top decile of three-month returns ({c.ret(iid, 63):+.0%}) "
                        "with rising volumes and upgrades. Adding while the trend and earnings revisions hold.",
                        4,
                        Horizon.M3_TO_12,
                        "Falls 12% from its high or drops out of the top quintile",
                    )
                )
        held = sorted(c.held_equities(), key=lambda i: c.ret(i, 63))[:3]
        for iid in held:
            if c.weight(iid) > 0.004:
                out.append(
                    sell(
                        iid,
                        c.weight(iid) * _na_cr(c) * 0.6,
                        f"Cutting {c.name(iid)}: bottom of the book on three-month momentum "
                        f"({c.ret(iid, 63):+.0%}); capital is better used in leaders.",
                        3,
                        Horizon.UNDER_3M,
                        "Momentum turns and it re-enters the top half",
                    )
                )
    out += deploy_cash(c, sorted(pool, key=lambda i: -c.ret(i, 63))[:6], keep=0.02)
    return out


def hugger(c: Ctx) -> list[Decision]:
    out = raise_cash(c)
    if c.session % 21 == 10:
        top = sorted(c.held_equities(), key=lambda i: -c.weight(i))[:6]
        out += deploy_cash(c, top)
    return out


def cautious(c: Ctx) -> list[Decision]:
    out: list[Decision] = []
    tb = _tbill(c, 120) if c.session == 2 else None
    if tb is not None:
        out.append(
            buy(
                tb,
                _na_cr(c) * 0.05,
                "Building a 5% reserve in a T-bill: valuations are stretched and I want "
                "dry powder plus a cushion for redemptions without selling equities.",
                3,
                Horizon.UNDER_3M,
                "Nifty corrects 8% from the high: redeploy into equities",
            )
        )
        aaa = c.sm.corporate_bonds[min(1, len(c.sm.corporate_bonds) - 1)]
        out.append(
            buy(
                aaa,
                _na_cr(c) * 0.02,
                f"{c.name(aaa)}: {c.m.instruments[aaa].rating} paper yielding {c.ytm(aaa):.2%}. A good carry "
                "trade and ballast against an equity drawdown.",
                3,
                Horizon.Y1_TO_3,
                "Spread compresses below 35 bp: sell and switch to G-secs",
            )
        )
    if c.nifty_vs_dma(50) < -0.04 and c.session % 5 == 0 and c.liquid() > 0.03:
        iid = sorted(c.sm.large[:20], key=lambda i: c.ret(i, 20))[0]
        out.append(
            buy(
                iid,
                _na_cr(c) * 0.012,
                f"Market is {abs(c.nifty_vs_dma(50)):.0%} below its 50-day average; using "
                f"the correction to add {c.name(iid)}, a quality name that fell hardest.",
                4,
                Horizon.Y1_TO_3,
                "Earnings downgrades exceed 10% for FY28",
            )
        )
    return out + raise_cash(c)


def midsmall(c: Ctx) -> list[Decision]:
    out = raise_cash(c)
    if c.session % 12 == 6:
        pool = sorted(c.sm.mid + c.sm.small, key=lambda i: -c.ret(i, 120))
        for iid in pool[:2]:
            if c.weight(iid) < 0.03:
                size = 0.008 if c.m.instruments[iid].market_cap is MarketCap.SMALL else 0.012
                out.append(
                    buy(
                        iid,
                        _na_cr(c) * size,
                        f"{c.name(iid)}: {c.m.instruments[iid].market_cap.value} cap up {c.ret(iid, 120):.0%} in "
                        "six months with earnings catching up; sizing the position for its liquidity.",
                        4,
                        Horizon.Y1_TO_3,
                        "Utilisation stalls or promoter pledges rise",
                    )
                )
    out += deploy_cash(c, c.sm.mid[:6])
    return out


def multi_asset(c: Ctx) -> list[Decision]:
    out = raise_cash(c)
    s = c.session
    if s == 1:
        out.append(
            buy(
                c.sm.gsecs[2],
                _na_cr(c) * 0.025,
                f"{c.name(c.sm.gsecs[2])} yields {c.ytm(c.sm.gsecs[2]):.2%}; adding "
                "duration ahead of an easing cycle and as ballast if equities correct.",
                4,
                Horizon.M3_TO_12,
                "Yield rises 40 bp or inflation surprises up",
            )
        )
        out.append(
            buy(
                c.sm.corporate_bonds[0],
                _na_cr(c) * 0.012,
                f"{c.name(c.sm.corporate_bonds[0])}: {c.m.instruments[c.sm.corporate_bonds[0]].rating} credit "
                f"yielding {c.ytm(c.sm.corporate_bonds[0]):.2%}, extra carry over sovereign paper.",
                3,
                Horizon.Y1_TO_3,
                "Spread tightens below 40 bp or rating outlook turns negative",
            )
        )
        out.append(
            buy(
                c.sm.reits[0],
                _na_cr(c) * 0.008,
                f"{c.name(c.sm.reits[0])}: contracted office rents with built-in escalations. REITs count "
                "as equity since January and diversify away from cyclicals.",
                3,
                Horizon.OVER_3Y,
                "Occupancy falls below 85%",
            )
        )
    if s == 3:
        out.append(
            buy(
                c.sm.invits[0],
                _na_cr(c) * 0.008,
                f"{c.name(c.sm.invits[0])}: long-dated contracted cash flows and a high distribution "
                "yield; low correlation with the equity book.",
                3,
                Horizon.OVER_3Y,
                "Regulator cuts allowed return on equity",
            )
        )
        out.append(
            buy(
                c.sm.overseas[min(1, len(c.sm.overseas) - 1)],
                _na_cr(c) * 0.009,
                f"{c.name(c.sm.overseas[min(1, len(c.sm.overseas) - 1)])}: a global franchise with no Indian "
                "equivalent; using our allotted overseas headroom for diversification and a dollar hedge.",
                4,
                Horizon.Y1_TO_3,
                "Growth guidance is cut",
            )
        )
    if s == 4 and (tb := _tbill(c, 150)) is not None:
        out.append(
            buy(
                tb,
                _na_cr(c) * 0.02,
                "Holding part of the liquidity buffer in a T-bill rather "
                "than overnight TREPS to lock a slightly higher yield.",
                2,
                Horizon.UNDER_3M,
                "Not applicable: hold to maturity",
            )
        )
    # tactical hedge into the late-summer weakness
    hedged = any(p.instrument.asset_class is AssetClass.INDEX_FUTURE for p in c.val.positions)
    fut = _near_future(c) if not hedged and c.nifty_vs_dma(30) < -0.015 and c.day.month in (8, 9) else None
    if fut is not None:
        lots = int(float(c.na) * 0.04 / (c.price(fut) * c.lot(fut)))
        out.append(
            Decision(
                OrderRequest(fut, Side.SELL, quantity=D(lots * c.lot(fut)), purpose=DerivativePurpose.HEDGE),
                JournalDraft(
                    "Breadth is deteriorating and the Nifty has broken its 30-day average. "
                    "Hedging about 4% of equity with index futures rather than selling stocks "
                    "with embedded gains.",
                    3,
                    Horizon.UNDER_3M,
                    "Nifty closes back above its 50-day average",
                ),
            )
        )
    if hedged and c.nifty_vs_dma(30) > 0.01:
        for p in c.val.positions:
            if p.instrument.asset_class is AssetClass.INDEX_FUTURE:
                out.append(
                    Decision(
                        OrderRequest(p.instrument.id, Side.BUY, quantity=-p.quantity, purpose=DerivativePurpose.HEDGE),
                        JournalDraft(
                            "Lifting the index hedge: the market has recovered above its "
                            "30-day average and breadth has improved.",
                            3,
                            Horizon.UNDER_3M,
                            "Re-hedge if the Nifty breaks below the August low",
                        ),
                    )
                )
    if s % 21 == 7:
        out += _covered_call(c)
    out += deploy_cash(c, c.sm.large[:6])
    return out


def rotator(c: Ctx) -> list[Decision]:
    out = raise_cash(c)
    if c.session % 21 == 12:
        sectors: dict[str, list[str]] = {}
        for iid in c.sm.large + c.sm.mid:
            sectors.setdefault(c.m.instruments[iid].sector or "", []).append(iid)
        perf = {s: float(np.mean([c.ret(i, 21) for i in ids])) for s, ids in sectors.items()}
        best = max(perf, key=perf.get)  # type: ignore[arg-type]
        worst = min(perf, key=perf.get)  # type: ignore[arg-type]
        for iid in sectors[best][:2]:
            if c.weight(iid) < 0.06:
                out.append(
                    buy(
                        iid,
                        _na_cr(c) * 0.012,
                        f"Rotating into {best.lower()}: the sector led last month "
                        f"({perf[best]:+.1%}) on improving earnings revisions; {c.name(iid)} is the most "
                        "liquid way to own it.",
                        3,
                        Horizon.UNDER_3M,
                        "Sector underperforms the Nifty 500 for a month",
                    )
                )
        for iid in c.held_equities():
            if c.m.instruments[iid].sector == worst and c.weight(iid) > 0.005:
                out.append(
                    sell(
                        iid,
                        _na_cr(c) * c.weight(iid) * 0.5,
                        f"Rotating out of {worst.lower()}, last month's "
                        f"weakest sector ({perf[worst]:+.1%}); trimming {c.name(iid)}.",
                        3,
                        Horizon.UNDER_3M,
                        "Sector leadership returns",
                    )
                )
                break
    out += deploy_cash(c, c.sm.large[5:11])
    return out


def hedger(c: Ctx) -> list[Decision]:
    out = raise_cash(c)
    hedged = [p for p in c.val.positions if p.instrument.asset_class is AssetClass.INDEX_FUTURE]
    fut = _near_future(c) if not hedged and c.nifty_vs_dma(50) < -0.012 else None
    if fut is not None:
        lots = int(float(c.na) * 0.12 / (c.price(fut) * c.lot(fut)))
        out.append(
            Decision(
                OrderRequest(fut, Side.SELL, quantity=D(lots * c.lot(fut)), purpose=DerivativePurpose.HEDGE),
                JournalDraft(
                    f"Nifty is {abs(c.nifty_vs_dma(50)):.1%} below its 50-day average and breadth is "
                    "weak. Hedging 12% of equity with index futures.",
                    4,
                    Horizon.UNDER_3M,
                    "Nifty reclaims its 50-day average",
                ),
            )
        )
    elif hedged and (
        c.nifty_vs_dma(50) > 0.005
        or any(p.instrument.expiry and (p.instrument.expiry - c.day).days < 3 for p in hedged)
    ):
        for p in hedged:
            out.append(
                Decision(
                    OrderRequest(p.instrument.id, Side.BUY, quantity=-p.quantity, purpose=DerivativePurpose.HEDGE),
                    JournalDraft(
                        "Closing the index hedge: the trend has turned or the contract is close "
                        "to expiry; will re-hedge if the signal returns.",
                        3,
                        Horizon.UNDER_3M,
                        "Nifty falls back below its 50-day average",
                    ),
                )
            )
    # Owns large caps outside the index top ten, where it sees better value per unit of risk.
    out += deploy_cash(c, c.sm.large[16:22])
    return out


def concentrated(c: Ctx) -> list[Decision]:
    out = raise_cash(c)
    s = c.session
    held = sorted(c.held_equities(), key=lambda i: -c.weight(i))
    if held and c.weight(held[0]) > 0.1 and s % 7 == 0:
        # A passive breach from a rally: trim back inside the limit well before the cure date.
        top = held[0]
        out.append(
            sell(
                top,
                (c.weight(top) - 0.092) * _na_cr(c),
                f"{c.name(top)} has rallied to {c.weight(top):.1%} of NAV, above the 10% single-company "
                "limit. Trimming to about 9% to cure the passive breach; conviction is unchanged.",
                4,
                Horizon.UNDER_3M,
                "Not applicable: regulatory rebalancing",
            )
        )
    if s in (2, 3, 4, 5):
        for iid in held[-8:]:
            if c.weight(iid) > 0:
                out.append(
                    sell(
                        iid,
                        0,
                        f"Exiting {c.name(iid)}: too small to matter at {c.weight(iid):.1%} and not a "
                        "high-conviction idea. Concentrating the book on 25 names.",
                        4,
                        Horizon.Y1_TO_3,
                        "Not applicable: full exit",
                        quantity=c.state.quantity(iid),
                    )
                )
    if s % 10 == 6:
        for iid in held[:4]:
            if c.weight(iid) < 0.082:
                out.append(
                    buy(
                        iid,
                        _na_cr(c) * 0.008,
                        f"Adding to {c.name(iid)}, a top-five conviction holding; "
                        "position stays under the 10% single-company limit.",
                        5,
                        Horizon.OVER_3Y,
                        "Management changes capital allocation policy",
                    )
                )
    out += deploy_cash(c, held[:5], keep=0.02)
    return out


def overtrader(c: Ctx) -> list[Decision]:
    out = raise_cash(c)
    if c.session % 2 == 0:
        pool = c.sm.large[:40] + c.sm.mid[:30]
        iid = pool[int(c.rng.integers(len(pool)))]
        if c.ret(iid, 5) > 0 and c.weight(iid) < 0.05:
            out.append(
                buy(
                    iid,
                    _na_cr(c) * 0.006,
                    f"Short-term breakout in {c.name(iid)} on volume; playing the move for a few weeks.",
                    2,
                    Horizon.UNDER_3M,
                    "Closes below the breakout level",
                )
            )
        held = c.held_equities()
        if held:
            j = held[int(c.rng.integers(len(held)))]
            if c.weight(j) > 0.004:
                out.append(
                    sell(
                        j,
                        _na_cr(c) * 0.004,
                        f"Trimming {c.name(j)}: short-term overbought, will look to buy back lower.",
                        2,
                        Horizon.UNDER_3M,
                        "Breaks out to a new high",
                    )
                )
    out += deploy_cash(c, c.sm.large[10:16])
    return out


def defensive(c: Ctx) -> list[Decision]:
    out = raise_cash(c)
    if c.session % 14 == 4:
        pool = [i for i in c.sm.large + c.sm.mid if c.m.instruments[i].sector in ("Consumer Staples", "Health Care")]
        iid = sorted(pool, key=lambda i: c.ret(i, 60))[len(pool) // 2]
        if c.weight(iid) < 0.05:
            out.append(
                buy(
                    iid,
                    _na_cr(c) * 0.012,
                    f"Adding {c.name(iid)}: defensive earnings with pricing power; "
                    "late-cycle positioning as growth slows.",
                    3,
                    Horizon.Y1_TO_3,
                    "Volume growth turns negative for two quarters",
                )
            )
        cyc = [i for i in c.held_equities() if c.m.instruments[i].sector in ("Materials", "Industrials", "Energy")]
        if cyc:
            j = max(cyc, key=c.weight)
            out.append(
                sell(
                    j,
                    _na_cr(c) * c.weight(j) * 0.4,
                    f"Reducing cyclical exposure in {c.name(j)}; commodity prices are rolling over.",
                    3,
                    Horizon.M3_TO_12,
                    "Global PMIs turn up",
                )
            )
    if c.session == 8:
        out.append(
            buy(
                c.sm.gsecs[0],
                _na_cr(c) * 0.02,
                f"Adding {c.name(c.sm.gsecs[0])} at {c.ytm(c.sm.gsecs[0]):.2%} as a defensive anchor; real "
                "yields are attractive and duration helps if growth disappoints.",
                3,
                Horizon.M3_TO_12,
                "Fiscal slippage pushes the 10-year above 7%",
            )
        )
    out += deploy_cash(
        c,
        pool
        if (pool := [i for i in c.sm.large if c.m.instruments[i].sector in ("Consumer Staples", "Health Care")])
        else c.sm.large[:5],
    )
    return out


def _tbill(c: Ctx, min_days: int) -> str | None:
    return next(
        (
            t
            for t in c.sm.tbills
            if c.m.bar(t, c.day) is not None and (c.m.instruments[t].maturity - c.day).days >= min_days
        ),
        None,
    )


def _near_future(c: Ctx) -> str | None:
    return next(
        (
            f
            for f in c.sm.index_futures
            if c.m.instruments[f].expiry
            and (c.m.instruments[f].expiry - c.day).days > 7
            and c.m.bar(f, c.day) is not None
        ),
        None,
    )


def _covered_call(c: Ctx) -> list[Decision]:
    out = []
    for opt in c.sm.stock_calls:
        inst = c.m.instruments[opt]
        if not inst.expiry or not 12 <= (inst.expiry - c.day).days <= 35 or c.m.price(opt, c.day) is None:
            continue
        held = c.state.quantity(inst.underlying or "")
        if held <= 0 or (inst.strike or ZERO) < D(repr(c.price(inst.underlying or "") * 1.08)):
            continue
        lots = int(float(held) * 0.2 / inst.lot_size)
        if lots < 1:
            continue
        prem = c.price(opt) / max(1.0, c.price(inst.underlying or ""))
        out.append(
            Decision(
                OrderRequest(opt, Side.SELL, quantity=D(lots * inst.lot_size), purpose=DerivativePurpose.COVERED_CALL),
                JournalDraft(
                    f"Writing out-of-the-money calls on {c.name(inst.underlying or '')}: happy "
                    f"to sell at the strike, and the premium adds about {prem:.1%} this month "
                    "while the stock consolidates.",
                    3,
                    Horizon.UNDER_3M,
                    "Stock rallies within 2% of the strike: roll up",
                ),
            )
        )
        break
    return out


STYLES: list[tuple[str, str, Callable[[Ctx], list[Decision]]]] = [
    ("P-01", "Quality compounder", quality),
    ("P-02", "Value contrarian", contrarian),
    ("P-03", "Momentum", momentum),
    ("P-04", "Benchmark-aware", hugger),
    ("P-05", "Capital preservation", cautious),
    ("P-06", "Mid and small cap tilt", midsmall),
    ("P-07", "Multi-asset", multi_asset),
    ("P-08", "Sector rotation", rotator),
    ("P-09", "Tactical hedger", hedger),
    ("P-10", "Concentrated", concentrated),
    ("P-11", "High turnover", overtrader),
    ("P-12", "Defensive", defensive),
]

PEOPLE = [
    "Ananya Rao",
    "Vikram Mehta",
    "Farah Siddiqui",
    "Rohan Iyer",
    "Meera Krishnan",
    "Arjun Malhotra",
    "Kavya Nair",
    "Siddharth Bose",
    "Priya Deshpande",
    "Nikhil Kulkarni",
    "Ishita Chawla",
    "Aditya Menon",
]
