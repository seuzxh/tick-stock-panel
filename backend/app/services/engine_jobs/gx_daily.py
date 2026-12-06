"""Capture the workbench's explicitly selected GXQuotes raw stock bars."""

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime, time
from decimal import Decimal

import httpx
from pydantic import ValidationError
from tivelo_contracts.errors import ErrorCode, TiveloError
from tivelo_data.adapters.cn_observation import CNDailyObservation
from tivelo_data.adapters.v1 import V1BarAdapter
from tivelo_data.providers import ProviderCapability, ProviderDescriptor

from app.data_providers.base import ProviderRequestError
from app.plugins.gxquotes import gateway
from app.services import preferences
from app.services.provider_routing import ensure_market_ready

from .preparation_models import RoutedDailyInput


def _check_response(response: httpx.Response) -> None:
    if response.status_code in (401, 403):
        raise TiveloError(ErrorCode.AUTHENTICATION_FAILED, "GXQuotes 拒绝访问")
    if response.status_code == 429:
        raise TiveloError(ErrorCode.RATE_LIMITED, "GXQuotes 请求受限")


class GXDailyObservation(CNDailyObservation):
    def __init__(self, source: RoutedDailyInput, *, now: Callable[[], datetime]):
        if source.expected_provider != "gxquotes":
            raise TiveloError(ErrorCode.DATA_CONFLICT, "日 K 来源与 GXQuotes 不匹配")
        super().__init__(source, now, days_per_page=32, symbols_per_page=100)
        self.client = None
        try:
            self._gateway = gateway.configured_gateway()
            gateway.validate_url(self._gateway[0])
        except (gateway.GatewayError, ValueError, httpx.InvalidURL, OSError):
            raise TiveloError(ErrorCode.SOURCE_UNAVAILABLE, "GXQuotes 网关配置无效") from None
        declaration = {
            "gateway": self._gateway,
            "provider": self.describe().model_dump(),
            "calendar": self.preset.version_id,
            "bindings": [s.model_dump() for s in source.symbols],
        }
        self.configuration_digest = hashlib.sha256(
            json.dumps(declaration, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    def describe(self) -> ProviderDescriptor:
        return ProviderDescriptor(
            provider_id="gxquotes",
            version="gxquotes.daily.1",
            source_ids=("gxquotes",),
            capabilities=(
                ProviderCapability(
                    market_id="cn.equity",
                    asset_class="equity",
                    record_type="bar",
                    timeframes=("1d",),
                    price_bases=("raw",),
                    knowledge_basis="latest_reconstruction",
                    normalization_version="gxquotes.daily.raw.lots.v1",
                    bar_convention_id=self.preset.contents.bar_convention_id,
                ),
            ),
        )

    def check_ready(self, context):
        super().check_ready(context)
        if self.next_page is None:
            return

        def request_guard(request):
            context.check_cancelled()
            ensure_market_ready()
            selected = preferences.load().get("daily_data_provider")
            if (
                not isinstance(selected, str)
                or selected.lower() != "gxquotes"
                or gateway.configured_gateway() != self._gateway
            ):
                raise TiveloError(ErrorCode.DATA_CONFLICT, "GXQuotes 日 K 来源或网关已变更")

        self.client = gateway.BuiltinProvider(
            gateway=self._gateway,
            event_hooks={"request": [request_guard], "response": [_check_response]},
            strict_daily=True,
        )

    def _read(self, days, symbols, context) -> tuple:
        bindings = {s.symbol: s.instrument_id for s in symbols}
        sessions = {d.trading_date: d for d in days}
        try:
            frame = self.client.get_daily(
                list(bindings),
                datetime.combine(days[0].trading_date, time.min),
                datetime.combine(days[-1].trading_date, time.max),
                asset_type="stock",
            )
        except (ProviderRequestError, OSError):
            raise TiveloError(ErrorCode.SOURCE_UNAVAILABLE, "GXQuotes 日 K 采集失败") from None
        context.check_cancelled()
        stamp = self._now().astimezone(UTC)
        adapter = V1BarAdapter(
            source_id="gxquotes",
            input_schema="daily_raw_v1",
            price_basis="raw",
            timeframe="1d",
            currency="CNY",
            quantity_unit="share",
            volume_unit="lot",
            lot_size=lambda instrument, day: Decimal(100),
            resolve_instrument=lambda symbol, day: bindings[symbol],
            ingested_at=stamp,
            daily_bounds=lambda day: self._bounds(sessions[day]),
        )
        revision = "observation-" + stamp.strftime("%Y%m%dT%H%M%S%fZ")
        records, seen = [], set()
        for row in frame.iter_rows(named=True):
            key = row.get("symbol"), row.get("date")
            if key in seen or key[0] not in bindings or key[1] not in sessions:
                raise TiveloError(ErrorCode.DATA_CONFLICT, "GXQuotes 日 K 重复或超出采集范围")
            try:
                bar = adapter.convert(row, revision_id=revision)
            except (KeyError, ValidationError):
                raise TiveloError(ErrorCode.CONTRACT_INVALID, "GXQuotes 日 K 字段无效") from None
            if min(bar.open, bar.high, bar.low, bar.close) <= 0:
                raise TiveloError(ErrorCode.CONTRACT_INVALID, "GXQuotes 日 K 价格必须为正数")
            seen.add(key)
            records.append(bar)
        self._record_coverage(bindings, sessions, seen)
        return tuple(records)

    def close(self) -> None:
        if self.client is not None:
            self.client.close()
            self.client = None
        super().close()
