"""Discover BaoStock without opening a session during startup."""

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
