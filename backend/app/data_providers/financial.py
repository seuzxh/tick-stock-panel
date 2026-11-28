"""财务来源门控；属性快照不能充当历史报表。"""

from __future__ import annotations


def financial_unavailable_reason(provider: str | None = None) -> str | None:
    from app.services import preferences

    if provider is None:
        provider = preferences.get_financial_provider()
    if provider == "gxquotes":
        return "GXQuotes 财务数据不可用：报表、报告期、公告日及修订历史尚未核验"
    if provider != "tickflow":
        from app.data_providers import custom

        try:
            available = custom.provider_has_dataset(provider, "financial")
        except Exception:  # noqa: BLE001 — 不向用户泄露插件配置或异常载荷。
            return "财务数据不可用：数据源能力检查失败"
        if not available:
            return "财务数据不可用：所选来源未提供财务报表"
    return None


def require_financial_source(provider: str | None = None) -> None:
    reason = financial_unavailable_reason(provider)
    if reason:
        raise RuntimeError(reason)
