"""Command line for operators: ``shadowpf <command>``.

shadowpf migrate                       create or upgrade the database schema
shadowpf seed-demo [--data live|sample] [--end D]
                                       load the demo programme (wipes the database); live uses real
                                       NSE / AMFI data for Parag Parikh Flexi Cap up to the last session
shadowpf create-admin --subject S --name N
shadowpf load-scheme scheme.yaml       create or update a scheme and pin its rule pack
shadowpf load-instruments master.csv   load or update the instrument master
shadowpf load-holdings SCHEME DATE f.csv
                                       load the real fund's portfolio disclosure
shadowpf load-market [--date D]        fetch and store a day's prices, indices and NAVs
shadowpf run-days [--cohort ID] [--until DATE]
                                       process every pending trading day, in order
shadowpf verify                        re-verify the audit log and every decision journal
shadowpf serve [--host H --port P]     run the API
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import uuid
from datetime import date
from pathlib import Path

from sqlalchemy import select

log = logging.getLogger("shadowpf")


def _alembic_config() -> object:
    from alembic.config import Config

    here = Path(__file__).resolve()
    for root in (here.parents[2], Path.cwd()):
        ini = root / "alembic.ini"
        if ini.exists():
            cfg = Config(str(ini))
            cfg.set_main_option("script_location", str(root / "migrations"))
            return cfg
    raise SystemExit("alembic.ini not found: run from the backend directory or the container image")


def cmd_migrate(_: argparse.Namespace) -> int:
    from alembic import command

    command.upgrade(_alembic_config(), "head")  # type: ignore[arg-type]
    log.info("database schema is up to date")
    return 0


def cmd_seed_demo(a: argparse.Namespace) -> int:
    from shadowpf.core.settings import Environment, get_settings
    from shadowpf.db.session import owner_session
    from shadowpf.sample.seed import seed

    if get_settings().environment is Environment.PRODUCTION and not a.force:
        raise SystemExit("refusing to wipe a production database; pass --force if you really mean it")
    cache = Path(a.cache_dir) if a.cache_dir else None
    r = seed(owner_session, end=a.end, data=a.data, cache_dir=cache)
    log.info(
        "demo programme loaded: %d days, %d orders, %d rejected, %.0fs", r.days_run, r.orders, r.rejected, r.seconds
    )
    return 0


def cmd_create_admin(a: argparse.Namespace) -> int:
    from shadowpf.db.models import RoleAssignment, User
    from shadowpf.db.session import owner_session
    from shadowpf.services.audit_log import audit

    with owner_session() as s:
        u = s.scalar(select(User).where(User.subject == a.subject))
        if u is None:
            u = User(subject=a.subject, name=a.name, email=a.email)
            s.add(u)
            s.flush()
        if not s.scalar(select(RoleAssignment).where(RoleAssignment.user_id == u.id, RoleAssignment.role == "admin")):
            s.add(RoleAssignment(user_id=u.id, role="admin", cohort_id=None))
        audit(s, "cli", "role.granted", "user", str(u.id), {"role": "admin", "subject": a.subject})
    log.info("%s is a programme admin", a.subject)
    return 0


def cmd_run_days(a: argparse.Namespace) -> int:
    from shadowpf.core.settings import get_settings
    from shadowpf.db.models import Cohort, TradingDay
    from shadowpf.db.session import owner_session
    from shadowpf.services.cycle import CycleError, run_cohort_day

    with owner_session() as s:
        q = select(Cohort).where(Cohort.status == "active")
        if a.cohort:
            q = q.where(Cohort.id == a.cohort)
        cohorts = [(c.id, c.name, c.last_run_date) for c in s.scalars(q)]
        until = a.until or s.scalar(
            select(TradingDay.on).where(TradingDay.on <= date.today()).order_by(TradingDay.on.desc()).limit(1)
        )
    from datetime import UTC, datetime

    from shadowpf.services.ops import record_run

    started = datetime.now(UTC)
    failures = 0
    processed: list[str] = []
    errors: list[str] = []
    for cid, name, last in cohorts:
        if last is None or until is None:
            continue
        with owner_session() as s:
            days = list(
                s.scalars(
                    select(TradingDay.on).where(TradingDay.on > last, TradingDay.on <= until).order_by(TradingDay.on)
                )
            )
        for d in days:
            try:
                with owner_session() as s:  # one transaction per day: a failure leaves earlier days committed
                    run_cohort_day(s, cid, d)
                log.info("%s: processed %s", name, d)
                processed.append(f"{name} {d}")
            except CycleError as exc:
                log.error("%s: stopped at %s: %s", name, d, exc)
                errors.append(f"{name}: stopped at {d}: {exc}")
                failures += 1
                break
            except Exception as exc:
                log.exception("%s: failed at %s", name, d)
                errors.append(f"{name}: failed at {d}: {type(exc).__name__}: {exc}")
                failures += 1
                break
    record_run(
        owner_session,
        "run-days",
        "failed" if failures else "succeeded",
        started,
        {"processed": len(processed), "days": processed[-20:], "until": until.isoformat() if until else None},
        "; ".join(errors) or None,
        get_settings().alert_webhook_url.get_secret_value(),
    )
    return 1 if failures else 0


def cmd_load_instruments(a: argparse.Namespace) -> int:
    from shadowpf.db.session import owner_session
    from shadowpf.services.audit_log import audit
    from shadowpf.services.ingest import load_instrument_master

    with owner_session() as s:
        n = load_instrument_master(s, Path(a.file))
        audit(s, "cli", "instruments.loaded", "instruments", Path(a.file).name, {"count": n})
    log.info("loaded %d instruments", n)
    return 0


def cmd_load_scheme(a: argparse.Namespace) -> int:
    from shadowpf.db.session import owner_session
    from shadowpf.services.audit_log import audit
    from shadowpf.services.ingest import SetupError, load_scheme

    try:
        with owner_session() as s:
            sid, created = load_scheme(s, Path(a.file), replace_rules=a.replace_rules)
            audit(
                s,
                "cli",
                "scheme.loaded",
                "scheme",
                sid,
                {"file": Path(a.file).name, "created": created, "replace_rules": a.replace_rules},
            )
    except SetupError as exc:
        raise SystemExit(f"error: {exc}") from None
    log.info("%s scheme %s", "created" if created else "updated", sid)
    return 0


def cmd_load_holdings(a: argparse.Namespace) -> int:
    from decimal import Decimal

    from shadowpf.db.session import owner_session
    from shadowpf.services.audit_log import audit
    from shadowpf.services.ingest import SetupError, load_real_fund_holdings

    aum = Decimal(a.aum) if a.aum else None
    try:
        with owner_session() as s:
            n = load_real_fund_holdings(s, a.scheme, a.as_of, Path(a.file), aum)
            audit(
                s,
                "cli",
                "holdings.loaded",
                "scheme",
                a.scheme,
                {"as_of": a.as_of.isoformat(), "file": Path(a.file).name, "rows": n},
            )
    except SetupError as exc:
        raise SystemExit(f"error: {exc}") from None
    log.info("loaded %d holdings for %s as of %s", n, a.scheme, a.as_of)
    return 0


def cmd_extend_calendar(a: argparse.Namespace) -> int:
    from datetime import timedelta

    from shadowpf.db.models import TradingDay
    from shadowpf.db.session import owner_session
    from shadowpf.services.market_store import upsert_calendar

    holidays: set[date] = set()
    if a.holidays:
        for line in Path(a.holidays).read_text(encoding="utf-8").splitlines():
            line = line.split("#", 1)[0].strip()
            if line:
                holidays.add(date.fromisoformat(line))
    with owner_session() as s:
        last = s.scalar(select(TradingDay.on).order_by(TradingDay.on.desc()).limit(1)) or date.today()
        days, d = [], last + timedelta(days=1)
        while d <= a.until:
            if d.weekday() < 5 and d not in holidays:
                days.append(d)
            d += timedelta(days=1)
        upsert_calendar(s, days)
        for h in holidays:
            if s.get(TradingDay, h) is not None:
                s.delete(s.get(TradingDay, h))
    log.info("calendar extended by %d days to %s (%d holidays applied)", len(days), a.until, len(holidays))
    return 0


def cmd_load_market(a: argparse.Namespace) -> int:
    from datetime import timedelta

    from sqlalchemy import func

    from shadowpf.adapters import DataNotAvailable, get_adapter
    from shadowpf.adapters.amfi import fetch_navs
    from shadowpf.adapters.base import RealFundData
    from shadowpf.adapters.files import FilesAdapter
    from shadowpf.adapters.nse import NseEodAdapter
    from shadowpf.adapters.public import Fetcher
    from shadowpf.core.settings import get_settings
    from shadowpf.db.models import Cohort, RealFundDayRow, Scheme
    from shadowpf.db.session import owner_session
    from shadowpf.services.audit_log import audit
    from shadowpf.services.ingest import store_day, store_real_fund
    from shadowpf.services.public_feed import known_fo_symbols, supplement

    settings = get_settings()
    adapter = get_adapter(settings)
    files = FilesAdapter(settings.data_dir)
    options = dict(settings.market_data_options)
    free_data = isinstance(adapter, NseEodAdapter)
    # Free-data fallbacks (derived TRI, ECB FX, overseas closes, bond carry, corporate actions) fill
    # only what the primary source and the AMC's files left empty; a vendor plug-in needs none of them.
    public = options.get("public_supplements", "true" if free_data else "false").lower() == "true"
    add_new_equities = options.get("new_equities", "skip" if free_data else "add").lower() != "skip"
    fetcher = Fetcher(Path(settings.cache_dir) if settings.cache_dir else None) if public else None
    with owner_session() as s:
        scheme_ids = sorted({c.scheme_id for c in s.scalars(select(Cohort).where(Cohort.status != "closed"))})
        amfi_codes = {sid: (s.get(Scheme, sid).config or {}).get("amfi_codes") for sid in scheme_ids}  # type: ignore[union-attr]
        if isinstance(adapter, NseEodAdapter) and adapter.underlyings is None:
            adapter.underlyings = known_fo_symbols(s) or None
        # Catch up: start the day after the last one every active scheme has its NAV for (at most 10 days back).
        last_nav = min(
            (
                s.scalar(select(func.max(RealFundDayRow.on)).where(RealFundDayRow.scheme_id == sid))
                for sid in scheme_ids
            ),
            default=None,
            key=lambda d: d or date.min,
        )
    today = date.today()
    catch_up = max(last_nav + timedelta(days=1), today - timedelta(days=10)) if last_nav else today
    start = a.date or a.from_ or min(catch_up, today)
    end = a.date or a.to or (today if not (a.date or a.from_) else start)
    from datetime import UTC, datetime

    from shadowpf.services.ops import record_run

    started = datetime.now(UTC)
    problems: list[str] = []
    loaded: list[str] = []
    status = 0
    d = start
    while d <= end:
        if d.weekday() >= 5:
            d += timedelta(days=1)
            continue
        try:
            day = adapter.fetch_day(d)
            if not isinstance(adapter, FilesAdapter):
                day = files.supplement(day)  # TRI levels, FX, vendor valuations, corporate actions
        except DataNotAvailable as exc:
            log.warning("%s: no market data (%s); if it was a market holiday run: shadowpf mark-holiday %s", d, exc, d)
            problems.append(f"{d}: no market data ({exc})")
            d += timedelta(days=1)
            continue
        except Exception as exc:  # a feed or parser failure must reach the operations screen
            log.exception("%s: market data load failed", d)
            problems.append(f"{d}: {type(exc).__name__}: {exc}")
            status = 1
            d += timedelta(days=1)
            continue
        with owner_session() as s:
            if fetcher is not None:
                try:
                    day.notes += supplement(s, day, fetcher)
                except Exception as exc:  # a fallback source failing must not lose the exchange data
                    log.exception("%s: public data supplement failed", d)
                    problems.append(f"{d}: public data supplement failed: {exc}")
            rep = store_day(s, day, add_new_equities=add_new_equities)
            for sid in scheme_ids:
                try:
                    rf = files.fetch_real_fund(sid, d)
                except DataNotAvailable:
                    codes = amfi_codes.get(sid)
                    if not codes:
                        log.error("%s: no real fund data for %s (add it to real_fund.csv)", d, sid)
                        problems.append(f"{d}: no real fund data for {sid}")
                        status = 1
                        continue
                    try:
                        rf = RealFundData(on=d, source="amfi", navs=fetch_navs(codes, d))
                    except DataNotAvailable as exc:
                        log.error("%s: %s", d, exc)
                        problems.append(f"{d}: {sid}: {exc}")
                        status = 1
                        continue
                    log.warning("%s %s: NAV from AMFI; no registrar flows for the day, treated as none", d, sid)
                store_real_fund(s, sid, rf)
            audit(
                s,
                "cli",
                "market.loaded",
                "market",
                d.isoformat(),
                {
                    "source": rep.source,
                    "prices": rep.prices,
                    "new_instruments": rep.new_instruments,
                    "indices": rep.indices,
                    "fx": rep.fx,
                    "corporate_actions": rep.corporate_actions,
                },
            )
        log.info(
            "%s: %d prices, %d new instruments, %d indices, %d fx",
            d,
            rep.prices,
            rep.new_instruments,
            rep.indices,
            rep.fx,
        )
        if rep.unclassified_equities:
            log.warning(
                "%s: %d new equities need a sector and market-cap category: %s",
                d,
                len(rep.unclassified_equities),
                ", ".join(rep.unclassified_equities[:20]),
            )
        for n in rep.notes[:20]:
            log.info("  note: %s", n)
        loaded.append(f"{d}: {rep.prices} prices, {rep.indices} indices")
        d += timedelta(days=1)
    record_run(
        owner_session,
        "load-market",
        "failed" if status else ("succeeded" if loaded else "nothing_loaded"),
        started,
        {"source": settings.market_data_adapter, "days": loaded[-20:], "problems": problems[-20:]},
        ("; ".join(problems) or None) if status else None,
        settings.alert_webhook_url.get_secret_value(),
    )
    return status


def cmd_mark_holiday(a: argparse.Namespace) -> int:
    from shadowpf.db.session import owner_session
    from shadowpf.services.audit_log import audit
    from shadowpf.services.ingest import mark_holiday

    with owner_session() as s:
        mark_holiday(s, a.date)
        audit(s, "cli", "calendar.holiday", "calendar", a.date.isoformat(), {})
    log.info("%s marked as a market holiday", a.date)
    return 0


def cmd_verify(_: argparse.Namespace) -> int:
    from shadowpf.db.models import Portfolio
    from shadowpf.db.session import owner_session
    from shadowpf.services.audit_log import verify
    from shadowpf.services.orders import verify_journal

    ok = True
    with owner_session() as s:
        r = verify(s)
        log.info(
            "audit log: %s (%d records)%s",
            "OK" if r.ok else "BROKEN",
            r.checked,
            "" if r.ok else f" first bad seq {r.first_bad_seq}: {r.reason}",
        )
        ok &= r.ok
        for p in s.scalars(select(Portfolio).where(Portfolio.kind == "shadow").order_by(Portfolio.code)):
            j = verify_journal(s, p.id)
            if not j.ok:
                log.error("journal %s: BROKEN at seq %s: %s", p.code, j.first_bad_seq, j.reason)
            ok &= j.ok
    log.info("verification %s", "passed" if ok else "FAILED")
    return 0 if ok else 2


def cmd_serve(a: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run(
        "shadowpf.api.app:create_app",
        factory=True,
        host=a.host,
        port=a.port,
        proxy_headers=True,
        forwarded_allow_ips=a.forwarded_allow_ips,
        log_level="info",
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    p = argparse.ArgumentParser(prog="shadowpf", description="Shadow Portfolio operations")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate", help="create or upgrade the database schema").set_defaults(fn=cmd_migrate)
    sp = sub.add_parser("seed-demo", help="load the demo programme (wipes all data)")
    sp.add_argument(
        "--data",
        choices=["live", "sample"],
        default=os.environ.get("SHADOWPF_DEMO_DATA", "live"),
        help="live: real NSE/AMFI data (needs internet); sample: the offline synthetic market",
    )
    sp.add_argument("--end", type=date.fromisoformat, default=None, help="last session (default: latest published)")
    sp.add_argument("--cache-dir", default=os.environ.get("SHADOWPF_CACHE_DIR"), help="keep downloads here")
    sp.add_argument("--force", action="store_true")
    sp.set_defaults(fn=cmd_seed_demo)
    sp = sub.add_parser("create-admin", help="make someone a programme admin")
    sp.add_argument("--subject", required=True, help="their identity provider subject (sub claim)")
    sp.add_argument("--name", required=True)
    sp.add_argument("--email")
    sp.set_defaults(fn=cmd_create_admin)
    sp = sub.add_parser("run-days", help="process pending trading days for active programmes")
    sp.add_argument("--cohort", type=uuid.UUID)
    sp.add_argument("--until", type=date.fromisoformat)
    sp.set_defaults(fn=cmd_run_days)
    sp = sub.add_parser("load-instruments", help="load or update the instrument master")
    sp.add_argument("file")
    sp.set_defaults(fn=cmd_load_instruments)
    sp = sub.add_parser("load-scheme", help="create or update a scheme from its YAML file")
    sp.add_argument("file")
    sp.add_argument("--replace-rules", action="store_true", help="allow new limits for a scheme already in use")
    sp.set_defaults(fn=cmd_load_scheme)
    sp = sub.add_parser("load-holdings", help="load the real scheme's portfolio disclosure for a date")
    sp.add_argument("scheme")
    sp.add_argument("as_of", type=date.fromisoformat)
    sp.add_argument("file", help="CSV with instrument_id,quantity,market_value")
    sp.add_argument("--aum", help="disclosed net assets in rupees, to weight against (default: sum of rows)")
    sp.set_defaults(fn=cmd_load_holdings)
    sp = sub.add_parser("extend-calendar", help="add expected trading days")
    sp.add_argument("--until", type=date.fromisoformat, required=True)
    sp.add_argument("--holidays", help="text file, one ISO date per line (# comments allowed)")
    sp.set_defaults(fn=cmd_extend_calendar)
    sp = sub.add_parser("load-market", help="fetch and store market data for a day or a range")
    sp.add_argument("--date", type=date.fromisoformat)
    sp.add_argument("--from", dest="from_", type=date.fromisoformat)
    sp.add_argument("--to", type=date.fromisoformat)
    sp.set_defaults(fn=cmd_load_market)
    sp = sub.add_parser("mark-holiday", help="remove a day from the trading calendar")
    sp.add_argument("date", type=date.fromisoformat)
    sp.set_defaults(fn=cmd_mark_holiday)
    sub.add_parser("verify", help="re-verify the audit log and decision journals").set_defaults(fn=cmd_verify)
    sp = sub.add_parser("serve", help="run the API server")
    sp.add_argument("--host", default="0.0.0.0")  # noqa: S104 - inside a container behind a proxy
    sp.add_argument("--port", type=int, default=8000)
    sp.add_argument("--forwarded-allow-ips", default="127.0.0.1")
    sp.set_defaults(fn=cmd_serve)
    a = p.parse_args(argv)
    return int(a.fn(a))


if __name__ == "__main__":
    sys.exit(main())
