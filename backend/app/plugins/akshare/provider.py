"""Discover AKShare without importing the SDK in the application process."""

import logging
import re
from datetime import date
from importlib.util import find_spec
from threading import Event
from types import SimpleNamespace

import polars as pl

from app.data_providers.base import ProviderRequestError
from app.plugins.sdk_worker import run_isolated

from .dragon_tiger import fetch_dragon_tiger_day
from .financials import FIELDS, fetch_financials, valid_record
from .profile import fetch_profile

logger = logging.getLogger(__name__)


def _check_symbol(symbol: str) -> None:
    if not re.fullmatch(r"(?:(?:60[0135]|68[89])[0-9]{3}\.SH|(?:00[0123]|30[01])[0-9]{3}\.SZ|(?:4[0-9]|8[0-9]|92)[0-9]{4}\.BJ)", symbol):
        raise ProviderRequestError(f"AKShare 不支持该 A 股标的 {symbol}")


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
        self.config = SimpleNamespace(datasets={"financial": None})
        self._closed = Event()

    def close(self) -> None:
        self._closed.set()

    def get_financials(self, table: str, symbols: list[str], *, latest_only: bool) -> pl.DataFrame:
        if table not in FIELDS:
            raise ValueError("不支持的财务表")
        schema = {
            "symbol": pl.String,
            "asset_type": pl.String,
            "period_end": pl.Date,
            "announce_date": pl.Date,
            "revision_date": pl.String,
            "observed_at": pl.Datetime("us", "UTC"),
            **dict.fromkeys(FIELDS[table], pl.Int64 if table == "shares" else pl.Float64),
        }
        if table == "shares":
            schema.update(disclosure_type=pl.String, float_scope=pl.String)
        rows = []
        for symbol in dict.fromkeys(symbols):
            try:
                _check_symbol(symbol)
                batch = run_isolated(
                    fetch_financials, table, symbol, latest_only=latest_only, cancel=self._closed
                )
            except ProviderRequestError as exc:
                raise ProviderRequestError(f"AKShare {table} {symbol} 请求失败，{exc}") from exc
            valid = [r for r in batch if valid_record(table, r)]
            if (
                not valid
                or len(valid) != len(batch)
                or any(r["announce_date"] is None for r in valid)
            ):
                logger.warning("AKShare %s %s 缺少有效数据、报告期或公告日", table, symbol)
            if table == "shares":
                if any(r["total_shares"] is None or r["float_shares"] is None for r in valid):
                    logger.warning("AKShare %s %s 股本缺失或口径冲突", table, symbol)
            elif any(r["revision_date"] is None for r in valid):
                logger.warning("AKShare %s %s 缺少更新日期", table, symbol)
            rows.extend(valid)
        df = pl.DataFrame(rows, schema=schema).sort(
            ["symbol", "period_end", "announce_date", "revision_date"],
            descending=[False, True, True, True],
            nulls_last=True,
        )
        if latest_only:
            return df.unique("symbol", keep="first", maintain_order=True)
        return df

    def get_profile(self, symbol: str) -> dict:
        _check_symbol(symbol)
        try:
            return run_isolated(fetch_profile, symbol, cancel=self._closed)
        except ProviderRequestError as exc:
            raise ProviderRequestError(f"AKShare profile {symbol} 请求失败，{exc}") from exc

    def get_dragon_tiger_day(self, trade_date: date) -> dict[str, list[dict]]:
        """专题只读接口，独立于通用行情能力路由。"""
        return run_isolated(
            fetch_dragon_tiger_day, trade_date.strftime("%Y%m%d"), cancel=self._closed,
        )
