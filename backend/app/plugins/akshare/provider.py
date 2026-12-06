"""Discover AKShare without importing the SDK in the application process."""

from importlib.util import find_spec
from threading import Event
from types import SimpleNamespace


def availability() -> tuple[bool, str]:
    try:
        installed = find_spec("akshare") is not None
    except (ImportError, OSError, ValueError):
        return False, "AKShare 加载异常，请检查 open-data 可选依赖"
    if not installed:
        return False, "缺少 AKShare，请使用 Python 3.11.5 或更高版本安装 open-data 可选依赖"
    return True, ""


class Provider:
    name = "akshare"

    def __init__(self):
        self.config = SimpleNamespace(datasets={})
        self._closed = Event()

    def close(self) -> None:
        self._closed.set()
