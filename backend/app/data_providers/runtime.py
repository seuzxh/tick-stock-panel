"""Capabilities granted by the selected, ready provider for each dataset."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Cap(StrEnum):
    """所有 capability 的命名常量。新增能力时只在这里加一行。"""

    INSTRUMENTS            = "instruments"
    TRADE_DETAIL           = "trade_detail"
    QUOTE_BY_SYMBOL        = "quote.by_symbol"
    QUOTE_BATCH            = "quote.batch"
    QUOTE_POOL             = "quote.pool"
    KLINE_DAILY_BY_SYMBOL  = "kline.daily.by_symbol"
    KLINE_DAILY_BATCH      = "kline.daily.batch"
    KLINE_MINUTE_BY_SYMBOL = "kline.minute.by_symbol"
    KLINE_MINUTE_BATCH     = "kline.minute.batch"
    INTRADAY               = "intraday"
    INTRADAY_BATCH         = "intraday.batch"
    INTRADAY_UNIVERSE      = "intraday.universe"
    DEPTH5                 = "depth5"
    DEPTH5_BATCH           = "depth5.batch"
    WEBSOCKET              = "websocket"
    FINANCIAL              = "financial"
    ADJ_FACTOR             = "adj_factor"


@dataclass(slots=True, frozen=True)
class CapabilityLimits:
    """单个 capability 的运行时限制。"""
    rpm: int | None = None        # 次/分钟,None 表示未知或不限
    batch: int | None = None      # 标的/次
    subscribe: int | None = None  # WS 订阅上限


class CapabilitySet:
    """探测得到的"用户当前可用能力"。业务代码的唯一真理源。"""

    def __init__(self, caps: dict[Cap, CapabilityLimits] | None = None) -> None:
        self._caps: dict[Cap, CapabilityLimits] = dict(caps or {})
        self.label = ""

    def has(self, cap: Cap) -> bool:
        return cap in self._caps

    def limits(self, cap: Cap) -> CapabilityLimits | None:
        return self._caps.get(cap)

    def require(self, cap: Cap) -> CapabilityLimits:
        """断言可用,否则抛 CapabilityDenied。"""
        if cap not in self._caps:
            raise CapabilityDenied(cap)
        return self._caps[cap]

    def all(self) -> dict[Cap, CapabilityLimits]:
        return dict(self._caps)

    def grant(self, cap: Cap, limits: CapabilityLimits | None = None) -> None:
        if cap not in self._caps:
            self._caps[cap] = limits or CapabilityLimits()

    def to_dict(self) -> dict[str, dict]:
        return {
            str(cap): {
                "rpm": lim.rpm,
                "batch": lim.batch,
                "subscribe": lim.subscribe,
            }
            for cap, lim in self._caps.items()
        }


class CapabilityDenied(Exception):
    """请求的 capability 当前不可用。"""

    def __init__(self, cap: Cap, suggestion: str | None = None) -> None:
        self.cap = cap
        self.suggestion = suggestion or f"请在数据源设置中配置可提供 {cap} 的来源"
        super().__init__(f"capability not available: {cap}; {self.suggestion}")


_DATASET_CAPS = {
    "instruments": (Cap.INSTRUMENTS,),
    "daily": (Cap.KLINE_DAILY_BATCH, Cap.KLINE_DAILY_BY_SYMBOL),
    "minute": (Cap.KLINE_MINUTE_BATCH, Cap.KLINE_MINUTE_BY_SYMBOL, Cap.INTRADAY),
    "realtime": (Cap.QUOTE_BY_SYMBOL, Cap.QUOTE_BATCH),
    "full_minute": (Cap.INTRADAY_UNIVERSE,),
    "financial": (Cap.FINANCIAL,),
    "depth5": (Cap.DEPTH5_BATCH, Cap.DEPTH5),
    "adj_factor": (Cap.ADJ_FACTOR,),
    "trade_detail": (Cap.TRADE_DETAIL,),
}


def detect_capabilities(force: bool = False) -> CapabilitySet:
    from app.data_providers.capabilities import resolve_capability_sources
    from app.services.provider_routing import migration_pending

    if force:
        from app.data_providers import custom
        from app.services.provider_routing import routing_lock

        with routing_lock:
            custom.load_all()
    result = CapabilitySet()
    rows = resolve_capability_sources()
    result.label = _readiness_label(rows)
    if not migration_pending():
        for row in rows:
            if row["usable"]:
                for cap in _DATASET_CAPS[row["id"]]:
                    result.grant(cap)
    return result


def readiness_label() -> str:
    from app.data_providers.capabilities import resolve_capability_sources

    return _readiness_label(resolve_capability_sources())


def _readiness_label(rows: list[dict]) -> str:
    return f"已就绪 {sum(bool(row['usable']) for row in rows)}/{len(rows)}"
