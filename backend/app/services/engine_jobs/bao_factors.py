"""Capture per-stock ex-date ratios from the bundled BaoStock adapter."""

from collections.abc import Callable
from datetime import date, datetime, timedelta
from decimal import Decimal
from importlib.metadata import PackageNotFoundError, version
from typing import ClassVar

import polars as pl
from tivelo_contracts.errors import ErrorCode, TiveloError
from tivelo_data.adapters.cn_factor_observation import CNFactorObservation, collect_events
from tivelo_data.adapters.v1 import legacy_decimal

from app.data_providers.base import ProviderRequestError
from app.plugins.baostock.factors import supports_adj_factor
from app.plugins.baostock.provider import Provider

from .preparation_models import RoutedFactorInput
from .routed_daily import check_factor_route


def factor_rows(
    frame: pl.DataFrame, confirmed_empty: set[str]
) -> list[tuple[str, date | None, Decimal | None]]:
    rows = [(symbol, None, None) for symbol in sorted(confirmed_empty)]
    if frame.is_empty():
        return rows
    for symbol, day, ratio in frame.select("symbol", "trade_date", "ex_factor").iter_rows():
        if not symbol or type(day) is not date:
            raise TiveloError(ErrorCode.CONTRACT_INVALID, "BaoStock 除权事件缺少证券或日期")
        rows.append((symbol, day, legacy_decimal(ratio)))
    return rows


class BaoFactorObservation(CNFactorObservation):
    definitions: ClassVar = {
        **CNFactorObservation.definitions,
        "event_ratio": "baostock.cn.ex-factor.ratio-dec12.v1",
    }

    def __init__(self, source: RoutedFactorInput, *, now: Callable[[], datetime]):
        if source.expected_provider != "baostock":
            raise TiveloError(ErrorCode.DATA_CONFLICT, "除权因子来源与 BaoStock 不匹配")
        if any(not supports_adj_factor(entry.symbol, "stock") for entry in source.symbols):
            raise TiveloError(ErrorCode.UNSUPPORTED_CAPABILITY, "BaoStock 除权因子仅支持沪深 A 股")
        try:
            release = version("baostock")
        except PackageNotFoundError:
            raise TiveloError(ErrorCode.SOURCE_UNAVAILABLE, "请安装 BaoStock 可选依赖") from None
        self.client = None
        super().__init__(
            source,
            batch=1,
            now=now,
            version=f"baostock.factors.1.{release}",
            baseline_prefix="baostock:ex-factors",
            declaration={"baostock": release, "input": "stock.ex-factor.single-ratio.v1"},
        )

    def check_ready(self, context):
        super().check_ready(context)
        # The registry handle is shared with other workbench readers.
        self.client = Provider(cancelled=context.cancelled)

    def _read_window(self, symbols, lower, upper, context) -> dict:
        (symbol,) = symbols
        context.check_cancelled()
        check_factor_route(self.source.expected_provider)
        try:
            frame = self.client.get_adj_factors(
                [symbol], lower, upper - timedelta(days=1), asset_type="stock"
            )
        except ProviderRequestError as exc:
            context.check_cancelled()
            status = getattr(exc.__cause__ or exc, "status_code", None)
            if status in (401, 403):
                raise TiveloError(ErrorCode.AUTHENTICATION_FAILED, "BaoStock 拒绝访问") from None
            if status == 429:
                raise TiveloError(ErrorCode.RATE_LIMITED, "BaoStock 请求受限") from None
            raise TiveloError(ErrorCode.SOURCE_UNAVAILABLE, "BaoStock 除权因子采集失败") from None
        context.check_cancelled()
        check_factor_route(self.source.expected_provider)
        if not isinstance(frame, pl.DataFrame) or frame.schema != {
            "symbol": pl.String, "trade_date": pl.Date, "ex_factor": pl.Float64,
        }:
            raise TiveloError(ErrorCode.CONTRACT_INVALID, "BaoStock 除权因子字段无效")
        rows = factor_rows(frame, {symbol} if frame.is_empty() else set())
        events = collect_events(rows, symbols, lower, upper, context)
        if self.source.representation == "event_ratio":
            # Publish derived ratios at decimal128 scale. Cumulative checkpoints
            # instead use the original Float64 events and round only the result.
            for day, ratio in events[symbol].items():
                events[symbol][day] = Decimal(f"{float(ratio):.12f}")
        return events

    def close(self) -> None:
        try:
            super().close()
        finally:
            if self.client is not None:
                self.client.close()
                self.client = None
