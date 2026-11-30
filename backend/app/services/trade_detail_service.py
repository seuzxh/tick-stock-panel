"""Provider-neutral access to current-session L1 aggregated trade details."""

from __future__ import annotations

import math
from typing import Any

from app.data_providers import custom
from app.data_providers.base import ProviderRequestError
from app.services import preferences


class TradeDetailUnavailableError(RuntimeError):
    """The selected route cannot provide the standard trade-detail dataset."""


_REQUIRED_FIELDS = {
    "symbol",
    "sequence",
    "timestamp",
    "price",
    "volume_shares",
    "cumulative_volume_shares",
    "trade_count",
    "sign",
}


def _malformed() -> ProviderRequestError:
    return ProviderRequestError("Trade-detail provider returned malformed rows")


def _validate_rows(rows: Any, symbol: str, max_count: int) -> list[dict]:
    if not isinstance(rows, list) or len(rows) > max_count:
        raise _malformed()
    for row in rows:
        if not isinstance(row, dict) or not _REQUIRED_FIELDS.issubset(row):
            raise _malformed()
        if row["symbol"] != symbol:
            raise _malformed()
        if (
            type(row["sequence"]) is not int
            or row["sequence"] < 0
            or type(row["timestamp"]) is not int
            or row["timestamp"] <= 0
        ):
            raise _malformed()
        if (
            type(row["price"]) not in (int, float)
            or not math.isfinite(row["price"])
            or row["price"] <= 0
        ):
            raise _malformed()
        for field in (
            "volume_shares",
            "cumulative_volume_shares",
            "trade_count",
            "sign",
        ):
            if type(row[field]) is not int or (field != "sign" and row[field] < 0):
                raise _malformed()
    return rows


def get_trade_details(symbol: str, count: int = 100) -> dict:
    """Return bounded current-session L1 aggregates from the explicitly selected source.

    This route intentionally has no TickFlow implementation and never falls back to a
    different source when the selected external provider is unavailable.
    """
    if type(count) is not int or not 1 <= count <= 1500:
        raise ValueError("count must be between 1 and 1500")

    provider_name = preferences.get_trade_detail_provider()
    if provider_name == "tickflow":
        raise TradeDetailUnavailableError("L1 聚合成交明细尚未配置可用数据源")
    try:
        has_dataset = custom.provider_has_dataset(provider_name, "trade_detail")
    except Exception as exc:  # registry may change while a route is being resolved
        raise TradeDetailUnavailableError(f"所选数据源 {provider_name} 当前不可用") from exc
    if not has_dataset:
        raise TradeDetailUnavailableError(f"所选数据源 {provider_name} 不提供 L1 聚合成交明细")

    try:
        provider = custom.get_provider(provider_name)
    except Exception as exc:
        raise TradeDetailUnavailableError(f"所选数据源 {provider_name} 当前不可用") from exc
    method = getattr(provider, "get_trade_details", None)
    if not callable(method):
        raise TradeDetailUnavailableError(f"所选数据源 {provider_name} 未实现 L1 聚合成交明细接口")

    rows = _validate_rows(method(symbol, count=count), symbol, count)
    return {
        "provider": provider_name,
        "kind": "l1_aggregated",
        "symbol": symbol,
        "count": len(rows),
        "rows": rows,
    }
