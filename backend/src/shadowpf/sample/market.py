"""A synthetic but realistic Indian market for demos and tests.

Everything here is invented: company names, codes and prices. Nothing refers to a real security,
so the sample can be shown publicly without being mistaken for real data. The statistics are
chosen to look like the Indian market (volatility by size band, sector co-movement, turnover,
dividend yields, a yield curve, money market rates, monthly index derivatives).

For real data, load NSE/AMFI end-of-day files through ``shadowpf.adapters`` instead.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

import numpy as np

from shadowpf.domain.fixed_income import add_months, price_from_yield
from shadowpf.domain.instruments import AssetClass, DayCount, Instrument, MarketCap, OptionType
from shadowpf.domain.market import Bar, CorporateAction, CorporateActionType, MarketData
from shadowpf.domain.money import D

SOURCE = "synthetic-sample"

# A handful of exchange holidays so the calendar is not just weekdays (invented, like the rest).
HOLIDAYS = {
    date(2025, 10, 2),
    date(2025, 10, 21),
    date(2025, 11, 5),
    date(2025, 12, 25),
    date(2026, 1, 26),
    date(2026, 3, 4),
    date(2026, 4, 3),
    date(2026, 5, 1),
    date(2026, 8, 26),
    date(2026, 10, 2),
    date(2026, 11, 9),
    date(2026, 12, 25),
    date(2027, 1, 26),
}

RIVERS = [
    "Aravali",
    "Kaveri",
    "Narmada",
    "Sahyadri",
    "Godavari",
    "Himgiri",
    "Vindhya",
    "Konkan",
    "Malabar",
    "Deccan",
    "Coromandel",
    "Satpura",
    "Nilgiri",
    "Ganga",
    "Yamuna",
    "Tapti",
    "Mahanadi",
    "Brahmaputra",
    "Chambal",
    "Sutlej",
    "Indus",
    "Krishna",
    "Tungabhadra",
    "Pamba",
    "Periyar",
    "Sabarmati",
    "Luni",
    "Betwa",
    "Kosi",
    "Gomti",
    "Sharavati",
    "Bhima",
    "Pennar",
    "Vaigai",
    "Teesta",
    "Ravi",
    "Beas",
    "Jhelum",
    "Chenab",
    "Subarnarekha",
]

SECTORS: list[tuple[str, int, list[str], float]] = [
    # sector, count, name suffixes, sector volatility (annual)
    ("Financials", 22, ["Bank", "Finance", "Capital", "Housing Finance", "Insurance", "Small Finance Bank"], 0.10),
    ("Information Technology", 12, ["Software", "Infotech", "Digital", "Systems"], 0.12),
    ("Consumer Staples", 10, ["Foods", "Consumer", "Beverages", "Agro"], 0.07),
    ("Consumer Discretionary", 12, ["Retail", "Fashion", "Hotels", "Durables"], 0.11),
    ("Automobiles", 9, ["Motors", "Auto", "Tyres", "Auto Components"], 0.12),
    ("Health Care", 11, ["Pharma", "Healthcare", "Life Sciences", "Hospitals"], 0.09),
    ("Industrials", 14, ["Engineering", "Infra", "Electricals", "Defence", "Logistics"], 0.13),
    ("Materials", 12, ["Steel", "Cement", "Chemicals", "Metals", "Paints"], 0.13),
    ("Energy", 8, ["Petroleum", "Gas", "Oil", "Energy"], 0.12),
    ("Utilities", 6, ["Power", "Transmission", "Renewables"], 0.11),
    ("Telecom", 4, ["Telecom", "Communications"], 0.10),
    ("Real Estate", 5, ["Realty", "Estates", "Developers"], 0.16),
]

LOT_VALUE = 1_500_000  # NSE derivative contracts are sized at roughly ₹15 lakh


@dataclass
class SampleMarket:
    market: MarketData
    start: date
    end: date
    equities: list[str] = field(default_factory=list)
    large: list[str] = field(default_factory=list)
    mid: list[str] = field(default_factory=list)
    small: list[str] = field(default_factory=list)
    shares_outstanding: dict[str, float] = field(default_factory=dict)
    gsecs: list[str] = field(default_factory=list)
    corporate_bonds: list[str] = field(default_factory=list)
    tbills: list[str] = field(default_factory=list)
    cps_cds: list[str] = field(default_factory=list)
    reits: list[str] = field(default_factory=list)
    invits: list[str] = field(default_factory=list)
    overseas: list[str] = field(default_factory=list)
    index_futures: list[str] = field(default_factory=list)
    stock_calls: list[str] = field(default_factory=list)


def trading_days(start: date, end: date) -> list[date]:
    out, d = [], start
    while d <= end:
        if d.weekday() < 5 and d not in HOLIDAYS:
            out.append(d)
        d += timedelta(days=1)
    return out


def last_tuesday(year: int, month: int, cal: set[date]) -> date:
    d = add_months(date(year, month, 1), 1) - timedelta(days=1)
    while d.weekday() != 1:
        d -= timedelta(days=1)
    while d not in cal:  # holiday: expiry moves to the previous trading day
        d -= timedelta(days=1)
    return d


def _isin(prefix: str, n: int) -> str:
    return f"{prefix}{n:07d}"[:12]


def build(start: date = date(2025, 10, 1), end: date = date(2026, 12, 18), seed: int = 20260518) -> SampleMarket:
    rng = np.random.default_rng(seed)
    cal = trading_days(start, end)
    future_cal = trading_days(end + timedelta(days=1), end + timedelta(days=120))
    m = MarketData()
    m.set_calendar(cal + future_cal)
    n = len(cal)
    out = SampleMarket(market=m, start=start, end=end)

    # ---------------------------------------------------------------- equities
    # Market factor: about 12% a year, 13% volatility, with a correction in late summer 2026.
    noise = rng.normal(0, 0.13 / math.sqrt(252), n)
    mkt = 0.11 / 252 + noise - noise.mean()  # demeaned so the sample year is neither a boom nor a bust
    for i, d in enumerate(cal):
        if date(2026, 8, 3) <= d <= date(2026, 9, 18):
            mkt[i] += -0.0045  # a sharp correction that tests risk management
        if date(2026, 10, 5) <= d <= date(2026, 11, 13):
            mkt[i] += 0.0016
    names_used: set[str] = set()
    k = 0
    specs = []
    for sector, count, suffixes, svol in SECTORS:
        sf = rng.normal(0, svol / math.sqrt(252), n)
        for j in range(count):
            for _ in range(50):
                name = f"{RIVERS[rng.integers(len(RIVERS))]} {suffixes[j % len(suffixes)]}"
                if name not in names_used:
                    break
            names_used.add(name)
            mcap_cr = float(math.exp(rng.normal(math.log(60_000), 0.85)))
            specs.append((sector, name, sf, mcap_cr))
            k += 1
    specs.sort(key=lambda x: -x[3])
    for rank, (sector, name, sf, mcap_cr) in enumerate(specs, start=1):
        band = MarketCap.LARGE if rank <= 40 else MarketCap.MID if rank <= 85 else MarketCap.SMALL
        idio_vol = {MarketCap.LARGE: 0.17, MarketCap.MID: 0.25, MarketCap.SMALL: 0.33}[band]
        beta = float(rng.uniform(0.75, 1.25)) * (1.0 if band is MarketCap.LARGE else 1.1)
        alpha = rng.normal(0.0, 0.05) / 252
        idio = rng.normal(alpha, idio_vol / math.sqrt(252), n)
        rets = beta * mkt + sf + idio
        p0 = float(math.exp(rng.uniform(math.log(80), math.log(4500))))
        closes = p0 * np.exp(np.cumsum(rets - 0.5 * (rets.std() ** 2)))
        turnover_cr = {MarketCap.LARGE: 1100.0, MarketCap.MID: 240.0, MarketCap.SMALL: 45.0}[band]
        turnover_cr *= float(math.exp(rng.normal(0, 0.45)))
        sym = "".join(w[:4] for w in name.upper().split())[:10]
        iid = _isin("INE9S", rank * 10 + 1)
        indices = {"NIFTY500_TRI"} | ({"NIFTY50"} if rank <= 50 else set())
        inst = Instrument(
            iid,
            sym,
            name + " Ltd",
            AssetClass.EQUITY,
            sector=sector,
            market_cap=band,
            issuer=name + " Ltd",
            group=name.split()[0] + " Group",
            indices=frozenset(indices),
        )
        m.add_instrument(inst)
        vols = turnover_cr * 1e7 / closes * np.exp(rng.normal(0, 0.35, n))
        m.add_bars(
            iid,
            [
                (d, Bar(close=D(f"{c:.2f}"), volume=D(int(v)), vwap=D(f"{c * (1 + rng.normal(0, 0.002)):.2f}")))
                for d, c, v in zip(cal, closes, vols, strict=True)
            ],
        )
        out.equities.append(iid)
        {MarketCap.LARGE: out.large, MarketCap.MID: out.mid, MarketCap.SMALL: out.small}[band].append(iid)
        out.shares_outstanding[iid] = mcap_cr * 1e7 / p0
        # dividends: most companies pay once a year
        if rng.random() < 0.7:
            ex = cal[int(rng.integers(20, n - 5))]
            dps = closes[cal.index(ex)] * float(rng.uniform(0.004, 0.022))
            m.corporate_actions.append(
                CorporateAction(
                    iid, CorporateActionType.DIVIDEND, ex, D(f"{dps:.2f}"), m.next_trading_day(ex, 12), "Final dividend"
                )
            )

    # One split and one bonus, so corporate actions are exercised end to end.
    split_id, bonus_id = out.mid[3], out.large[12]
    for iid, kind, ratio, when in (
        (split_id, CorporateActionType.SPLIT, 5, date(2026, 7, 14)),
        (bonus_id, CorporateActionType.BONUS, 1, date(2026, 10, 20)),
    ):
        ex = next((d for d in cal if d >= when), None)
        if ex is None:
            continue
        factor = ratio if kind is CorporateActionType.SPLIT else ratio + 1
        series = m.bars[iid]
        for d in list(series):
            if d >= ex:
                b = series[d]
                series[d] = Bar(
                    close=D(f"{float(b.close) / factor:.2f}"),
                    volume=b.volume * factor,
                    vwap=D(f"{float(b.vwap or b.close) / factor:.2f}"),
                )
        m.add_bars(iid, [])
        m.corporate_actions.append(
            CorporateAction(
                iid, kind, ex, D(ratio), None, f"{'Split 1:' + str(ratio) if factor == ratio else 'Bonus 1:1'}"
            )
        )

    # ---------------------------------------------------------------- indices
    closes = {i: np.array([float(m.bars[i][d].close) for d in cal]) for i in out.equities}
    divs = {i: np.zeros(n) for i in out.equities}
    adj = {i: np.ones(n) for i in out.equities}
    for ca in m.corporate_actions:
        t = cal.index(ca.ex_date)
        if ca.kind is CorporateActionType.DIVIDEND:
            divs[ca.instrument_id][t] = float(ca.value)
        elif ca.kind is CorporateActionType.SPLIT:
            adj[ca.instrument_id][t] = float(ca.value)
        elif ca.kind is CorporateActionType.BONUS:
            adj[ca.instrument_id][t] = 1 + float(ca.value)
    tr = {
        i: np.concatenate([[0.0], (closes[i][1:] * adj[i][1:] + divs[i][1:]) / closes[i][:-1] - 1])
        for i in out.equities
    }
    pr = {i: np.concatenate([[0.0], (closes[i][1:] * adj[i][1:]) / closes[i][:-1] - 1]) for i in out.equities}
    w0 = {i: out.shares_outstanding[i] * closes[i][0] for i in out.equities}

    def index_series(members: list[str], rets: dict[str, np.ndarray], base: float) -> list[Decimal]:
        w = np.array([w0[i] for i in members])
        level = [base]
        weights = w / w.sum()
        for t in range(1, n):
            r = np.array([rets[i][t] for i in members])
            level.append(level[-1] * (1 + float(weights @ r)))
            weights = weights * (1 + r)
            weights /= weights.sum()
        return [D(f"{x:.2f}") for x in level]

    nifty50 = index_series(out.equities[:50], pr, 24_500.0)
    m.indices["NIFTY50"] = dict(zip(cal, nifty50, strict=True))
    m.indices["NIFTY500_TRI"] = dict(zip(cal, index_series(out.equities, tr, 36_800.0), strict=True))

    # ---------------------------------------------------------------- rates and debt
    repo = 0.0525
    y10 = 0.0655 + np.cumsum(rng.normal(0, 0.00025, n))
    short = repo + 0.0012 + np.cumsum(rng.normal(0, 0.00008, n))
    m.indices["TREPS_RATE"] = {d: D(f"{(short[t] - 0.0005) * 100:.2f}") for t, d in enumerate(cal)}

    def curve(t: int, years: float) -> float:
        return float(short[t] + (y10[t] - short[t]) * min(1.0, math.log1p(years) / math.log1p(10)))

    m.add_instrument(Instrument("TREPS", "TREPS", "TREPS (tri-party repo, CCIL)", AssetClass.TREPS))
    gsecs = [
        ("6.79% GS 2034", "0.0679", date(2024, 10, 7), date(2034, 10, 7), AssetClass.GSEC, 0.0),
        ("7.10% GS 2034", "0.0710", date(2024, 4, 8), date(2034, 4, 8), AssetClass.GSEC, 0.0),
        ("7.18% GS 2033", "0.0718", date(2023, 8, 14), date(2033, 8, 14), AssetClass.GSEC, 0.0),
        ("6.92% GS 2039", "0.0692", date(2024, 11, 18), date(2039, 11, 18), AssetClass.GSEC, 0.0005),
        ("7.06% GS 2028", "0.0706", date(2023, 4, 10), date(2028, 4, 10), AssetClass.GSEC, 0.0),
        ("7.45% Maharashtra SDL 2034", "0.0745", date(2024, 3, 20), date(2034, 3, 20), AssetClass.SDL, 0.0035),
        ("7.32% Karnataka SDL 2031", "0.0732", date(2023, 9, 13), date(2031, 9, 13), AssetClass.SDL, 0.0030),
        ("7.20% Gujarat SDL 2029", "0.0720", date(2024, 1, 17), date(2029, 1, 17), AssetClass.SDL, 0.0025),
    ]
    for k, (name, cpn, iss, mat, ac, spread) in enumerate(gsecs, start=1):
        inst = Instrument(
            _isin("IN00S", k),
            name.replace(" ", "")[:12].upper(),
            name,
            ac,
            issuer="Government of India" if ac is AssetClass.GSEC else name.split()[1] + " Government",
            rating="SOV",
            coupon_rate=D(cpn),
            coupon_frequency=2,
            day_count=DayCount.THIRTY_360,
            issue_date=iss,
            maturity=mat,
            lot_size=10_000,
        )
        m.add_instrument(inst)
        m.add_bars(
            inst.id,
            [
                (
                    d,
                    Bar(
                        close=price_from_yield(inst, curve(t, (mat - d).days / 365) + spread, d),
                        volume=D(int(5e9 * rng.uniform(0.5, 1.5))),
                    ),
                )
                for t, d in enumerate(cal)
            ],
        )
        out.gsecs.append(inst.id)
    corps = [
        (
            "7.55% National Power Finance 2031",
            "0.0755",
            "National Power Finance Corp",
            "PSU Group",
            "Power finance",
            "AAA",
            date(2021, 7, 15),
            date(2031, 7, 15),
            0.0060,
        ),
        (
            "7.79% Rural Electrification 2030",
            "0.0779",
            "Rural Electrification Corp",
            "PSU Group",
            "Power finance",
            "AAA",
            date(2023, 5, 12),
            date(2030, 5, 12),
            0.0058,
        ),
        (
            "7.62% National Housing Bank 2029",
            "0.0762",
            "National Housing Bank",
            "PSU Group",
            "Housing finance",
            "AAA",
            date(2024, 2, 1),
            date(2029, 2, 1),
            0.0062,
        ),
        (
            "8.05% Kaveri Housing Finance 2029",
            "0.0805",
            "Kaveri Housing Finance Ltd",
            "Kaveri Group",
            "Housing finance",
            "AA+",
            date(2024, 6, 20),
            date(2029, 6, 20),
            0.0105,
        ),
        (
            "7.95% Deccan Capital 2028",
            "0.0795",
            "Deccan Capital Ltd",
            "Deccan Group",
            "NBFC",
            "AAA",
            date(2023, 11, 3),
            date(2028, 11, 3),
            0.0075,
        ),
        (
            "8.40% Konkan Infra 2030",
            "0.0840",
            "Konkan Infra Ltd",
            "Konkan Group",
            "Infrastructure",
            "AA",
            date(2025, 1, 30),
            date(2030, 1, 30),
            0.0150,
        ),
        (
            "7.70% Indus Telecom 2031",
            "0.0770",
            "Indus Telecom Ltd",
            "Indus Group",
            "Telecom",
            "AA+",
            date(2024, 9, 9),
            date(2031, 9, 9),
            0.0110,
        ),
        (
            "7.40% Malabar Bank Tier 2 2033",
            "0.0740",
            "Malabar Bank Ltd",
            "Malabar Group",
            "Banking",
            "AAA",
            date(2023, 3, 28),
            date(2033, 3, 28),
            0.0070,
        ),
    ]
    for k, (name, cpn, issuer, group, sector, rating, iss, mat, spread) in enumerate(corps, start=1):
        inst = Instrument(
            _isin("INE9B", k),
            name.split()[1][:6].upper() + str(mat.year)[2:],
            name,
            AssetClass.CORPORATE_BOND,
            issuer=issuer,
            group=group,
            sector=sector,
            rating=rating,
            coupon_rate=D(cpn),
            coupon_frequency=1,
            day_count=DayCount.ACT_365,
            issue_date=iss,
            maturity=mat,
            lot_size=100_000,
        )
        m.add_instrument(inst)
        m.add_bars(
            inst.id,
            [
                (
                    d,
                    Bar(
                        close=price_from_yield(
                            inst, curve(t, (mat - d).days / 365) + spread + float(rng.normal(0, 0.0003)), d
                        ),
                        volume=D(int(2e8 * rng.uniform(0.2, 1.5))),
                    ),
                )
                for t, d in enumerate(cal)
            ],
        )
        out.corporate_bonds.append(inst.id)
    # T-bills auctioned every Wednesday (91-day weekly; 182 and 364-day alternate weeks); CP and CD monthly.
    k = 0
    for t, d in enumerate(cal):
        if d.weekday() != 2:
            continue
        tenors = [91] + ([182] if (t // 5) % 2 == 0 else [364])
        for tenor in tenors:
            k += 1
            mat = d + timedelta(days=tenor)
            inst = Instrument(
                _isin("IN00T", k),
                f"TB{tenor}D{mat:%d%m%y}",
                f"{tenor}-day T-bill, {mat:%d %b %Y}",
                AssetClass.TBILL,
                issuer="Government of India",
                rating="SOV",
                maturity=mat,
            )
            m.add_instrument(inst)
            rows = []
            for u in range(t, n):
                dd = cal[u]
                if dd >= mat:
                    break
                rows.append(
                    (
                        dd,
                        Bar(
                            close=price_from_yield(inst, curve(u, (mat - dd).days / 365) + 0.0002, dd),
                            volume=D(int(3e9)),
                        ),
                    )
                )
            m.add_bars(inst.id, rows)
            out.tbills.append(inst.id)
    issuers = [
        ("Malabar Bank", AssetClass.CD, "Malabar Group", "Banking", 0.0035),
        ("Ganga Bank", AssetClass.CD, "Ganga Group", "Banking", 0.0040),
        ("Deccan Capital", AssetClass.CP, "Deccan Group", "NBFC", 0.0060),
        ("Sahyadri Finance", AssetClass.CP, "Sahyadri Group", "NBFC", 0.0070),
    ]
    k = 0
    for t, d in enumerate(cal):
        if t == 0 or cal[t - 1].month == d.month:
            continue
        for name, ac, group, sector, spread in issuers:
            k += 1
            mat = d + timedelta(days=91)
            kind = "CD" if ac is AssetClass.CD else "CP"
            inst = Instrument(
                _isin("INE9M", k),
                f"{name.split()[0][:5].upper()}{kind}{mat:%m%y}",
                f"{name} {kind}, {mat:%b %Y}",
                ac,
                issuer=f"{name} Ltd",
                group=group,
                sector=sector,
                rating="A1+",
                maturity=mat,
            )
            m.add_instrument(inst)
            rows = []
            for u in range(t, n):
                dd = cal[u]
                if dd >= mat:
                    break
                rows.append((dd, Bar(close=price_from_yield(inst, curve(u, (mat - dd).days / 365) + spread, dd))))
            m.add_bars(inst.id, rows)
            out.cps_cds.append(inst.id)

    # ---------------------------------------------------------------- REITs, InvITs, overseas
    trusts = [
        ("Kaveri Office REIT", AssetClass.REIT, 380.0, 0.062),
        ("Aravali Commercial REIT", AssetClass.REIT, 310.0, 0.068),
        ("Konkan Retail REIT", AssetClass.REIT, 140.0, 0.070),
        ("Grid Transmission InvIT", AssetClass.INVIT, 98.0, 0.110),
        ("Deccan Roads InvIT", AssetClass.INVIT, 112.0, 0.095),
        ("Indus Towers InvIT", AssetClass.INVIT, 104.0, 0.100),
    ]
    for k, (name, ac, p0, yld) in enumerate(trusts, start=1):
        iid = _isin("INE9R", k)
        inst = Instrument(
            iid,
            "".join(w[0] for w in name.split()) + ("REIT" if ac is AssetClass.REIT else "INV"),
            name,
            ac,
            issuer=name,
            sector="Real Estate" if ac is AssetClass.REIT else "Infrastructure",
        )
        m.add_instrument(inst)
        rets = 0.35 * mkt + rng.normal(0.08 / 252 - yld / 252, 0.12 / math.sqrt(252), n)
        closes_t = p0 * np.exp(np.cumsum(rets))
        m.add_bars(
            iid,
            [
                (d, Bar(close=D(f"{c:.2f}"), volume=D(int(4e7 / c * rng.uniform(0.5, 1.5)))))
                for d, c in zip(cal, closes_t, strict=True)
            ],
        )
        for q in range(4, n, 63):  # quarterly distributions
            m.corporate_actions.append(
                CorporateAction(
                    iid,
                    CorporateActionType.DISTRIBUTION,
                    cal[q],
                    D(f"{closes_t[q] * yld / 4:.2f}"),
                    m.next_trading_day(cal[q], 8),
                    "Quarterly distribution",
                )
            )
        (out.reits if ac is AssetClass.REIT else out.invits).append(iid)
    usd = 88.2 * np.exp(np.cumsum(rng.normal(0.02 / 252, 0.04 / math.sqrt(252), n)))
    m.fx["USD"] = {d: D(f"{x:.4f}") for d, x in zip(cal, usd, strict=True)}
    us_mkt = rng.normal(0.10 / 252, 0.15 / math.sqrt(252), n)
    overseas = [
        ("Northwind Cloud Inc", "NWCL", 410.0),
        ("Bluefin Semiconductors", "BFSM", 175.0),
        ("Orchard Devices Inc", "ORCD", 225.0),
        ("Summit Search Corp", "SMSC", 168.0),
        ("Harbor Health Inc", "HRBH", 96.0),
        ("Lattice Payments Inc", "LTPY", 288.0),
    ]
    for k, (name, sym, p0) in enumerate(overseas, start=1):
        iid = f"US9S{k:08d}"
        inst = Instrument(
            iid,
            sym,
            name,
            AssetClass.OVERSEAS_EQUITY,
            currency="USD",
            issuer=name,
            sector="Overseas technology" if k != 5 else "Overseas health care",
        )
        m.add_instrument(inst)
        rets = 1.1 * us_mkt + rng.normal(0.0, 0.22 / math.sqrt(252), n)
        closes_u = p0 * np.exp(np.cumsum(rets))
        m.add_bars(
            iid,
            [
                (d, Bar(close=D(f"{c:.2f}"), volume=D(int(3e7 * rng.uniform(0.6, 1.4)))))
                for d, c in zip(cal, closes_u, strict=True)
            ],
        )
        out.overseas.append(iid)

    # ---------------------------------------------------------------- derivatives
    calset = set(cal) | set(future_cal)
    months = sorted({(d.year, d.month) for d in cal} | {(future_cal[0].year, future_cal[0].month)})
    nifty_lot = 65
    for y, mo in months:
        expiry = last_tuesday(y, mo, calset)
        list_from = add_months(date(y, mo, 1), -2)
        fid = f"NIFTY-F-{expiry:%y%m}"
        m.add_instrument(
            Instrument(
                fid,
                f"NIFTY{expiry:%y%b}FUT".upper(),
                f"Nifty 50 futures, {expiry:%b %Y}",
                AssetClass.INDEX_FUTURE,
                underlying="NIFTY50",
                lot_size=nifty_lot,
                expiry=expiry,
                indices=frozenset({"NIFTY50"}),
            )
        )
        rows = []
        for t, d in enumerate(cal):
            if d < list_from or d > expiry:
                continue
            tau = (expiry - d).days / 365
            px = float(nifty50[t]) * math.exp((short[t] + 0.004) * tau)
            rows.append((d, Bar(close=D(f"{px:.2f}"), volume=D(int(8e6 * rng.uniform(0.6, 1.4))))))
        m.add_bars(fid, rows)
        out.index_futures.append(fid)
        # covered-call candidates: monthly calls on the ten largest stocks, struck 5% and 10% out of the money
        for iid in out.large[:10]:
            if list_from < cal[0]:
                t0 = 0
            else:
                t0 = next((t for t, d in enumerate(cal) if d >= list_from), None)
                if t0 is None:
                    continue
            s0 = float(m.bars[iid][cal[t0]].close)
            under = m.instruments[iid]
            lot = max(25, round(LOT_VALUE / s0 / 25) * 25)
            for otm in (1.05, 1.10):
                strike = _round_strike(s0 * otm)
                oid = f"{under.symbol[:8]}-C{int(strike)}-{expiry:%y%m}"
                if oid in m.instruments:
                    continue
                inst = Instrument(
                    oid,
                    f"{under.symbol[:8]}{expiry:%y%b}{int(strike)}CE".upper(),
                    f"{under.name.replace(' Ltd', '')} {int(strike)} call, {expiry:%b %Y}",
                    AssetClass.STOCK_OPTION,
                    underlying=iid,
                    lot_size=lot,
                    expiry=expiry,
                    strike=D(strike),
                    option_type=OptionType.CALL,
                )
                m.add_instrument(inst)
                rows = []
                closes_s = closes[iid]
                for t, d in enumerate(cal):
                    if t < t0 or d > expiry:
                        continue
                    tau = max((expiry - d).days, 0) / 365
                    sigma = 0.24 if under.market_cap is MarketCap.LARGE else 0.3
                    prem = _bs_call(float(closes_s[t]), strike, tau, short[t], sigma)
                    rows.append((d, Bar(close=D(f"{max(prem, 0.05):.2f}"), volume=D(int(lot * 400)))))
                m.add_bars(oid, rows)
                out.stock_calls.append(oid)
    return out


def _round_strike(x: float) -> float:
    step = 5 if x < 250 else 10 if x < 1000 else 20 if x < 2500 else 50
    return float(round(x / step) * step)


def _bs_call(s: float, k: float, tau: float, r: float, sigma: float) -> float:
    if tau <= 0:
        return max(s - k, 0.0)
    d1 = (math.log(s / k) + (r + 0.5 * sigma**2) * tau) / (sigma * math.sqrt(tau))
    d2 = d1 - sigma * math.sqrt(tau)
    cdf = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))  # noqa: E731
    return s * cdf(d1) - k * math.exp(-r * tau) * cdf(d2)


__all__ = ["SOURCE", "SampleMarket", "build", "trading_days"]
