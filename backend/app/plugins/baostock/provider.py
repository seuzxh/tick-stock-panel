"""Discover BaoStock without opening a session during startup."""

from collections.abc import Callable
from datetime import date
from importlib.util import find_spec
from threading import Event
from types import SimpleNamespace

import polars as pl


def availability() -> tuple[bool, str]:
    try:
        installed = find_spec("baostock") is not None
    except (ImportError, OSError, ValueError):
        return False, "BaoStock 加载异常，请检查 open-data 可选依赖"
    if not installed:
        return False, "缺少 BaoStock，请安装 open-data 可选依赖"
    return True, ""


class _SessionCancellation(Event):
    """Let the session lock and SDK worker poll the owning job as well as close()."""

    def __init__(self, cancelled: Callable[[], bool]):
        super().__init__()
        self._cancelled = cancelled

    def is_set(self) -> bool:
        return super().is_set() or self._cancelled()


class Provider:
    name = "baostock"

    def __init__(self, *, cancelled: Callable[[], bool] | None = None):
        self.config = SimpleNamespace(datasets={"adj_factor": None})
        self._closed = Event() if cancelled is None else _SessionCancellation(cancelled)

    def close(self) -> None:
        self._closed.set()

    def trading_day_on(self, day: date) -> bool | None:
        from .reference import trading_day_on

        return trading_day_on(day, cancel=self._closed)

    def trading_days(self, start: date, end: date) -> set[date] | None:
        from .reference import trading_days

        return trading_days(start, end, cancel=self._closed)

    def constituents(self, pool_id: str, day: date) -> list[str]:
        from .reference import constituents

        return constituents(pool_id, day, cancel=self._closed)

    def quarter_shares(self, symbol: str, year: int, quarter: int) -> dict:
        from .reference import quarter_shares

        return quarter_shares(symbol, year, quarter, cancel=self._closed)

    def supports_adj_factor(self, symbol: str, asset_type: str) -> bool:
        from .factors import supports_adj_factor

        return supports_adj_factor(symbol, asset_type)

    def get_adj_factors(self, symbols, start_time, end_time, asset_type="stock", on_chunk_done=None) -> pl.DataFrame:
        from .factors import get_adj_factors

        return get_adj_factors(symbols, start_time, end_time, asset_type, on_chunk_done, cancel=self._closed)
