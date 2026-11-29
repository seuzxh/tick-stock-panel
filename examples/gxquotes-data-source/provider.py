from __future__ import annotations

import os
from datetime import datetime, timedelta
from types import SimpleNamespace

import polars as pl
from app.data_providers.base import ProviderRequestError
from app.market_time import CN_TZ

from .client import GXQuotesClient, GXQuotesError

_DAILY_SCHEMA = {
    "symbol": pl.String,
    "date": pl.Date,
    "open": pl.Float64,
    "high": pl.Float64,
    "low": pl.Float64,
    "close": pl.Float64,
    "volume": pl.Float64,
    "amount": pl.Float64,
}


def availability() -> tuple[bool, str]:
    if os.environ.get("KLINE_API_BASE_URL", "").strip():
        return True, "ok"
    return False, "未配置 KLINE_API_BASE_URL"


class Provider:
    name = "gxquotes"

    def __init__(self, client=None):
        self.config = SimpleNamespace(datasets={"daily": {}})
        self.client = client or GXQuotesClient(os.environ.get("KLINE_API_BASE_URL", ""))

    def close(self):
        self.client.close()

    def iter_daily(self, symbols, start_time, end_time, asset_type="stock", on_chunk_done=None):
        if asset_type == "etf":
            raise ProviderRequestError("ETF 日K未纳入首期，当前不可用")
        if asset_type not in {"stock", "index"}:
            raise ProviderRequestError(f"不支持的日K资产类型：{asset_type}")
        try:
            total = len(symbols)
            for current, symbol in enumerate(symbols, 1):
                rows = self.client.daily(symbol, self._as_date(start_time), self._as_date(end_time))
                for row in rows:
                    row["symbol"] = symbol
                frame = pl.DataFrame(rows, schema=_DAILY_SCHEMA, orient="row")
                if not frame.is_empty():
                    yield frame.select(list(_DAILY_SCHEMA))
                if on_chunk_done:
                    on_chunk_done(current, total)
        except GXQuotesError as exc:
            raise ProviderRequestError(str(exc)) from exc

    def get_daily(self, symbols, start_time, end_time, asset_type="stock", on_chunk_done=None):
        frames = list(self.iter_daily(
            symbols, start_time, end_time, asset_type=asset_type, on_chunk_done=on_chunk_done,
        ))
        if not frames:
            return pl.DataFrame(schema=_DAILY_SCHEMA)
        return pl.concat(frames).unique(subset=["symbol", "date"], keep="last").sort(["symbol", "date"])

    def resolve_instrument(self, term: str, *, prefer=None, require_unique=False):
        try:
            result = self.client.resolve(term, prefer=prefer)
        except GXQuotesError as exc:
            raise ProviderRequestError(str(exc)) from exc
        if require_unique and result["status"] == "ambiguous":
            raise ProviderRequestError("证券代码存在多个市场，请选择市场")
        if require_unique and result["status"] == "not_found":
            raise ProviderRequestError("未找到证券")
        return result

    def get_instruments(self, asset_type="stock"):
        raise ProviderRequestError("GXQuotes 全量标的目录尚未核验，保留现有维表")

    def test_dataset(self, dataset, symbols=None):
        result = {"provider": self.name, "dataset": dataset, "rows": 0, "columns": [], "preview": []}
        if dataset != "daily":
            result["error"] = "当前外部包只提供原价日K；除权因子与其他能力不可用"
            return result
        try:
            end = datetime.now(CN_TZ)
            start = end - timedelta(days=7)
            frame = self.get_daily(symbols or ["600519.SH"], start, end)
            preview = frame.head(20).with_columns(pl.col("date").cast(pl.String)).to_dicts()
            result.update(rows=frame.height, columns=frame.columns, preview=preview)
        except Exception as exc:  # noqa: BLE001 - settings preview must contain a safe error
            result["error"] = str(exc)
        return result

    @staticmethod
    def _as_date(value):
        if isinstance(value, datetime):
            return value.astimezone(CN_TZ).date() if value.tzinfo else value.date()
        return value
