"""The real scheme's published NAV from AMFI (``NAVAll.txt``, updated nightly).

AMFI publishes NAVs, not flows. Daily subscriptions and redemptions of the real scheme come from the
AMC's registrar (CAMS / KFintech) and are supplied through the ``files`` adapter; AUM is published
monthly. When daily flows are missing the cycle treats the day as having none, which the operator
sees in the load report.

Format (semicolon separated, header-driven; section-heading lines are skipped)::

    Scheme Code;ISIN Div Payout/ ISIN Growth;ISIN Div Reinvestment;Scheme Name;Plan;Option;Net Asset Value;Date
    135762;INF846K01WO1;-;Axis Children's Fund;Direct Plan;Growth Option;31.7791;17-Dec-2026

Older files have no ``Plan`` / ``Option`` columns; both layouts parse.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

import httpx

from .base import DataNotAvailable

NAV_ALL_URL = "https://portal.amfiindia.com/spages/NAVAll.txt"


@dataclass(frozen=True)
class AmfiNav:
    scheme_code: str
    isin: str
    name: str
    nav: Decimal
    on: date


class AmfiFormatChanged(ValueError):
    pass


def parse_nav_all(text: str) -> dict[str, AmfiNav]:
    """Scheme code -> NAV record, for every row with a numeric NAV."""
    lines = text.lstrip("\ufeff").splitlines()
    header_idx = next((i for i, ln in enumerate(lines) if ln.startswith("Scheme Code;")), None)
    if header_idx is None:
        raise AmfiFormatChanged("header line not found")
    cols = [c.strip() for c in lines[header_idx].split(";")]
    try:
        i_code = cols.index("Scheme Code")
        i_isin = next(i for i, c in enumerate(cols) if c.startswith("ISIN Div Payout"))
        i_name = cols.index("Scheme Name")
        i_nav = cols.index("Net Asset Value")
        i_date = cols.index("Date")
    except (ValueError, StopIteration) as exc:
        raise AmfiFormatChanged(f"unexpected columns {cols}") from exc
    out = {}
    for ln in lines[header_idx + 1 :]:
        parts = ln.split(";")
        if len(parts) != len(cols):
            continue  # blank line or a category / AMC heading
        try:
            nav = Decimal(parts[i_nav].strip())
            on = datetime.strptime(parts[i_date].strip(), "%d-%b-%Y").date()
        except (InvalidOperation, ValueError):
            continue  # "N.A." and similar
        code = parts[i_code].strip()
        out[code] = AmfiNav(code, parts[i_isin].strip(), parts[i_name].strip(), nav, on)
    return out


def fetch_navs(plan_codes: Mapping[str, str], on: date, client: httpx.Client | None = None) -> dict[str, Decimal]:
    """NAV per plan for ``on``. ``plan_codes`` maps plan -> AMFI scheme code (eg {"direct": "120503"})."""
    c = client or httpx.Client(timeout=30, follow_redirects=True)
    r = c.get(NAV_ALL_URL)
    r.raise_for_status()
    navs = parse_nav_all(r.text)
    out = {}
    for plan, code in plan_codes.items():
        rec = navs.get(code)
        if rec is None or rec.on != on:
            raise DataNotAvailable(f"AMFI NAV for scheme {code} on {on} (latest: {rec.on if rec else 'none'})")
        out[plan] = rec.nav
    return out
