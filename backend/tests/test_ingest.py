"""Loading a new day from files into the database, then running the daily cycle on it."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

pytestmark = pytest.mark.usefixtures("seeded")


def test_load_a_day_from_files_then_run_the_cycle(tmp_path) -> None:
    from shadowpf.adapters.files import FilesAdapter
    from shadowpf.db.models import (
        Cohort,
        IndexLevelRow,
        InstrumentRow,
        PortfolioDay,
        PriceRow,
        RealFundDayRow,
        TradingDay,
    )
    from shadowpf.db.session import owner_session
    from shadowpf.services.cycle import run_cohort_day
    from shadowpf.services.ingest import store_day, store_real_fund

    with owner_session() as s:
        cohort = s.scalars(select(Cohort).where(Cohort.status == "active")).one()
        last = cohort.last_run_date
        nxt = s.scalar(select(TradingDay.on).where(TradingDay.on > last).order_by(TradingDay.on).limit(1))
        prices = s.execute(
            select(PriceRow.instrument_id, PriceRow.close, PriceRow.volume).where(PriceRow.on == last)
        ).all()
        levels = s.execute(select(IndexLevelRow.index, IndexLevelRow.level).where(IndexLevelRow.on == last)).all()
        prev_rf = s.get(RealFundDayRow, (cohort.scheme_id, last))
        equity = s.scalars(select(InstrumentRow).where(InstrumentRow.asset_class == "equity").limit(1)).one()
        sector_before = equity.data["sector"]
        cid = cohort.id

    (tmp_path / "prices").mkdir()
    lines = ["instrument_id,close,volume"]
    lines += [f"{i},{(c * Decimal('1.004')).quantize(Decimal('0.01'))},{v}" for i, c, v in prices]
    lines.append("NOT-AN-INSTRUMENT,10,1")
    (tmp_path / "prices" / f"{nxt}.csv").write_text("\n".join(lines) + "\n")
    (tmp_path / "indices.csv").write_text(
        "index,date,level\n" + "".join(f"{ix},{nxt},{lv * Decimal('1.004')}\n" for ix, lv in levels)
    )
    navs = {k: (Decimal(str(v)) * Decimal("1.0035")).quantize(Decimal("0.0001")) for k, v in prev_rf.navs.items()}
    (tmp_path / "real_fund.csv").write_text(
        "scheme_id,date,subscriptions,sip,redemptions,"
        + ",".join(f"nav_{k}" for k in navs)
        + f"\n{cohort.scheme_id},{nxt},150000000,90000000,60000000,"
        + ",".join(f"{v:.4f}" for v in navs.values())
        + "\n"
    )

    files = FilesAdapter(tmp_path)
    with owner_session() as s:
        rep = store_day(s, files.fetch_day(nxt))
        assert rep.prices == len(prices) and any("unknown instruments" in n for n in rep.notes)
        row = store_real_fund(s, cohort.scheme_id, files.fetch_real_fund(cohort.scheme_id, nxt))
        # AUM was not supplied: rolled forward by NAV growth from the previous day plus its net flows
        plan = sorted(navs)[0]
        growth = navs[plan] / Decimal(str(prev_rf.navs[plan]))
        expected = (
            prev_rf.aum + prev_rf.sip + prev_rf.lumpsum + prev_rf.switch_in - prev_rf.redemptions - prev_rf.switch_out
        ) * growth
        assert abs(row.aum - expected) <= Decimal("0.01")
        assert row.sip == Decimal(90000000) and row.lumpsum == Decimal(60000000)
        assert "rolled forward" in row.source

    with owner_session() as s:
        # re-loading the same day is harmless, and never wipes the AMC's classification
        store_day(s, files.fetch_day(nxt))
        assert s.get(InstrumentRow, equity.id).data["sector"] == sector_before  # type: ignore[union-attr]
        report = run_cohort_day(s, cid, nxt)
        assert len(report["portfolios"]) == 13

    with owner_session() as s:
        days = s.scalars(select(PortfolioDay).where(PortfolioDay.on == nxt)).all()
        assert len(days) == 13
        assert s.get(Cohort, cid).last_run_date == nxt  # type: ignore[union-attr]
        fund = [d for d in days if d.summary.get("aum")]
        assert len(fund) == 1 and Decimal(fund[0].summary["aum"]) == row.aum
    assert nxt > date(2026, 6, 8)
