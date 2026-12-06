"""可选的公告、个股新闻、市场快讯和研报索引采集器。"""

from collections.abc import Mapping
from contextlib import suppress
from typing import Any, ClassVar

from app.data_providers.base import ProviderRequestError
from app.extensions import (
    BACKEND_EXTENSION_API_VERSION,
    BackendExtensionRegistrar,
    ExtCollector,
    ExtCollectorContext,
    ExtCollectorResult,
    ExtensionContext,
)
from app.market_time import cn_now
from app.plugins.akshare.news import event_id as event_id
from app.plugins.akshare.news import fetch_news
from app.plugins.akshare.provider import _check_symbol, availability
from app.plugins.sdk_worker import SDKRequestError, run_isolated
from app.services.ext_data import (
    MARKET_NEWS_COLLECTOR,
    ExtConfig,
    ExtConfigStore,
    ExtField,
    PullConfig,
)

EXTENSION_ID = "market_news"
EXTENSION_API_VERSION = BACKEND_EXTENSION_API_VERSION

_KINDS = {
    "announcements": "公司公告",
    "stock_news": "个股新闻",
    "market_briefs": "市场快讯",
    "research_reports": "研报索引",
}
_FIELDS = {
    "scope": "范围", "asset_type": "资产类型", "event_id": "事件编号",
    "source": "来源", "title": "标题", "url": "原文链接", "publisher": "媒体或机构",
    "rating": "研报评级", "published_at": "发布时间", "time_precision": "时间精度",
    "first_seen_at": "首次观察时间",
}


def _requests(kind: str, symbols) -> list[tuple[str, str]]:
    if kind == "market_briefs":
        return [("cls", ""), ("eastmoney", "")]
    if isinstance(symbols, str):
        symbols = symbols.split(",")
    if not isinstance(symbols, (list, tuple)) or not all(isinstance(s, str) for s in symbols):
        raise ValueError("请填写证券代码列表")
    selected = dict.fromkeys(s.strip().upper() for s in symbols if s.strip())
    if not selected:
        raise ValueError("请选择证券，代码须带交易所后缀")
    for symbol in selected:
        _check_symbol(symbol)
    source = "cninfo" if kind == "announcements" else "eastmoney"
    return [(source, symbol) for symbol in selected]


class MarketNewsCollector(ExtCollector):
    label = "公告与资讯"
    description = "巨潮公告可按日期回补；个股新闻、市场快讯和研报仅采集当前可见索引。"
    default_fields = tuple(
        {"name": key, "dtype": "string", "label": label} for key, label in _FIELDS.items()
    )
    params_schema: ClassVar[Mapping[str, Any]] = {
        "kind": {"type": "string", "label": "类型 (" + ", ".join(_KINDS) + ")", "default": "announcements"},
        "symbols": {"type": "string", "label": "证券代码（如 600519.SH,000001.SZ，快讯留空）"},
    }

    def collect(self, context: ExtCollectorContext) -> ExtCollectorResult:
        kind = context.params.get("kind", context.config_id)
        if not isinstance(kind, str) or kind not in _KINDS:
            raise ValueError("未知资讯类型")
        today = cn_now().date()
        if context.target_date > today or (kind != "announcements" and context.target_date != today):
            return ExtCollectorResult(skipped_reason="该日期不支持采集或回补", replace_partition=False)
        requests = _requests(kind, context.params.get("symbols"))
        available, message = availability()
        if not available:
            raise ProviderRequestError(message)
        rows = []
        errors = []
        cancel = context.params.get("_cancel")
        for source, symbol in requests:
            if cancel is not None and cancel.is_set():
                break
            label = f"{source} {symbol}".strip()
            try:
                batch, invalid = run_isolated(
                    fetch_news, kind, source, symbol, context.target_date, cancel=cancel,
                )
            except SDKRequestError as exc:
                if exc.status_code == 429:
                    if not rows:
                        raise
                    errors.insert(0, f"{label} {exc}，已暂停其余证券请求")
                    break
                errors.append(f"{label} {exc}")
                continue
            except Exception:  # noqa: BLE001 — 第三方异常可能含完整请求及鉴权信息
                errors.append(f"{label} 请求失败")
                continue
            observed = cn_now().isoformat()
            for row in batch:
                # 发布时间和观察时间均为北京时间 ISO 字符串。
                if row["published_at"] > observed:
                    invalid += 1
                    continue
                rows.append({**row, "first_seen_at": observed})
            if invalid:
                errors.append(f"{label} 有 {invalid} 条标题、时间或证券信息异常")
        if not rows and errors:
            raise ProviderRequestError("；".join(errors[:3]))
        return ExtCollectorResult(
            rows=tuple(rows), partial_errors=tuple(errors), replace_partition=False,
            message=f"{_KINDS[kind]}采集到 {len(rows)} 条",
        )


def setup(registrar: BackendExtensionRegistrar) -> None:
    registrar.register_ext_collector(MARKET_NEWS_COLLECTOR, MarketNewsCollector())


def startup(context: ExtensionContext) -> None:
    store = ExtConfigStore(context.data_dir)
    for kind, label in _KINDS.items():
        if store.get(kind) is not None:
            continue
        config = ExtConfig(
            id=kind, label=label, mode="timeseries", market_level=kind == "market_briefs",
            fields=[ExtField(**field) for field in MarketNewsCollector.default_fields],
            pull=PullConfig(
                collector=MARKET_NEWS_COLLECTOR, collector_params={"kind": kind, "symbols": []},
                enabled=False, time_field="published_at", timeout_seconds=120,
                date_param="date" if kind == "announcements" else None,
            ),
        )
        with suppress(FileExistsError):
            store.create(config)
