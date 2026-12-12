"""Bind workbench stock data capabilities to independent providers."""

from datetime import UTC, datetime

from tivelo_contracts.errors import ErrorCode, TiveloError

from app.config import settings
from app.data_providers import custom as custom_sources
from app.data_providers.capabilities import resolve_capability_sources
from app.data_providers.custom import provider as custom_http
from app.data_providers.custom.config import CustomSourceConfig
from app.services import preferences
from app.services.legacy_market import is_retired


class DailySourceError(TiveloError):
    """Daily routing failures with safe, user-facing messages."""


def _bundled_source(source, *, factors=False):
    if not custom_sources.is_builtin(source.expected_provider):
        raise TiveloError(
            ErrorCode.SOURCE_UNAVAILABLE, "Selected bundled stock source is unavailable"
        )
    try:
        if source.expected_provider == "fuyao":
            from tivelo_data.fuyao_daily import FuyaoDailyConfig as Config

            from app.plugins.fuyao.provider import get_api_key

            if factors:
                from tivelo_data.fuyao_factors import FuyaoFactorProvider as Provider
            else:
                from tivelo_data.fuyao_daily import FuyaoDailyProvider as Provider
        else:
            from tivelo_data.tdx_daily import TdxQuantDailyConfig as Config

            from app.plugins.tdxquant.provider import get_api_key

            if factors:
                from tivelo_data.tdx_factors import TdxQuantFactorProvider as Provider
            else:
                from tivelo_data.tdx_daily import TdxQuantDailyProvider as Provider
    except ModuleNotFoundError as exc:
        if exc.name not in {
            "tivelo_data.fuyao_factors",
            "tivelo_data.tdx_factors",
            "tivelo_market_cn",
            "httpx",
            "tdxaidata",
        }:
            raise
        raise TiveloError(
            ErrorCode.UNSUPPORTED_CAPABILITY,
            "Installed Tivelo Data lacks this stock source capability",
        ) from None
    return Provider(source, Config(), resolve_token=lambda _: get_api_key())


def _check_request(request):
    from app.services.provider_routing import ensure_market_ready

    ensure_market_ready()
    custom_http._check_destination(request)


def check_workspace(store):
    from app.services.provider_routing import migration_pending

    if migration_pending():
        raise TiveloError(ErrorCode.SOURCE_UNAVAILABLE, "请先确认行情源迁移")
    if store.data_dir != settings.data_dir.resolve():
        raise TiveloError(
            ErrorCode.DATA_CONFLICT, "Source routing belongs to a different workspace"
        )


def open_minute_source(store, source):
    if is_retired(source.expected_provider):
        raise TiveloError(ErrorCode.SOURCE_UNAVAILABLE, "研究任务的原行情来源已停用，请重新选择来源")
    check_workspace(store)
    if preferences.configured_minute_data_provider() != source.expected_provider:
        raise TiveloError(ErrorCode.DATA_CONFLICT, "The selected minute source changed")
    if custom_sources.is_builtin(source.expected_provider):
        raise TiveloError(ErrorCode.UNSUPPORTED_CAPABILITY, "Source has no declared HTTP minute adapter")
    selected = next(row for row in resolve_capability_sources() if row["id"] == "minute")
    if selected["source"] != source.expected_provider or not selected["usable"]:
        raise TiveloError(ErrorCode.SOURCE_UNAVAILABLE, "The selected minute source is unavailable")
    handle = custom_sources.get_provider(source.expected_provider)
    if handle.builtin or not isinstance(handle.config, CustomSourceConfig):
        raise TiveloError(ErrorCode.UNSUPPORTED_CAPABILITY, "Source has no checked minute adapter")
    try:
        from tivelo_data.http.cn_minute import CNHTTPMinuteProvider
    except ModuleNotFoundError as exc:
        if exc.name not in {"tivelo_data.http.cn_minute", "tivelo_market_cn", "httpx"}:
            raise
        raise TiveloError(ErrorCode.UNSUPPORTED_CAPABILITY, "Installed Tivelo Data lacks the HTTP minute adapter") from None
    return CNHTTPMinuteProvider(source, handle.config, request_guard=_check_request, resolve_token=custom_http._token_from_env)


def check_factor_route(expected):
    selected = preferences.load().get("adj_factor_provider")
    if not isinstance(selected, str) or not selected.strip():
        raise DailySourceError(ErrorCode.SOURCE_UNAVAILABLE, "请先在数据源设置中明确选择除权因子来源")
    if selected.lower() != expected:
        raise DailySourceError(ErrorCode.DATA_CONFLICT, "除权因子来源已变更，请重新检查研究输入")
    route = next(row for row in resolve_capability_sources() if row["id"] == "adj_factor")
    if (
        route["source"] != expected
        or not route["usable"]
        or not custom_sources.provider_has_dataset(expected, "adj_factor")
    ):
        raise DailySourceError(ErrorCode.SOURCE_UNAVAILABLE, "所选除权因子来源不可用，请检查数据源配置和依赖")
    if expected in {"baostock", "ifind"} and not custom_sources.is_builtin(expected):
        raise DailySourceError(ErrorCode.UNSUPPORTED_CAPABILITY, "研究除权因子仅支持内置适配器")


def open_factor_source(store, source):
    from tivelo_data.adapters import cn_daily

    if is_retired(source.expected_provider):
        raise TiveloError(ErrorCode.SOURCE_UNAVAILABLE, "研究任务的原行情来源已停用，请重新选择来源")
    check_workspace(store)
    check_factor_route(source.expected_provider)
    if not hasattr(cn_daily, "CNFactorRequest"):
        raise TiveloError(ErrorCode.UNSUPPORTED_CAPABILITY, "This Tivelo Data release has no live factor adapter")
    if source.expected_provider == "baostock":
        from .bao_factors import BaoFactorObservation

        return BaoFactorObservation(source, now=lambda: datetime.now(UTC))
    if source.expected_provider == "ifind":
        from .ifind_factors import IFindFactorObservation

        return IFindFactorObservation(source, now=lambda: datetime.now(UTC))
    if source.expected_provider in ("fuyao", "tdxquant"):
        return _bundled_source(source, factors=True)
    handle = custom_sources.get_provider(source.expected_provider)
    if handle.builtin or not isinstance(handle.config, CustomSourceConfig):
        raise TiveloError(ErrorCode.UNSUPPORTED_CAPABILITY, "Source has no checked factor adapter")
    from tivelo_data.http.cn_factors import CNHTTPFactorProvider

    return CNHTTPFactorProvider(source, handle.config, request_guard=_check_request, resolve_token=custom_http._token_from_env)


def open_daily_source(store, source):
    if is_retired(source.expected_provider):
        raise TiveloError(ErrorCode.SOURCE_UNAVAILABLE, "研究任务的原行情来源已停用，请重新选择来源")
    check_workspace(store)
    # Research requires an explicit source even when the workbench has a default.
    selected = preferences.load().get("daily_data_provider")
    if not isinstance(selected, str) or not selected.strip():
        raise DailySourceError(
            ErrorCode.SOURCE_UNAVAILABLE, "请先在数据源设置中明确选择日 K 来源，再重新检查研究输入"
        )
    if selected.lower() != source.expected_provider:
        raise DailySourceError(ErrorCode.DATA_CONFLICT, "日 K 来源已变更，请重新检查研究输入")
    daily = next(row for row in resolve_capability_sources() if row["id"] == "daily")
    if daily["source"] != source.expected_provider or not daily["usable"]:
        raise DailySourceError(
            ErrorCode.SOURCE_UNAVAILABLE, "所选日 K 来源不可用，请检查数据源配置与日 K 能力"
        )
    if source.expected_provider == "gxquotes":
        if not custom_sources.is_builtin("gxquotes"):
            raise DailySourceError(ErrorCode.UNSUPPORTED_CAPABILITY, "研究日 K 仅支持内置 GXQuotes")
        from .gx_daily import GXDailyObservation

        return GXDailyObservation(source, now=lambda: datetime.now(UTC))
    if source.expected_provider in ("fuyao", "tdxquant"):
        return _bundled_source(source)
    if not custom_sources.provider_has_dataset(source.expected_provider, "daily"):
        raise DailySourceError(ErrorCode.UNSUPPORTED_CAPABILITY, "所选来源未提供可验证的引擎日 K 能力")
    handle = custom_sources.get_provider(source.expected_provider)
    config = handle.config
    if handle.builtin or not isinstance(config, CustomSourceConfig):
        raise DailySourceError(
            ErrorCode.UNSUPPORTED_CAPABILITY,
            "外部 Python 数据源包暂不可用于引擎日 K；当前研究输入不可用，不会切换来源或读取本地行情缓存",
        )
    from tivelo_data.http.cn_daily import CNDailyProvider

    return CNDailyProvider(
        source, config, request_guard=_check_request, resolve_token=custom_http._token_from_env, now=lambda: datetime.now(UTC)
    )
