"""Parsers for the free public data sources and the files adapter.

The fixtures reproduce the published layouts (column names and order as published, extra columns
included) so a parser that relied on position rather than name would fail here.
"""

from __future__ import annotations

import io
import zipfile
from datetime import date
from decimal import Decimal

import httpx
import pytest

from shadowpf.adapters import DataNotAvailable, get_adapter
from shadowpf.adapters.amfi import AmfiFormatChanged, fetch_navs, parse_nav_all
from shadowpf.adapters.files import FilesAdapter
from shadowpf.adapters.nse import (
    FormatChanged,
    NseEodAdapter,
    derivative_id,
    index_id,
    parse_cm,
    parse_fo,
    parse_index_close,
)
from shadowpf.core.settings import Settings
from shadowpf.domain.instruments import AssetClass, OptionType

ON = date(2026, 12, 17)
UDIFF_COLS = (
    "TradDt,BizDt,Sgmt,Src,FinInstrmTp,FinInstrmId,ISIN,TckrSymb,SctySrs,XpryDt,FininstrmActlXpryDt,StrkPric,OptnTp,"
    "FinInstrmNm,OpnPric,HghPric,LwPric,ClsPric,LastPric,PrvsClsgPric,UndrlygPric,SttlmPric,OpnIntrst,"
    "ChngInOpnIntrst,TtlTradgVol,TtlTrfVal,TtlNbOfTxsExctd,SsnId,NewBrdLotQty,Rmks,Rsvd1,Rsvd2,Rsvd3,Rsvd4"
)


def udiff(rows: list[dict[str, str]]) -> str:
    cols = UDIFF_COLS.split(",")
    lines = [UDIFF_COLS]
    for r in rows:
        lines.append(",".join(r.get(c, "") for c in cols))
    return "\n".join(lines) + "\n"


CM = udiff(
    [
        {
            "TradDt": "2026-12-17",
            "Sgmt": "CM",
            "FinInstrmTp": "STK",
            "ISIN": "INE002A01018",
            "TckrSymb": "RELIANCE",
            "SctySrs": "EQ",
            "FinInstrmNm": "RELIANCE INDUSTRIES LTD",
            "ClsPric": "1520.40",
            "TtlTradgVol": "1000",
            "TtlTrfVal": "1521000.00",
        },
        # the same security in a second series: EQ must win
        {
            "TradDt": "2026-12-17",
            "ISIN": "INE002A01018",
            "TckrSymb": "RELIANCE",
            "SctySrs": "BL",
            "FinInstrmNm": "RELIANCE INDUSTRIES LTD",
            "ClsPric": "1499.00",
            "TtlTradgVol": "50000",
            "TtlTrfVal": "1",
        },
        {
            "TradDt": "2026-12-17",
            "ISIN": "INE0CCU25019",
            "TckrSymb": "EMBASSY",
            "SctySrs": "RR",
            "FinInstrmNm": "EMBASSY OFFICE PARKS REIT",
            "ClsPric": "402.15",
            "TtlTradgVol": "200",
            "TtlTrfVal": "80430",
        },
        {
            "TradDt": "2026-12-17",
            "ISIN": "INE219X23014",
            "TckrSymb": "INDIGRID",
            "SctySrs": "IV",
            "FinInstrmNm": "INDIA GRID TRUST",
            "ClsPric": "151.20",
            "TtlTradgVol": "10",
            "TtlTrfVal": "1512",
        },
        {
            "TradDt": "2026-12-17",
            "ISIN": "INE040A01034",
            "TckrSymb": "HDFCBANK",
            "SctySrs": "EQ",
            "FinInstrmNm": "HDFC BANK LTD",
            "ClsPric": "",
            "TtlTradgVol": "0",
            "TtlTrfVal": "0",
        },
        # government securities and bonds trade in other series and are ignored here
        {
            "TradDt": "2026-12-17",
            "ISIN": "IN0020230085",
            "TckrSymb": "718GS2033",
            "SctySrs": "GS",
            "FinInstrmNm": "GOI LOAN 7.18% 2033",
            "ClsPric": "101.2",
            "TtlTradgVol": "5",
            "TtlTrfVal": "506",
        },
    ]
)

FO = udiff(
    [
        {
            "TradDt": "2026-12-17",
            "FinInstrmTp": "IDF",
            "TckrSymb": "NIFTY",
            "XpryDt": "2026-12-29",
            "StrkPric": "",
            "OptnTp": "",
            "ClsPric": "24510.00",
            "SttlmPric": "24512.35",
            "UndrlygPric": "24480.10",
            "TtlTradgVol": "650000",
            "NewBrdLotQty": "65",
        },
        {
            "TradDt": "2026-12-17",
            "FinInstrmTp": "IDF",
            "TckrSymb": "NIFTY",
            "XpryDt": "2027-01-26",
            "ClsPric": "24650",
            "SttlmPric": "24655",
            "UndrlygPric": "24480.10",
            "TtlTradgVol": "1",
            "NewBrdLotQty": "65",
        },
        {
            "TradDt": "2026-12-17",
            "FinInstrmTp": "IDF",
            "TckrSymb": "NIFTY",
            "XpryDt": "2027-02-23",
            "ClsPric": "24790",
            "SttlmPric": "24790",
            "UndrlygPric": "24480.10",
            "TtlTradgVol": "1",
            "NewBrdLotQty": "65",
        },
        {
            "TradDt": "2026-12-17",
            "FinInstrmTp": "IDF",
            "TckrSymb": "NIFTY",
            "XpryDt": "2027-03-30",
            "ClsPric": "24900",
            "SttlmPric": "24900",
            "UndrlygPric": "24480.10",
            "TtlTradgVol": "1",
            "NewBrdLotQty": "65",
        },
        {
            "TradDt": "2026-12-17",
            "FinInstrmTp": "STO",
            "TckrSymb": "RELIANCE",
            "XpryDt": "2026-12-29",
            "StrkPric": "1600",
            "OptnTp": "CE",
            "ClsPric": "12.40",
            "SttlmPric": "0",
            "UndrlygPric": "1520.40",
            "TtlTradgVol": "5000",
            "NewBrdLotQty": "500",
        },
        # far out of the money: filtered
        {
            "TradDt": "2026-12-17",
            "FinInstrmTp": "STO",
            "TckrSymb": "RELIANCE",
            "XpryDt": "2026-12-29",
            "StrkPric": "2400",
            "OptnTp": "CE",
            "ClsPric": "0.05",
            "UndrlygPric": "1520.40",
            "NewBrdLotQty": "500",
        },
        # underlying not in today's cash file: skipped with a note
        {
            "TradDt": "2026-12-17",
            "FinInstrmTp": "STF",
            "TckrSymb": "UNKNOWNCO",
            "XpryDt": "2026-12-29",
            "ClsPric": "10",
            "SttlmPric": "10",
            "UndrlygPric": "10",
            "NewBrdLotQty": "100",
        },
    ]
)

IX = """Index Name,Index Date,Open Index Value,High Index Value,Low Index Value,Closing Index Value,Points Change,Change(%),Volume,Turnover (Rs. Cr.),P/E,P/B,Div Yield
Nifty 50,17-12-2026,24400.00,24520.10,24390.00,24480.10,80.10,0.33,250000000,22000.12,22.1,3.6,1.2
Nifty 500,17-12-2026,22100.00,22190.10,22050.00,22170.55,70.55,0.32,400000000,52000.12,24.0,3.9,1.1
Nifty Bank,16-12-2026,51000,51100,50900,51050,0,0,0,0,0,0,0
"""

NAV_ALL = (
    "\ufeffScheme Code;ISIN Div Payout/ ISIN Growth;ISIN Div Reinvestment;Scheme Name;Plan;Option;Net Asset Value;Date\n"
    " \n"
    "Open Ended Schemes(Equity Scheme - Flexi Cap Fund)\n"
    " \n"
    "Demo Mutual Fund\n"
    " \n"
    "120503;INF000K01AA1;-;Demo Flexi Cap Fund;Direct Plan;Growth Option;57.4120;17-Dec-2026\n"
    "120504;INF000K01AB9;-;Demo Flexi Cap Fund;Regular Plan;Growth Option;53.0650;17-Dec-2026\n"
    "120505;INF000K01AC7;-;Demo Flexi Cap Fund;Regular Plan;IDCW Option;N.A.;17-Dec-2026\n"
    "120506;INF000K01AD5;-;Old Fund;Regular Plan;Growth Option;10.0000;15-Sep-2017\n"
)


# ------------------------------------------------------------------------------------ NSE
def test_cash_market_bhavcopy() -> None:
    instruments, bars, symbols, notes = parse_cm(CM, ON)
    by_id = {i.id: i for i in instruments}
    assert set(by_id) == {"INE002A01018", "INE0CCU25019", "INE219X23014"}
    assert by_id["INE0CCU25019"].asset_class is AssetClass.REIT
    assert by_id["INE219X23014"].asset_class is AssetClass.INVIT
    assert bars["INE002A01018"].close == Decimal("1520.40")  # EQ line, not the block deal line
    assert bars["INE002A01018"].vwap == Decimal("1521.0000")
    assert symbols["RELIANCE"] == "INE002A01018"
    assert any("HDFCBANK" in n for n in notes)


def test_cash_market_rejects_wrong_day_and_missing_columns() -> None:
    with pytest.raises(FormatChanged, match="expected"):
        parse_cm(CM, date(2026, 12, 18))
    with pytest.raises(FormatChanged, match="missing columns"):
        parse_cm(CM.replace("ClsPric", "ClosePrice"), ON)


def test_derivatives_bhavcopy_filters_and_maps() -> None:
    _, _, symbols, _ = parse_cm(CM, ON)
    instruments, bars, notes = parse_fo(FO, ON, symbols)
    ids = {i.id for i in instruments}
    fut = derivative_id("NIFTY", "IDF", date(2026, 12, 29), None, None)
    assert fut in ids and derivative_id("NIFTY", "IDF", date(2027, 3, 30), None, None) not in ids  # 3 expiries
    assert bars[fut].close == Decimal("24512.35")  # futures at settlement price
    nifty = next(i for i in instruments if i.id == fut)
    assert nifty.underlying == "NIFTY50" and nifty.lot_size == 65 and nifty.asset_class is AssetClass.INDEX_FUTURE
    call = next(i for i in instruments if i.asset_class is AssetClass.STOCK_OPTION)
    assert call.underlying == "INE002A01018" and call.strike == Decimal("1600")
    assert call.option_type is OptionType.CALL and bars[call.id].close == Decimal("12.40")
    assert not any(i.strike == Decimal("2400") for i in instruments)
    assert any("UNKNOWNCO" in n for n in notes)


def test_derivatives_can_be_restricted_to_chosen_underlyings() -> None:
    _, _, symbols, _ = parse_cm(CM, ON)
    instruments, _, _ = parse_fo(FO, ON, symbols, underlyings={"NIFTY"})
    assert {i.symbol for i in instruments} == {"NIFTY"}


def test_index_closes() -> None:
    levels = parse_index_close(IX, ON)
    assert levels == {"NIFTY50": Decimal("24480.10"), "NIFTY500": Decimal("22170.55")}
    assert index_id("NIFTY Midcap Select") == "NIFTYMIDCAPSELECT"


def _zip(name: str, text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(name, text)
    return buf.getvalue()


def test_nse_adapter_downloads_all_three_files() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path.endswith("BhavCopy_NSE_CM_0_0_0_20261217_F_0000.csv.zip"):
            return httpx.Response(200, content=_zip("cm.csv", CM))
        if path.endswith("BhavCopy_NSE_FO_0_0_0_20261217_F_0000.csv.zip"):
            return httpx.Response(200, content=_zip("fo.csv", FO))
        if path.endswith("ind_close_all_17122026.csv"):
            return httpx.Response(200, content=IX.encode())
        return httpx.Response(404)

    adapter = NseEodAdapter(client=httpx.Client(transport=httpx.MockTransport(handler)))
    day = adapter.fetch_day(ON)
    assert len(day.prices) == 3 + 4 and day.indices["NIFTY500"] == Decimal("22170.55")
    with pytest.raises(DataNotAvailable):
        adapter.fetch_day(date(2026, 12, 18))


# ------------------------------------------------------------------------------------ AMFI
def test_amfi_nav_all() -> None:
    navs = parse_nav_all(NAV_ALL)
    assert navs["120503"].nav == Decimal("57.4120") and navs["120503"].on == ON
    assert "120505" not in navs  # N.A.
    old_layout = (
        NAV_ALL.replace("Scheme Name;Plan;Option;", "Scheme Name;")
        .replace("Direct Plan;Growth Option;", "")
        .replace("Regular Plan;Growth Option;", "")
        .replace("Regular Plan;IDCW Option;", "")
    )
    assert parse_nav_all(old_layout)["120504"].nav == Decimal("53.0650")
    with pytest.raises(AmfiFormatChanged):
        parse_nav_all("nothing here")


def test_amfi_fetch_requires_the_days_nav() -> None:
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=NAV_ALL)))
    assert fetch_navs({"direct": "120503", "regular": "120504"}, ON, client) == {
        "direct": Decimal("57.4120"),
        "regular": Decimal("53.0650"),
    }
    with pytest.raises(DataNotAvailable):
        fetch_navs({"direct": "120506"}, ON, client)  # stale NAV


# ------------------------------------------------------------------------------------ files
def test_files_adapter(tmp_path) -> None:
    (tmp_path / "prices").mkdir()
    (tmp_path / "prices" / "2026-12-17.csv").write_text(
        "instrument_id,close,volume,vwap\nINE002A01018,1520.40,1000,1521\nBAD,,0,\n"
    )
    (tmp_path / "indices.csv").write_text(
        "index,date,level\nNIFTY500_TRI,2026-12-17,36800.5\nNIFTY500_TRI,2026-12-16,36700\n"
    )
    (tmp_path / "fx.csv").write_text("currency,date,rate\nUSD,2026-12-17,85.12\n")
    (tmp_path / "corporate_actions.csv").write_text(
        "instrument_id,kind,ex_date,value,pay_date,note\nINE002A01018,dividend,2026-12-17,5.5,2027-01-10,Interim\n"
    )
    (tmp_path / "real_fund.csv").write_text(
        "scheme_id,date,aum,subscriptions,sip,redemptions,nav_direct,nav_regular,share_direct,share_regular\n"
        "demo,2026-12-17,253000000000,1200000000,800000000,900000000,57.412,53.065,0.55,0.45\n"
    )
    a = FilesAdapter(tmp_path)
    day = a.fetch_day(ON)
    assert day.prices["INE002A01018"].close == Decimal("1520.40") and "BAD" not in day.prices
    assert day.indices == {"NIFTY500_TRI": Decimal("36800.5")} and day.fx == {"USD": Decimal("85.12")}
    assert day.corporate_actions[0].value == Decimal("5.5")
    rf = a.fetch_real_fund("demo", ON)
    assert rf.navs == {"direct": Decimal("57.412"), "regular": Decimal("53.065")}
    assert rf.plan_share_of_flows["direct"] == Decimal("0.55") and rf.sip == Decimal("800000000")
    with pytest.raises(DataNotAvailable):
        a.fetch_day(date(2026, 12, 18))
    with pytest.raises(DataNotAvailable):
        a.fetch_real_fund("other", ON)


def test_adapter_is_chosen_by_configuration_only(tmp_path) -> None:
    assert get_adapter(Settings(market_data_adapter="files", data_dir=tmp_path)).name == "files"
    assert get_adapter(Settings(market_data_adapter="nse_eod")).name == "nse_eod"
    with pytest.raises(ValueError, match="unknown market data adapter"):
        get_adapter(Settings(market_data_adapter="no-such-vendor"))


def test_files_folder_supplements_another_source(tmp_path) -> None:
    from datetime import date
    from decimal import Decimal

    from shadowpf.adapters.base import DayData
    from shadowpf.adapters.files import FilesAdapter
    from shadowpf.domain.market import Bar

    on = date(2026, 12, 18)
    (tmp_path / "prices").mkdir()
    (tmp_path / "prices" / f"{on}.csv").write_text(
        "instrument_id,close,volume\nINE000A01001,999,1\nIN0020240019,101.25,0\n"
    )
    (tmp_path / "indices.csv").write_text(f"index,date,level\nNIFTY500_TRI,{on},36000.5\nNIFTY500,{on},1\n")
    (tmp_path / "fx.csv").write_text(f"currency,date,rate\nUSD,{on},84.10\n")
    (tmp_path / "corporate_actions.csv").write_text(f"instrument_id,kind,ex_date,value\nINE000A01001,dividend,{on},5\n")
    exchange = DayData(
        on=on,
        source="nse_eod",
        prices={"INE000A01001": Bar(close=Decimal("450"), volume=Decimal(1000))},
        indices={"NIFTY500": Decimal("23000")},
    )
    day = FilesAdapter(tmp_path).supplement(exchange)
    assert day.prices["INE000A01001"].close == Decimal("450")  # the exchange's own price is kept
    assert day.prices["IN0020240019"].close == Decimal("101.25")  # a vendor valuation fills the gap
    assert day.indices == {"NIFTY500": Decimal("1"), "NIFTY500_TRI": Decimal("36000.5")}
    assert day.fx == {"USD": Decimal("84.10")}
    assert [a.instrument_id for a in day.corporate_actions] == ["INE000A01001"]
