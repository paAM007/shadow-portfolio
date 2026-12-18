"""A small, fully deterministic market used across the domain tests."""

from __future__ import annotations

import math
import os
import uuid
from collections.abc import Iterator
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from shadowpf.domain.engine import PlanConfig, SchemeConfig, inception_state
from shadowpf.domain.instruments import AssetClass, DayCount, Instrument, MarketCap, OptionType
from shadowpf.domain.market import Bar, MarketData
from shadowpf.domain.money import CRORE, D
from shadowpf.domain.scheme import load_rule_pack

START = date(2026, 1, 5)


def weekdays(start: date, n: int) -> list[date]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def path(base: float, drift: float, wiggle: float, n: int, phase: float = 0.0) -> list[Decimal]:
    return [D(f"{base * (1 + drift * i / n + wiggle * math.sin(i / 3 + phase)):.2f}") for i in range(n)]


def build_market(n_days: int = 60) -> MarketData:
    m = MarketData()
    days = weekdays(START, n_days)
    m.set_calendar(days)
    stocks = [
        ("INE001A01036", "BANKA", "Alpha Bank", "Financials", MarketCap.LARGE, 1500.0, 0.10, 0.01, 2_000_000),
        (
            "INE002A01018",
            "SOFTB",
            "Beta Software",
            "Information Technology",
            MarketCap.LARGE,
            1800.0,
            -0.05,
            0.015,
            1_500_000,
        ),
        ("INE003A01024", "FINC", "Gamma Finance", "Financials", MarketCap.MID, 600.0, 0.20, 0.02, 400_000),
        ("INE004A01022", "ENRD", "Delta Energy", "Energy", MarketCap.SMALL, 250.0, 0.05, 0.03, 50_000),
    ]
    extra_sectors = [
        "Consumer Staples",
        "Industrials",
        "Health Care",
        "Materials",
        "Utilities",
        "Telecom",
        "Consumer Discretionary",
        "Automobiles",
    ]
    for k, sec in enumerate(extra_sectors):
        stocks.append(
            (
                f"INE1{k:02d}B01010",
                f"STK{k}",
                f"Stock {k} Ltd",
                sec,
                MarketCap.LARGE if k < 5 else MarketCap.MID,
                500.0 + 100 * k,
                0.02 * (k - 3),
                0.01 + 0.002 * k,
                1_000_000,
            )
        )
    for isin, sym, name, sector, cap, px, drift, wig, vol in stocks:
        m.add_instrument(
            Instrument(
                isin,
                sym,
                name,
                AssetClass.EQUITY,
                sector=sector,
                market_cap=cap,
                issuer=name,
                indices=frozenset({"NIFTY500_TRI", "NIFTY50"})
                if cap is MarketCap.LARGE
                else frozenset({"NIFTY500_TRI"}),
            )
        )
        m.add_bars(
            isin, [(d, Bar(close=p, volume=D(vol))) for d, p in zip(days, path(px, drift, wig, n_days, len(sym)))]
        )
    m.add_instrument(
        Instrument(
            "IN0020230085",
            "GS2033",
            "7.18% GOI 2033",
            AssetClass.GSEC,
            issuer="Government of India",
            rating="SOV",
            coupon_rate=D("0.0718"),
            coupon_frequency=2,
            day_count=DayCount.THIRTY_360,
            issue_date=date(2023, 8, 14),
            maturity=date(2033, 8, 14),
            lot_size=10000,
        )
    )
    m.add_bars("IN0020230085", [(d, Bar(close=D("102.40") + D(i) / 100, volume=D(0))) for i, d in enumerate(days)])
    m.add_instrument(
        Instrument(
            "INE134E08LX5",
            "PFC2031",
            "7.55% PFC 2031",
            AssetClass.CORPORATE_BOND,
            issuer="Power Finance Corp",
            group="Government PSU",
            sector="Financial Services",
            rating="AAA",
            coupon_rate=D("0.0755"),
            coupon_frequency=1,
            day_count=DayCount.ACT_365,
            issue_date=date(2021, 7, 15),
            maturity=date(2031, 7, 15),
            lot_size=100000,
        )
    )
    m.add_bars("INE134E08LX5", [(d, Bar(close=D("101.10"))) for d in days])
    tb_mat = days[30]
    m.add_instrument(
        Instrument(
            "IN002025X999",
            "TB91",
            "91-day T-bill",
            AssetClass.TBILL,
            issuer="Government of India",
            rating="SOV",
            maturity=tb_mat,
        )
    )
    for i, d in enumerate(days[:31]):
        dtm = (tb_mat - d).days
        m.add_bar("IN002025X999", d, Bar(close=D(f"{100 / (1 + 0.0645 * dtm / 365):.4f}")))
    m.add_instrument(Instrument("TREPS", "TREPS", "TREPS (CCIL)", AssetClass.TREPS))
    m.indices["TREPS_RATE"] = {d: D("6.40") for d in days}
    m.add_instrument(
        Instrument(
            "INE041025011", "EMBREIT", "Embassy-like REIT", AssetClass.REIT, issuer="Office REIT", sector="Real Estate"
        )
    )
    m.add_bars("INE041025011", [(d, Bar(close=D("380"), volume=D(300_000))) for d in days])
    m.add_instrument(Instrument("INE0GGX23010", "PGINVIT", "Grid InvIT", AssetClass.INVIT, issuer="Grid InvIT"))
    m.add_bars("INE0GGX23010", [(d, Bar(close=D("95"), volume=D(500_000))) for d in days])
    m.add_instrument(
        Instrument("US0231351067", "ALPH", "Alpha Inc", AssetClass.OVERSEAS_EQUITY, currency="USD", issuer="Alpha Inc")
    )
    m.add_bars(
        "US0231351067", [(d, Bar(close=p, volume=D(5_000_000))) for d, p in zip(days, path(180.0, 0.08, 0.01, n_days))]
    )
    m.fx["USD"] = {d: D("88.50") for d in days}
    nifty = path(24000.0, 0.03, 0.008, n_days)
    m.indices["NIFTY50"] = dict(zip(days, nifty))
    m.indices["NIFTY500_TRI"] = dict(zip(days, path(30000.0, 0.035, 0.009, n_days, 1.0)))
    expiry = days[40]
    m.add_instrument(
        Instrument(
            "NIFTY-FUT-1",
            "NIFTYFUT",
            "Nifty 50 futures",
            AssetClass.INDEX_FUTURE,
            underlying="NIFTY50",
            lot_size=75,
            expiry=expiry,
        )
    )
    m.add_bars("NIFTY-FUT-1", [(d, Bar(close=p + D(40), volume=D(10_000_000))) for d, p in zip(days[:41], nifty[:41])])
    m.add_instrument(
        Instrument(
            "BANKA-C1600",
            "BANKA1600CE",
            "Alpha Bank 1600 call",
            AssetClass.STOCK_OPTION,
            underlying="INE001A01036",
            lot_size=500,
            expiry=expiry,
            strike=D(1600),
            option_type=OptionType.CALL,
        )
    )
    m.add_bars("BANKA-C1600", [(d, Bar(close=D("12.50"), volume=D(1_000_000))) for d in days[:41]])
    return m


@pytest.fixture()
def market() -> MarketData:
    return build_market()


@pytest.fixture()
def config() -> SchemeConfig:
    return SchemeConfig(
        scheme_id="demo-flexi",
        name="Demo Flexi Cap Fund",
        category="flexi_cap",
        benchmark="NIFTY500_TRI",
        plans=(PlanConfig("direct", D("0.0068")), PlanConfig("regular", D("0.0162"))),
        rule_pack=load_rule_pack("flexi_cap"),
        amc={"overseas_headroom_inr": str(50 * CRORE)},
        cash_sweep=False,  # most tests look at bank cash directly; the sweep has its own test
    )


@pytest.fixture()
def state(config, market):
    """₹100 Cr scheme: about 72% in twelve stocks, the rest in cash."""
    prices = {
        iid: market.price(iid, START)
        for iid, inst in market.instruments.items()
        if inst.asset_class is AssetClass.EQUITY
    }
    holdings = {iid: (D(6) * CRORE / px).to_integral_value() for iid, px in prices.items()}
    s = inception_state(
        config,
        market,
        START,
        D(100) * CRORE,
        {"direct": D("0.55"), "regular": D("0.45")},
        {"direct": D("64.0500"), "regular": D("58.9100")},
        holdings,
    )
    return s


# ------------------------------------------------------------------------------------ database
# Tests that need PostgreSQL use the ``seeded`` fixture. Point it at a disposable database:
#
#   SHADOWPF_TEST_OWNER_URL=postgresql+psycopg://shadowpf_owner:owner@localhost:5432/shadowpf_test
#   SHADOWPF_TEST_APP_URL=postgresql+psycopg://shadowpf_app:app@localhost:5432/shadowpf_test
#
# It migrates the schema and seeds three weeks of the demo programme. Without the variables those
# tests are skipped.
TEST_OWNER_URL = os.environ.get("SHADOWPF_TEST_OWNER_URL")
TEST_APP_URL = os.environ.get("SHADOWPF_TEST_APP_URL")
TEST_DEV_SECRET = "test-only-dev-secret-0123456789abcdef"


@pytest.fixture(scope="session")
def seeded() -> Iterator[dict[str, uuid.UUID]]:
    if not (TEST_OWNER_URL and TEST_APP_URL):
        pytest.skip("needs SHADOWPF_TEST_OWNER_URL and SHADOWPF_TEST_APP_URL")
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import select

    from shadowpf.core.settings import get_settings
    from shadowpf.db.models import Portfolio, User
    from shadowpf.db.session import owner_session, reset_engines
    from shadowpf.sample.seed import seed

    os.environ.update(
        SHADOWPF_DATABASE_OWNER_URL=TEST_OWNER_URL,
        SHADOWPF_DATABASE_URL=TEST_APP_URL,
        SHADOWPF_ENVIRONMENT="test",
        SHADOWPF_AUTH_MODE="dev",
        SHADOWPF_DEV_SECRET=TEST_DEV_SECRET,
    )
    get_settings.cache_clear()
    reset_engines()
    root = Path(__file__).resolve().parents[1]
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    command.upgrade(cfg, "head")
    seed(owner_session, end=date(2026, 6, 8))
    with owner_session() as s:
        ids = {p.code: p.id for p in s.scalars(select(Portfolio))}
        ids |= {f"user:{u.subject}": u.id for u in s.scalars(select(User))}
    yield ids
    reset_engines()
    get_settings.cache_clear()
