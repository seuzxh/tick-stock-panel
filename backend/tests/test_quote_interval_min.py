"""实时行情轮询间隔下限契约测试。

适用于全部实时插件，通用下限为 1 秒。
- 默认间隔 6s 不因路由变化而改变 (只放宽下限, 不动存量偏好)。
"""
from __future__ import annotations

from app.services.quote_service import QuoteService


def _route(monkeypatch, provider: str) -> None:
    from app.services import preferences
    monkeypatch.setattr(preferences, "get_realtime_data_provider", lambda: provider)


def _bare() -> QuoteService:
    """绕过 __init__ (单例/线程副作用), 只用无状态方法。"""
    return QuoteService.__new__(QuoteService)


def test_custom_provider_min_interval_1s(monkeypatch):
    """插件和自定义源使用相同下限。"""
    _route(monkeypatch, "gxquotes")
    assert _bare().get_min_interval() == 1.0


def test_custom_provider_clamp_allows_1s(monkeypatch):
    """所选源路由下设置 1s 不再被抬到 6s; 超过上限仍被压回。"""
    _route(monkeypatch, "gxquotes")
    qs = _bare()
    assert qs._clamp_interval(1.0) == 1.0
    assert qs._clamp_interval(0.5) == 1.0
    assert qs._clamp_interval(120.0) == QuoteService.MAX_INTERVAL


def test_default_interval_unchanged():
    """默认间隔仍是 6s — 放宽的只是下限, 不是默认值。"""
    assert QuoteService.DEFAULT_INTERVAL == 6.0
