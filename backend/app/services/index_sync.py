"""指数 / ETF 数据同步服务。

标的清单走独立 ``instruments`` 能力路由；来源不可用或无法证明目录完整性时
明确失败并保留旧维表，不回退其他行情源，也不使用行情排行补充名册。
"""
from __future__ import annotations

import gc
import logging
import re
from collections.abc import Callable
from datetime import datetime, timedelta

import polars as pl

from app.indicators.pipeline import compute_enriched
from app.parquet import parquet_glob, scan_daily_parquet
from app.services import kline_sync, preferences
from app.data_providers.runtime import Cap, CapabilitySet
from app.data_providers.rate_limits import chunked, min_batch, resolve_limit, sleep_between_batches
from app.market_repository import KlineRepository

logger = logging.getLogger(__name__)


class InstrumentCatalogUnavailableError(RuntimeError):
    """清单获取失败；调用方必须保留旧维表并报告不可用。"""

    def __init__(self, provider_name: str, asset_type: str, reason: str):
        super().__init__(
            f"INSTRUMENT_CATALOG_UNAVAILABLE: {provider_name} {asset_type} 标的清单不可用：{reason}"
        )


def _fetch_instruments_by_type(
    instrument_type: str, provider_name: str | None = None
) -> pl.DataFrame:
    """读取并严格校验完整指数/ETF 目录，不允许跨源或部分结果。"""
    from app.data_providers import custom as custom_sources

    provider_name = provider_name or preferences.configured_instruments_data_provider()
    if not (
        custom_sources.is_custom_provider(provider_name)
        and custom_sources.provider_has_dataset(provider_name, "instruments")
    ):
        raise InstrumentCatalogUnavailableError(
            provider_name,
            instrument_type,
            "所选标的目录源不可用或未声明 instruments 能力",
        )
    try:
        provider = custom_sources.get_provider(provider_name)
        # 完整性必须由插件经核验后声明，排行和行情样本不能作为全量名册。
        complete_types = getattr(provider, "complete_instrument_types", ())
        if (
            not isinstance(complete_types, (tuple, list, set, frozenset))
            or instrument_type not in complete_types
        ):
            raise InstrumentCatalogUnavailableError(
                provider_name, instrument_type, "数据源尚未声明完整名册"
            )
        fetch = getattr(provider, "get_instruments", None)
        if not callable(fetch):
            raise InstrumentCatalogUnavailableError(
                provider_name, instrument_type, "未实现标的清单接口"
            )
        items = fetch(instrument_type)
    except InstrumentCatalogUnavailableError:
        raise
    except Exception as exc:
        # 不把供应商异常文本（可能包含凭据或 URL）传到日志和前端。
        raise InstrumentCatalogUnavailableError(
            provider_name, instrument_type, "数据源加载或请求失败"
        ) from exc

    if not isinstance(items, list) or not items:
        raise InstrumentCatalogUnavailableError(
            provider_name, instrument_type, "目录为空或返回格式异常"
        )
    rows: dict[str, dict] = {}
    for item in items:
        if not isinstance(item, dict):
            raise InstrumentCatalogUnavailableError(
                provider_name, instrument_type, "标的记录格式异常"
            )
        symbol, name = item.get("symbol"), item.get("name")
        if (
            not isinstance(symbol, str)
            or not re.fullmatch(r"[0-9]{6}\.(SH|SZ|BJ)", symbol)
            or not isinstance(name, str)
            or not name.strip()
            or item.get("asset_type") not in (None, instrument_type)
            or item.get("type") not in (None, instrument_type)
        ):
            raise InstrumentCatalogUnavailableError(
                provider_name,
                instrument_type,
                "市场、代码、名称或资产类型异常",
            )
        row = {
            "symbol": symbol,
            "name": name.strip(),
            "code": symbol[:6],
            "asset_type": instrument_type,
        }
        if symbol in rows and rows[symbol] != row:
            raise InstrumentCatalogUnavailableError(
                provider_name, instrument_type, "重复代码的名称冲突"
            )
        rows[symbol] = row
    return pl.DataFrame(list(rows.values())).sort("symbol")


def sync_index_instruments(
    repo: KlineRepository,
    pull_index: bool = True,
    pull_etf: bool = True,
) -> int:
    """按所选标的目录源更新；所有请求校验成功后才写入维表。"""
    if not pull_index and not pull_etf:
        return 0
    provider_name = preferences.configured_instruments_data_provider()
    frames: dict[str, pl.DataFrame] = {}
    for asset_type, enabled in (("index", pull_index), ("etf", pull_etf)):
        if enabled:
            frames[asset_type] = _fetch_instruments_by_type(asset_type, provider_name).with_columns(
                pl.lit(provider_name).alias("source")
            )
    if "index" in frames:
        repo.save_index_instruments(frames["index"])
    if "etf" in frames:
        repo.save_etf_instruments(frames["etf"])
    repo.refresh_index_views()
    total = sum(frame.height for frame in frames.values())
    logger.info("指数/ETF 标的同步完成: source=%s, count=%d", provider_name, total)
    return total


def sync_etf_instruments(repo: KlineRepository) -> int:
    """单独同步 ETF 标的维表。"""
    return sync_index_instruments(repo, pull_index=False, pull_etf=True)


def _iter_custom_daily_frames(provider, symbols, asset_type, start_time, end_time, on_chunk_done):
    """自定义源日K帧迭代器: iter_daily 流式优先, 仅实现 get_daily 的源包装为单帧。

    asset_type 按内部契约传 "index"/"etf"; 只服务股票的源 (fuyao/tdxquant/amber
    对 asset_type≠stock 一律空手而归) 由此自然表达「不支持」, 保留本地数据。"""
    yield from kline_sync.iter_custom_daily_frames(
        provider, symbols, asset_type=asset_type, start_time=start_time,
        end_time=end_time, on_chunk_done=on_chunk_done,
    )


def _sync_custom_daily(
    repo: KlineRepository,
    symbols: list[str],
    *,
    asset_type: str,
    asset_label: str,
    start_time: datetime,
    end_time: datetime,
    on_chunk_done: Callable[[int, int], None] | None,
    persist_frame: Callable[[pl.DataFrame], int],
) -> int:
    """日K源为自定义 provider 时接管指数/ETF 日K同步 (#502)。

    与个股 sync_and_persist_daily_batch 同一路由语义, 路由判定在 TickFlow 能力
    检查之前 —— 纯自定义源部署 (未配置 TickFlow) 也能同步指数/ETF。

    仅明确选择 TickFlow 时返回 -1。其他源缺少能力或无数据时保留本地数据。

    persist_frame 接收一帧原始日K并完成 append_*_daily + enriched 落盘,
    返回行数 —— 指数/ETF 各自复用与 TickFlow 路径相同的落盘逻辑, 不另起一套。
    """
    provider_name = preferences.get_daily_data_provider()
    if provider_name == "tickflow":
        return -1
    from app.data_providers import custom as custom_sources
    if not custom_sources.provider_has_dataset(provider_name, "daily"):
        kline_sync._log_cap_unavailable("daily", f"{asset_label}日K同步")
        return 0

    provider = custom_sources.get_provider(provider_name)
    total_rows = 0
    for raw in _iter_custom_daily_frames(
        provider, symbols, asset_type, start_time, end_time, on_chunk_done,
    ):
        if raw is None or raw.is_empty():
            continue
        total_rows += persist_frame(raw.with_columns(pl.lit(provider_name).alias("source")))
        logger.info("%s daily synced (custom %s): +%d rows", asset_label, provider_name, raw.height)
        del raw
        gc.collect()
    if total_rows > 0:
        repo.refresh_index_views()
        return total_rows
    logger.warning(
        "自定义源 %s 未返回%s日K数据 (源仅服务股票时属预期), 保留本地数据",
        provider_name, asset_label,
    )
    return 0


def sync_and_persist_index_daily(
    repo: KlineRepository,
    capset: CapabilitySet,
    count: int | None = None,
    start_date: datetime | None = None,
    end_date: datetime | None = None,
    symbols_override: list[str] | None = None,
    on_chunk_done: Callable[[int, int], None] | None = None,
) -> int:
    """同步指数/ETF 日K到独立 parquet,并计算 enriched。

    symbols_override 非空时,只拉这些代码(跳过 instruments 表),用于自定义范围。
    否则取 index_instruments 表全量(指数+ETF 合并存储)。
    on_chunk_done(current, total) 每个批次完成后回调。
    """
    if symbols_override:
        symbols = sorted(set(s for s in symbols_override if s))
        if not symbols:
            return 0
    else:
        instruments = repo.get_index_instruments()
        if instruments.is_empty():
            sync_index_instruments(repo, pull_index=True, pull_etf=False)
            instruments = repo.get_index_instruments()
        if not instruments.is_empty() and "asset_type" in instruments.columns:
            instruments = instruments.filter(pl.col("asset_type") != "etf")
        if instruments.is_empty() or "symbol" not in instruments.columns:
            return 0
        symbols = sorted(set(instruments["symbol"].to_list()))

    end_time = end_date or datetime.now()
    start_time = start_date or (end_time - timedelta(days=365))

    def _persist_index_frame(raw: pl.DataFrame) -> int:
        repo.append_index_daily(raw)
        enriched = compute_enriched(raw, factors=None, instruments=None)
        repo.append_index_enriched(enriched)
        del enriched
        return raw.height

    # 自定义日K源优先接管指数日K (#502): 路由判定在 TickFlow 能力检查之前,
    # 纯自定义源部署 (未配置 TickFlow) 也能同步。
    custom_rows = _sync_custom_daily(
        repo, symbols,
        asset_type="index", asset_label="指数",
        start_time=start_time, end_time=end_time,
        on_chunk_done=on_chunk_done,
        persist_frame=_persist_index_frame,
    )
    if custom_rows >= 0:
        return custom_rows

    if not capset.has(Cap.KLINE_DAILY_BATCH):
        kline_sync._log_cap_unavailable("daily", "指数/ETF 日K同步")
        return 0
    limit = resolve_limit(capset, Cap.KLINE_DAILY_BATCH)
    batch_size = min_batch(preferences.get_index_daily_batch_size(), limit)

    total_rows = 0
    chunks = chunked(symbols, batch_size)
    for i, chunk in enumerate(chunks):
        sleep_between_batches(i, limit.rpm)
        raw = kline_sync.sync_daily_batch(
            chunk,
            count=count,
            batch_size=None,
            start_time=start_time,
            end_time=end_time,
        )
        if raw.is_empty():
            continue

        total_rows += _persist_index_frame(raw)
        logger.info("index/etf daily synced: %d/%d chunks, +%d rows", i + 1, len(chunks), raw.height)
        if on_chunk_done:
            on_chunk_done(i + 1, len(chunks))
        del raw
        gc.collect()
    repo.refresh_index_views()
    return total_rows


def _load_etf_factors(repo: KlineRepository) -> pl.DataFrame:
    factor_path = repo.store.data_dir / "adj_factor_etf" / "all.parquet"
    if not preferences.get_adj_factor_provider() or not factor_path.exists():
        return pl.DataFrame()
    try:
        return pl.read_parquet(factor_path, glob=False)
    except Exception as e:  # noqa: BLE001
        logger.warning("ETF 复权因子读取失败: %s", e)
        return pl.DataFrame()


def etf_adj_factor_window_start(adj_path, history_start: datetime) -> datetime:
    """ETF 除权拉取窗口起点。

    本地还没有因子文件时与日K历史对齐 (调用方传入 today-365 或最早分区日),
    不要只拉最近 30 天: 拆分落在窗口外则全年日K都不复权。已有文件则从最新
    事件日续拉。
    """
    if not adj_path.exists():
        return history_start
    try:
        max_date = pl.scan_parquet(adj_path, glob=False).select(pl.col("trade_date").max()).collect().item()
    except Exception as e:
        logger.warning("读取 ETF 除权因子最新日期失败, 回退日K历史起点: %s", e)
        return history_start
    if max_date is None:
        return history_start
    if isinstance(max_date, str):
        stored = datetime.combine(datetime.fromisoformat(max_date).date(), datetime.min.time())
    elif isinstance(max_date, datetime):
        stored = datetime.combine(max_date.date(), datetime.min.time())
    else:
        stored = datetime.combine(max_date, datetime.min.time())
    return stored


def _load_local_etf_daily(repo: KlineRepository, symbols: list[str]) -> pl.DataFrame:
    """读本批 symbol 的完整本地 ETF 日K, 供前复权改写历史价。"""
    daily_dir = repo.store.data_dir / "kline_etf_daily"
    if not daily_dir.exists() or not any(daily_dir.glob("date=*")):
        return pl.DataFrame()
    try:
        return (
            scan_daily_parquet(parquet_glob(daily_dir))
            .filter(pl.col("symbol").is_in(symbols))
            .collect()
        )
    except Exception as e:
        logger.warning("读取本地 ETF 日K失败: %s", e)
        return pl.DataFrame()


def sync_etf_adj_factor(
    symbols: list[str],
    repo: KlineRepository,
    capset: CapabilitySet,
    start_time: datetime | None = None,
    end_time: datetime | None = None,
    on_chunk_done=None,
) -> tuple[int, list[str]]:
    """同步 ETF 复权因子；失败由调用方降级为 warning。"""
    return kline_sync.sync_adj_factor(
        symbols,
        repo,
        capset,
        start_time=start_time,
        end_time=end_time,
        on_chunk_done=on_chunk_done,
        asset_type="etf",
    )


def sync_and_persist_etf_daily(
    repo: KlineRepository,
    capset: CapabilitySet,
    count: int | None = None,
    start_date: datetime | None = None,
    end_date: datetime | None = None,
    symbols_override: list[str] | None = None,
    on_chunk_done: Callable[[int, int], None] | None = None,
) -> int:
    """同步 ETF 日K到独立 kline_etf_* parquet,并计算 ETF enriched。
    on_chunk_done(current, total) 每个批次完成后回调。
    """
    if symbols_override:
        symbols = sorted(set(s for s in symbols_override if s))
    else:
        instruments = repo.get_etf_instruments()
        if instruments.is_empty():
            sync_etf_instruments(repo)
            instruments = repo.get_etf_instruments()
        if instruments.is_empty() or "symbol" not in instruments.columns:
            return 0
        symbols = sorted(set(instruments["symbol"].to_list()))
    if not symbols:
        return 0

    end_time = end_date or datetime.now()
    start_time = start_date or (end_time - timedelta(days=365))

    factors = _load_etf_factors(repo)

    def _persist_etf_frame(raw: pl.DataFrame) -> int:
        frame_symbols = raw["symbol"].unique().to_list()
        repo.append_etf_daily(raw)
        batch_factors = (
            factors.filter(pl.col("symbol").is_in(frame_symbols))
            if not factors.is_empty() else factors
        )
        # 前复权 ratio = cum/total, 新除权事件会改写全部历史价。只用本次拉取
        # 窗口算 enriched 时, 拆分日前的分区停在未复权价, 日K 留下跳空。
        local = _load_local_etf_daily(repo, frame_symbols)
        hist = local if not local.is_empty() else raw
        # ETF 使用复权和通用技术指标; 不传 instruments, 避免套用 A股涨跌停/连板逻辑。
        enriched = compute_enriched(hist, factors=batch_factors, instruments=None)
        repo.append_etf_enriched(enriched)
        del enriched, local, hist
        return raw.height

    # 自定义日K源优先接管 ETF 日K (#502), 语义与上方指数分支一致
    custom_rows = _sync_custom_daily(
        repo, symbols,
        asset_type="etf", asset_label="ETF",
        start_time=start_time, end_time=end_time,
        on_chunk_done=on_chunk_done,
        persist_frame=_persist_etf_frame,
    )
    if custom_rows >= 0:
        return custom_rows

    if not capset.has(Cap.KLINE_DAILY_BATCH):
        kline_sync._log_cap_unavailable("daily", "ETF 日K同步")
        return 0
    limit = resolve_limit(capset, Cap.KLINE_DAILY_BATCH)
    batch_size = min_batch(preferences.get_index_daily_batch_size(), limit)

    total_rows = 0
    chunks = chunked(symbols, batch_size)
    for i, chunk in enumerate(chunks):
        sleep_between_batches(i, limit.rpm)
        raw = kline_sync.sync_daily_batch(
            chunk,
            count=count,
            batch_size=None,
            start_time=start_time,
            end_time=end_time,
        )
        if raw.is_empty():
            continue

        total_rows += _persist_etf_frame(raw)
        logger.info("etf daily synced: %d/%d chunks, +%d rows", i + 1, len(chunks), raw.height)
        if on_chunk_done:
            on_chunk_done(i + 1, len(chunks))
        del raw
        gc.collect()
    repo.refresh_index_views()
    return total_rows
