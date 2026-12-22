"""日 K 同步服务(§7.7 Step 1)。

调度器在 capability 允许下,把符号集合的日 K 批量同步到本地 Parquet。
策略:
  - 日 K 仅使用 `kline.daily.batch`
  - 除权因子仅使用 `adj_factor`
"""
from __future__ import annotations

import contextlib
import logging
import shutil
import time
import uuid
from collections.abc import Callable
from datetime import date, datetime, timedelta
from datetime import time as clock_time
from pathlib import Path
from typing import NamedTuple

import polars as pl

from app.data_providers.base import AssetType, ProviderRequestError
from app.data_providers.minute_normalizer import (
    CANONICAL_MINUTE_COLS as CANONICAL_MINUTE_COLS,
)
from app.data_providers.minute_normalizer import (
    _enforce_minute_beijing_wallclock,
    _normalize_minute,
    _timestamp_to_beijing_datetime,
)
from app.data_providers.minute_stream import iter_minute_frames
from app.data_providers.rate_limits import resolve_limit
from app.data_providers.runtime import Cap, CapabilitySet
from app.indicators.pipeline import filter_halt_days
from app.market_repository import KlineRepository, replace_with_retry
from app.market_time import CN_TZ, cn_now
from app.parquet import parquet_glob, scan_daily_parquet
from app.services import adj_factor_store, minute_adjust, preferences
from app.services.shared_work import SharedWork, WorkBusyError

logger = logging.getLogger(__name__)

_single_minute_work = SharedWork("minute.single", max_pending=128, max_entries=512,
                               max_bytes=16 * 1024 * 1024, size_of=lambda frame: frame.estimated_size())


def _log_cap_unavailable(cap_id: str, action: str) -> None:
    """门禁未通过时记一条带生效源的日志。

    原实现是静默 return —— 切换数据源后「什么都没发生」且无迹可循。
    标注当前来源和不可用能力。
    """
    try:
        from app.data_providers.capabilities import capability_gate
        _, label = capability_gate(cap_id)
    except Exception:  # noqa: BLE001 — 仅日志, 失败不应影响主流程
        label = cap_id
    logger.info("%s 跳过: %s 不可用", action, label)

def _atomic_write_parquet(df: pl.DataFrame, out, *, metadata: dict | None = None) -> None:
    """先写临时文件再原子替换, 避免进程中断留下损坏的 parquet。

    与 repository._atomic_write_parquet 同语义。adj_factor 的 all.parquet 是全市场
    单文件、每次「读→concat→原地写」, 直接 write_parquet(out) 在进程被 kill
    (dev.sh 清端口用 kill -9)、reap 超时或断电时会留下半截文件, 之后复权视图
    scan_parquet 整条链路报错、enriched 全市场重算不出。临时文件后缀 .tmp 不匹配
    *.parquet glob, 不会被扫描误读。Windows 下目标正被并发读取时由
    replace_with_retry 短退避穿过。
    """
    # 唯一后缀: 两个写入者共用固定名 tmp 并发写同一文件会交错损坏 (被 rename
    # 定版后分区报废)。崩溃残留的孤儿 tmp 不匹配 *.parquet glob, 读侧无影响。
    tmp = out.with_name(f"{out.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        df.write_parquet(tmp, metadata=metadata)
        replace_with_retry(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)


# 标准列(无论 SDK 返回什么形状,我们把它规范成这套)
CANONICAL_DAILY_COLS = [
    "symbol", "date", "open", "high", "low", "close", "volume", "amount",
]


def _normalize_daily(df_in, default_symbol: str | None = None) -> pl.DataFrame:
    """把 SDK 返回的 pandas/任意 DataFrame 规范成 canonical 列。"""
    if df_in is None or len(df_in) == 0:
        return pl.DataFrame()

    if not isinstance(df_in, pl.DataFrame):
        df = pl.from_pandas(df_in.reset_index() if hasattr(df_in, "reset_index") else df_in)
    else:
        df = df_in

    # 兼容字段名差异
    rename_map = {
        "ts_code": "symbol",
        "trade_date": "date",
        "vol": "volume",
        "amt": "amount",
        "datetime": "date",
    }
    df = df.rename({k: v for k, v in rename_map.items() if k in df.columns})

    if "symbol" not in df.columns and default_symbol is not None:
        df = df.with_columns(pl.lit(default_symbol).alias("symbol"))

    # 类型规范
    if "date" in df.columns and df.schema["date"] != pl.Date:
        df = df.with_columns(pl.col("date").cast(pl.Date, strict=False))

    for col in ("open", "high", "low", "close"):
        if col in df.columns:
            df = df.with_columns(pl.col(col).cast(pl.Float64, strict=False))
    for col in ("volume", "amount"):
        if col in df.columns:
            df = df.with_columns(pl.col(col).cast(pl.Float64, strict=False))

    # 过滤停牌日 (open/high 为 0; close 可能被填充为前收盘价, 不能用全零判断)
    df = filter_halt_days(df)

    # 只保留 canonical 列
    keep = [c for c in CANONICAL_DAILY_COLS if c in df.columns]
    return df.select(keep)


def _instruments_symbol_index(data_dir) -> dict[str, list[str]] | None:
    """裸代码 → instruments 维表完整符号列表; 维表缺失/不可读返回 None。"""
    path = data_dir / "instruments" / "instruments.parquet"
    if not path.exists():
        return None
    try:
        symbols = pl.read_parquet(path, glob=False, columns=["symbol"])["symbol"].drop_nulls().to_list()
    except Exception as e:
        logger.warning("instruments 维表读取失败, 裸符号无法补全后缀: %s", e)
        return None
    index: dict[str, list[str]] = {}
    for s in symbols:
        code, _, _suffix = str(s).partition(".")
        if code:
            index.setdefault(code, []).append(str(s))
    return index


def _normalize_bare_symbols(
    symbols: list[str], data_dir,
) -> tuple[list[str], dict[str, str], list[str]]:
    """裸符号(无交易所后缀, 如 600000)按 instruments 维表补全为 600000.SH (#302)。

    返回 (规范化后的去重请求列表, {裸符号: 补全后符号}, 被跳过的裸符号)。
    上游对裸符号返回 200 空 payload, 本地静默写 0 行 — 补全失败时显式跳过并告警,
    不再带着已知无效的符号发请求。全部带后缀时不读维表, 行为与开销同旧版;
    带后缀符号原样透传, 由上游照常处理。
    """
    bare = [s for s in symbols if "." not in s]
    if not bare:
        return symbols, {}, []

    index = _instruments_symbol_index(data_dir)
    resolved: dict[str, str] = {}
    skipped: list[str] = []
    for s in bare:
        matches = (index or {}).get(s, [])
        if len(matches) == 1:
            resolved[s] = matches[0]
        else:
            skipped.append(s)

    if index is None:
        logger.warning(
            "日K同步: instruments 维表不可用, %d 个裸符号(无交易所后缀)将被跳过 — "
            "请先同步标的维表, 或改用带后缀符号 (如 600000.SH)", len(skipped))
    elif skipped:
        logger.warning(
            "日K同步: %d 个裸符号在维表中无唯一匹配(不支持或非股票), 已跳过: %s",
            len(skipped), skipped[:20])
    if resolved:
        logger.info("日K同步: 已按维表补全 %d 个裸符号后缀 (样例: %s)",
                    len(resolved), list(resolved.items())[:5])

    out: list[str] = []
    seen: set[str] = set()
    skipped_set = set(skipped)
    for s in symbols:
        if s in skipped_set:
            continue  # 无法补全的裸符号不发请求 (上游必然 200 空 payload)
        full = resolved.get(s, s)
        if full not in seen:
            seen.add(full)
            out.append(full)
    return out, resolved, skipped


def iter_custom_daily_frames(provider, symbols, *, asset_type="stock", **kwargs):
    """复用流式/单帧插件契约; 旧股票插件可继续省略 asset_type 参数。"""
    if asset_type != "stock":
        kwargs["asset_type"] = asset_type
    stream = getattr(provider, "iter_daily", None)
    if callable(stream):
        yield from stream(symbols, **kwargs)
    else:
        frame = provider.get_daily(symbols, **kwargs)
        if not frame.is_empty():
            yield frame


class DailySourceUnavailableError(RuntimeError):
    """有效日K路由没有可用数据能力。"""


class HistorySource(NamedTuple):
    dataset: str
    name: str
    provider: object | None
    generation: int | None
    stamp: tuple

    @contextlib.contextmanager
    def publication(self):
        """Serialize the final check and write with route changes, never the fetch."""
        from app.services.provider_routing import routing_lock

        with routing_lock:
            current = pin_history_source(self.dataset)
            if current.provider is not self.provider or current != self:
                label = "日K" if self.dataset == "daily" else "复权因子"
                raise ProviderRequestError(f"{label}数据源已变化，请重新同步")
            yield


def pin_history_source(dataset: str) -> HistorySource:
    from app.data_providers import custom
    from app.services.provider_routing import routing_lock

    with routing_lock, preferences.mutation():
        name = (preferences.get_daily_data_provider() if dataset == "daily"
                else preferences.get_adj_factor_provider())
        provider = custom.get_provider(name) if name and custom.provider_has_dataset(name, dataset) else None
        return HistorySource(dataset, name, provider, getattr(provider, "generation", None),
                             preferences.data_source_stamp())


def daily_available(capset: CapabilitySet) -> bool:
    from app.data_providers import custom

    name = preferences.get_daily_data_provider()
    return bool(name) and custom.provider_has_dataset(name, "daily")


def adj_factor_available(capset: CapabilitySet) -> bool:
    from app.data_providers import custom

    name = preferences.get_adj_factor_provider()
    return bool(name) and custom.provider_has_dataset(name, "adj_factor")


def adj_factor_symbols(symbols: list[str], asset_type: str) -> tuple[list[str], list[str]]:
    """Split a scheduled universe only when a provider declares its coverage."""
    from app.data_providers import custom

    name = preferences.get_adj_factor_provider()
    supports = getattr(custom.get_provider(name), "supports_adj_factor", None)
    if not callable(supports):
        return symbols, []
    covered, gaps = [], []
    for symbol in symbols:
        (covered if supports(symbol, asset_type) else gaps).append(symbol)
    if gaps:
        logger.warning("除权因子 %s 未覆盖 %d 只 %s，保留原价，示例 %s", name, len(gaps), asset_type, gaps[:5])
    return covered, gaps


def iter_daily_frames(
    symbols: list[str], capset: CapabilitySet, *,
    start_time: datetime, end_time: datetime, asset_type: str = "stock", on_chunk_done=None,
):
    """只取标准日K帧, 不写正式数据、不计算指标; 调用方决定校验和发布边界。"""
    if asset_type not in {"stock", "etf", "index"}:
        raise ValueError("不支持的日K资产类型")
    from app.data_providers import custom

    provider_name = preferences.get_daily_data_provider()
    logger.info("日K修补取数: provider=%s asset=%s symbols=%d start=%s end=%s",
                provider_name, asset_type, len(symbols), start_time.isoformat(), end_time.isoformat())
    if not provider_name or not custom.provider_has_dataset(provider_name, "daily"):
        raise DailySourceUnavailableError("当前日K数据源不可用, 请检查数据源配置")
    for frame in iter_custom_daily_frames(
        custom.get_provider(provider_name), symbols, asset_type=asset_type,
        start_time=start_time, end_time=end_time, on_chunk_done=on_chunk_done,
    ):
        if not frame.is_empty():
            yield frame.with_columns(pl.lit(provider_name).alias("source"))


def sync_and_persist_daily_batch(
    symbols: list[str],
    repo: KlineRepository,
    capset: CapabilitySet,
    count: int | None = None,
    start_date: datetime | None = None,
    end_date: datetime | None = None,
    on_chunk_done: Callable[[int, int], None] | None = None,
    zero_row_out: list[str] | None = None,
    failed_out: list[str] | None = None,
) -> int:
    """批量同步日 K 并落到 Parquet。返回写入的行数。

    start_date/end_date: 外部传入的时间范围(由 pipeline 根据已有数据计算)。
    未传入时默认拉最近 1 年。
    zero_row_out: 可选出参。本轮实际入库 0 行的标的(含无法识别被跳过的裸符号、
                  上游 200 空 payload 的静默 0 行)按调用方原始写法追加进该 list,
                  供上层 fail-loud 展示, 不再"显示成功实则全空" (#302)。
    failed_out: 可选出参。分块拉取失败(超时/异常)的标的, 供上层把单票失败
                上浮为 stage_errors 而非静默当成功 (#514)。
    """
    seen: set[str] = set()
    failed_syms: list[str] = []
    skipped_bare: list[str] = []

    def _finalize(written: int) -> int:
        if failed_out is not None and failed_syms:
            # 单票失败上浮给调用方 (daily_pipeline 汇入 stage_errors, #514)
            failed_out.extend(failed_syms)
        zero_full = [s for s in requested if s not in seen and s not in failed_syms]
        if zero_full or skipped_bare:
            zero = [orig_by_full.get(s, s) for s in zero_full] + skipped_bare
            logger.warning(
                "日K批量同步: %d/%d 标的本轮入库 0 行 (符号无法识别/停牌/窗口内无数据; 样例: %s)",
                len(zero), len(requested) + len(skipped_bare), zero[:10])
            if zero_row_out is not None:
                zero_row_out.extend(zero)
        return written

    original = list(symbols)
    symbols, resolved, skipped_bare = _normalize_bare_symbols(symbols, repo.store.data_dir)
    requested = symbols
    # 完整符号 → 调用方原始写法: 0 行回报用用户输入的形式, 裸符号也能对上
    orig_by_full: dict[str, str] = {}
    for orig in original:
        orig_by_full.setdefault(resolved.get(orig, orig), orig)

    if not symbols:
        return _finalize(0)

    source = pin_history_source("daily")
    if source.provider is not None:
        provider_name, provider = source.name, source.provider
        end_time = end_date or datetime.now()
        days = count or 365
        start_time = start_date or (end_time - timedelta(days=days))
        iter_daily = getattr(provider, "iter_daily", None)
        if callable(iter_daily):

            def _tracking_chunks(chunks):
                for df in chunks:
                    if not df.is_empty() and "symbol" in df.columns:
                        seen.update(df["symbol"].cast(pl.Utf8).unique().to_list())
                    yield df.with_columns(pl.lit(provider_name).alias("source"))

            written = _persist_daily_chunks(
                _tracking_chunks(iter_daily(
                    symbols,
                    start_time=start_time,
                    end_time=end_time,
                    on_chunk_done=on_chunk_done,
                )),
                repo,
                source=source,
            )
            if written:
                repo.refresh_view("kline_daily", parquet_glob(repo.store.data_dir / "kline_daily"))
            return _finalize(written)
        df = provider.get_daily(
            symbols,
            start_time=start_time,
            end_time=end_time,
            on_chunk_done=on_chunk_done,
        )
        if df.is_empty():
            return _finalize(0)
        if "symbol" in df.columns:
            seen.update(df["symbol"].cast(pl.Utf8).unique().to_list())
        with source.publication():
            repo.append_daily(df.with_columns(pl.lit(provider_name).alias("source")))
        d = repo.store.data_dir
        repo.refresh_view("kline_daily", parquet_glob(d / "kline_daily"))
        return _finalize(df.height)
    _log_cap_unavailable("daily", "日K同步")
    if failed_out is not None:
        failed_out.extend(original)
    raise DailySourceUnavailableError("当前日 K 来源不可用，请检查数据源配置")


def _persist_daily_chunks(chunks, repo: KlineRepository, *, source: HistorySource | None = None) -> int:
    """先把流式 provider 结果写入私有 staging,完整取数后再提交正式分区。"""
    staging_base = repo.store.data_dir / ".daily_sync_staging"
    _sweep_stale_daily_staging(staging_base)
    root = staging_base / uuid.uuid4().hex
    written = 0
    try:
        for index, df in enumerate(chunks):
            if df.is_empty():
                continue
            # Buffer one month per provider batch. Publishing still works a
            # month at a time and each day lands as one canonical partition.
            buffered = df.with_columns(pl.col("date").dt.strftime("%Y-%m").alias("_staging_month"))
            for month_df in buffered.partition_by("_staging_month"):
                month = month_df["_staging_month"][0]
                out = root / f"month={month}" / f"part-{index:08d}.parquet"
                out.parent.mkdir(parents=True, exist_ok=True)
                month_df.drop("_staging_month").write_parquet(out)
                written += month_df.height

        with source.publication() if source else contextlib.nullcontext():
            _publish_daily_chunks(root, repo)
    finally:
        shutil.rmtree(root, ignore_errors=True)
        with contextlib.suppress(OSError):
            root.parent.rmdir()

    return written


def _publish_daily_chunks(root: Path, repo: KlineRepository) -> None:
    for month_dir in sorted(root.glob("month=*")):
        files = sorted(month_dir.glob("*.parquet"))
        if not files:
            continue
        incoming_month = (
            pl.concat([pl.scan_parquet(path, glob=False) for path in files], how="diagonal_relaxed")
            .collect(engine="streaming")
            .sort("date", maintain_order=True)
        )
        for incoming in incoming_month.partition_by("date"):
            dt = incoming["date"][0]
            ds = dt.isoformat() if hasattr(dt, "isoformat") else str(dt)
            target_dir = repo.store.data_dir / "kline_daily" / f"date={ds}"
            existing = sorted(target_dir.glob("*.parquet"))
            if existing:
                # 当天分区可能混有实时快照的 quote_ts 列，按存储 schema 合并。
                base = scan_daily_parquet(existing, glob=False).collect(engine="streaming")
                incoming = pl.concat([base, incoming], how="diagonal_relaxed")
            merged = incoming.unique(subset=["symbol", "date"], keep="last")
            repo.append_daily(merged)
            for part in target_dir.glob("part-stream-*.parquet"):
                part.unlink(missing_ok=True)


def _sweep_stale_daily_staging(staging_base, max_age_s: int = 24 * 60 * 60) -> None:
    """清理崩溃遗留的旧同步目录,不碰仍可能活跃的新目录。"""
    if not staging_base.exists():
        return
    cutoff = time.time() - max_age_s
    for run_dir in staging_base.iterdir():
        try:
            if run_dir.is_dir() and run_dir.stat().st_mtime < cutoff:
                shutil.rmtree(run_dir)
        except OSError:
            logger.warning("failed to clean stale daily staging: %s", run_dir)


# 除权事件明细列 (可选, 缺省为 null): 等差显示投影 (原始价 - Σ未来每股分红,
# 分红按其后送转比例缩放) 与官方金额全精度因子链重建使用。
# 存量 all.parquet 只有规范三列, 合并用 how="diagonal" 自动补 null;
# 读取方 (_apply_adj_factor / minute_adjust) 只按规范三列消费, 不受影响。
ADJ_DETAIL_COLS = ("dividend", "bonus", "allot", "allot_price", "prev_close")


def _normalize_adj_factor(raw) -> pl.DataFrame:
    """Normalize SDK ex_factors response to symbol/trade_date/ex_factor."""
    if raw is None or len(raw) == 0:
        return pl.DataFrame()
    if isinstance(raw, dict):
        rows: list[dict] = []
        for sym, values in raw.items():
            for item in values or []:
                row = dict(item or {})
                row.setdefault("symbol", sym)
                rows.append(row)
        df = pl.DataFrame(rows) if rows else pl.DataFrame()
    elif isinstance(raw, pl.DataFrame):
        df = raw
    else:
        df = pl.from_pandas(raw.reset_index() if hasattr(raw, "reset_index") else raw)
    if df.is_empty():
        return df
    # rename: timestamp/date → trade_date, adj_factor → ex_factor
    # 注意: 新版 SDK 可能同时返回 timestamp 和 trade_date (或 adj_factor 和 ex_factor),
    # 直接 rename 会产生重复列报错。仅当目标列不存在时才 rename。
    rename_map: dict[str, str] = {}
    for src, dst in (("timestamp", "trade_date"), ("date", "trade_date"), ("adj_factor", "ex_factor")):
        if src in df.columns and dst not in df.columns:
            rename_map[src] = dst
    df = df.rename(rename_map)
    if "trade_date" in df.columns:
        if df.schema["trade_date"] in {pl.Int64, pl.Int32, pl.UInt64, pl.UInt32, pl.Float64, pl.Float32}:
            # 毫秒时间戳 → 北京墙钟日期。不能直接 from_epoch().dt.date():
            # 那是 UTC 日期, 除权事件时间戳为北京零点 (= UTC 前一日 16:00),
            # 会整体早一天 (与 SDK True 路径 fromtimestamp(ts/1000, Asia/Shanghai) 不一致)。
            df = df.with_columns(
                _timestamp_to_beijing_datetime(pl.col("trade_date")).dt.date().alias("trade_date")
            )
        else:
            df = df.with_columns(pl.col("trade_date").cast(pl.Date, strict=False))
    if "ex_factor" in df.columns:
        df = df.with_columns(pl.col("ex_factor").cast(pl.Float64, strict=False))
    if not all(c in df.columns for c in ("symbol", "trade_date", "ex_factor")):
        return pl.DataFrame()
    # 明细列存在则透传 (缺省不影响规范三列); drop_nulls 只作用于规范三列 ——
    # 明细列合法可为 null (如纯送转事件的 dividend)。
    df = df.with_columns([
        pl.col(c).cast(pl.Float64, strict=False)
        for c in ADJ_DETAIL_COLS if c in df.columns
    ])
    cols = ["symbol", "trade_date", "ex_factor"] + [
        c for c in ADJ_DETAIL_COLS if c in df.columns
    ]
    return df.select(cols).drop_nulls(subset=["symbol", "trade_date", "ex_factor"])


def _align_adj_factor_frame(df: pl.DataFrame) -> pl.DataFrame:
    """除权因子帧对齐为统一 schema: 规范三列 + 明细列 (缺则补 null 列)。"""
    df = df.with_columns(
        pl.col("trade_date").cast(pl.Date, strict=False),
        pl.col("ex_factor").cast(pl.Float64, strict=False),
        *[pl.col(c).cast(pl.Float64, strict=False)
          for c in ADJ_DETAIL_COLS if c in df.columns],
    )
    df = df.with_columns([
        pl.lit(None, dtype=pl.Float64).alias(c)
        for c in ADJ_DETAIL_COLS if c not in df.columns
    ])
    return df.select(["symbol", "trade_date", "ex_factor", *ADJ_DETAIL_COLS])


def _merge_adj_factor_store(
    out: Path, new_data: pl.DataFrame, *, provider: str | None = None,
) -> tuple[int, list[str]]:
    """合并写入 adj_factor 的 all.parquet, 返回 (新增行数, 因子发生变化的 symbol 列表)。

    how="diagonal" 兼容存量三列 schema (旧行明细自动为 null);
    unique keep="last" → 重复 (symbol, trade_date) 以本次同步为准,
    重跑一次同步即完成存量数据的明细回填。

    变化判定只看 ex_factor (新键 + 因子值差异 > 1e-9): 仅明细列回填
    (dividend/prev_close 等补 null) 不改变复权价格 → 不计入变化列表,
    enriched 局部重算因此不会被明细回填触发全市场重算。
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    new_data = _align_adj_factor_frame(new_data)
    metadata = {adj_factor_store.PROVIDER_KEY: provider} if provider else None
    if not out.exists() or (provider and not adj_factor_store.matches_provider(out, provider)):
        affected = set(new_data["symbol"].to_list())
        if out.exists():
            # Keep the old store outside all workbench Parquet globs. Until the
            # replacement succeeds the original remains the active file.
            affected.update(pl.read_parquet(out, columns=["symbol"], glob=False)["symbol"].to_list())
            backup = out.parents[1] / ".factor-history" / out.parent.name / uuid.uuid4().hex
            backup.mkdir(parents=True)
            shutil.copy2(out, backup / out.name)
        _atomic_write_parquet(new_data.sort(["symbol", "trade_date"]), out, metadata=metadata)
        return new_data.height, sorted(affected)
    existing = pl.read_parquet(out, glob=False)
    before = existing.height
    # ex_factor 变化判定 (明细回填不算): 与存量按 (symbol, trade_date) 对齐,
    # 旧值缺失 (新事件) 或值差超容差即视为变化。
    diffed = new_data.select(["symbol", "trade_date", "ex_factor"]).join(
        existing.select(["symbol", "trade_date", "ex_factor"]),
        on=["symbol", "trade_date"], how="left", suffix="_old",
    ).filter(
        pl.col("ex_factor_old").is_null()
        | ((pl.col("ex_factor") - pl.col("ex_factor_old")).abs() > 1e-9)
    )
    changed_symbols = sorted(set(diffed["symbol"].to_list()))
    if provider == adj_factor_store.IFIND_PRICE_ID and all(c in existing.columns for c in ADJ_DETAIL_COLS):
        # Only retain manually verified details when the price observation is identical.
        keys = ["symbol", "trade_date", "ex_factor"]
        verified = existing.filter(pl.any_horizontal(pl.col(c).is_not_null() for c in ADJ_DETAIL_COLS))
        if not verified.is_empty():
            new_data = new_data.join(verified.select(*keys, *ADJ_DETAIL_COLS), on=keys, how="left").with_columns(
                pl.coalesce(c, f"{c}_right").alias(c) for c in ADJ_DETAIL_COLS
            ).select(*keys, *ADJ_DETAIL_COLS)
    merged = pl.concat([existing, new_data], how="diagonal").unique(
        subset=["symbol", "trade_date"], keep="last",
    ).sort(["symbol", "trade_date"])
    _atomic_write_parquet(merged, out, metadata=metadata)
    return merged.height - before, changed_symbols


def sync_adj_factor(symbols: list[str], repo: KlineRepository,
                    capset: CapabilitySet,
                    start_time: datetime | None = None,
                    end_time: datetime | None = None,
                    on_chunk_done: Callable[[int, int], None] | None = None,
                    asset_type: str = "stock") -> tuple[int, list[str]]:
    """同步所选来源的除权因子。

    支持增量: 传 start_time/end_time 只拉取该时间范围内的新除权事件。
    返回 (写入行数, 受影响的 symbol 列表) — 供 enriched 局部重算使用。
    受影响 = 因子新增或值变化 (ex_factor diff) 的标的; 仅事件明细列
    (dividend 等) 回填不改变复权价, 不计入受影响列表。
    """
    if not symbols:
        return 0, []

    source = pin_history_source("adj_factor")
    provider_name, provider = source.name, source.provider
    provider_id = adj_factor_store.provider_identity(provider_name)
    if provider is None:
        _log_cap_unavailable("adj_factor", "除权因子同步")
        return 0, []
    if asset_type not in {"stock", "etf"}:
        raise ProviderRequestError("不支持该资产类型的复权因子")
    factor_dir = "adj_factor_etf" if asset_type == "etf" else "adj_factor"
    out = repo.store.data_dir / factor_dir / "all.parquet"
    if (asset_type == "stock" and start_time is not None
            and not adj_factor_store.matches_provider(out, provider_id)):
        # The first sync after changing providers must cover the existing
        # daily history even when the daily incremental window is very short.
        earliest = getattr(repo, "earliest_daily_date", lambda: None)()
        if isinstance(earliest, date):
            start_day = start_time.date() if isinstance(start_time, datetime) else start_time
            if earliest < start_day:
                start_time = datetime.combine(earliest, datetime.min.time())
    new_data = provider.get_adj_factors(
        symbols, start_time=start_time, end_time=end_time,
        asset_type=asset_type, on_chunk_done=on_chunk_done,
    )
    with source.publication(), preferences.mutation():
        if new_data.is_empty():
            if not out.exists() or adj_factor_store.matches_provider(out, provider_id):
                return 0, []
            new_data = pl.DataFrame(schema={"symbol": pl.String, "trade_date": pl.Date, "ex_factor": pl.Float64})
        return _merge_adj_factor_store(out, new_data, provider=provider_id)


# ===== 分钟 K 同步 =====

def _write_minute_partition(df: pl.DataFrame, minute_dir: Path, *, missing_only: bool = False) -> int:
    """按日期原子合并。普通同步返回写入分区行数，定日修补与旧分区迁移只统计新增。"""
    if df.is_empty():
        return 0
    keys = ["symbol", "datetime"]
    df = df.drop_nulls(keys)
    if df.is_empty():
        return 0
    df = df.with_columns(pl.col("datetime").dt.date().alias("_trade_date"))
    written = 0
    for day_df in df.partition_by("_trade_date"):
        out = minute_dir / f"date={day_df['_trade_date'][0]}" / "part.parquet"
        incoming = day_df.drop("_trade_date")
        if missing_only:
            incoming = incoming.unique(subset=keys, keep="last")
        if out.exists():
            existing = pl.read_parquet(out, glob=False).filter(pl.col("datetime").is_not_null())
            if missing_only:
                # 老分区可能用毫秒，新数据用微秒。按北京墙钟对齐后仅插入缺失键。
                incoming = incoming.with_columns(pl.col("datetime").cast(pl.Datetime("us")))
                existing_keys = existing.select("symbol", pl.col("datetime").cast(pl.Datetime("us")))
                incoming = incoming.join(existing_keys, on=keys, how="anti")
                if incoming.is_empty():
                    continue
                merged = pl.concat([existing, incoming], how="diagonal_relaxed")
            else:
                # 普通同步允许更新已存在的分钟，只对触及的标的去重。
                touched = pl.col("symbol").is_in(incoming["symbol"].unique().to_list())
                updated = pl.concat([existing.filter(touched), incoming], how="diagonal_relaxed")
                merged = pl.concat([existing.filter(~touched), updated.unique(subset=keys, keep="last")],
                                   how="diagonal_relaxed")
        else:
            merged = incoming
        out.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_parquet(merged.sort(keys), out)
        written += incoming.height if missing_only else merged.height
    return written


def _selected_minute_provider_name() -> str:
    return preferences.get_minute_data_provider()


def check_minute_write_basis(root: Path, provider: str) -> None:
    """GXQuotes 返回原始价，旧库迁移前不得混入原价分钟。"""
    if provider == "gxquotes":
        from app.services.provider_routing import needs_minute_migration

        if needs_minute_migration(root):
            raise WorkBusyError("请先迁移存量分钟数据至原始价格基准")


class MinuteSourceStamp(NamedTuple):
    data_dir: Path
    provider: str
    fingerprint: bytes


def minute_source_stamp() -> MinuteSourceStamp:
    """分钟请求只随当前分钟源、该源的配置和凭据失效。"""
    from app.config import settings
    from app.data_providers import custom

    name = _selected_minute_provider_name()
    fingerprint = custom.minute_config_fingerprint(name)
    return MinuteSourceStamp(settings.data_dir, name, fingerprint)


def _resolve_minute_provider(
    provider_name: str,
) -> tuple[object | None, str | None]:
    """统一解析 custom minute provider, 把所有 resolver 调用纳入同一异常边界。

    供分钟拉取和落盘共用，解析失败统一返回错误，不跨源补数据。

    """
    from app.data_providers import custom as custom_sources
    try:
        provider = custom_sources.get_provider(provider_name)
        datasets = provider.config.datasets
    except Exception as e:  # noqa: BLE001
        return (None, str(e))
    if "minute" not in datasets:
        return (None, f"provider {provider_name} does not configure minute data")
    return (provider, None)


def _try_custom_minute(
    symbols: list[str],
    start_time: datetime | None,
    end_time: datetime | None,
    asset_type: AssetType,
    freq: str = "1m",
    on_chunk_done: Callable[[int, int, str], None] | None = None,
    on_segment: Callable[[pl.DataFrame], None] | None = None,
) -> pl.DataFrame:
    """从所选来源拉取分钟帧，并传递取消及进度回调。"""
    provider_name = _selected_minute_provider_name()
    provider, err = _resolve_minute_provider(provider_name)
    if err is not None or provider is None:
        logger.warning("custom minute provider %s has no usable minute dataset: %s", provider_name, err)
        return pl.DataFrame()

    # 包装 on_chunk_done: provider 调 2 参 → 补 seg_label="custom" → 转发上层 3 参
    wrapped_cb: Callable[[int, int], None] | None = None
    callback_failed = False
    if on_chunk_done is not None:
        def _wrapped_cb(cur: int, total: int) -> None:
            nonlocal callback_failed
            try:
                on_chunk_done(cur, total, "custom")
            except BaseException:
                callback_failed = True
                raise
        wrapped_cb = _wrapped_cb

    if on_segment is not None:
        stream = iter_minute_frames(
            provider, symbols, start_time=start_time, end_time=end_time,
            asset_type=asset_type, freq=freq, on_chunk_done=wrapped_cb,
        )
        try:
            while True:
                try:
                    incoming = next(stream)
                except StopIteration:
                    break
                except ProviderRequestError:
                    raise
                except Exception as exc:  # iterator errors happen on next()
                    if callback_failed:
                        raise
                    raise ProviderRequestError(f"分钟源 {provider_name} 取数失败: {type(exc).__name__}") from exc
                try:
                    if not isinstance(incoming, pl.DataFrame):
                        raise ValueError("分钟源未返回标准数据帧")
                    df = _normalize_minute(incoming, source=provider_name)
                    if not df.is_empty():
                        required = set(CANONICAL_MINUTE_COLS) - {"amount"}
                        if required - set(df.columns):
                            raise ValueError("分钟数据缺少必要字段")
                        if df["symbol"].null_count() or df["datetime"].null_count():
                            raise ValueError("分钟数据标的或时间为空")
                except Exception as exc:  # malformed frames must not be published
                    raise ProviderRequestError(f"分钟源 {provider_name} 数据校验失败") from exc
                if not df.is_empty():
                    on_segment(df)
        finally:
            stream.close()
        return pl.DataFrame()

    try:
        df = provider.get_minute(
            symbols, start_time=start_time, end_time=end_time,
            asset_type=asset_type, freq=freq, on_chunk_done=wrapped_cb,
        )
    except ProviderRequestError:
        raise
    except Exception as e:
        if callback_failed:
            raise
        logger.warning(
            "custom minute provider %s call failed: %s",
            provider_name, e,
        )
        return pl.DataFrame()
    try:
        # 时区契约守卫: 插件/自定义源帧同样收口为北京墙钟 (CONTRIBUTING §3.3)
        df = _normalize_minute(df, source=provider_name)
    except Exception as e:  # noqa: BLE001
        logger.warning(
            "custom minute provider %s datetime 契约校验失败: %s",
            provider_name, e,
        )
        return pl.DataFrame()
    return df


def sync_minute_batch(
    symbols: list[str],
    start_time: datetime | None = None,
    end_time: datetime | None = None,
    count: int | None = None,
    batch_size: int | None = None,
    rpm: int | None = None,
    on_chunk_done: Callable[[int, int, str] | None] | None = None,
    segment_trading_days: int = 20,
    on_segment: Callable[[pl.DataFrame], None] | None = None,
    asset_type: AssetType = "stock",
    raw_basis: bool = False,
) -> pl.DataFrame:
    """向选中的分钟源交付完整标的列表和时间窗;消费源返回的标准帧。

    核心不拆网络请求。原生 iter_minute 由源管理标的分批、时间分段、限速、
    重试和有界输出;旧 get_minute 仍一次收到完整请求,返回一帧。
    on_chunk_done(cur,total,label) 转发源进度;回调异常原样透传以支持取消。
    on_segment 每收到一帧立即调用(并非固定时间段),用于有界流式落盘;
    不传时保持原返回契约,合并帧后返回 DataFrame。
    """
    if not symbols:
        return pl.DataFrame()
    df = _try_custom_minute(
        symbols,
        start_time=_as_beijing(start_time) if start_time is not None else None,
        end_time=_as_beijing(end_time) if end_time is not None else None,
        asset_type=asset_type, freq="1m", on_chunk_done=on_chunk_done, on_segment=on_segment,
    )
    return df


def intraday_monitor_support(capset: CapabilitySet | None) -> dict[str, object]:
    """返回分时信号监控可用的数据能力和单轮标的上限。"""
    provider_name = _selected_minute_provider_name()
    _, error = _resolve_minute_provider(provider_name)
    if error is not None:
        logger.warning("minute provider resolution failed while checking monitor support: %s", error)
        return {
            "available": False, "source": None, "max_symbols": 0,
            "reason": "当前分钟数据源不可用，请检查数据源配置",
        }
    return {
        "available": True, "source": "custom_minute", "max_symbols": 100,
        "reason": "使用已配置的分钟数据插件",
    }


def fetch_intraday_monitor_batch(
    symbols: list[str], capset: CapabilitySet | None, *, now: datetime | None = None,
) -> pl.DataFrame:
    """按当前能力获取分时信号所需的当日分钟数据，不落盘。"""
    if not symbols:
        return pl.DataFrame()
    support = intraday_monitor_support(capset)
    if not support["available"] or len(symbols) > int(support["max_symbols"]):
        return pl.DataFrame()

    now = now or cn_now()
    start_time = now.replace(hour=9, minute=25, second=0, microsecond=0)
    return sync_minute_batch(symbols, start_time=start_time, end_time=now)


def _resolve_full_minute_provider(
    provider_name: str,
) -> tuple[object | None, str | None]:
    """选择支持盘中全量分钟的数据源。"""
    from app.data_providers import custom as custom_sources
    try:
        provider = custom_sources.get_provider(provider_name)
        datasets = provider.config.datasets
    except Exception as e:  # noqa: BLE001
        return (None, str(e))
    if "full_minute" not in datasets:
        return (None, f"provider {provider_name} does not configure full_minute data")
    return (provider, None)


def fetch_intraday_custom_batch(
    provider: object,
    provider_name: str,
    symbols: list[str],
) -> tuple[pl.DataFrame, int]:
    """自定义源全量分钟修复轮: 当日窗口全市场批量拉取 (不落盘)。

    provider 契约 (见 docs/development/plugin-development.md):
    - get_intraday_batch(symbols, count, asset_type) 优先 — 源自管批量端点;
    - 未实现则回退 get_minute(symbols, 当日窗口) — 复用逐标的分钟K机制,
      请求数按 chunk 回调统计。
    帧统一过北京墙钟守卫 (与 _try_custom_minute 同纪律)。
    返回 (当日分钟K, 请求数); 失败返回空 df 由调用方按空轮处理。
    """
    try:
        method = getattr(provider, "get_intraday_batch", None)
        if callable(method):
            df = method(symbols)
            requests = 1
        else:
            counted = {"requests": 0}

            def _count_requests(cur: int, total: int) -> None:
                counted["requests"] = max(counted["requests"], int(total))

            end = cn_now()
            start = end.replace(hour=0, minute=0, second=0, microsecond=0)
            df = provider.get_minute(
                symbols, start_time=start, end_time=end,
                asset_type="stock", freq="1m", on_chunk_done=_count_requests,
            )
            requests = counted["requests"]
    except Exception as e:  # noqa: BLE001
        logger.warning("custom full_minute batch via %s failed: %s", provider_name, e)
        return (pl.DataFrame(), 0)
    try:
        df = _enforce_minute_beijing_wallclock(df, source=provider_name)
        if not df.is_empty():
            df = df.with_columns(pl.lit(provider_name).alias("source"))
    except Exception as e:  # noqa: BLE001
        logger.warning("custom full_minute datetime 契约校验失败 (%s): %s", provider_name, e)
        return (pl.DataFrame(), 0)
    return (df, max(requests, 1))


def fetch_intraday_custom_latest(
    provider: object,
    provider_name: str,
    *,
    count: int = 3,
) -> tuple[pl.DataFrame, int] | None:
    """自定义源全量分钟稳态增量轮 (不落盘)。

    provider 可选实现 get_intraday_latest(symbols=None, count) → 每只标的最新
    count 根分钟K, 尽量单请求/低请求量。
    未实现返回 None — 调用方降级为仅修复轮模式。失败返回 (空 df, 0) 按空轮处理。
    """
    method = getattr(provider, "get_intraday_latest", None)
    if not callable(method):
        return None
    try:
        df = method(count=count)
    except Exception as e:  # noqa: BLE001
        logger.warning("custom full_minute latest via %s failed: %s", provider_name, e)
        return (pl.DataFrame(), 0)
    try:
        df = _enforce_minute_beijing_wallclock(df, source=provider_name)
        if not df.is_empty():
            df = df.with_columns(pl.lit(provider_name).alias("source"))
    except Exception as e:  # noqa: BLE001
        logger.warning("custom full_minute datetime 契约校验失败 (%s): %s", provider_name, e)
        return (pl.DataFrame(), 0)
    return (df, 1)


def fetch_minute_single(
    symbol: str,
    trade_date: date,
    asset_type: AssetType = "stock",
    *,
    capset: CapabilitySet,
    raw_basis: bool = False,
) -> pl.DataFrame:
    source = minute_source_stamp()
    key = (source, capset, symbol, trade_date, asset_type, raw_basis)

    def fetch():
        frame = _fetch_minute_single(symbol, trade_date, asset_type, capset=capset, raw_basis=raw_basis)
        if source != minute_source_stamp():
            raise WorkBusyError("分钟数据源配置已变化，请重新加载")
        return frame

    return _single_minute_work.run(key, fetch, ttl_s=2)


def _fetch_minute_single(
    symbol: str, trade_date: date, asset_type: AssetType, *, capset: CapabilitySet, raw_basis: bool,
) -> pl.DataFrame:
    """实时拉取单股单日分钟 K(不写入本地)。

    已选自定义源缺少能力或请求失败时 fail-closed，不混用来源。
    """
    from datetime import datetime
    # 北京时间窗口必须带时区: naive datetime 会被 .timestamp() 按服务器本地时区解释,
    # UTC 容器上窗口整体偏移 8 小时, 分时补拉必然为空。
    start_time = datetime(trade_date.year, trade_date.month, trade_date.day, 9, 25, 0, tzinfo=CN_TZ)
    end_time = datetime(trade_date.year, trade_date.month, trade_date.day, 15, 5, 0, tzinfo=CN_TZ)

    # 按用户当前选择的分钟数据源路由，避免无提示跨源。
    df = _try_custom_minute(
        [symbol], start_time=start_time, end_time=end_time,
        asset_type=asset_type, freq="1m",
    )
    return df


def fetch_adj_factor_single(
    symbol: str, *, asset_type: AssetType = "stock", capset: CapabilitySet | None = None, strict: bool = False,
    start_time: date | datetime | None = None,
) -> pl.DataFrame:
    """按已配置的数据源获取单标的除权因子，不写入本地。

    返回结构: symbol, trade_date, ex_factor。未覆盖或无事件时使用原价，查询失败向上抛出。
    与 _apply_adj_factor / compute_enriched 的 factors 参数格式一致。
    """
    provider_name = preferences.get_adj_factor_provider()
    from app.data_providers import custom

    if provider_name and custom.provider_has_dataset(provider_name, "adj_factor"):
        provider = custom.get_provider(provider_name)
        supports = getattr(provider, "supports_adj_factor", None)
        if callable(supports) and not supports(symbol, asset_type):
            logger.warning("除权因子 %s 未覆盖 %s %s，保留原价", provider_name, asset_type, symbol)
            return pl.DataFrame()
        # Built-in iFinD needs a covered price window, not full listing history,
        # for this on-demand read. Keep the latest-date QFQ anchor and other providers' requests.
        start = start_time if provider_name == "ifind" and custom.is_builtin(provider_name) else None
        return provider.get_adj_factors([symbol], start_time=start, end_time=None, asset_type=asset_type)
    if strict and adj_factor_store.provider_identity(provider_name) == adj_factor_store.IFIND_PRICE_ID:
        from app.plugins.ifind.factors import supports_adj_factor

        if supports_adj_factor(symbol, asset_type):
            raise ProviderRequestError("所选 iFinD 复权因子源不可用，请检查数据源配置")
    return pl.DataFrame()


def _as_beijing(d: datetime) -> datetime:
    """落盘的分钟 datetime 是北京墙钟 naive, 带上北京时区再交给取数窗口。

    naive 值经 _datetime_to_ms 会被 .timestamp() 按服务器本地时区解释, 与同
    窗口另一端的服务器本地时间混用后整体错位 (UTC 容器上错 8 小时)。
    """
    return d if d.tzinfo is not None else d.replace(tzinfo=CN_TZ)


def _latest_minute_datetime(repo: KlineRepository, asset_type: AssetType = "stock") -> datetime | None:
    """本地分钟 K 数据的最新时间 (北京时区)。"""
    try:
        table = "kline_etf_minute" if asset_type == "etf" else "kline_minute"
        res = repo.execute_one(f"SELECT max(datetime) FROM {table}")
        if res and res[0]:
            d = res[0]
            if isinstance(d, datetime):
                return _as_beijing(d)
            return _as_beijing(datetime.fromisoformat(str(d)))
    except Exception:  # noqa: BLE001
        pass
    return None


def _earliest_minute_datetime(repo: KlineRepository, asset_type: AssetType = "stock") -> datetime | None:
    """本地分钟 K 数据的最早时间 (北京时区, 用于向前扩展的起点)。"""
    try:
        table = "kline_etf_minute" if asset_type == "etf" else "kline_minute"
        res = repo.execute_one(f"SELECT min(datetime) FROM {table}")
        if res and res[0]:
            d = res[0]
            if isinstance(d, datetime):
                return _as_beijing(d)
            return _as_beijing(datetime.fromisoformat(str(d)))
    except Exception:  # noqa: BLE001
        pass
    return None


def _cleanup_null_datetime_minute(repo: KlineRepository) -> None:
    """检测并清除 datetime 全为 null 的旧版分钟 K 数据(迁移用)。"""
    minute_dir = repo.store.data_dir / "kline_minute"
    if not minute_dir.exists():
        return
    try:
        row = repo.execute_one(
            "SELECT count(*) AS total, count(datetime) AS non_null FROM kline_minute"
        )
        if row and row[0] > 0 and (row[1] is None or row[1] == 0):
            # 视图可能滞后于刚写入的分区，在写锁内按实际文件确认再清理。
            with repo._write_lock:
                for part in minute_dir.rglob("*.parquet"):
                    times = pl.read_parquet(part, glob=False, columns=["datetime"])["datetime"]
                    if len(times) and times.null_count() == len(times):
                        part.unlink()
    except Exception as e:  # noqa: BLE001
        logger.debug("minute cleanup check failed: %s", e)


def _migrate_symbol_to_date_partition(repo: KlineRepository, minute_table: str = "kline_minute") -> bool:
    """将旧版 symbol= 分区迁移为 date= 分区。迁移完成后删除旧目录。"""
    minute_dir = repo.store.data_dir / minute_table
    if next(minute_dir.glob("symbol=*/*.parquet"), None) is None:
        return False
    with repo._write_lock:
        sources = sorted(minute_dir.glob("symbol=*/*.parquet"))
        frames = []
        for part in sources:
            df = pl.read_parquet(part, glob=False)
            if "datetime" not in df.columns:
                raise ValueError(f"旧分钟分区缺少 datetime: {part.name}")
            symbol = part.parent.name.removeprefix("symbol=")
            df = df.with_columns(
                (pl.col("symbol").fill_null(symbol) if "symbol" in df.columns else pl.lit(symbol)).alias("symbol")
            )
            frames.append(df)
        if not frames:
            return False
        # 全部读入且写入成功才删除源文件。中途失败可以安全重试。
        added = _write_minute_partition(pl.concat(frames, how="diagonal_relaxed"), minute_dir, missing_only=True)
        for part in sources:
            part.unlink()
        for folder in {part.parent for part in sources}:
            if not any(folder.iterdir()):
                folder.rmdir()
        logger.info("minute-K migration done: %d rows added", added)
        return True


def sync_and_persist_minute(
    symbols: list[str],
    repo: KlineRepository,
    capset: CapabilitySet,
    days: int = 5,
    on_chunk_done: Callable[[int, int, str], None] | None = None,
    extend_backward: bool = False,
    force_full_days: bool = False,
    *,
    asset_type: AssetType | None = None,
    repair_date: date | None = None,
    date_range: tuple[date, date] | None = None,
    expected_source: MinuteSourceStamp | None = None,
    on_updated: Callable[[str], None] | None = None,
) -> int:
    """同步分钟 K 并存到 Parquet。返回写入行数。

    存储口径由基准标记决定 (services/minute_adjust): 存量未迁移 → SDK adjust=qfq
    前复权 (旧行为); 已迁移 → adjust='none' 原始价落盘, 复权读取时投影。
    使用 start_time / end_time 区间拉取, 确保所有标的覆盖同一时间段。
    on_chunk_done(current, total) 每个 chunk 完成后回调。
    force_full_days=True 时强制回溯 days 自然日 (不增量补, 用于个股补齐历史)。
    repair_date 指定北京时间的单日窗口，只补缺失记录，返回实际新增根数。
    date_range 按北京时间取指定起止日，过滤越界数据后分批合并。
    未指定资产类型时按维表拆分股票/ETF，分别取数、落盘与刷新视图。
    """
    if not symbols:
        return 0
    if date_range is not None and repair_date is not None:
        raise ValueError("指定日期范围与定日补缺须分别执行")
    source_stamp = minute_source_stamp()
    if expected_source is not None and source_stamp != expected_source:
        raise WorkBusyError("分钟数据源配置已变化，请重新补齐")
    if asset_type is None:
        etf_set = repo.get_etf_symbol_set()
        etf_symbols = [symbol for symbol in symbols if symbol in etf_set]
        if etf_symbols:
            stock_symbols = [symbol for symbol in symbols if symbol not in etf_set]
            written = 0
            for asset, group in (("stock", stock_symbols), ("etf", etf_symbols)):
                if group:
                    written += sync_and_persist_minute(
                        group, repo, capset, days=days, on_chunk_done=on_chunk_done,
                        extend_backward=extend_backward, force_full_days=force_full_days,
                        asset_type=asset, repair_date=repair_date, date_range=date_range,
                        expected_source=source_stamp, on_updated=on_updated,
                    )
            return written
        asset_type = "stock"
    if asset_type not in {"stock", "etf"}:
        raise ValueError("分钟落库同步仅支持股票和 ETF")

    minute_table = "kline_etf_minute" if asset_type == "etf" else "kline_minute"
    minute_provider = source_stamp.provider
    check_minute_write_basis(repo.store.data_dir, minute_provider)
    # 自定义源的能力和请求失败时都 fail-closed；共享能力集可能包含第三方源增补。
    _, resolve_err = _resolve_minute_provider(minute_provider)
    if resolve_err is not None:
        logger.warning(
            "custom minute provider %s resolution failed at sync_and_persist_minute: %s",
            minute_provider, resolve_err,
        )
        return 0

    # 迁移:旧版 _normalize_minute 未转换 timestamp→datetime,导致全部 datetime 为 null
    # 检测到后直接清除(这些数据无法使用)
    if asset_type == "stock" and date_range is None:
        if repair_date is None:
            _cleanup_null_datetime_minute(repo)
        # 迁移:旧版按 symbol= 分区转为 date= 分区
        _migrate_symbol_to_date_partition(repo)

    # 窗口两端统一为北京时区: 起止点会与本地分钟 K 的北京墙钟混用, 用服务器
    # 本地时间会让窗口整体错位 (UTC 容器上起点晚于终点, 增量补拉一个请求都发不出)。
    now = cn_now()

    selected_days = (repair_date, repair_date) if repair_date is not None else date_range
    if selected_days is not None:
        start_time, end_time = _minute_date_window(*selected_days, now)
        if end_time <= start_time:
            return 0
    else:
        end_time = now
        calendar_days = days
        last_dt = None
        if extend_backward:
            end_time = _earliest_minute_datetime(repo, asset_type) or now
            calendar_days = int(days * 7 / 5) + (10 if days > 41 else 0)
        elif force_full_days:
            calendar_days = int(days * 7 / 5) + 5
        else:
            last_dt = _latest_minute_datetime(repo, asset_type)
        # 只有追尾增量沿用精确分钟。历史首日从开盘前取，避免继承点击时刻。
        start_time = last_dt or datetime.combine(
            end_time.date() - timedelta(days=calendar_days), clock_time(9, 25), CN_TZ,
        )

    limit = resolve_limit(
        capset,
        Cap.KLINE_MINUTE_BATCH,
        default_batch=100,
        default_rpm=30,
        default_rpm_when_unset=False,
    )

    # 原生流式源每帧立即写盘, 核心不再积累全量;旧源仍保留 get_minute 返回契约。
    # 全量攒内存曾导致 1 年全市场分钟 K OOM 卡死 (3 亿行 / 数十 GB)。
    minute_dir = repo.store.data_dir / minute_table
    raw_basis = minute_adjust.minute_basis_is_raw(repo.store.data_dir)
    written = 0
    range_write_started = False

    def check_write_context() -> None:
        check_minute_write_basis(repo.store.data_dir, minute_provider)
        if raw_basis != minute_adjust.minute_basis_is_raw(repo.store.data_dir):
            raise WorkBusyError("分钟价格基准已变化，请重新补齐")
        if source_stamp != minute_source_stamp():
            raise WorkBusyError("分钟数据源配置已变化，请重新补齐")

    def _persist(seg_df: pl.DataFrame) -> None:
        nonlocal written, range_write_started
        if date_range is not None:
            seg_df = _valid_reload_minutes(seg_df, symbols, start_time, end_time)
            if seg_df.is_empty():
                return
            if not range_write_started:
                check_write_context()
                range_write_started = True
                # 新建日期分区前迁移旧布局，保留旧分区中未重拉的记录。
                _migrate_symbol_to_date_partition(repo, minute_table)
        elif repair_date is not None:
            seg_df = seg_df.filter(
                pl.col("symbol").is_in(symbols)
                & pl.col("datetime").is_between(start_time.replace(tzinfo=None), end_time.replace(tzinfo=None))
            )
        # 单股自动补齐可能与另一个补齐请求同时写同一日期分区。Windows 不允许
        # 替换仍被另一写入占用的临时文件,因此读-改-写必须复用仓库写锁。
        with repo._write_lock:
            check_write_context()
            if repair_date is not None:
                written += _write_minute_partition(seg_df, minute_dir, missing_only=True)
            else:
                written += _write_minute_partition(seg_df, minute_dir)

    segment_days = preferences.get_minute_sync_segment_days()
    try:
        sync_minute_batch(
            symbols, start_time=start_time, end_time=end_time,
            batch_size=limit.batch, rpm=limit.rpm,
            on_chunk_done=on_chunk_done,
            segment_trading_days=segment_days,
            on_segment=_persist,
            asset_type=asset_type,
            raw_basis=raw_basis,
        )
    finally:
        # 后续批次失败时，先前已落盘的股票/ETF 分区仍需可查询。
        if written or range_write_started:
            d = repo.store.data_dir
            repo.refresh_view(minute_table, parquet_glob(d / minute_table))
            if on_updated is not None:
                on_updated("minute")

    if written:
        logger.info("minute K synced: %d rows (%d symbols)", written, len(symbols))
    return written


def _minute_date_window(start_day: date, end_day: date, now: datetime) -> tuple[datetime, datetime]:
    start = datetime.combine(start_day, clock_time(9, 25), CN_TZ)
    end = min(datetime.combine(end_day, clock_time(15, 5), CN_TZ), now)
    return start, end


def _valid_reload_minutes(
    frame: pl.DataFrame, symbols: list[str], start: datetime, end: datetime,
) -> pl.DataFrame:
    if frame.is_empty():
        return frame
    required = set(CANONICAL_MINUTE_COLS) - {"amount"}
    if required - set(frame.columns):
        raise ProviderRequestError("分钟数据源缺少必要行情字段")
    timestamp = pl.col("datetime")
    time = timestamp.dt.time()
    return frame.filter(
        pl.col("symbol").is_in(symbols)
        & timestamp.is_between(start.replace(tzinfo=None), end.replace(tzinfo=None))
        & (timestamp == timestamp.dt.truncate("1m"))
        & (time.is_between(pl.time(9, 25), pl.time(11, 30)) | time.is_between(pl.time(13), pl.time(15)))
        & pl.all_horizontal(pl.col(c).is_finite() & (pl.col(c) > 0) for c in ("open", "high", "low", "close"))
        & (pl.col("high") >= pl.max_horizontal("open", "close", "low"))
        & (pl.col("low") <= pl.min_horizontal("open", "close"))
        & pl.col("volume").is_finite()
        & (pl.col("volume") >= 0)
    ).select(
        *(column for column in CANONICAL_MINUTE_COLS if column in frame.columns and column != "amount"),
        pl.when(pl.col("amount").is_finite() & (pl.col("amount") >= 0)).then(pl.col("amount")).alias("amount")
        if "amount" in frame.columns else pl.lit(None, dtype=pl.Float64).alias("amount"),
        *(["source"] if "source" in frame.columns else []),
    )


def _merge_reloaded_minute_day(existing: pl.DataFrame, incoming: pl.DataFrame) -> tuple[pl.DataFrame, int, int]:
    """只更新源返回且确有变化的分钟，保留缺省成交额和已有扩展列。"""
    if incoming.is_empty():
        return existing, 0, 0
    keys = ["symbol", "datetime"]
    incoming = incoming.unique(subset=keys, keep="last")
    if existing.is_empty():
        return incoming, incoming.height, 0

    existing = existing.with_columns(pl.col("datetime").cast(pl.Datetime("us")))
    values = [column for column in incoming.columns if column not in keys]
    original = existing.join(incoming.select(keys), on=keys, how="semi").unique(subset=keys, keep="last")
    previous = original.select(
        *keys,
        pl.lit(True).alias("_found"),
        *(
            (pl.col(column) if column in original.columns else pl.lit(None)).alias(f"_previous_{column}")
            for column in values
        ),
        *(column for column in original.columns if column not in incoming.columns),
    )
    compared = incoming.join(previous, on=keys, how="left").with_columns(
        pl.coalesce("amount", "_previous_amount").alias("amount")
    )
    changed = compared.filter(
        pl.col("_found").is_null()
        | pl.any_horizontal(pl.col(column).ne_missing(pl.col(f"_previous_{column}")) for column in values)
    )
    if changed.is_empty():
        return existing, 0, 0
    added = changed["_found"].null_count()
    updates = changed.drop("_found", *(f"_previous_{column}" for column in values))
    merged = pl.concat([existing.join(updates.select(keys), on=keys, how="anti"), updates], how="diagonal_relaxed")
    return merged, added, updates.height - added


def reload_minute_day(
    repo: KlineRepository, capset: CapabilitySet, day: date, groups: dict[AssetType, list[str]], *,
    on_chunk_done: Callable[[int, int, str], None], before_write: Callable[[], None],
    on_updated: Callable[[str], None] | None = None,
) -> dict[str, int]:
    """在一次任务内获取指定交易日，完整接收响应后按标的及分钟合并。"""
    from app.services.minute_gaps import estimate_missing_bars

    source = minute_source_stamp()
    check_minute_write_basis(repo.store.data_dir, source.provider)
    _, error = _resolve_minute_provider(source.provider)
    if error is not None:
        raise ProviderRequestError("当前分钟数据源不可用，请检查数据源配置")
    data_dir = repo.store.data_dir
    raw_basis = minute_adjust.minute_basis_is_raw(data_dir)
    now = cn_now()
    start, end = _minute_date_window(day, day, now)
    limit = resolve_limit(capset, Cap.KLINE_MINUTE_BATCH, default_batch=100, default_rpm=30,
                          default_rpm_when_unset=False)
    frames_by_table: dict[str, tuple[list[str], pl.DataFrame]] = {}

    for index, (asset_type, symbols) in enumerate(groups.items()):
        table = "kline_etf_minute" if asset_type == "etf" else "kline_minute"
        frames: list[pl.DataFrame] = []

        def collect(frame: pl.DataFrame, *, selected=symbols, collected=frames) -> None:
            valid = _valid_reload_minutes(frame, selected, start, end)
            if not valid.is_empty():
                collected.append(valid)

        def progress(done: int, total: int, _label: str, *, group_index=index) -> None:
            percent = int((group_index + min(done / max(total, 1), 1)) / len(groups) * 100)
            on_chunk_done(percent, 100, day.isoformat())

        if end > start:
            sync_minute_batch(
                symbols, start_time=start, end_time=end, batch_size=limit.batch, rpm=limit.rpm,
                on_chunk_done=progress, on_segment=collect, asset_type=asset_type, raw_basis=raw_basis,
            )
        incoming = pl.concat(frames, how="diagonal_relaxed") if frames else pl.DataFrame()
        frames_by_table[table] = symbols, incoming

    added = updated = received = missing = 0
    touched_tables: set[str] = set()

    def check_context() -> None:
        check_minute_write_basis(data_dir, source.provider)
        if source != minute_source_stamp() or raw_basis != minute_adjust.minute_basis_is_raw(data_dir):
            raise WorkBusyError("分钟数据源或价格基准已变化，请重新拉取")

    try:
        for table, (_, incoming) in frames_by_table.items():
            # 新建日期分区前接入原有迁移，否则直读日期分区会遮住旧分区同日数据。
            if not incoming.is_empty() and next((data_dir / table).glob("symbol=*/*.parquet"), None) is not None:
                before_write()
                check_context()
                if _migrate_symbol_to_date_partition(repo, table):
                    touched_tables.add(table)
        with repo._write_lock:
            before_write()
            check_context()
            for table, (symbols, incoming) in frames_by_table.items():
                path = data_dir / table / f"date={day}" / "part.parquet"
                existing = pl.read_parquet(path, glob=False) if path.exists() else pl.DataFrame()
                merged, inserted, replaced = _merge_reloaded_minute_day(existing, incoming)
                if inserted or replaced:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    _atomic_write_parquet(merged.sort(["symbol", "datetime"]), path)
                    touched_tables.add(table)
                added += inserted
                updated += replaced
                if not incoming.is_empty():
                    received += incoming.n_unique(subset=["symbol", "datetime"])
                missing += estimate_missing_bars(merged, day, symbols, now)
    finally:
        for table in sorted(touched_tables):
            repo.refresh_view(table, parquet_glob(data_dir / table))
        if touched_tables and on_updated is not None:
            on_updated("minute")

    return {
        "minute_rows": added + updated, "minute_added": added, "minute_updated": updated,
        "minute_received": received, "minute_missing": missing,
    }
