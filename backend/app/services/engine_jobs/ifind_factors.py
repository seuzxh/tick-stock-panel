"""Capture iFinD price-adjustment ratios for the research engine."""

from collections.abc import Callable
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import ClassVar

import polars as pl
from tivelo_contracts.errors import ErrorCode, TiveloError
from tivelo_data.adapters.cn_factor_observation import CNFactorObservation, collect_events
from tivelo_data.adapters.v1 import legacy_decimal

from app.data_providers import custom as custom_sources
from app.data_providers.base import ProviderRequestError
from app.plugins.ifind.factors import supports_adj_factor
from app.plugins.ifind.provider import Provider

from .preparation_models import RoutedFactorInput
from .routed_daily import check_factor_route


class _ContextCancel:
    def __init__(self, context):
        self.context = context

    def is_set(self) -> bool:
        return self.context.cancelled()


def factor_rows(frame: pl.DataFrame, confirmed_empty: set[str]):
    rows = [(symbol, None, None) for symbol in sorted(confirmed_empty)]
    if frame.is_empty():
        return rows
    for symbol, day, ratio in frame.select("symbol", "trade_date", "ex_factor").iter_rows():
        if not symbol or type(day) is not date:
            raise TiveloError(ErrorCode.CONTRACT_INVALID, "iFinD 除权事件缺少证券或日期")
        rows.append((symbol, day, legacy_decimal(ratio)))
    return rows


class IFindFactorObservation(CNFactorObservation):
    definitions: ClassVar = {
        **CNFactorObservation.definitions,
        "event_ratio": "ifind.cn.af2-price.ratio-dec12.v1",
        "cumulative_forward": "ifind.cn.af2-price.cum-f64-dec12.v1",
    }

    def __init__(self, source: RoutedFactorInput, *, now: Callable[[], datetime]):
        if source.expected_provider != "ifind":
            raise TiveloError(ErrorCode.DATA_CONFLICT, "除权因子来源与 iFinD 不匹配")
        if not custom_sources.is_builtin("ifind"):
            raise TiveloError(ErrorCode.UNSUPPORTED_CAPABILITY, "研究除权因子仅支持内置 iFinD 适配器")
        if any(not supports_adj_factor(entry.symbol, "stock") for entry in source.symbols):
            raise TiveloError(ErrorCode.UNSUPPORTED_CAPABILITY, "iFinD 除权因子仅支持沪深 A 股")
        self.client = None
        super().__init__(
            source,
            batch=50,
            now=now,
            version="ifind.factors.1",
            baseline_prefix="ifind:af2-price.v1",
            declaration={"input": "stock.af2-price.single-ratio.v1"},
        )

    def check_ready(self, context):
        super().check_ready(context)
        self.client = Provider(cancel=_ContextCancel(context))

    def _read_window(self, symbols, lower, upper, context):
        context.check_cancelled()
        check_factor_route(self.source.expected_provider)
        try:
            frame = self.client.get_adj_factors(
                list(symbols), lower, upper - timedelta(days=1), asset_type="stock"
            )
        except ProviderRequestError as exc:
            context.check_cancelled()
            status = getattr(exc, "status_code", None)
            if status in (401, 403):
                raise TiveloError(ErrorCode.AUTHENTICATION_FAILED, "iFinD 拒绝访问") from None
            if status == 429:
                raise TiveloError(ErrorCode.RATE_LIMITED, "iFinD 请求受限") from None
            raise TiveloError(ErrorCode.SOURCE_UNAVAILABLE, "iFinD 除权因子采集失败") from None
        context.check_cancelled()
        check_factor_route(self.source.expected_provider)
        if not isinstance(frame, pl.DataFrame) or frame.schema != {
            "symbol": pl.String, "trade_date": pl.Date, "ex_factor": pl.Float64,
        }:
            raise TiveloError(ErrorCode.CONTRACT_INVALID, "iFinD 除权因子字段无效")
        rows = factor_rows(frame, set(symbols) if frame.is_empty() else set())
        events = collect_events(rows, symbols, lower, upper, context)
        if self.source.representation == "event_ratio":
            for days in events.values():
                for day, ratio in days.items():
                    days[day] = Decimal(f"{float(ratio):.12f}")
        return events

    def close(self) -> None:
        try:
            super().close()
        finally:
            if self.client is not None:
                self.client.close()
                self.client = None
