"""Load the sample market, the Demo Flexi Cap Fund and a 12-person cohort, then run the programme.

Every order goes through the same services the API uses (pre-trade checks, journal, audit log),
and every day goes through the same batch. The result is a realistic database to explore, and an
end-to-end test of the platform.
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from datetime import time as dtime
from pathlib import Path
from typing import Any

import numpy as np
import yaml
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from shadowpf.db.models import (
    BreachRow,
    Cohort,
    ComplianceReview,
    Job,
    JournalEntryRow,
    Portfolio,
    PortfolioDay,
    RealFundDayRow,
    RealFundHoldingRow,
    RoleAssignment,
    Scheme,
    User,
)
from shadowpf.domain.engine import SchemeConfig
from shadowpf.domain.money import CRORE, D
from shadowpf.domain.portfolio import PortfolioState, Position
from shadowpf.domain.rules import RulePack
from shadowpf.domain.scheme import RULEPACK_DIR, scheme_from_mapping
from shadowpf.domain.valuation import value_portfolio
from shadowpf.services import market_store
from shadowpf.services.audit_log import audit
from shadowpf.services.cycle import run_cohort_day, start_cohort
from shadowpf.services.orders import OrderError, place, reserved_cash

from . import market as sample_market
from .participants import PEOPLE, STYLES, Ctx, within_budget
from .real_fund import START_NAVS, simulate

log = logging.getLogger(__name__)

IST = timedelta(hours=5, minutes=30)


def ist(d: date, hh: int, mm: int = 0) -> datetime:
    """A wall-clock time in India on a given day, as an aware UTC datetime."""
    return (datetime.combine(d, dtime(hh, mm)) - IST).replace(tzinfo=UTC)


SCHEME: dict[str, Any] = {
    "id": "demo-flexi-cap",
    "name": "Demo Flexi Cap Fund",
    "category": "flexi_cap",
    "benchmark": "NIFTY500_TRI",
    "plans": [{"name": "direct", "ter": "0.0062"}, {"name": "regular", "ter": "0.0145"}],
    "rule_pack": "flexi_cap",
    "flows": {"mode": "percent_of_aum", "exit_load_rate": "0.01", "plan_share": {"direct": "0.55", "regular": "0.45"}},
    "amc": {"overseas_headroom_inr": str(600 * CRORE)},
}

STAFF = [
    ("demo:cio", "Rajiv Khanna", "cio@demo-amc.example", ["reviewer"]),
    ("demo:compliance", "Sunita Pillai", "compliance@demo-amc.example", ["compliance"]),
    ("demo:admin", "Programme Office", "cio-office@demo-amc.example", ["admin"]),
    ("demo:operator", "Platform Operations", "it-ops@demo-amc.example", ["operator"]),
]

COHORT_START = date(2026, 5, 18)
REAL_FUND_START = date(2026, 4, 30)


@dataclass
class SeedResult:
    cohort_id: uuid.UUID
    days_run: int
    orders: int
    rejected: int
    seconds: float


def reset_database(s: Session) -> None:
    """Drop all data (keeps the schema). Used only for the demo database."""
    tables = [
        "manager_assessments",
        "ai_summaries",
        "compliance_reviews",
        "journal_notes",
        "fills",
        "orders",
        "journal_entries",
        "breaches",
        "portfolio_days",
        "role_assignments",
        "portfolios",
        "cohorts",
        "real_fund_holdings",
        "real_fund_days",
        "schemes",
        "corporate_actions",
        "prices",
        "fx_rates",
        "index_levels",
        "trading_calendar",
        "instruments",
        "jobs",
        "users",
    ]
    s.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_truncate"))
    s.execute(text(f"TRUNCATE {', '.join(tables)}, audit_log RESTART IDENTITY CASCADE"))
    s.execute(text("ALTER TABLE audit_log ENABLE TRIGGER audit_log_no_truncate"))


def seed(
    s_factory: Any,
    end: date | None = None,
    reset: bool = True,
    data: str = "sample",
    cache_dir: Path | None = None,
) -> SeedResult:
    """``s_factory`` is a context manager factory yielding owner sessions (one per transaction).

    ``data``: ``sample`` is the synthetic market (offline, used by the tests); ``live`` downloads
    real NSE, AMFI and AMC data for Parag Parikh Flexi Cap Fund up to the latest published session.
    """
    t0 = time.time()
    rule_pack = yaml.safe_load((RULEPACK_DIR / "flexi_cap.yaml").read_text(encoding="utf-8"))
    if data == "live":
        from shadowpf.adapters.public import Fetcher

        from . import live

        demo = live.build(Fetcher(cache_dir), today=date.today(), end=end)
        for n in demo.notes:
            log.info("note: %s", n)
        sm, scheme_dict, src, end = demo.sm, demo.scheme, live.SOURCE, demo.end
        rule_pack = live.calibrate_rules(rule_pack, demo)
        start_row = RealFundDayRow(
            scheme_id=scheme_dict["id"],
            on=live.REAL_FUND_START,
            aum=demo.start_aum,
            navs={k: str(v) for k, v in demo.start_navs.items()},
            plan_share_of_flows={"direct": "0.55", "regular": "0.45"},
            source="amfi + AMC disclosure",
        )
        rf_days, day_source = demo.days, "amfi NAV; flows estimated from monthly AUM"
        holdings = {
            as_of: [(iid, q, v, (v / demo.disclosed_aum[as_of]).quantize(D("0.00000001"))) for iid, q, v in rows]
            for as_of, rows in demo.holdings.items()
        }
    else:
        end = end or date(2026, 12, 18)
        sm = sample_market.build(end=end)
        scheme_dict, src = SCHEME, sample_market.SOURCE
        log.info("simulating the real fund")
        rf = simulate(sm, scheme_from_mapping(SCHEME), REAL_FUND_START, end)
        start_row = RealFundDayRow(
            scheme_id=SCHEME["id"],
            on=REAL_FUND_START,
            aum=rf.days[0].aum,
            navs={k: str(v) for k, v in START_NAVS.items()},
            plan_share_of_flows={"direct": "0.55", "regular": "0.45"},
            source=src,
        )
        rf_days, day_source = rf.days, src
        holdings = {}
        for as_of, qty in rf.disclosures.items():
            dummy = PortfolioState(as_of=as_of, cash=D(0))
            for iid, q in qty.items():
                dummy.positions[iid] = Position(iid, q, D(0), as_of)
            val = value_portfolio(dummy, sm.market, as_of)
            aum = next((x.aum for x in rf.days if x.on == as_of), rf.days[0].aum)
            holdings[as_of] = [
                (pv.instrument.id, pv.quantity, pv.total_value, (pv.total_value / aum).quantize(D("0.00000001")))
                for pv in val.positions
            ]
    m = sm.market
    config = scheme_from_mapping(scheme_dict, RulePack.from_mapping(rule_pack))

    with s_factory() as s:
        if reset:
            reset_database(s)
        market_store.upsert_instruments(s, m.instruments.values(), src)
        market_store.upsert_calendar(s, m.calendar)
        market_store.upsert_prices(s, ((i, d, b) for i, ser in m.bars.items() for d, b in ser.items()), src)
        for cur, ser in m.fx.items():
            market_store.upsert_fx(s, cur, ser.items(), src)
        for ix, ser in m.indices.items():
            market_store.upsert_index(s, ix, ser.items(), src)
        market_store.insert_corporate_actions(s, m.corporate_actions, src)
        s.add(
            Scheme(
                id=scheme_dict["id"],
                name=scheme_dict["name"],
                category=scheme_dict["category"],
                benchmark=scheme_dict["benchmark"],
                config=scheme_dict,
                rule_pack=rule_pack,
            )
        )
        s.flush()
        s.add(start_row)
        for d in rf_days:
            s.add(
                RealFundDayRow(
                    scheme_id=scheme_dict["id"],
                    on=d.on,
                    aum=d.aum,
                    sip=d.sip,
                    lumpsum=d.lumpsum,
                    redemptions=d.redemptions,
                    exit_load_share=d.exit_load_share,
                    navs={k: str(v) for k, v in d.nav.items()},
                    plan_share_of_flows={k: str(v) for k, v in d.plan_share_of_flows.items()},
                    source=day_source,
                )
            )
        for as_of, rows in holdings.items():
            for iid, q, value, weight in rows:
                s.add(
                    RealFundHoldingRow(
                        scheme_id=scheme_dict["id"],
                        as_of=as_of,
                        instrument_id=iid,
                        quantity=q,
                        market_value=value,
                        weight=weight,
                    )
                )
        users: dict[str, User] = {}
        for code_people, (code, _, _) in zip(PEOPLE, STYLES, strict=True):
            subj = f"demo:{code.lower()}"
            u = User(subject=subj, name=code_people, email=f"{code.lower()}@demo-amc.example")
            s.add(u)
            users[code] = u
        staff_users = []
        for subj, name, email, roles in STAFF:
            u = User(subject=subj, name=name, email=email)
            s.add(u)
            staff_users.append((u, roles))
        s.flush()
        cohort = Cohort(
            scheme_id=scheme_dict["id"],
            name="Flexi Cap programme 2026-27",
            start_date=COHORT_START,
            end_date=date(2027, 5, 18),
            start_mode="copy",
            real_fund_visibility="mix",
            reviewer_visibility="live",
        )
        s.add(cohort)
        s.flush()
        for u, roles in staff_users:
            for r in roles:
                s.add(RoleAssignment(user_id=u.id, role=r, cohort_id=None))
        for code, style, _ in STYLES:
            u = users[code]
            s.add(RoleAssignment(user_id=u.id, role="participant", cohort_id=cohort.id))
            s.add(Portfolio(cohort_id=cohort.id, kind="shadow", code=code, owner_id=u.id, display_name=style))
        fund_name = scheme_dict["name"]
        s.add(Portfolio(cohort_id=cohort.id, kind="real_fund", code="FUND", owner_id=None, display_name=fund_name))
        s.flush()
        audit(
            s,
            "demo:admin",
            "cohort.created",
            "cohort",
            str(cohort.id),
            {"name": cohort.name, "participants": len(STYLES)},
            at=ist(COHORT_START - timedelta(days=4), 11, 5),
        )
        start_cohort(s, cohort, "demo:admin", market=m, at=ist(COHORT_START, 23, 15))
        cohort_id = cohort.id
        owners = {code: users[code].id for code, _, _ in STYLES}

    days = [d for d in m.calendar if COHORT_START < d <= end]
    rng = np.random.default_rng(5)
    review_rng = np.random.default_rng(11)
    reviewed: set[tuple[str, str]] = set()
    review_through = days[-11] if len(days) > 11 else (days[0] if days else COHORT_START)
    n_orders = n_rejected = 0
    for i, day in enumerate(days):
        with s_factory() as s:
            placed, rejected = _play_day(s, sm, config, cohort_id, owners, day, i, rng)
            _demo_reviews(s, cohort_id, day, review_through, reviewed, review_rng)
            n_orders += placed
            n_rejected += rejected
            run_cohort_day(s, cohort_id, day, market=m, at=ist(day, 23, 15))
        if i % 20 == 0:
            log.info("ran %s (%d/%d), %d orders so far", day, i + 1, len(days), n_orders)
    with s_factory() as s:
        _demo_operations(s, days, src)
    return SeedResult(cohort_id, len(days), n_orders, n_rejected, time.time() - t0)


def _demo_operations(s: Session, days: list[date], source: str) -> None:
    """The last few weeks of the nightly batch, as the operations screen would show them."""
    what = "NSE bhavcopy, index closes, AMFI NAV" if source == "nse_eod" else "sample market"
    for day in days[-15:]:
        s.add(
            Job(
                kind="load-market",
                payload={"source": source, "days": [f"{day}: {what}"], "problems": []},
                status="succeeded",
                run_after=ist(day, 23, 15),
                attempts=1,
                finished_at=ist(day, 23, 16),
            )
        )
        s.add(
            Job(
                kind="run-days",
                payload={"processed": 1, "days": [f"Flexi Cap programme 2026-27 {day}"], "until": day.isoformat()},
                status="succeeded",
                run_after=ist(day, 23, 16),
                attempts=1,
                finished_at=ist(day, 23, 18),
            )
        )


REVIEW_TEXT = {
    "accepted": [
        "Reason is specific and the shortfall is small and temporary. Accepted; no further action.",
        "Override is consistent with the stated liquidity plan. Accepted.",
        "Checked against the settlement ladder: the floor is restored within the week. Accepted.",
    ],
    "action_required": [
        "Second override of this house limit in a month. Bring the portfolio back inside the limit and "
        "explain the plan in a journal note.",
        "The reason does not say when the limit will be restored. Add a dated cure plan to the journal.",
    ],
    "escalated": [
        "Hard-to-sell position is now a material share of the book; sent to the CIO for a decision on "
        "whether to keep it.",
    ],
}


def _demo_reviews(
    s: Session, cohort_id: uuid.UUID, day: date, review_through: date, done: set[tuple[str, str]], rng: Any
) -> None:
    """Compliance works through overrides and breaches at 11:00 two sessions later; the last two weeks
    of the demo are left pending so the queue has work in it."""
    if day > review_through:
        return
    reviewer = s.scalar(select(User).where(User.subject == "demo:compliance"))
    if reviewer is None:
        return
    pids = list(s.scalars(select(Portfolio.id).where(Portfolio.cohort_id == cohort_id, Portfolio.kind == "shadow")))
    before = day - timedelta(days=2)
    items: list[tuple[str, str, uuid.UUID]] = []
    for e in s.scalars(
        select(JournalEntryRow).where(
            JournalEntryRow.portfolio_id.in_(pids),
            JournalEntryRow.override_reason.is_not(None),
            JournalEntryRow.created_at < ist(before, 23, 59),
        )
    ):
        items.append(("override", e.id, e.portfolio_id))
    for b in s.scalars(select(BreachRow).where(BreachRow.portfolio_id.in_(pids), BreachRow.opened_on <= before)):
        items.append(("breach", str(b.id), b.portfolio_id))
    k = 0
    for kind, sid, pid in sorted(items):
        if (kind, sid) in done:
            continue
        done.add((kind, sid))
        roll = rng.random()
        decision = "escalated" if roll < 0.03 else "action_required" if roll < 0.15 else "accepted"
        texts = REVIEW_TEXT[decision]
        comment = texts[int(rng.integers(len(texts)))]
        when = ist(day, 11, min(59, 2 * k))
        k += 1
        row = ComplianceReview(
            portfolio_id=pid,
            subject_kind=kind,
            subject_id=sid,
            decision=decision,
            comment=comment,
            reviewer_id=reviewer.id,
            created_at=when,
        )
        s.add(row)
        s.flush()
        audit(
            s,
            reviewer.subject,
            "compliance.reviewed",
            kind,
            sid,
            {"decision": decision, "comment": comment, "portfolio": str(pid), "review_id": row.id},
            at=when,
        )


def _play_day(
    s: Session,
    sm: sample_market.SampleMarket,
    config: SchemeConfig,
    cohort_id: uuid.UUID,
    owners: dict[str, uuid.UUID],
    day: date,
    session_no: int,
    rng: np.random.Generator,
) -> tuple[int, int]:
    """Each demo participant reviews yesterday's close and sends today's orders through the real order path."""
    m = sm.market
    prev = m.previous_trading_day(day)
    assert prev is not None
    portfolios = {pf.code: pf for pf in s.scalars(select(Portfolio).where(Portfolio.cohort_id == cohort_id))}
    placed = rejected = 0
    for code, _, style in STYLES:
        pf = portfolios[code]
        row = s.get(PortfolioDay, (pf.id, prev))
        assert row is not None
        st = PortfolioState.from_json(row.state)
        ctx = Ctx(sm, m, prev, st, value_portfolio(st, m, prev), rng, session_no)
        when = ist(prev, 20, 15)  # after the evening batch has struck yesterday's NAV
        reserved = float(reserved_cash(s, pf.id) / CRORE)
        actor = f"demo:{code.lower()}"
        for k, dec in enumerate(within_budget(ctx, style(ctx), reserved)):
            draft = dec.draft
            for attempt in range(2):
                try:
                    place(
                        s,
                        config,
                        pf.id,
                        owners[code],
                        actor,
                        dec.req,
                        draft,
                        market=m,
                        now=when + timedelta(minutes=3 * k + attempt),
                    )
                    placed += 1
                    break
                except OrderError as exc:
                    reason = _override_reason(exc, rng) if attempt == 0 else None
                    if reason is None:
                        rejected += 1
                        log.debug("%s %s rejected: %s %s %s", code, day, exc, exc.problems, _offending(exc))
                        break
                    draft = replace(draft, override_reason=reason)
    return placed, rejected


def _offending(exc: OrderError) -> list[tuple[str, str]]:
    checks = exc.check.checks if exc.check else []
    return [(c.after.rule.id, str(round(c.after.value, 4))) for c in checks if c.blocks or c.needs_override]


_OVERRIDE_REASONS = {
    "liquid-min": "Accepting liquidity a little under the 3% house floor for a few days: SIP inflows run ahead of "
    "redemptions and the T-bill ladder matures inside the week.",
    "sellable-5d": "Position is a long-term holding; the 5-day sellable shortfall is small and the remaining book "
    "can meet a stress redemption without touching it.",
    "sector-house": "Deliberate overweight on a structural theme; reviewed against the benchmark weight and the "
    "risk is accepted until the next monthly review.",
    "reit-issuer-house": "REIT has long-dated leases with high occupancy; accepting the house limit breach briefly "
    "while the position is trimmed on strength.",
}


def _override_reason(exc: OrderError, rng: np.random.Generator) -> str | None:
    """Demo participants justify most soft breaches; about one in five they drop the trade instead."""
    if exc.check is None or any(c.blocks for c in exc.check.checks):
        return None
    soft = [c.after.rule.id for c in exc.check.checks if c.needs_override]
    if not soft or rng.random() < 0.2:
        return None
    return " ".join(
        _OVERRIDE_REASONS.get(
            r,
            f"Accepting the {r} house limit breach briefly; the risk is reviewed "
            "and will be brought back inside the limit within two weeks.",
        )
        for r in soft
    )


def write_scheme_yaml(path: Path) -> None:
    path.write_text(yaml.safe_dump(SCHEME, sort_keys=False), encoding="utf-8")


__all__ = ["SCHEME", "SeedResult", "seed"]
