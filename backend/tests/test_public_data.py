"""Parsers for the free public sources behind the live demo (no network: published layouts are inlined)."""

from __future__ import annotations

import io
import json
import zipfile
from datetime import date
from decimal import Decimal
from xml.sax.saxutils import escape

import pytest

from shadowpf.adapters import public as pub
from shadowpf.sample.live import _interp, group_of, sector_from_amfi


def _xlsx(rows: list[list[object]]) -> bytes:
    """A minimal workbook with inline strings, laid out like the AMC's monthly statement."""
    cols = "ABCDEFGHIJ"
    xml_rows = []
    for r, row in enumerate(rows, start=1):
        cells = []
        for c, v in enumerate(row):
            if v is None:
                continue
            ref = f"{cols[c]}{r}"
            if isinstance(v, (int, float)):
                cells.append(f'<c r="{ref}"><v>{v}</v></c>')
            else:
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(str(v))}</t></is></c>')
        xml_rows.append(f'<row r="{r}">{"".join(cells)}</row>')
    sheet = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        + "".join(xml_rows)
        + "</sheetData></worksheet>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/worksheets/sheet1.xml", sheet)
    return buf.getvalue()


STATEMENT = [
    ["Parag Parikh Flexi Cap Fund"],
    [],
    ["Monthly Portfolio Statement as on November 30, 2026"],
    [
        None,
        "Name of the Instrument",
        "ISIN",
        "Industry / Rating",
        "Quantity",
        "Market/Fair Value (Rs. in Lakhs)",
        "% to Net Assets",
        "YTM~",
    ],
    ["Equity & Equity related"],
    ["(a) Listed / awaiting listing on Stock Exchanges"],
    ["HDFB03", "HDFC Bank Limited", "INE040A01034", "Banks", 158729224, 1387769.61, 0.0859],
    ["Sub Total", None, None, None, None, 1387769.61, 0.0859],
    ["Arbitrage"],
    ["RIND01", "Reliance Industries Limited", "INE002A01018", "Petroleum Products", 3501000, 48432.83, 0.003],
    ["(b) Reits"],
    ["EOPR01", "Embassy Office Parks REIT", "INE041025011", "Realty", 83312247, 350011.41, 0.0217],
    ["Equity & Equity related Foreign Investments"],
    ["29798540USD", "Alphabet Inc A", "US02079K3059", "Software ##", 1889757, 514955.39, 0.0319],
    ["Money Market Instruments"],
    ["Certificate of Deposit"],
    [
        "NBAR871",
        "National Bank For Agriculture and Rural Development (19/01/2027)",
        "INE261F16AE9",
        "ICRA A1+",
        5000,
        24740.28,
        0.0015,
        0.0782,
    ],
    ["Treasury Bill"],
    ["TBIL2719", "182 Days Tbill (MD 08/04/2027)", "IN002026Y279", "Sovereign", 21500000, 21029.86, 0.0013, 0.063749],
    ["Reverse Repo / TREPS"],
    ["TRP_011226", "TRP_011226", None, None, None, 464950, 0.0288, 0.0560],
    ["Sub Total", None, None, None, None, 464950, 0.0288],
    ["GRAND TOTAL", None, None, None, None, 16156208.59, 1],
]


def test_disclosure_is_read_by_section_and_heading() -> None:
    d = pub.parse_ppfas_disclosure(_xlsx(STATEMENT), "PPFCF")
    assert d.as_of == date(2026, 11, 30)
    assert d.aum == Decimal("1615620859000.00")
    kinds = {ln.isin: ln.kind for ln in d.lines if ln.isin}
    assert kinds == {
        "INE040A01034": "equity",
        "INE002A01018": "arbitrage",
        "INE041025011": "reit",
        "US02079K3059": "overseas",
        "INE261F16AE9": "cd",
        "IN002026Y279": "tbill",
    }
    hdfc = d.of("equity")[0]
    assert hdfc.quantity == 158729224 and hdfc.value == Decimal("138776961000.00")
    (treps,) = d.of("treps")
    assert treps.ytm == Decimal("0.056")


def test_disclosure_without_grand_total_is_rejected() -> None:
    with pytest.raises(ValueError):
        pub.parse_ppfas_disclosure(_xlsx(STATEMENT[:-1]), "PPFCF")


def test_debt_terms_from_names() -> None:
    assert pub.debt_terms("7.21% Tamilnadu SDL (MD 21/01/2032)") == (Decimal("0.0721"), date(2032, 1, 21), None)
    assert pub.debt_terms("182 Days Tbill (MD 08/04/2027)") == (None, date(2027, 4, 8), 182)
    assert pub.issuer_of("7.7% IndiGRID Infra Trust Ser 3 (MD 06/05/2028)") == "IndiGRID Infra Trust"
    assert pub.face_per_unit(Decimal(5000), Decimal("2474028000")) == 500_000  # CD of ₹5 lakh
    assert pub.face_per_unit(Decimal(21_500_000), Decimal("2102986000")) == 100  # T-bill units of ₹100


def test_amfi_history_report() -> None:
    text = (
        "Scheme Code;Scheme Name;Plan;Option;ISIN Div Payout/ISIN Growth;ISIN Div Reinvestment;Net Asset Value;Date\n"
        "\nPPFAS Mutual Fund\n"
        "122639;Parag Parikh Flexi Cap Fund;Direct Plan;Growth;INF879O01027;;96.5438;15-Dec-2026\n"
        "122639;Parag Parikh Flexi Cap Fund;Direct Plan;Growth;INF879O01027;;N.A.;16-Dec-2026\n"
        "122640;Parag Parikh Flexi Cap Fund;Regular Plan;Growth;INF879O01019;;87.8007;18-Dec-2026\n"
    )
    out = pub.parse_amfi_history(text)
    assert out == {
        "122639": {date(2026, 12, 15): Decimal("96.5438")},
        "122640": {date(2026, 12, 18): Decimal("87.8007")},
    }


def test_yahoo_chart_with_events() -> None:
    blob = json.dumps(
        {
            "chart": {
                "result": [
                    {
                        "meta": {"currency": "INR", "gmtoffset": 19800},
                        "timestamp": [1797392700, 1797479100],  # 16 and 17 Dec 2026, 09:15 IST
                        "indicators": {"quote": [{"close": [1244.0, None], "volume": [100, 0]}]},
                        "events": {
                            "dividends": {"1": {"amount": 5.5, "date": 1797392700}},
                            "splits": {"2": {"numerator": 2, "denominator": 1, "date": 1797479100}},
                        },
                    }
                ]
            }
        }
    ).encode()
    ch = pub.parse_yahoo_chart(blob)
    assert ch.currency == "INR"
    assert ch.closes == {date(2026, 12, 16): Decimal("1244.0000")}
    assert ch.dividends == {date(2026, 12, 16): Decimal("5.5000")}
    assert ch.splits == {date(2026, 12, 17): Decimal("2.000000")}


def test_total_return_index_adds_the_dividend_yield() -> None:
    tri = pub.derive_total_return(Decimal(10_000), Decimal(20_000), Decimal(20_000), Decimal("1.46"), 365)
    assert tri == Decimal("10146.00")
    flat_market_one_day = pub.derive_total_return(Decimal(10_000), Decimal(100), Decimal(101), Decimal(0), 1)
    assert flat_market_one_day == Decimal("10100.00")


def test_index_yields_from_the_close_file() -> None:
    text = (
        "Index Name,Index Date,Open Index Value,High Index Value,Low Index Value,Closing Index Value,"
        "Points Change,Change(%),Volume,Turnover (Rs. Cr.),P/E,P/B,Div Yield\n"
        "Nifty 500,18-12-2026,24083.3,24173.05,23948.1,24122.05,92.45,.38,2910112050,118744.99,22.5,3.4,1.21\n"
    )
    assert pub.parse_index_yields(text, date(2026, 12, 18)) == {"NIFTY500": Decimal("1.21")}


def test_classification_helpers() -> None:
    assert sector_from_amfi("Pharmaceuticals & Biotechnology") == "Health Care"
    assert sector_from_amfi("IT - Software") == "Information Technology"
    assert group_of("Tata Consultancy Services Ltd") == "Tata Group"
    assert group_of("Coal India Ltd") == "Coal India Ltd"
    pts = [(date(2026, 4, 30), 1.0), (date(2026, 5, 30), 4.0)]
    assert _interp(pts, date(2026, 5, 10)) == pytest.approx(2.0)
    assert _interp(pts, date(2026, 7, 1)) == 4.0
