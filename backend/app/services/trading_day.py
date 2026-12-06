"""交易日判定：True 为交易日，False 为确定休市，None 为证据不足。

周末按北京时间直接判休市；工作日只查询当前选择的交易日历。
日历缺失、异常或超出覆盖范围时返回 None。
GXQuotes 指数日 K 仅是行情日期索引，不作为权威日历。
调用方仅在 is False 时按休市处理，未知时保留时段与行情新鲜度检查。
结论沿用内存缓存与并发合并；未知缓存 5 分钟，重启后重新判定。
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import date, datetime

from app.market_time import CN_TZ, cn_now
from app.services import preferences
from app.services.shared_work import SharedWork, WorkBusyError

_TTL_TRADING_S = 3600.0   # 交易日结论每小时复探 (跨日天然失效)
_TTL_HOLIDAY_S = 1800.0   # 休市结论 30 分钟复探, 误判自愈上限
_TTL_UNKNOWN_S = 300.0    # 未知结论 5 分钟后重试探测

_CACHE_LOCK = threading.Lock()
_CACHE_EPOCH = 0
# Followers degrade to the documented "unknown" state quickly while a slow
# oracle finishes; they must not occupy the whole HTTP thread pool or probe again.
_PROBES = SharedWork("market.calendar", max_pending=8, wait_timeout_s=0.25)


@dataclass
class _Cache:
    day: date | None = None
    provider: str = ""
    verdict: bool | None = None
    probed_at: float = 0.0


_CACHE = _Cache()


def _active_provider() -> str:
    from app.data_providers import custom

    provider = preferences.get_trading_calendar_provider()
    return provider if provider and custom.is_custom_provider(provider) else ""


def cached_verdict(now: datetime | None = None) -> bool | None:
    """Read the current day's verdict without starting network work in API readers."""
    now = now or cn_now()
    now = now.replace(tzinfo=CN_TZ) if now.tzinfo is None else now.astimezone(CN_TZ)
    if now.weekday() >= 5:
        return False
    provider = _active_provider()
    with _CACHE_LOCK:
        if (
            _CACHE.provider == provider and _CACHE.day == now.date()
            and time.monotonic() - _CACHE.probed_at < _ttl_of(_CACHE.verdict)
        ):
            return _CACHE.verdict
    return None


def reset_cache() -> None:
    """清空探针缓存，丢弃切换前的在途结果。"""
    global _CACHE_EPOCH
    with _CACHE_LOCK:
        _CACHE_EPOCH += 1
        _CACHE.day = None
        _CACHE.provider = ""
        _CACHE.verdict = None
        _CACHE.probed_at = 0.0


def _probe_fuyao(now: datetime) -> bool | None:
    """fuyao 交易日历: 今天在列表内 ⇔ 交易日。未配置 fuyao / 失败 → None。"""
    try:
        from app.data_providers import custom as custom_sources

        if not custom_sources.is_custom_provider("fuyao"):
            return None
        provider = custom_sources.get_provider("fuyao")
        days = provider.trading_days()
        # 集合不含覆盖元数据，边界外不能把缺日期当作休市。
        if not days or any(type(day) is not date for day in days):
            return None
        today = now.date()
        if not min(days) <= today <= max(days):
            return None
        return today in days
    except Exception:  # noqa: BLE001 — 探针失败按未知处理, 不上抛
        return None


def _probe_baostock(now: datetime) -> bool | None:
    from app.data_providers import custom
    from app.services.provider_routing import ensure_market_ready

    try:
        ensure_market_ready()
        return custom.get_provider("baostock").trading_day_on(now.date())
    except Exception:  # noqa: BLE001 — optional provider failures leave the day unknown
        return None


def is_trading_day(now: datetime | None = None) -> bool | None:
    """今天是否 A 股交易日。True=交易日, False=确定休市, None=未知 (维持周几近似)。

    周末零成本直判; 工作日只查所选日历,
    结论按 TTL 缓存。线程安全: 实时行情与分钟增量两个线程共用。
    """
    now = now or cn_now()
    now = now.replace(tzinfo=CN_TZ) if now.tzinfo is None else now.astimezone(CN_TZ)
    if now.weekday() >= 5:
        return False

    provider = _active_provider()
    if not provider:
        return None
    with _CACHE_LOCK:
        epoch = _CACHE_EPOCH
        # 「未知」(None) 也是一个结论, 同样按 TTL 缓存 —— 它正是 _TTL_UNKNOWN_S 要
        # 挡住的场景 (fuyao 日历不可用时, 轮询每拍都会重打一次探测)。
        # _CACHE.day 只在探测写回时设置, 因此「当天已探过」用它判定即可。
        if (
            _CACHE.provider == provider and _CACHE.day == now.date()
            and (time.monotonic() - _CACHE.probed_at) < _ttl_of(_CACHE.verdict)
        ):
            return _CACHE.verdict

    def probe():
        # A caller can reach single-flight just after another probe retired.
        with _CACHE_LOCK:
            if (_CACHE.provider == provider and _CACHE.day == now.date()
                    and time.monotonic() - _CACHE.probed_at < _ttl_of(_CACHE.verdict)):
                return _CACHE.verdict
        verdict = _probe_fuyao(now) if provider == "fuyao" else _probe_baostock(now)

        if _active_provider() != provider:
            return None
        with _CACHE_LOCK:
            if epoch != _CACHE_EPOCH:
                return None
            _CACHE.provider = provider
            _CACHE.day = now.date()
            _CACHE.verdict = verdict
            _CACHE.probed_at = time.monotonic()
        return verdict

    try:
        return _PROBES.run((now.date(), provider, epoch), probe)
    except WorkBusyError:
        return None


def _ttl_of(verdict: bool | None) -> float:
    if verdict is True:
        return _TTL_TRADING_S
    if verdict is False:
        return _TTL_HOLIDAY_S
    return _TTL_UNKNOWN_S
