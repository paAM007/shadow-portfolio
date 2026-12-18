"""Instrument master rows arrive as strings from CSV and as typed values from JSON."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from shadowpf.domain.instruments import AssetClass, MarketCap
from shadowpf.services.codec import instrument_from_dict, instrument_to_dict


def test_csv_strings_are_parsed_not_taken_literally() -> None:
    inst = instrument_from_dict(
        {
            "id": "IN0020240019",
            "symbol": "GS2034",
            "name": "7.10% GS 2034",
            "asset_class": "gsec",
            "listed": "false",
            "coupon_rate": "0.071",
            "maturity": "2034-04-08",
            "indices": "CRISIL_GILT | NIFTY_GSEC;",
        }
    )
    assert inst.asset_class is AssetClass.GSEC
    assert inst.listed is False
    assert inst.coupon_rate == Decimal("0.071")
    assert inst.maturity == date(2034, 4, 8)
    assert inst.indices == frozenset({"CRISIL_GILT", "NIFTY_GSEC"})


def test_defaults_and_json_round_trip() -> None:
    inst = instrument_from_dict(
        {"id": "INE000A01001", "symbol": "ABC", "name": "Abc Ltd", "asset_class": "equity", "market_cap": "mid"}
    )
    assert inst.listed is True and inst.indices == frozenset() and inst.market_cap is MarketCap.MID
    again = instrument_from_dict(instrument_to_dict(inst))
    assert again == inst
