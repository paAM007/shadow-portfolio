"""Free end-of-day data from NSE (UDiFF bhavcopies, index closes).

Files (published after the close, typically by 18:00-19:00 IST):

* cash market   ``/content/cm/BhavCopy_NSE_CM_0_0_0_{YYYYMMDD}_F_0000.csv.zip``
* derivatives   ``/content/fo/BhavCopy_NSE_FO_0_0_0_{YYYYMMDD}_F_0000.csv.zip``
* index closes  ``/content/indices/ind_close_all_{DDMMYYYY}.csv``

on ``https://nsearchives.nseindia.com``. Parsing is by column name, not position, and fails loudly
if a required column disappears, so a format change is caught on the first day rather than
producing silent garbage.

What these files do not carry, and where it comes from instead:

* sector, market-cap category, issuer and group: the AMC's instrument master (``files`` adapter or
  ``shadowpf load-instruments``); new listings appear here with those fields empty until classified;
* total-return index levels (eg Nifty 500 TRI): published by NSE Indices; load them with the
  ``files`` adapter or a vendor plug-in (``tri_file`` option);
* bond, T-bill, CP/CD valuations: AMFI-appointed valuation agencies (CRISIL / ICRA) via a vendor
  plug-in or files;
* corporate actions: the exchange's corporate-action file or a vendor; supplied via files.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from collections.abc import Iterable, Mapping
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from shadowpf.domain.instruments import AssetClass, Instrument, OptionType
from shadowpf.domain.market import Bar

from .base import DataNotAvailable, DayData

BASE = "https://nsearchives.nseindia.com"
SOURCE = "nse_eod"

# Cash-market series kept, and how they map to asset classes. EQ / BE / BZ / SM are equity
# series (rolling, trade-for-trade, ...); RR and IV are REIT and InvIT units.
EQUITY_SERIES = {"EQ", "BE", "BZ", "SM", "ST"}
SERIES_CLASS = {"RR": AssetClass.REIT, "IV": AssetClass.INVIT} | dict.fromkeys(EQUITY_SERIES, AssetClass.EQUITY)

# Derivative instrument types in the UDiFF F&O file.
FO_CLASS = {
    "IDF": AssetClass.INDEX_FUTURE,
    "STF": AssetClass.STOCK_FUTURE,
    "IDO": AssetClass.INDEX_OPTION,
    "STO": AssetClass.STOCK_OPTION,
}

# F&O underlying symbol -> index id used across the platform (see ``index_id``).
INDEX_UNDERLYINGS = {
    "NIFTY": "NIFTY50",
    "BANKNIFTY": "NIFTYBANK",
    "FINNIFTY": "NIFTYFINANCIALSERVICES",
    "MIDCPNIFTY": "NIFTYMIDCAPSELECT",
    "NIFTYNXT50": "NIFTYNEXT50",
}

CM_REQUIRED = ("TradDt", "ISIN", "TckrSymb", "SctySrs", "FinInstrmNm", "ClsPric", "TtlTradgVol", "TtlTrfVal")
FO_REQUIRED = (
    "TradDt",
    "FinInstrmTp",
    "TckrSymb",
    "XpryDt",
    "StrkPric",
    "OptnTp",
    "ClsPric",
    "SttlmPric",
    "TtlTradgVol",
    "NewBrdLotQty",
    "UndrlygPric",
)
IX_REQUIRED = ("Index Name", "Index Date", "Closing Index Value")


class FormatChanged(ValueError):
    """A published file no longer has the columns this parser relies on."""


def index_id(name: str) -> str:
    """'Nifty 500' -> 'NIFTY500', 'NIFTY Midcap Select' -> 'NIFTYMIDCAPSELECT'."""
    return re.sub(r"[^A-Z0-9]", "", name.upper())


def _dec(v: str | None) -> Decimal | None:
    if v is None:
        return None
    v = v.strip().replace(",", "")
    if v in ("", "-", "NA"):
        return None
    try:
        return Decimal(v)
    except InvalidOperation:
        return None


def _date(v: str) -> date:
    v = v.strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d-%b-%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            continue
    raise FormatChanged(f"unrecognised date {v!r}")


def _rows(text: str, required: Iterable[str]) -> list[dict[str, str]]:
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    cols = {c.strip() for c in (reader.fieldnames or [])}
    missing = [c for c in required if c not in cols]
    if missing:
        raise FormatChanged(f"missing columns {missing}; got {sorted(cols)}")
    return [{(k or "").strip(): (v or "").strip() for k, v in row.items()} for row in reader]


def _vwap(r: Mapping[str, str]) -> Decimal | None:
    vol, val = _dec(r.get("TtlTradgVol")), _dec(r.get("TtlTrfVal"))
    if not vol or not val:
        return None
    return (val / vol).quantize(Decimal("0.0001"))


def parse_cm(text: str, on: date) -> tuple[list[Instrument], dict[str, Bar], dict[str, str], list[str]]:
    """Cash-market bhavcopy. Returns instruments, bars by ISIN, symbol -> ISIN, and notes.

    A security can print in more than one series on a day; the normal-market ``EQ`` line wins.
    """
    found: dict[str, tuple[str, Instrument, Bar]] = {}
    symbols: dict[str, str] = {}
    notes: list[str] = []
    for r in _rows(text, CM_REQUIRED):
        series = r["SctySrs"]
        cls = SERIES_CLASS.get(series)
        if cls is None or not r["ISIN"]:
            continue
        if _date(r["TradDt"]) != on:
            raise FormatChanged(f"file is for {r['TradDt']}, expected {on}")
        close = _dec(r["ClsPric"])
        if close is None or close <= 0:
            notes.append(f"{r['TckrSymb']}: no close price")
            continue
        isin = r["ISIN"]
        if isin in found and (found[isin][0] == "EQ" or series != "EQ"):
            continue
        inst = Instrument(id=isin, symbol=r["TckrSymb"], name=r["FinInstrmNm"] or r["TckrSymb"], asset_class=cls)
        bar = Bar(close=close, volume=_dec(r["TtlTradgVol"]) or Decimal(0), vwap=_vwap(r))
        found[isin] = (series, inst, bar)
        symbols[r["TckrSymb"]] = isin
    return [v[1] for v in found.values()], {k: v[2] for k, v in found.items()}, symbols, notes


def derivative_id(symbol: str, kind: str, expiry: date, strike: Decimal | None, opt: str | None) -> str:
    base = f"NSE:{symbol}:{expiry:%Y%m%d}"
    if kind in ("IDF", "STF"):
        return base + ":FUT"
    return f"{base}:{strike.normalize():f}:{opt}" if strike is not None else base


def parse_fo(
    text: str,
    on: date,
    stock_isin: Mapping[str, str],
    underlyings: set[str] | None = None,
    max_expiries: int = 3,
    moneyness: Decimal = Decimal("0.15"),
) -> tuple[list[Instrument], dict[str, Bar], list[str]]:
    """Derivatives bhavcopy, filtered to what a mutual fund could plausibly trade.

    Futures: the nearest ``max_expiries`` expiries. Options: the same expiries, strikes within
    ``moneyness`` of the underlying. ``underlyings`` (F&O symbols) restricts the universe further.
    Futures are valued at the daily settlement price (what MTM uses); options at the close premium.
    """
    rows = _rows(text, FO_REQUIRED)
    expiries: dict[str, list[date]] = {}
    for r in rows:
        if r["FinInstrmTp"] in FO_CLASS:
            expiries.setdefault(r["TckrSymb"], []).append(_date(r["XpryDt"]))
    keep_exp = {s: set(sorted(set(v))[:max_expiries]) for s, v in expiries.items()}
    instruments, bars, notes = [], {}, []
    unknown: dict[str, int] = {}  # one note per underlying, not one per contract
    for r in rows:
        kind = r["FinInstrmTp"]
        cls = FO_CLASS.get(kind)
        sym = r["TckrSymb"]
        if cls is None or (underlyings is not None and sym not in underlyings):
            continue
        exp = _date(r["XpryDt"])
        if exp not in keep_exp.get(sym, set()) or exp < on:
            continue
        index_under = cls in (AssetClass.INDEX_FUTURE, AssetClass.INDEX_OPTION)
        under = INDEX_UNDERLYINGS.get(sym) if index_under else stock_isin.get(sym)
        if under is None:
            unknown[sym] = unknown.get(sym, 0) + 1
            continue
        strike = _dec(r["StrkPric"]) if kind in ("IDO", "STO") else None
        opt = r["OptnTp"] if kind in ("IDO", "STO") else None
        if kind in ("IDO", "STO"):
            spot = _dec(r["UndrlygPric"])
            if strike is None or opt not in ("CE", "PE"):
                continue
            if spot and abs(strike / spot - 1) > moneyness:
                continue
            price = _dec(r["ClsPric"])
        else:
            price = _dec(r["SttlmPric"]) or _dec(r["ClsPric"])
        if price is None or price < 0:
            continue
        lot = int(_dec(r["NewBrdLotQty"]) or 1)
        iid = derivative_id(sym, kind, exp, strike, opt)
        label = "FUT" if opt is None else f"{strike.normalize():f} {opt}" if strike is not None else ""
        instruments.append(
            Instrument(
                id=iid,
                symbol=sym,
                name=f"{sym} {exp:%d %b %Y} {label}".strip(),
                asset_class=cls,
                underlying=under,
                lot_size=lot,
                expiry=exp,
                strike=strike,
                option_type=(OptionType.CALL if opt == "CE" else OptionType.PUT) if opt else None,
            )
        )
        # TtlTradgVol as published (underlying units); used only for liquidity estimates.
        bars[iid] = Bar(close=price, volume=_dec(r["TtlTradgVol"]) or Decimal(0), vwap=None)
    notes += [
        f"{sym}: unknown underlying, {n} contract{'s' if n > 1 else ''} skipped" for sym, n in sorted(unknown.items())
    ]
    return instruments, bars, notes


def parse_index_close(text: str, on: date) -> dict[str, Decimal]:
    out = {}
    for r in _rows(text, IX_REQUIRED):
        if _date(r["Index Date"]) != on:
            continue
        lv = _dec(r["Closing Index Value"])
        if lv is not None and lv > 0:
            out[index_id(r["Index Name"])] = lv
    return out


class NseEodAdapter:
    """Downloads and parses NSE's daily files. Options (``SHADOWPF_MARKET_DATA_OPTIONS``):

    ``fo_underlyings``  comma-separated F&O symbols to keep (default: all index products and every
                        stock with F&O)
    ``max_expiries``    expiries per underlying (default 3)
    ``timeout``         seconds per request (default 30)
    """

    name = SOURCE

    def __init__(self, options: Mapping[str, Any] | None = None, client: httpx.Client | None = None) -> None:
        o = dict(options or {})
        und = o.get("fo_underlyings")
        self.underlyings = {u.strip().upper() for u in str(und).split(",") if u.strip()} if und else None
        self.max_expiries = int(o.get("max_expiries", 3))
        self.client = client or httpx.Client(
            timeout=float(o.get("timeout", 30)),
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (compatible; shadowpf-eod/0.1)", "Accept": "*/*"},
        )

    def _get(self, path: str) -> bytes:
        r = self.client.get(BASE + path)
        if r.status_code == 404:
            raise DataNotAvailable(path)
        r.raise_for_status()
        return r.content

    @staticmethod
    def _unzip(blob: bytes) -> str:
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            names = [n for n in z.namelist() if n.lower().endswith(".csv")]
            if len(names) != 1:
                raise FormatChanged(f"expected one CSV in the archive, found {names}")
            info = z.getinfo(names[0])
            if info.file_size > 200 * 1024 * 1024:  # zip-bomb guard
                raise FormatChanged("archive member is implausibly large")
            return z.read(names[0]).decode("utf-8-sig")

    def fetch_day(self, on: date) -> DayData:
        ymd = f"{on:%Y%m%d}"
        cm = self._unzip(self._get(f"/content/cm/BhavCopy_NSE_CM_0_0_0_{ymd}_F_0000.csv.zip"))
        instruments, bars, symbols, notes = parse_cm(cm, on)
        day = DayData(on=on, source=SOURCE, instruments=instruments, prices=bars, notes=notes)
        try:
            fo = self._unzip(self._get(f"/content/fo/BhavCopy_NSE_FO_0_0_0_{ymd}_F_0000.csv.zip"))
            d_inst, d_bars, d_notes = parse_fo(fo, on, symbols, self.underlyings, self.max_expiries)
            day.instruments += d_inst
            day.prices |= d_bars
            day.notes += d_notes
        except DataNotAvailable:
            day.notes.append("derivatives bhavcopy not published yet")
        try:
            ix = self._get(f"/content/indices/ind_close_all_{on:%d%m%Y}.csv").decode("utf-8-sig", "replace")
            day.indices = parse_index_close(ix, on)
            from .public import parse_index_yields

            day.index_yields = parse_index_yields(ix, on)
        except DataNotAvailable:
            day.notes.append("index closes not published yet")
        return day
