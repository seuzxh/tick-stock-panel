"""Discover BaoStock without opening a session during startup."""

from datetime import date
from importlib.util import find_spec
from threading import Event
from types import SimpleNamespace


def availability() -> tuple[bool, str]:
    try:
        installed = find_spec("baostock") is not None
    except (ImportError, OSError, ValueError):
        return False, "BaoStock 加载异常，请检查 open-data 可选依赖"
    if not installed:
        return False, "缺少 BaoStock，请安装 open-data 可选依赖"
    return True, ""


class Provider:
    name = "baostock"

    def __init__(self):
        self.config = SimpleNamespace(datasets={})
        self._closed = Event()

    def close(self) -> None:
        self._closed.set()

    def trading_day_on(self, day: date) -> bool | None:
        from .reference import trading_day_on

        return trading_day_on(day, cancel=self._closed)

    def constituents(self, pool_id: str, day: date) -> list[str]:
        from .reference import constituents

        return constituents(pool_id, day, cancel=self._closed)

    def quarter_shares(self, symbol: str, year: int, quarter: int) -> dict:
        from .reference import quarter_shares

        return quarter_shares(symbol, year, quarter, cancel=self._closed)
