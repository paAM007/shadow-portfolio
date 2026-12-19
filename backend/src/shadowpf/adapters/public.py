"""Free, public market and fund data, for the demo programme and as a fallback for a pilot.

What comes from where (all published without a login):

=====================================  ===========================================================
NSE cash and F&O bhavcopies, index     ``nsearchives.nseindia.com`` (see ``adapters.nse``)
closes, index constituent lists
Fund NAV history                       AMFI NAV history report (``portal.amfiindia.com``)
Fund holdings, AUM, debt yields        the AMC's statutory monthly portfolio disclosure (xlsx)
USD/INR                                ECB reference rate, via ``api.frankfurter.app``
Overseas share prices, dividends and   Yahoo Finance chart API (``query1.finance.yahoo.com``)
splits of NSE-listed shares
=====================================  ===========================================================

None of it is a licensed feed: prices are end of day, total-return index levels are derived
from the price index and its published dividend yield, bonds are valued from the yields the AMC
discloses each month, and corporate actions come from a free aggregator. A licensed vendor
plug-in replaces all of this with one setting (``SHADOWPF_MARKET_DATA_ADAPTER``).

Downloads are cached on disk when a cache folder is given, so rebuilding the demo is fast and
polite to the publishers. Files for past dates never change and are kept; anything that can still
change (today's files, open-ended ranges) is fetched again.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import re
import time
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import httpx

log = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
MAX_BYTES = 40 * 1024 * 1024

NSE = "https://nsearchives.nseindia.com"
AMFI_HISTORY = "https://portal.amfiindia.com/DownloadNAVHistoryReport_Po.aspx"
FX_URL = "https://api.frankfurter.app"
YAHOO_CHART = "https://query1.finance.yahoo.com/v8/finance/chart/"
YAHOO_SEARCH = "https://query2.finance.yahoo.com/v1/finance/search"
PPFAS_DISCLOSURES = "https://amc.ppfas.com/downloads/portfolio-disclosure"

MONTHS = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]


class NotPublished(Exception):
    """The publisher has no file at that address (yet): a holiday, a future date, a missing month."""


# --------------------------------------------------------------------------------------------- fetching
class Fetcher:
    """HTTP GET with an optional on-disk cache, a size guard and a small pause between requests."""

    def __init__(self, cache_dir: Path | None = None, client: httpx.Client | None = None, pause: float = 0.05):
        self.cache_dir = cache_dir
        if cache_dir is not None:
            try:
                cache_dir.mkdir(parents=True, exist_ok=True)
                probe = cache_dir / ".write-test"
                probe.write_bytes(b"")
                probe.unlink()
            except OSError as exc:
                log.warning("download cache %s is not writable (%s); continuing without it", cache_dir, exc)
                self.cache_dir = None
        self.client = client or httpx.Client(
            timeout=45, follow_redirects=True, headers={"User-Agent": USER_AGENT, "Accept": "*/*"}
        )
        self.pause = pause
        self.requests = 0

    def _path(self, url: str) -> Path | None:
        if self.cache_dir is None:
            return None
        h = hashlib.sha256(url.encode()).hexdigest()[:24]
        tail = re.sub(r"[^A-Za-z0-9._-]", "_", url.rsplit("/", 1)[-1])[:60]
        return self.cache_dir / f"{h}-{tail}"

    def get(self, url: str, *, keep: bool = True, headers: dict[str, str] | None = None) -> bytes:
        """The body of ``url``. ``keep``: cache the answer for good (it can no longer change)."""
        path = self._path(url)
        if keep and path is not None and path.exists():
            data = path.read_bytes()
            if data == b"404":
                raise NotPublished(url)
            return data
        for attempt in range(4):
            try:
                self.requests += 1
                r = self.client.get(url, headers=headers)
                if r.status_code == 404:
                    if keep and path is not None:
                        path.write_bytes(b"404")
                    raise NotPublished(url)
                if r.status_code in (429, 500, 502, 503, 504) and attempt < 3:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                r.raise_for_status()
                if len(r.content) > MAX_BYTES:
                    raise ValueError(f"{url}: response larger than {MAX_BYTES} bytes")
                if path is not None and keep:
                    path.write_bytes(r.content)
                time.sleep(self.pause)
                return r.content
            except httpx.TransportError:
                if attempt == 3:
                    raise
                time.sleep(1.5 * (attempt + 1))
        raise RuntimeError("unreachable")


# --------------------------------------------------------------------------------------------- helpers
def _dec(v: Any) -> Decimal | None:
    if v is None:
        return None
    if isinstance(v, Decimal):
        return v
    if isinstance(v, (int, float)):
        return Decimal(repr(v))
    s = str(v).strip().replace(",", "")
    if s in ("", "-", "NA", "N.A.", "NIL"):
        return None
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def unzip_single_csv(blob: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        names = [n for n in z.namelist() if n.lower().endswith(".csv")]
        if len(names) != 1:
            raise ValueError(f"expected one CSV in the archive, found {names}")
        if z.getinfo(names[0]).file_size > 200 * 1024 * 1024:  # zip-bomb guard
            raise ValueError("archive member is implausibly large")
        return z.read(names[0]).decode("utf-8-sig")


# --------------------------------------------------------------------------------------------- NSE
def nse_cm(f: Fetcher, on: date, today: date) -> str:
    return unzip_single_csv(
        f.get(f"{NSE}/content/cm/BhavCopy_NSE_CM_0_0_0_{on:%Y%m%d}_F_0000.csv.zip", keep=on < today)
    )


def nse_fo(f: Fetcher, on: date, today: date) -> str:
    return unzip_single_csv(
        f.get(f"{NSE}/content/fo/BhavCopy_NSE_FO_0_0_0_{on:%Y%m%d}_F_0000.csv.zip", keep=on < today)
    )


def nse_index_close(f: Fetcher, on: date, today: date) -> str:
    return f.get(f"{NSE}/content/indices/ind_close_all_{on:%d%m%Y}.csv", keep=on < today).decode("utf-8-sig", "replace")


def parse_index_yields(text: str, on: date) -> dict[str, Decimal]:
    """Index id -> dividend yield in percent, from the same ``ind_close_all`` file as the levels."""
    from .nse import _date, index_id

    out = {}
    for r in csv.DictReader(io.StringIO(text.lstrip("\ufeff"))):
        r = {(k or "").strip(): (v or "").strip() for k, v in r.items()}
        try:
            if _date(r.get("Index Date", "")) != on:
                continue
        except ValueError:
            continue
        dy = _dec(r.get("Div Yield"))
        if dy is not None and dy >= 0:
            out[index_id(r.get("Index Name", ""))] = dy
    return out


@dataclass(frozen=True)
class IndexMember:
    name: str
    industry: str
    symbol: str
    isin: str


def nse_index_members(f: Fetcher, slug: str) -> list[IndexMember]:
    """Current constituents of an NSE index, eg ``nifty500``, ``nifty100``, ``niftymidcap150``."""
    text = f.get(f"{NSE}/content/indices/ind_{slug}list.csv", keep=False).decode("utf-8-sig", "replace")
    out = []
    for r in csv.DictReader(io.StringIO(text)):
        r = {(k or "").strip(): (v or "").strip() for k, v in r.items()}
        if r.get("ISIN Code") and r.get("Symbol"):
            out.append(IndexMember(r.get("Company Name", ""), r.get("Industry", ""), r["Symbol"], r["ISIN Code"]))
    if not out:
        raise ValueError(f"index list {slug} is empty or changed format")
    return out


def derive_total_return(
    prev_tri: Decimal, prev_price: Decimal, price: Decimal, div_yield_pct: Decimal, days: int
) -> Decimal:
    """Total-return index from the price index and its dividend yield (dividends reinvested daily).

    An approximation of the official TRI, which reinvests each constituent's dividend on its ex-date;
    over a year the two differ by a few basis points.
    """
    carry = Decimal(1) + div_yield_pct / Decimal(100) * Decimal(days) / Decimal(365)
    return (prev_tri * price / prev_price * carry).quantize(Decimal("0.01"))


# --------------------------------------------------------------------------------------------- AMFI
def parse_amfi_history(text: str) -> dict[str, dict[date, Decimal]]:
    """Scheme code -> {date: NAV} from AMFI's NAV history report (semicolon separated)."""
    out: dict[str, dict[date, Decimal]] = {}
    for line in text.lstrip("\ufeff").splitlines():
        parts = [p.strip() for p in line.split(";")]
        if len(parts) < 8 or not parts[0].isdigit():
            continue
        nav = _dec(parts[-2])
        try:
            on = datetime.strptime(parts[-1], "%d-%b-%Y").date()
        except ValueError:
            continue
        if nav is not None and nav > 0:
            out.setdefault(parts[0], {})[on] = nav
    return out


def amfi_nav_history(
    f: Fetcher, fund_house: int, codes: Iterable[str], start: date, end: date, today: date
) -> dict[str, dict[date, Decimal]]:
    """NAVs of the given scheme codes, fetched in 60-day pieces (the report rejects long ranges)."""
    want = set(codes)
    out: dict[str, dict[date, Decimal]] = {c: {} for c in want}
    lo = start
    while lo <= end:
        hi = min(end, lo + timedelta(days=59))
        url = f"{AMFI_HISTORY}?mf={fund_house}&tp=1&frmdt={lo:%d-%b-%Y}&todt={hi:%d-%b-%Y}"
        text = f.get(url, keep=hi < today - timedelta(days=3)).decode("utf-8", "replace")
        for code, series in parse_amfi_history(text).items():
            if code in want:
                out[code] |= series
        lo = hi + timedelta(days=1)
    return out


# --------------------------------------------------------------------------------------------- FX, overseas
def ecb_fx(f: Fetcher, currency: str, start: date, end: date, today: date) -> dict[date, Decimal]:
    """INR per unit of ``currency`` (ECB reference rates)."""
    url = f"{FX_URL}/{start:%Y-%m-%d}..{end:%Y-%m-%d}?from={currency}&to=INR"
    data = json.loads(f.get(url, keep=end < today - timedelta(days=3)))
    out = {}
    for d, rates in (data.get("rates") or {}).items():
        r = _dec(rates.get("INR"))
        if r is not None and r > 0:
            out[date.fromisoformat(d)] = r
    return out


@dataclass
class ChartSeries:
    currency: str
    closes: dict[date, Decimal] = field(default_factory=dict)
    volumes: dict[date, Decimal] = field(default_factory=dict)
    dividends: dict[date, Decimal] = field(default_factory=dict)  # ex-date -> amount per share
    splits: dict[date, Decimal] = field(default_factory=dict)  # ex-date -> new shares per old share


def parse_yahoo_chart(blob: bytes) -> ChartSeries:
    data = json.loads(blob)
    res = ((data.get("chart") or {}).get("result") or [None])[0]
    if not res:
        raise NotPublished("no chart data")
    meta = res.get("meta") or {}
    offset = int(meta.get("gmtoffset") or 0)

    def day(ts: Any) -> date:
        return datetime.fromtimestamp(int(ts) + offset, tz=UTC).date()

    out = ChartSeries(currency=str(meta.get("currency") or ""))
    quote = (((res.get("indicators") or {}).get("quote")) or [{}])[0]
    for ts, c, v in zip(res.get("timestamp") or [], quote.get("close") or [], quote.get("volume") or [], strict=False):
        if c is None:
            continue
        out.closes[day(ts)] = Decimal(f"{c:.4f}")
        out.volumes[day(ts)] = Decimal(int(v or 0))
    ev = res.get("events") or {}
    for x in (ev.get("dividends") or {}).values():
        amt = _dec(x.get("amount"))
        if amt is not None and amt > 0:
            out.dividends[day(x["date"])] = amt.quantize(Decimal("0.0001"))
    for x in (ev.get("splits") or {}).values():
        num, den = _dec(x.get("numerator")), _dec(x.get("denominator"))
        if num and den:
            out.splits[day(x["date"])] = (num / den).quantize(Decimal("0.000001"))
    return out


def yahoo_chart(f: Fetcher, symbol: str, start: date, end: date, today: date) -> ChartSeries:
    p1 = int(datetime(start.year, start.month, start.day, tzinfo=UTC).timestamp())
    p2 = int(datetime(end.year, end.month, end.day, tzinfo=UTC).timestamp()) + 86400
    url = f"{YAHOO_CHART}{httpx.URL(symbol)}?period1={p1}&period2={p2}&interval=1d&events=div%2Csplit"
    return parse_yahoo_chart(f.get(url, keep=end < today - timedelta(days=3)))


# Yahoo's search misses some share classes; the overseas names Indian funds commonly hold.
KNOWN_US_ISINS = {
    "US02079K3059": "GOOGL",
    "US02079K1079": "GOOG",
    "US0231351067": "AMZN",
    "US5949181045": "MSFT",
    "US64110L1061": "NFLX",
    "US30303M1027": "META",
    "US0378331005": "AAPL",
    "US67066G1040": "NVDA",
    "US8740391003": "TSM",
}


def yahoo_symbol_for_isin(f: Fetcher, isin: str) -> str | None:
    if isin in KNOWN_US_ISINS:
        return KNOWN_US_ISINS[isin]
    data = json.loads(f.get(f"{YAHOO_SEARCH}?q={isin}&quotesCount=3&newsCount=0"))
    for q in data.get("quotes") or []:
        if q.get("quoteType") == "EQUITY" and q.get("symbol"):
            return str(q["symbol"])
    return None


def nse_yahoo_symbol(symbol: str) -> str:
    return f"{symbol}.NS"


# --------------------------------------------------------------------------------------------- disclosures
def _xml(data: bytes) -> ET.Element:
    # The workbook comes from a statutory publisher, but treat it as untrusted: ElementTree never
    # resolves external entities, and the bundled expat (2.6+) refuses entity-expansion attacks.
    return ET.fromstring(data)  # noqa: S314


_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
_CELL = re.compile(r"([A-Z]+)(\d+)")


def read_xlsx_first_sheet(blob: bytes) -> list[list[Any]]:
    """Rows of the first worksheet as lists (``None`` for empty cells). Numbers come back as floats."""
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        for info in z.infolist():
            if info.file_size > 50 * 1024 * 1024:
                raise ValueError("workbook member is implausibly large")
        shared: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in _xml(z.read("xl/sharedStrings.xml")).findall("m:si", _NS):
                shared.append("".join(t.text or "" for t in si.iter(f"{{{_NS['m']}}}t")))
        sheets = sorted(n for n in z.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n))
        if not sheets:
            raise ValueError("workbook has no worksheet")
        root = _xml(z.read(sheets[0]))
    rows: list[list[Any]] = []
    for row in root.iter(f"{{{_NS['m']}}}row"):
        cells: dict[int, Any] = {}
        for c in row.findall("m:c", _NS):
            m = _CELL.fullmatch(c.get("r", ""))
            if not m:
                continue
            col = 0
            for ch in m.group(1):
                col = col * 26 + ord(ch) - 64
            t = c.get("t")
            v = c.find("m:v", _NS)
            if t == "s" and v is not None and v.text is not None:
                val: Any = shared[int(v.text)]
            elif t == "inlineStr":
                val = "".join(x.text or "" for x in c.iter(f"{{{_NS['m']}}}t"))
            elif v is None or v.text is None:
                continue
            elif t in ("str", "e"):
                val = v.text
            elif t == "b":
                val = v.text == "1"
            else:
                try:
                    val = float(v.text)
                except ValueError:
                    val = v.text
            cells[col - 1] = val
        r_idx = int(row.get("r", len(rows) + 1)) - 1
        while len(rows) < r_idx:
            rows.append([])
        width = max(cells) + 1 if cells else 0
        rows.append([cells.get(i) for i in range(width)])
    return rows


@dataclass(frozen=True)
class DisclosedLine:
    kind: str  # equity, arbitrage, reit, invit, overseas, gsec, sdl, corporate_bond, tbill, cp, cd, mf, treps, other
    name: str
    isin: str
    industry: str  # AMFI industry for shares, rating for debt
    quantity: Decimal  # as published: shares, units, or number of bonds / bills
    value: Decimal  # rupees
    ytm: Decimal | None = None  # fraction


@dataclass
class Disclosure:
    scheme: str
    as_of: date
    aum: Decimal  # rupees
    lines: list[DisclosedLine] = field(default_factory=list)

    def of(self, *kinds: str) -> list[DisclosedLine]:
        return [ln for ln in self.lines if ln.kind in kinds]


_SECTIONS = [
    ("foreign", "overseas"),
    ("arbitrage", "arbitrage"),
    ("special situation", "equity"),
    ("equity & equity related", "equity"),
    ("reits", "reit"),
    ("invits", "invit"),
    ("infrastructure investment trust", "invit"),
    ("debt instruments", "debt"),
    ("certificate of deposit", "cd"),
    ("commercial paper", "cp"),
    ("treasury bill", "tbill"),
    ("money market instruments", "money_market"),
    ("mutual fund units", "mf"),
    ("reverse repo", "treps"),
    ("treps", "treps"),
    ("corporate debt market development fund", "other"),
    ("derivatives", "stop"),
    ("others", "other"),
]
_AS_ON = re.compile(r"as on\s+([A-Za-z]+)\s+(\d{1,2}),\s*(\d{4})", re.I)


def _debt_kind(name: str) -> str:
    n = name.upper()
    if " SDL" in n or "STATE DEVELOPMENT" in n:
        return "sdl"
    if "GOVERNMENT OF INDIA" in n or n.startswith("GOI") or " GOI " in n:
        return "gsec"
    return "corporate_bond"


def parse_ppfas_disclosure(blob: bytes, scheme: str) -> Disclosure:
    """A PPFAS monthly portfolio statement (xlsx). Columns are found by their headings."""
    rows = read_xlsx_first_sheet(blob)
    as_of: date | None = None
    header: dict[str, int] = {}
    kind = "other"
    lines: list[DisclosedLine] = []
    aum: Decimal | None = None
    for row in rows:
        texts = [str(v).strip() for v in row if v is not None and str(v).strip()]
        if not texts:
            continue
        if as_of is None:
            for t in texts:
                m = _AS_ON.search(t)
                if m:
                    as_of = datetime.strptime(f"{m.group(1)} {m.group(2)} {m.group(3)}", "%B %d %Y").date()
        if not header and any(t.startswith("Name of the Instrument") for t in texts):
            for i, v in enumerate(row):
                s = str(v or "").strip().lower()
                if s.startswith("name of the instrument"):
                    header["name"] = i
                elif s == "isin":
                    header["isin"] = i
                elif s.startswith("industry"):
                    header["industry"] = i
                elif s.startswith("quantity"):
                    header["qty"] = i
                elif s.startswith("market"):
                    header["value"] = i
                elif s.startswith("ytm"):
                    header["ytm"] = i
            continue
        if not header:
            continue
        first = texts[0].lower()
        if first.startswith("grand total"):
            vals = [v for v in row if isinstance(v, (int, float))]
            if vals:
                aum = Decimal(repr(vals[0])) * Decimal(100_000)
            break
        name_v = row[header["name"]] if header["name"] < len(row) else None
        isin_v = row[header["isin"]] if header.get("isin", 99) < len(row) else None
        isin = str(isin_v or "").strip()
        if len(texts) <= 2 and not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}\d", isin):
            label = " ".join(texts).lower()
            for key, k in _SECTIONS:
                if key in label:
                    kind = k
                    break
            continue
        if kind == "stop":
            continue

        def cell(key: str, row: list[Any] = row) -> Any:
            i = header.get(key)
            return row[i] if i is not None and i < len(row) else None

        value = _dec(cell("value"))
        if value is None:
            continue
        value *= Decimal(100_000)  # published in rupees lakh
        name = str(name_v or "").strip()
        k = kind
        if kind == "debt":
            k = _debt_kind(name)
        elif kind == "money_market":
            k = "tbill" if "tbill" in name.lower().replace(" ", "") else "cp"
        if k == "treps":
            if first.startswith(("sub total", "total", "net receivable")):
                continue
            ytm = _dec(cell("ytm")) or _dec(row[-1] if row else None)
            lines.append(DisclosedLine("treps", name, "", "", Decimal(0), value, ytm))
            continue
        if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}\d", isin):
            continue
        qty = _dec(cell("qty")) or Decimal(0)
        ytm = _dec(cell("ytm"))
        lines.append(DisclosedLine(k, name, isin, str(cell("industry") or "").strip(), qty, value, ytm))
    if as_of is None or aum is None:
        raise ValueError(f"{scheme}: disclosure has no statement date or grand total")
    return Disclosure(scheme, as_of, aum, lines)


def month_end(year: int, month: int) -> date:
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    return nxt - timedelta(days=1)


def ppfas_disclosure(f: Fetcher, scheme: str, year: int, month: int) -> Disclosure:
    """``scheme`` is the PPFAS file prefix, eg ``PPFCF`` (Flexi Cap), ``PPLF`` (Liquid)."""
    me = month_end(year, month)
    base = f"{PPFAS_DISCLOSURES}/{year}/{scheme}_PPFAS_Monthly_Portfolio_Report_{MONTHS[month - 1]}_{me.day}_{year}"
    try:
        blob = f.get(base + ".xlsx")
    except NotPublished:
        blob = f.get(base + ".xls")  # older files; only the xlsx layout is supported
    if not blob.startswith(b"PK"):
        raise NotPublished(f"{scheme} {year}-{month:02d}: not an xlsx workbook")
    return parse_ppfas_disclosure(blob, scheme)


# --------------------------------------------------------------------------------------------- debt terms
_COUPON = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_MATURITY = re.compile(r"(\d{2})/(\d{2})/(\d{4})")
_TENOR = re.compile(r"(\d{2,3})\s*Days", re.I)


def debt_terms(name: str) -> tuple[Decimal | None, date | None, int | None]:
    """Coupon (fraction), maturity and, for T-bills, the original tenor in days, read from the name."""
    c = _COUPON.search(name)
    m = _MATURITY.findall(name)
    t = _TENOR.search(name)
    coupon = Decimal(c.group(1)) / 100 if c else None
    maturity = None
    if m:
        dd, mm, yy = m[-1]
        try:
            maturity = date(int(yy), int(mm), int(dd))
        except ValueError:
            maturity = None
    return coupon, maturity, int(t.group(1)) if t else None


def face_per_unit(quantity: Decimal, value: Decimal) -> Decimal:
    """Face value of one published unit (₹100 for G-secs and T-bills, ₹1 lakh / ₹5 lakh for bonds, CDs, CPs)."""
    if quantity <= 0:
        return Decimal(100)
    per = value / quantity
    for face in (Decimal(100), Decimal(1000), Decimal(10_000), Decimal(100_000), Decimal(500_000), Decimal(1_000_000)):
        if Decimal("0.75") <= per / face <= Decimal("1.2"):
            return face
    return Decimal(10) ** max(2, len(str(int(per))) - 1)


def issuer_of(name: str) -> str:
    n = re.sub(r"^\s*\d+(?:\.\d+)?\s*%\s*", "", name)
    n = re.sub(r"\s*\(.*$", "", n)
    n = re.sub(r"\s+(Ser|Series|Tranche)\b.*$", "", n, flags=re.I)
    return n.strip() or name


__all__ = [
    "ChartSeries",
    "DisclosedLine",
    "Disclosure",
    "Fetcher",
    "IndexMember",
    "NotPublished",
    "amfi_nav_history",
    "debt_terms",
    "derive_total_return",
    "ecb_fx",
    "face_per_unit",
    "issuer_of",
    "month_end",
    "nse_cm",
    "nse_fo",
    "nse_index_close",
    "nse_index_members",
    "parse_amfi_history",
    "parse_index_yields",
    "parse_ppfas_disclosure",
    "parse_yahoo_chart",
    "ppfas_disclosure",
    "read_xlsx_first_sheet",
    "yahoo_chart",
    "yahoo_symbol_for_isin",
]
