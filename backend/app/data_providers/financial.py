"""财务来源门控；属性快照不能充当历史报表。"""

from __future__ import annotations


def financial_unavailable_reason(provider: str | None = None) -> str | None:
    from app.services import preferences

    if provider is None:
        provider = preferences.get_financial_provider()
    if provider == "gxquotes":
        return "GXQuotes 财务数据不可用：报表、报告期、公告日及修订历史尚未核验"
    return "财务数据不可用：仅允许 GXQuotes，旧财务来源已停用"


def require_financial_source(provider: str | None = None) -> None:
    reason = financial_unavailable_reason(provider)
    if reason:
        raise RuntimeError(reason)
