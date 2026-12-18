"""Market-data sources. ``get_adapter`` picks one from settings; see ``base`` for the contract."""

from __future__ import annotations

from importlib.metadata import entry_points
from typing import Any

from shadowpf.core.settings import Settings

from .base import DataNotAvailable, DayData, MarketDataAdapter, RealFundAdapter, RealFundData

ENTRY_POINT_GROUP = "shadowpf.market_data"


def get_adapter(settings: Settings) -> MarketDataAdapter:
    name = settings.market_data_adapter
    options: dict[str, Any] = dict(settings.market_data_options)
    if name == "files":
        from .files import FilesAdapter

        return FilesAdapter(settings.data_dir, options)
    if name == "nse_eod":
        from .nse import NseEodAdapter

        return NseEodAdapter(options)
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        if ep.name == name:
            factory = ep.load()
            adapter = factory(options)
            if not isinstance(adapter, MarketDataAdapter):
                raise TypeError(f"plug-in {name!r} does not implement MarketDataAdapter")
            return adapter
    raise ValueError(f"unknown market data adapter {name!r}: use files, nse_eod or an installed plug-in")


__all__ = ["DataNotAvailable", "DayData", "MarketDataAdapter", "RealFundAdapter", "RealFundData", "get_adapter"]
