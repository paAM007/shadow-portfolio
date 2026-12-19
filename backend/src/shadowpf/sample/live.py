"""The demo programme on real market data: Parag Parikh Flexi Cap Fund and the NSE.

Everything comes from free public files (see ``shadowpf.adapters.public``):

* every NSE session since November 2025: cash-market and F&O bhavcopies, index closes;
* the Nifty 500 universe with NSE's sector for each company, and its large / mid / small split
  (Nifty 100, Midcap 150, Smallcap 250 membership, the same bands AMFI's ranking produces);
* the real scheme: its NAV per plan from AMFI, and its monthly portfolio disclosures (holdings,
  AUM, debt yields, TREPS rate) from the AMC;
* the bond and money-market universe from the same AMC's other schemes' disclosures, valued daily
  at the yields they disclose each month;
* USD/INR (ECB), the overseas holdings' prices, and dividends and splits of NSE shares (Yahoo).

What is estimated, and says so in the data's ``source``: daily subscriptions and redemptions of the
real fund (AMFI publishes NAVs; flows come only from the AMC's registrar, so they are inferred from
the change in units between monthly AUM disclosures), and the Nifty 500 total-return index (derived
from the price index and its published dividend yield).
"""

from __future__ import annotations

import bisect
import logging
import statistics
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import numpy as np

from shadowpf.adapters import public as pub
from shadowpf.adapters.nse import parse_cm, parse_fo, parse_index_close
from shadowpf.domain.fixed_income import price_from_yield
from shadowpf.domain.flows import RealFundDay
from shadowpf.domain.instruments import AssetClass, DayCount, Instrument, MarketCap
from shadowpf.domain.market import Bar, CorporateAction, CorporateActionType, MarketData
from shadowpf.domain.money import CRORE, D

from .market import SampleMarket

log = logging.getLogger(__name__)

SOURCE = "nse_eod"
FUND_HOUSE = 64  # PPFAS Mutual Fund on AMFI's NAV history report
FUND_FILE = "PPFCF"  # Parag Parikh Flexi Cap Fund in PPFAS's disclosure file names
AMFI_CODES = {"direct": "122639", "regular": "122640"}  # growth options
DEBT_FILES = ["PPFCF", "PPLF", "PPCHF", "PPDAAF"]  # where the bond and money-market universe comes from

HISTORY_START = date(2025, 11, 3)  # enough sessions before the programme for 6-month lookbacks
REAL_FUND_START = date(2026, 4, 30)  # the disclosure the programme starts from
FO_START = date(2026, 4, 27)
KEEP_INDICES = {
    "NIFTY50",
    "NIFTYNEXT50",
    "NIFTY100",
    "NIFTY500",
    "NIFTYMIDCAP150",
    "NIFTYSMALLCAP250",
    "NIFTYBANK",
    "NIFTYIT",
}
TRI_OF = {"NIFTY500_TRI": "NIFTY500", "NIFTY50_TRI": "NIFTY50"}
# Known exchange holidays ahead of the data (NSE announces the next year's list in December).
FUTURE_HOLIDAYS = {date(2026, 12, 25), date(2027, 1, 26), date(2027, 3, 22), date(2027, 4, 14), date(2027, 5, 1)}

SCHEME: dict[str, Any] = {
    "id": "ppfas-flexi-cap",
    "name": "Parag Parikh Flexi Cap Fund",
    "category": "flexi_cap",
    "benchmark": "NIFTY500_TRI",
    # Base TER from the AMC's factsheet (August 2026); the engine accrues it daily.
    "plans": [{"name": "direct", "ter": "0.0053"}, {"name": "regular", "ter": "0.0105"}],
    "rule_pack": "flexi_cap",
    "flows": {"mode": "percent_of_aum", "exit_load_rate": "0.01", "plan_share": {"direct": "0.55", "regular": "0.45"}},
    "amfi_codes": dict(AMFI_CODES),
    "amc": {},
}

# NSE's macro-economic sectors (index constituent lists) -> the platform's sectors.
NSE_SECTOR = {
    "Financial Services": "Financials",
    "Information Technology": "Information Technology",
    "Fast Moving Consumer Goods": "Consumer Staples",
    "Healthcare": "Health Care",
    "Automobile and Auto Components": "Automobiles",
    "Consumer Durables": "Consumer Discretionary",
    "Consumer Services": "Consumer Discretionary",
    "Textiles": "Consumer Discretionary",
    "Media, Entertainment & Publication": "Consumer Discretionary",
    "Capital Goods": "Industrials",
    "Construction": "Industrials",
    "Services": "Industrials",
    "Diversified": "Industrials",
    "Construction Materials": "Materials",
    "Chemicals": "Materials",
    "Metals & Mining": "Materials",
    "Forest Materials": "Materials",
    "Oil Gas & Consumable Fuels": "Energy",
    "Power": "Utilities",
    "Utilities": "Utilities",
    "Telecommunication": "Telecom",
    "Realty": "Real Estate",
}

# AMFI industry (as the AMC discloses it) -> sector, for holdings outside the Nifty 500.
AMFI_SECTOR = [
    (("bank", "finance", "capital market", "insurance"), "Financials"),
    (("it -", "software"), "Information Technology"),
    (("pharma", "healthcare"), "Health Care"),
    (("auto",), "Automobiles"),
    (("fmcg", "food", "beverage", "agricultural", "personal products"), "Consumer Staples"),
    (("gas", "oil", "petroleum", "consumable fuels"), "Energy"),
    (("power",), "Utilities"),
    (("telecom",), "Telecom"),
    (("realty",), "Real Estate"),
    (("cement", "metals", "chemical", "minerals", "paper"), "Materials"),
    (("industrial", "aerospace", "commercial services", "construction", "capital goods", "electrical"), "Industrials"),
]

# Business groups, for group-exposure limits (name prefix -> group). Anything else is its own group.
GROUPS = [
    (("Tata ", "Titan ", "Trent ", "Voltas ", "Indian Hotels", "Tejas Networks"), "Tata"),
    (("Adani ", "Ambuja", "ACC "), "Adani"),
    (("Bajaj ", "Maharashtra Scooters"), "Bajaj"),
    (("Mahindra", "Tech Mahindra", "Swaraj Engines", "CIE Automotive"), "Mahindra"),
    (("Aditya Birla", "Grasim", "Hindalco", "UltraTech", "Vodafone Idea"), "Aditya Birla"),
    (("JSW ",), "JSW"),
    (("Godrej ",), "Godrej"),
    (("Reliance ", "Jio Financial"), "Reliance"),
    (("Larsen", "L&T ", "LTIMindtree"), "L&T"),
    (("Vedanta", "Hindustan Zinc"), "Vedanta"),
    (("TVS ",), "TVS"),
    (("Torrent ",), "Torrent"),
    (("EID Parry", "Coromandel", "Cholamandalam", "Tube Investments", "Carborundum"), "Murugappa"),
]


def group_of(name: str) -> str:
    for prefixes, g in GROUPS:
        if any(name.startswith(p) for p in prefixes):
            return f"{g} Group"
    return name


def sector_from_amfi(industry: str) -> str:
    low = industry.lower()
    for keys, sector in AMFI_SECTOR:
        if any(k in low for k in keys):
            return sector
    return "Consumer Discretionary"


def _clean_name(name: str) -> str:
    n = name.strip().rstrip(".")
    for long, short in ((" Limited", " Ltd"), (" Ltd.", " Ltd")):
        n = n.replace(long, short)
    return n


@dataclass
class LiveDemo:
    sm: SampleMarket
    scheme: dict[str, Any]
    start_aum: Decimal
    start_navs: dict[str, Decimal]
    days: list[RealFundDay]
    holdings: dict[date, list[tuple[str, Decimal, Decimal]]]  # as_of -> (instrument, quantity, value)
    disclosed_aum: dict[date, Decimal]
    end: date
    notes: list[str] = field(default_factory=list)


def weekdays(start: date, end: date) -> Iterable[date]:
    d = start
    while d <= end:
        if d.weekday() < 5:
            yield d
        d += timedelta(days=1)


def _interp(points: list[tuple[date, float]], on: date) -> float:
    """Linear interpolation in calendar days; flat beyond the first and last points."""
    xs = [p[0] for p in points]
    i = bisect.bisect_left(xs, on)
    if i < len(xs) and xs[i] == on:
        return points[i][1]
    if i == 0:
        return points[0][1]
    if i == len(xs):
        return points[-1][1]
    (d0, y0), (d1, y1) = points[i - 1], points[i]
    return y0 + (y1 - y0) * (on - d0).days / (d1 - d0).days


def build(
    fetch: pub.Fetcher,
    today: date,
    end: date | None = None,
    cohort_start: date = date(2026, 5, 18),
) -> LiveDemo:
    notes: list[str] = []
    last = end or today - timedelta(days=1)

    # ------------------------------------------------------------------ the real fund's disclosures
    fund: dict[date, pub.Disclosure] = {}
    debt_points: dict[str, list[tuple[date, float]]] = {}
    debt_lines: dict[str, pub.DisclosedLine] = {}
    months = [(y, m) for y in (2026, 2027) for m in range(1, 13) if date(2026, 4, 1) <= date(y, m, 1) <= last]
    for code in DEBT_FILES:
        for y, mo in months:
            try:
                disc = pub.ppfas_disclosure(fetch, code, y, mo)
            except pub.NotPublished:
                continue
            except Exception as exc:  # one bad month should not stop the demo
                notes.append(f"{code} {y}-{mo:02d}: disclosure skipped ({exc})")
                continue
            if code == FUND_FILE:
                fund[disc.as_of] = disc
            for ln in disc.of("gsec", "sdl", "corporate_bond", "tbill", "cp", "cd"):
                if ln.ytm is not None and Decimal("0.01") < ln.ytm < Decimal("0.2"):
                    debt_points.setdefault(ln.isin, []).append((disc.as_of, float(ln.ytm)))
                    debt_lines[ln.isin] = ln
    if REAL_FUND_START not in fund:
        raise RuntimeError(f"{FUND_FILE} disclosure for {REAL_FUND_START} is not available")
    log.info("fund disclosures: %s", ", ".join(d.isoformat() for d in sorted(fund)))

    # ------------------------------------------------------------------ universe
    members = {
        slug: pub.nse_index_members(fetch, slug) for slug in ("nifty500", "nifty100", "niftymidcap150", "nifty50")
    }
    by_symbol = {m.symbol: m for m in members["nifty500"]}
    large_syms = {m.symbol for m in members["nifty100"]}
    mid_syms = {m.symbol for m in members["niftymidcap150"]}
    n50_syms = {m.symbol for m in members["nifty50"]}
    fund_lines = {ln.isin: ln for d in fund.values() for ln in d.of("equity", "arbitrage", "reit", "invit")}
    want_isins = set(fund_lines) | {m.isin for m in members["nifty500"]}

    # ------------------------------------------------------------------ NSE sessions
    bars: dict[str, dict[date, Bar]] = {}
    cm_inst: dict[str, Instrument] = {}
    symbol_isins: dict[str, list[tuple[date, str]]] = {}
    traded_value: dict[str, list[float]] = {}
    sessions: list[date] = []
    levels: dict[str, dict[date, Decimal]] = {}
    yields: dict[str, dict[date, Decimal]] = {}
    for d in weekdays(HISTORY_START, last):
        try:
            text = pub.nse_cm(fetch, d, today)
        except pub.NotPublished:
            continue
        insts, day_bars, _symbols, _ = parse_cm(text, d)
        sessions.append(d)
        for inst in insts:
            keep = (
                inst.id in want_isins
                or inst.symbol in by_symbol
                or inst.asset_class in (AssetClass.REIT, AssetClass.INVIT)
            )
            if not keep:
                continue
            cm_inst[inst.id] = inst
            b = day_bars[inst.id]
            bars.setdefault(inst.id, {})[d] = b
            hist = symbol_isins.setdefault(inst.symbol, [])
            if not hist or hist[-1][1] != inst.id:
                hist.append((d, inst.id))
            if d < cohort_start:
                traded_value.setdefault(inst.id, []).append(float(b.close * b.volume))
        try:
            ix = pub.nse_index_close(fetch, d, today)
            for k, v in parse_index_close(ix, d).items():
                if k in KEEP_INDICES:
                    levels.setdefault(k, {})[d] = v
            for k, v in pub.parse_index_yields(ix, d).items():
                if k in KEEP_INDICES:
                    yields.setdefault(k, {})[d] = v
        except pub.NotPublished:
            notes.append(f"{d}: index closes not published")
        if len(sessions) % 25 == 0:
            log.info("NSE sessions loaded through %s (%d)", d, len(sessions))
    if not sessions:
        raise RuntimeError("no NSE bhavcopies could be downloaded")

    # A face-value split gives the share a new ISIN; keep one instrument per company (the newest ISIN).
    alias: dict[str, str] = {}
    for _sym, hist in symbol_isins.items():
        newest = hist[-1][1]
        for _, isin in hist[:-1]:
            if isin != newest:
                alias[isin] = newest
                bars.setdefault(newest, {}).update(bars.pop(isin, {}))
                traded_value.setdefault(newest, []).extend(traded_value.pop(isin, []))
                cm_inst.pop(isin, None)

    def canon(isin: str) -> str:
        return alias.get(isin, isin)

    # ------------------------------------------------------------------ the real fund's NAV
    navs = pub.amfi_nav_history(
        fetch, FUND_HOUSE, AMFI_CODES.values(), REAL_FUND_START - timedelta(days=7), last, today
    )
    nav = {plan: navs.get(code, {}) for plan, code in AMFI_CODES.items()}
    both = set(nav["direct"]) & set(nav["regular"])
    if REAL_FUND_START not in both:
        raise RuntimeError(f"AMFI has no NAV for {REAL_FUND_START}")
    # A session counts once the real fund has published its NAV for it (eg not a Muhurat session).
    cal = [d for d in sessions if d <= REAL_FUND_START or d in both]
    end_day = cal[-1]
    if end_day < cohort_start:
        raise RuntimeError("market data does not reach the programme start")
    dropped = sorted(set(sessions) - set(cal))
    if dropped:
        notes.append(f"sessions without a published NAV left out: {', '.join(map(str, dropped))}")
    calset = set(cal)
    for series in bars.values():
        for d in [d for d in series if d not in calset]:
            del series[d]

    m = MarketData()
    future = [
        d for d in weekdays(end_day + timedelta(days=1), end_day + timedelta(days=150)) if d not in FUTURE_HOLIDAYS
    ]
    m.set_calendar(cal + future)
    sm = SampleMarket(market=m, start=cal[0], end=end_day)
    m.add_instrument(Instrument("TREPS", "TREPS", "TREPS (tri-party repo, CCIL)", AssetClass.TREPS))

    # ------------------------------------------------------------------ shares, REITs, InvITs
    def rank(iids: list[str]) -> list[str]:
        return sorted(iids, key=lambda i: -statistics.median(traded_value.get(i) or [0.0]))

    for iid, inst in cm_inst.items():
        if not bars.get(iid):
            continue
        idx = by_symbol.get(inst.symbol)
        fl = fund_lines.get(iid) or next(
            (fund_lines[k] for k, v in alias.items() if v == iid and k in fund_lines), None
        )
        if inst.asset_class is AssetClass.EQUITY:
            if idx is None and fl is None:
                continue
            name = _clean_name(idx.name if idx else fl.name if fl else inst.name)
            sector = NSE_SECTOR.get(idx.industry, "Industrials") if idx else sector_from_amfi(fl.industry if fl else "")
            band = (
                MarketCap.LARGE
                if inst.symbol in large_syms
                else MarketCap.MID
                if inst.symbol in mid_syms
                else MarketCap.SMALL
            )
            indices = {"NIFTY500", "NIFTY500_TRI"} if idx else set()
            if inst.symbol in n50_syms:
                indices |= {"NIFTY50", "NIFTY50_TRI"}
            m.add_instrument(
                Instrument(
                    iid,
                    inst.symbol,
                    name,
                    AssetClass.EQUITY,
                    sector=sector,
                    industry=(idx.industry if idx else fl.industry if fl else None),
                    market_cap=band,
                    issuer=name,
                    group=group_of(name),
                    indices=frozenset(indices),
                )
            )
        else:
            name = _clean_name(fl.name if fl else inst.name)
            reit = inst.asset_class is AssetClass.REIT
            m.add_instrument(
                Instrument(
                    iid,
                    inst.symbol,
                    name,
                    inst.asset_class,
                    sector="Real Estate" if reit else "Infrastructure",
                    issuer=name,
                    group=group_of(name),
                )
            )
        m.add_bars(iid, bars[iid].items())
    eq = [i for i, x in m.instruments.items() if x.asset_class is AssetClass.EQUITY]
    sm.equities = rank(eq)
    sm.large = [i for i in sm.equities if m.instruments[i].market_cap is MarketCap.LARGE]
    sm.mid = [i for i in sm.equities if m.instruments[i].market_cap is MarketCap.MID]
    sm.small = [i for i in sm.equities if m.instruments[i].market_cap is MarketCap.SMALL]
    sm.reits = rank([i for i, x in m.instruments.items() if x.asset_class is AssetClass.REIT])
    sm.invits = rank([i for i, x in m.instruments.items() if x.asset_class is AssetClass.INVIT])
    log.info(
        "universe: %d large, %d mid, %d small, %d REITs, %d InvITs",
        len(sm.large),
        len(sm.mid),
        len(sm.small),
        len(sm.reits),
        len(sm.invits),
    )

    # ------------------------------------------------------------------ indices
    for k, ix_series in levels.items():
        m.indices[k] = {d: v for d, v in ix_series.items() if d in calset}
    for tri, base in TRI_OF.items():
        px = m.indices.get(base, {})
        dy = yields.get(base, {})
        days_ = sorted(px)
        if not days_:
            continue
        out = {days_[0]: px[days_[0]]}
        for d0, d1 in zip(days_, days_[1:], strict=False):
            out[d1] = pub.derive_total_return(out[d0], px[d0], px[d1], dy.get(d0, Decimal("1.2")), (d1 - d0).days)
        m.indices[tri] = out
    treps = sorted(
        (d, float(ln.ytm) * 100)
        for d, disc in fund.items()
        for ln in disc.of("treps")
        if ln.ytm is not None and ln.name.upper().startswith("TRP") and 0.01 < float(ln.ytm) < 0.2
    )
    if treps:
        m.indices["TREPS_RATE"] = {
            d: D(f"{_interp(treps, d):.2f}") for d in cal if d >= REAL_FUND_START - timedelta(days=40)
        }

    # ------------------------------------------------------------------ FX and overseas shares
    usd = pub.ecb_fx(fetch, "USD", REAL_FUND_START - timedelta(days=40), end_day, today)
    m.fx["USD"] = usd
    overseas = {ln.isin: ln for d in sorted(fund) for ln in fund[d].of("overseas")}
    for isin, ln in overseas.items():
        try:
            ysym = pub.yahoo_symbol_for_isin(fetch, isin)
            if ysym is None:
                raise pub.NotPublished(isin)
            ch = pub.yahoo_chart(fetch, ysym, REAL_FUND_START - timedelta(days=60), end_day, today)
        except Exception as exc:
            notes.append(f"{ln.name}: no overseas prices ({exc}); held at the disclosed value")
            continue
        name = ln.name.replace(" Inc A", " Inc (Class A)").replace(" Com Inc", ".com Inc")
        m.add_instrument(
            Instrument(
                isin,
                ysym,
                name,
                AssetClass.OVERSEAS_EQUITY,
                currency=ch.currency or "USD",
                sector="Overseas "
                + ("technology" if "Software" in ln.industry or "Data" in ln.industry else "consumer"),
                industry=ln.industry.replace("##", "").strip(),
                issuer=name,
                group=name,
            )
        )
        # A US close is known in India the next morning: book it on the following calendar day.
        m.add_bars(
            isin,
            [(d + timedelta(days=1), Bar(close=c, volume=ch.volumes.get(d, Decimal(0)))) for d, c in ch.closes.items()],
        )
        sm.overseas.append(isin)
    sm.overseas.sort(key=lambda i: -float(overseas[i].value))

    # ------------------------------------------------------------------ bonds and money market
    for isin, ln in debt_lines.items():
        coupon, maturity, tenor = pub.debt_terms(ln.name)
        if maturity is None or maturity <= REAL_FUND_START:
            continue
        rating = ln.industry.split()[-1] if ln.industry else ""
        rating = "SOV" if rating.lower().startswith("sovereign") else rating
        kind = AssetClass(ln.kind)
        issuer = pub.issuer_of(ln.name)
        if kind is AssetClass.TBILL:
            inst = Instrument(
                isin,
                f"TB{maturity:%d%m%y}",
                ln.name,
                kind,
                issuer="Government of India",
                rating="SOV",
                maturity=maturity,
            )
            first = maturity - timedelta(days=tenor or 364)
        elif kind in (AssetClass.CP, AssetClass.CD):
            inst = Instrument(
                isin,
                f"{issuer.split()[0][:6].upper()}{'CD' if kind is AssetClass.CD else 'CP'}{maturity:%d%m%y}",
                f"{issuer} {'CD' if kind is AssetClass.CD else 'CP'}, {maturity:%d %b %Y}",
                kind,
                issuer=issuer,
                group=group_of(issuer),
                sector="Banking" if kind is AssetClass.CD else "Finance",
                rating=rating,
                maturity=maturity,
            )
            first = maturity - timedelta(days=365)
        elif coupon is not None:
            sov = kind in (AssetClass.GSEC, AssetClass.SDL)
            inst = Instrument(
                isin,
                ln.name.split("(")[0].replace(" ", "")[:14].upper(),
                ln.name.replace("(MD ", "(matures "),
                kind,
                issuer="Government of India"
                if kind is AssetClass.GSEC
                else issuer.replace(" SDL", " Government")
                if sov
                else issuer,
                group=None if sov else group_of(issuer),
                sector=None if sov else "Corporate bonds",
                rating="SOV" if sov else rating,
                coupon_rate=coupon,
                coupon_frequency=2 if sov else 1,
                day_count=DayCount.THIRTY_360 if sov else DayCount.ACT_365,
                maturity=maturity,
                lot_size=10_000 if sov else 100_000,
            )
            first = REAL_FUND_START
        else:
            continue
        pts = sorted(debt_points[isin])
        rows = [
            (d, Bar(close=price_from_yield(inst, _interp(pts, d), d)))
            for d in cal
            if max(first, REAL_FUND_START - timedelta(days=10)) <= d < maturity
        ]
        if not rows:
            continue
        m.add_instrument(inst)
        m.add_bars(isin, rows)
        if kind is AssetClass.TBILL:
            sm.tbills.append(isin)
        elif kind in (AssetClass.CP, AssetClass.CD):
            sm.cps_cds.append(isin)
        elif kind is AssetClass.CORPORATE_BOND:
            sm.corporate_bonds.append(isin)
        else:
            sm.gsecs.append(isin)
    mat = {i: m.instruments[i].maturity or end_day for i in m.instruments}
    sm.tbills.sort(key=lambda i: mat[i])
    sm.cps_cds.sort(key=lambda i: mat[i])
    sm.gsecs.sort(key=lambda i: (m.instruments[i].asset_class is not AssetClass.GSEC, -mat[i].toordinal()))
    sm.corporate_bonds.sort(key=lambda i: (m.instruments[i].rating != "AAA", mat[i]))
    log.info(
        "debt: %d G-secs/SDLs, %d bonds, %d T-bills, %d CP/CDs",
        len(sm.gsecs),
        len(sm.corporate_bonds),
        len(sm.tbills),
        len(sm.cps_cds),
    )

    # ------------------------------------------------------------------ derivatives
    top = sorted(
        (canon(ln.isin) for ln in fund[REAL_FUND_START].of("equity")),
        key=lambda i: -float(fund_lines[i].value) if i in fund_lines else 0.0,
    )
    under_syms = {"NIFTY"} | {m.instruments[i].symbol for i in top[:12] if i in m.instruments}
    stock_isin = {x.symbol: i for i, x in m.instruments.items() if x.asset_class is AssetClass.EQUITY}
    for d in cal:
        if d < FO_START:
            continue
        try:
            text = pub.nse_fo(fetch, d, today)
        except pub.NotPublished:
            notes.append(f"{d}: derivatives bhavcopy not published")
            continue
        insts, day_bars, _ = parse_fo(text, d, stock_isin, under_syms, max_expiries=2)
        for inst in insts:
            if inst.asset_class is AssetClass.INDEX_FUTURE and inst.symbol == "NIFTY":
                inst = Instrument(**{**_fields(inst), "indices": frozenset({"NIFTY50"})})
            elif (
                inst.asset_class is AssetClass.STOCK_OPTION
                and inst.option_type is not None
                and inst.option_type.value == "call"
            ):
                spot = m.price(inst.underlying or "", d)
                if spot is None or not inst.strike or not spot <= inst.strike <= spot * Decimal("1.15"):
                    continue
            else:
                continue
            if inst.id not in m.instruments:
                m.add_instrument(inst)
                (sm.index_futures if inst.asset_class is AssetClass.INDEX_FUTURE else sm.stock_calls).append(inst.id)
            m.add_bar(inst.id, d, day_bars[inst.id])
    sm.index_futures.sort(key=lambda i: m.instruments[i].expiry or end_day)
    sm.stock_calls.sort(key=lambda i: (m.instruments[i].expiry or end_day, m.instruments[i].strike or 0))
    log.info("derivatives: %d Nifty futures, %d stock calls", len(sm.index_futures), len(sm.stock_calls))

    # ------------------------------------------------------------------ corporate actions
    m.corporate_actions.extend(_corporate_actions(fetch, m, cohort_start - timedelta(days=5), end_day, today, notes))

    # ------------------------------------------------------------------ the real fund
    holdings: dict[date, list[tuple[str, Decimal, Decimal]]] = {}
    disclosed_aum: dict[date, Decimal] = {}
    for as_of, disc in sorted(fund.items()):
        if as_of > end_day:
            continue
        held: list[tuple[str, Decimal, Decimal]] = []
        for ln in disc.lines:
            iid = canon(ln.isin)
            inst = m.instruments.get(iid)
            if ln.kind in ("arbitrage", "mf", "treps", "other") or inst is None:
                continue  # arbitrage pairs, liquid-fund units and TREPS are held as cash
            q = ln.quantity
            if inst.is_fixed_income:
                if inst.maturity is not None and inst.maturity <= max(as_of, cohort_start) + timedelta(days=7):
                    continue
                q = (ln.quantity * pub.face_per_unit(ln.quantity, ln.value)).to_integral_value()
            if m.price(iid, as_of) is None and m.price(iid, as_of + timedelta(days=7)) is None:
                notes.append(f"{as_of}: {ln.name} has no price; held as cash")
                continue
            held.append((iid, q, ln.value))
        holdings[as_of] = held
        disclosed_aum[as_of] = disc.aum
    headroom = sum(
        (v for i, _, v in holdings[REAL_FUND_START] if m.instruments[i].asset_class is AssetClass.OVERSEAS_EQUITY),
        Decimal(0),
    )
    scheme = {**SCHEME, "amc": {"overseas_headroom_inr": str((headroom * Decimal("1.02")).quantize(CRORE))}}

    days = _real_fund_days(cal, nav, disclosed_aum)
    start_navs = {p: nav[p][REAL_FUND_START] for p in AMFI_CODES}
    log.info(
        "real fund: %d days, AUM ₹%s Cr on %s, NAV direct %s on %s",
        len(days),
        f"{disclosed_aum[REAL_FUND_START] / CRORE:,.0f}",
        REAL_FUND_START,
        nav["direct"][end_day],
        end_day,
    )
    return LiveDemo(
        sm, scheme, disclosed_aum[REAL_FUND_START], start_navs, days, holdings, disclosed_aum, end_day, notes
    )


def calibrate_rules(rule_pack: dict[str, Any], demo: LiveDemo) -> dict[str, Any]:
    """Set the house limits to this fund's size and style, as its CIO would.

    The example house rules assume a mid-sized scheme. A ₹1.6 lakh crore fund cannot sell 80% of
    its book in five sessions at 20% of volume, and a value fund can run a larger financials
    weight, so each soft limit is set a notch beyond the worst the real fund itself reached in its
    monthly disclosures. SEBI limits are never changed.
    """
    from math import ceil, floor

    from shadowpf.domain.liquidity import LiquidityParams, sellable_within
    from shadowpf.domain.portfolio import PortfolioState, Position
    from shadowpf.domain.valuation import value_portfolio

    m = demo.sm.market
    worst_sellable, worst_sector, worst_share = 1.0, "", 0.0
    for as_of, held in sorted(demo.holdings.items()):
        on = next((d for d in m.calendar if d >= as_of), None)
        if on is None or not held:
            continue
        st = PortfolioState(as_of=on, cash=Decimal(0))
        for iid, q, _ in held:
            st.positions[iid] = Position(iid, q, D(0), on)
        invested = sum((p.total_value for p in value_portfolio(st, m, on).positions), Decimal(0))
        st.cash = max(Decimal(0), demo.disclosed_aum.get(as_of, invested) - invested)
        val = value_portfolio(st, m, on)
        by_sector: dict[str, Decimal] = {}
        for p in val.positions:
            if p.instrument.asset_class is AssetClass.EQUITY:
                k = p.instrument.sector or ""
                by_sector[k] = by_sector.get(k, Decimal(0)) + p.total_value
        sector, value = max(by_sector.items(), key=lambda kv: kv[1])
        share = float(value / val.net_assets)
        sellable = float(sellable_within(val, m, 5, LiquidityParams()))
        worst_sellable = min(worst_sellable, sellable)
        if share > worst_share:
            worst_sector, worst_share = sector, share
    rules = []
    for r in rule_pack["rules"]:
        r = dict(r)
        if r["id"] == "sellable-5d" and worst_sellable < float(r["limit"]) + 0.05:
            r["limit"] = max(0.15, floor(worst_sellable * 0.8 * 20) / 20)
            r["citation"] = (
                f"House rule sized to the fund: at its lowest the real fund could sell {worst_sellable:.0%} of its "
                f"book in 5 sessions at 20% of volume; the floor is set at {r['limit']:.0%}"
            )
        if r["id"] == "sector-house" and worst_share + 0.03 > float(r["limit"]):
            r["limit"] = ceil((worst_share + 0.05) * 20) / 20
            r["citation"] = (
                f"House rule sized to the fund: the real fund held up to {worst_share:.0%} of NAV in "
                f"{worst_sector}; no sector above {r['limit']:.0%}"
            )
        rules.append(r)
    log.info(
        "house limits: real fund sellable in 5 days at least %.0f%%, largest sector up to %s %.0f%%",
        worst_sellable * 100,
        worst_sector,
        worst_share * 100,
    )
    return {**rule_pack, "rules": rules}


def _fields(inst: Instrument) -> dict[str, Any]:
    return {f: getattr(inst, f) for f in inst.__dataclass_fields__}


def _real_fund_days(
    cal: list[date], nav: dict[str, dict[date, Decimal]], aum: dict[date, Decimal]
) -> list[RealFundDay]:
    """The real fund's daily AUM and flows, from its NAVs and month-end AUMs.

    Units outstanding are known at each month end (AUM / NAV); between disclosures they move in a
    straight line, so the month's net flow is spread over its sessions. Gross redemptions are taken
    as 1.2% of AUM a month (typical for an equity fund) and gross subscriptions as net flow plus
    redemptions, 45% of them SIPs. Totals per month match the published AUM; the daily pattern is an
    estimate, which the data source records.
    """
    direct = nav["direct"]
    days_nav = sorted(direct)

    def nav_on(d: date) -> Decimal:
        i = bisect.bisect_right(days_nav, d)
        return direct[days_nav[max(0, i - 1)]]

    pts = sorted((d, float(a / nav_on(d))) for d, a in aum.items())
    if len(pts) >= 2:  # carry the last month's pace past the last disclosure
        (d0, u0), (d1, u1) = pts[-2], pts[-1]
        slope = (u1 - u0) / max(1, (d1 - d0).days)
        pts.append((d1 + timedelta(days=60), u1 + slope * 60))
    rng = np.random.default_rng(7)
    out = []
    prev = REAL_FUND_START
    for d in cal:
        if d <= REAL_FUND_START:
            continue
        n = {p: nav[p][d] for p in nav}
        u_prev, u_now = _interp(pts, prev), _interp(pts, d)
        aum_before = Decimal(f"{u_prev * float(n['direct']):.2f}")
        net = (u_now - u_prev) * float(n["direct"])
        red = float(aum_before) * 0.012 / 21 * float(rng.uniform(0.7, 1.3))
        subs = net + red
        if subs < 0:
            red, subs = red - subs, 0.0
        out.append(
            RealFundDay(
                on=d,
                aum=aum_before,
                sip=D(f"{subs * 0.45:.2f}"),
                lumpsum=D(f"{subs * 0.55:.2f}"),
                redemptions=D(f"{red:.2f}"),
                exit_load_share=D("0.15"),
                nav=n,
                plan_share_of_flows={"direct": D("0.55"), "regular": D("0.45")},
            )
        )
        prev = d
    return out


def _corporate_actions(
    fetch: pub.Fetcher, m: MarketData, start: date, end: date, today: date, notes: list[str]
) -> list[CorporateAction]:
    """Dividends, splits and bonuses of NSE shares and trust distributions, cross-checked against
    the price change on the ex-date so a wrong event cannot silently move a portfolio."""
    targets = [
        x for x in m.instruments.values() if x.asset_class in (AssetClass.EQUITY, AssetClass.REIT, AssetClass.INVIT)
    ]

    def one(inst: Instrument) -> tuple[Instrument, pub.ChartSeries | None]:
        try:
            return inst, pub.yahoo_chart(fetch, pub.nse_yahoo_symbol(inst.symbol), start, end, today)
        except Exception:
            return inst, None

    out: list[CorporateAction] = []
    missing = 0
    with ThreadPoolExecutor(max_workers=6) as pool:
        for inst, ch in pool.map(one, targets):
            if ch is None:
                missing += 1
                continue
            later_splits = sorted(ch.splits.items())
            for ex, ratio in later_splits:
                if not start <= ex <= end:
                    continue
                prev = m.previous_trading_day(ex)
                p0 = m.price(inst.id, prev) if prev else None
                p1 = m.bar(inst.id, ex)
                if p0 is None or p1 is None or not 0.7 < float(p0 / p1.close) / float(ratio) < 1.3:
                    notes.append(f"{inst.symbol}: split {ratio} on {ex} not confirmed by prices; ignored")
                    continue
                out.append(
                    CorporateAction(inst.id, CorporateActionType.SPLIT, ex, ratio, None, f"Split/bonus {ratio}:1")
                )
            for ex, amt in ch.dividends.items():
                if not start <= ex <= end or not m.is_trading_day(ex):
                    continue
                # Yahoo restates dividends for later splits; put them back in the shares of the day.
                for sx, ratio in later_splits:
                    if sx > ex:
                        amt *= ratio
                px = m.price(inst.id, ex)
                if px is None or amt > px * Decimal("0.25"):
                    continue
                kind = (
                    CorporateActionType.DIVIDEND
                    if inst.asset_class is AssetClass.EQUITY
                    else CorporateActionType.DISTRIBUTION
                )
                out.append(
                    CorporateAction(
                        inst.id,
                        kind,
                        ex,
                        amt.quantize(Decimal("0.01")),
                        m.next_trading_day(ex, 15),
                        "Dividend" if kind is CorporateActionType.DIVIDEND else "Distribution",
                    )
                )
    if missing:
        notes.append(f"corporate actions unavailable for {missing} of {len(targets)} securities")
    log.info("corporate actions: %d (%d securities without data)", len(out), missing)
    return out


__all__ = ["AMFI_CODES", "REAL_FUND_START", "SCHEME", "SOURCE", "LiveDemo", "build", "calibrate_rules"]
