"""交易日判定：True 为交易日，False 为确定休市，None 为证据不足。

周末按北京时间直接判休市；工作日只查询当前选择的交易日历。
日历缺失、异常或超出覆盖范围时返回 None。
GXQuotes 指数日 K 仅是行情日期索引，不作为权威日历。
调用方仅在 is False 时按休市处理，未知时保留时段与行情新鲜度检查。
结论沿用内存缓存与并发合并；未知缓存 5 分钟，重启后重新判定。
"""
from __future__ import annotations

import hashlib
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime

from app import secrets_store
from app.market_time import CN_TZ, cn_now
from app.services import preferences
from app.services.shared_work import SharedWork, WorkBusyError

_TTL_TRADING_S = 3600.0   # 交易日结论每小时复探 (跨日天然失效)
_TTL_HOLIDAY_S = 1800.0   # 休市结论 30 分钟复探, 误判自愈上限
_TTL_UNKNOWN_S = 300.0    # 未知结论 5 分钟后重试探测
_RANGE_TTL_S = 1800.0

_CACHE_LOCK = threading.Lock()
_CACHE_EPOCH = 0
# Followers wait briefly for a slow oracle without occupying the HTTP
# thread pool for the duration of the upstream request.
_PROBES = SharedWork("market.calendar", max_pending=8, wait_timeout_s=0.25)


@dataclass
class _Cache:
    day: date | None = None
    source: tuple[str, bytes] | None = None
    verdict: bool | None = None
    probed_at: float = 0.0


_CACHE = _Cache()


@dataclass(frozen=True)
class CalendarRange:
    """Open dates with explicit, inclusive coverage. Outside it the verdict is unknown."""

    start: date
    end: date
    days: frozenset[date]

    def verdict(self, day: date) -> bool | None:
        return day in self.days if self.start <= day <= self.end else None


@dataclass(frozen=True)
class _RangeCache:
    source: tuple[str, bytes]
    start: date
    end: date
    range: CalendarRange | None
    fetched_at: float

    def covers(self, start: date, end: date) -> bool:
        return self.start <= start <= end <= self.end or bool(
            self.range and self.range.start <= start <= end <= self.range.end
        )


_RANGE_CACHE: _RangeCache | None = None


def _active_provider() -> str:
    from app.data_providers import custom

    provider = preferences.get_trading_calendar_provider()
    if provider == "ifind":
        try:
            custom.get_bundled_provider(provider)
        except ValueError:
            return ""
        return provider
    return provider if provider and custom.is_custom_provider(provider) else ""


def _active_source() -> tuple[str, bytes] | None:
    provider = _active_provider()
    if not provider:
        return None
    # Include the effective key (a digest only) to notice rotation by the
    # settings API, deployment environment or an external editor.
    if provider in ("fuyao", "ifind"):
        try:
            key = secrets_store.get_env_backed_secret(f"{provider}_api_key", f"{provider.upper()}_API_KEY")
            return provider, hashlib.sha256(key.encode()).digest()
        except (AttributeError, OSError, ValueError):
            return None
    return provider, b""


def cached_verdict(now: datetime | None = None) -> bool | None:
    """Read the current day's verdict without starting network work in API readers."""
    now = now or cn_now()
    now = now.replace(tzinfo=CN_TZ) if now.tzinfo is None else now.astimezone(CN_TZ)
    if now.weekday() >= 5:
        return False
    source = _active_source()
    with _CACHE_LOCK:
        if (
            source is not None and _CACHE.source == source and _CACHE.day == now.date()
            and time.monotonic() - _CACHE.probed_at < _ttl_of(_CACHE.verdict)
        ):
            return _CACHE.verdict
    return None


def reset_cache() -> None:
    """清空探针缓存，丢弃切换前的在途结果。"""
    global _CACHE_EPOCH, _RANGE_CACHE
    with _CACHE_LOCK:
        _CACHE_EPOCH += 1
        _CACHE.day = None
        _CACHE.source = None
        _CACHE.verdict = None
        _CACHE.probed_at = 0.0
        _RANGE_CACHE = None


def _calendar_provider(name: str):
    from app.data_providers import custom

    if name == "ifind":
        return custom.get_bundled_provider(name)
    if name == "baostock":
        from app.services.provider_routing import ensure_market_ready

        ensure_market_ready()
    return custom.get_provider(name)


def _fuyao_range() -> CalendarRange | None:
    days = _calendar_provider("fuyao").trading_days()
    # Legacy Fuyao doesn't report interval boundaries. Infer coverage only
    # between the first and last authoritative open dates.
    if not days or any(type(day) is not date for day in days):
        return None
    return CalendarRange(min(days), max(days), frozenset(days))


def _probe_fuyao(now: datetime) -> bool | None:
    try:
        result = _fuyao_range()
        return result.verdict(now.date()) if result is not None else None
    except Exception:  # noqa: BLE001 — legacy plugin failure leaves the day unknown
        return None


def _probe_day(name: str, now: datetime) -> bool | None:
    if name == "fuyao":
        return _probe_fuyao(now)
    try:
        verdict = _calendar_provider(name).trading_day_on(now.date())
        return verdict if type(verdict) is bool else None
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

    with _CACHE_LOCK:
        epoch = _CACHE_EPOCH
    source = _active_source()
    if source is None:
        return None
    with _CACHE_LOCK:
        if epoch != _CACHE_EPOCH:
            return None
        # 「未知」(None) 也是一个结论, 同样按 TTL 缓存 —— 它正是 _TTL_UNKNOWN_S 要
        # 挡住的场景 (fuyao 日历不可用时, 轮询每拍都会重打一次探测)。
        # _CACHE.day 只在探测写回时设置, 因此「当天已探过」用它判定即可。
        if (
            _CACHE.source == source and _CACHE.day == now.date()
            and (time.monotonic() - _CACHE.probed_at) < _ttl_of(_CACHE.verdict)
        ):
            return _CACHE.verdict

    def probe():
        # A caller can reach single-flight just after another probe retired.
        with _CACHE_LOCK:
            if (_CACHE.source == source and _CACHE.day == now.date()
                    and time.monotonic() - _CACHE.probed_at < _ttl_of(_CACHE.verdict)):
                return _CACHE.verdict
        verdict = _probe_day(source[0], now)

        if _active_source() != source:
            return None
        with _CACHE_LOCK:
            if epoch != _CACHE_EPOCH:
                return None
            _CACHE.source = source
            _CACHE.day = now.date()
            _CACHE.verdict = verdict
            _CACHE.probed_at = time.monotonic()
        return verdict

    try:
        return _PROBES.run((now.date(), source, epoch), probe)
    except WorkBusyError:
        return None


def _ttl_of(verdict: bool | None) -> float:
    if verdict is True:
        return _TTL_TRADING_S
    if verdict is False:
        return _TTL_HOLIDAY_S
    return _TTL_UNKNOWN_S


def _fetch_range(name: str, start: date, end: date) -> CalendarRange | None:
    try:
        if name == "fuyao":
            return _fuyao_range()
        days = _calendar_provider(name).trading_days(start, end)
        if isinstance(days, (set, frozenset)) and all(
            type(day) is date and start <= day <= end for day in days
        ):
            return CalendarRange(start, end, frozenset(days))
    except Exception:  # noqa: BLE001 — fetch failure is unknown, never closed
        return None
    return None


def trading_calendar(start: date, end: date) -> CalendarRange | None:
    """Fetch the selected A-share calendar for integrity checks; never switch sources."""
    if start > end:
        return None
    with _CACHE_LOCK:
        epoch = _CACHE_EPOCH
    source = _active_source()
    if source is None:
        return None

    def fresh(entry: _RangeCache | None) -> bool:
        return bool(entry and entry.source == source and entry.covers(start, end)
                    and time.monotonic() - entry.fetched_at < _RANGE_TTL_S)

    with _CACHE_LOCK:
        if epoch != _CACHE_EPOCH:
            return None
        if _RANGE_CACHE is not None and fresh(_RANGE_CACHE):
            return _RANGE_CACHE.range

    def probe() -> CalendarRange | None:
        global _RANGE_CACHE
        with _CACHE_LOCK:
            if epoch != _CACHE_EPOCH:
                return None
            if _RANGE_CACHE is not None and fresh(_RANGE_CACHE):
                return _RANGE_CACHE.range
        fetched = _fetch_range(source[0], start, end)
        if _active_source() != source:
            return None
        with _CACHE_LOCK:
            if epoch != _CACHE_EPOCH:
                return None
            if fetched is None and _RANGE_CACHE is not None and _RANGE_CACHE.source == source:
                # On upstream failure keep only evidence we really have. The
                # range's verdict will remain unknown outside its coverage.
                fetched = _RANGE_CACHE.range
            _RANGE_CACHE = _RangeCache(source, start, end, fetched, time.monotonic())
            return fetched

    try:
        return _PROBES.run((start, end, source, epoch), probe)
    except WorkBusyError:
        if _active_source() != source:
            return None
        with _CACHE_LOCK:
            if epoch == _CACHE_EPOCH and _RANGE_CACHE is not None and _RANGE_CACHE.source == source:
                previous = _RANGE_CACHE.range
                if previous is not None and previous.start <= end and start <= previous.end:
                    return previous
        return None
