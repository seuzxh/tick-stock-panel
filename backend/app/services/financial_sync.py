"""按已选来源更新财务快照，保留可用于历史查询的原始版本。"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import polars as pl

from app.data_providers import registry
from app.data_providers.base import ProviderRequestError
from app.data_providers.runtime import CapabilitySet
from app.services import preferences, provider_routing
from app.services.financial_versions import FINANCIAL_TABLES, publish_versions
from app.services.fs_utils import atomic_write_parquet, atomic_write_text

logger = logging.getLogger(__name__)

_BATCH_SIZE = 100
_job_lock = threading.Lock()


def _get_symbols(data_dir: Path) -> list[str]:
    path = data_dir / "instruments/instruments.parquet"
    if not path.exists():
        return []
    try:
        catalog = pl.read_parquet(path, glob=False)
        for kind in ("asset_type", "type"):
            if kind in catalog.columns:
                catalog = catalog.filter(pl.col(kind) == "stock")
        return catalog["symbol"].drop_nulls().unique(maintain_order=True).to_list()
    except (OSError, pl.exceptions.PolarsError):
        logger.warning("读取股票目录失败")
        return []


@dataclass(frozen=True)
class _Route:
    name: str
    provider: object
    stamp: tuple
    cancel: threading.Event | None = None

    @classmethod
    def capture(cls, cancel: threading.Event | None = None) -> _Route:
        with provider_routing.routing_lock, preferences.mutation():
            provider_routing.ensure_market_ready()
            provider = registry.require_provider("financial")
            config = getattr(provider, "config", None)
            digest = hashlib.sha256(repr(config).encode()).hexdigest()
            stamp = (*preferences.data_source_stamp(), digest)
            return cls(preferences.get_financial_provider(), provider, stamp, cancel)

    def check(self) -> None:
        if self.cancel is not None and self.cancel.is_set():
            raise ProviderRequestError("财务同步已取消")
        current = _Route.capture()
        if self.name != current.name or self.provider is not current.provider or self.stamp != current.stamp:
            raise ProviderRequestError("财务来源或配置已变化，请重新同步")

    @contextmanager
    def guard(self):
        with provider_routing.routing_lock, preferences.mutation():
            self.check()
            yield


class FinancialSyncAbortedError(ProviderRequestError):
    pass


def financial_available(capset: CapabilitySet, name: str | None = None) -> bool:
    try:
        selected = _Route.capture()
        return bool(selected.name) and (name is None or name == selected.name)
    except ProviderRequestError:
        return False


def _fetch_table(
    table: str,
    symbols: list[str],
    capset: CapabilitySet,
    latest_only: bool = True,
    *,
    route: _Route | None = None,
) -> pl.DataFrame:
    if not symbols:
        return pl.DataFrame()
    try:
        route = route or _Route.capture()
        df = route.provider.get_financials(table, symbols, latest_only=latest_only)
        if df.is_empty() or not {"symbol", "period_end"} <= set(df.columns):
            return pl.DataFrame()
        df = df.filter(pl.col("symbol").is_in(symbols) & pl.col("period_end").is_not_null())
        if "asset_type" in df.columns:
            df = df.filter(pl.col("asset_type") == "stock")
        else:
            df = df.with_columns(pl.lit("stock").alias("asset_type"))
        if "observed_at" not in df.columns:
            df = df.with_columns(pl.lit(datetime.now(UTC)).alias("observed_at"))
        return df
    except Exception as exc:  # noqa: BLE001 - isolate provider failures per batch
        if (
            route is not None
            and route.name == "ifind"
            and (
                getattr(exc, "kind", None) in {"business", "configuration"}
                or getattr(exc, "status_code", None) in {401, 403, 429}
            )
        ):
            raise FinancialSyncAbortedError("iFinD 财务请求被拒绝，已停止本轮同步") from None
        logger.warning("财务 %s %s 请求失败: %s", table, symbols, type(exc).__name__)
        return pl.DataFrame()


def _write_table(table: str, df: pl.DataFrame, data_dir: Path) -> int:
    if df.is_empty() or "symbol" not in df.columns:
        return 0

    # 写入 Parquet (全量覆盖)
    out_dir = data_dir / "financials" / table
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / "part.parquet"
    atomic_write_parquet(df, out_file)

    logger.info("sync_%s done: %d records written", table, len(df))
    return len(df)


def _merge_report_history(*frames: pl.DataFrame) -> pl.DataFrame:
    """按 (symbol, period_end) 合并各报告期, 同期多行逐列取最新非空值。

    语义(区分"覆盖"与"填空"): 每列独立取 announce_date 最新的非空值 —
    新同步行有值则覆盖旧值, 新行缺的列(如 fuyao 不提供的字段)由旧行补齐,
    该合并仅用于最新展示，历史查询逐版选取整行。
    无 announce_date 的帧按输入顺序, 后写优先(与旧行为 keep="last" 一致);
    公告日为空视为最旧, 不得压过带公告日的行。
    """
    valid = [
        frame
        for frame in frames
        if not frame.is_empty() and {"symbol", "period_end"} <= set(frame.columns)
    ]
    if not valid:
        return pl.DataFrame()
    merged = (
        pl.concat(valid, how="diagonal_relaxed")
        .filter(pl.col("symbol").is_not_null() & pl.col("period_end").is_not_null())
    )
    sort_keys = ["symbol", "period_end"] + (
        ["announce_date"] if "announce_date" in merged.columns else []
    )
    if "revision_date" in merged.columns and "announce_date" in merged.columns:
        from app.services.financial_versions import revision_order

        merged = merged.with_columns(revision_order(merged).alias("_revision"))
        sort_keys = ["symbol", "period_end", "_revision"]
    if "observed_at" in merged.columns:
        sort_keys.append("observed_at")
    # 公告日为空排在最前: 排到最后会让"公告日未知"的旧行在逐列 last() 时胜出,
    # 产出 announce_date 是新公告、数值却是旧值的自相矛盾行。symbol/period_end
    # 已在上面过滤掉空值, 不受该参数影响。
    merged = merged.sort(sort_keys, nulls_last=False, maintain_order=True).drop("_revision", strict=False)
    value_cols = [c for c in merged.columns if c not in ("symbol", "period_end")]
    return (
        merged.group_by("symbol", "period_end")
        .agg([pl.col(c).drop_nulls().last() for c in value_cols])
        .sort(["symbol", "period_end"])
    )


def table_coverage(root: Path, table: str) -> dict:
    path = root / "financial_versions" / table / "status.json"
    try:
        status = json.loads(path.read_text(encoding="utf-8"))
        return status if isinstance(status, dict) else {}
    except (OSError, ValueError):
        return {}


def _profile(route: _Route, symbol: str) -> pl.DataFrame:
    try:
        row = route.provider.get_profile(symbol)
        if row.get("symbol") == symbol and row.get("asset_type") == "stock":
            return pl.DataFrame([{**row, "source": route.name}], infer_schema_length=None)
    except Exception as exc:  # noqa: BLE001 - isolate provider failures per batch
        logger.warning("公司资料 %s 请求失败: %s", symbol, type(exc).__name__)
    return pl.DataFrame()


def _sync_history_table_for_symbols(
    table: str, symbols: list[str], data_dir: Path, capset: CapabilitySet, route: _Route,
) -> int:
    """Checkpoint successful batches. Retry gaps before beginning a new full round."""
    directory = data_dir / "financial_versions" / table
    directory.mkdir(parents=True, exist_ok=True)
    signature = hashlib.sha256(repr((route.name, route.stamp, symbols)).encode()).hexdigest()
    previous = table_coverage(data_dir, table)
    pending = directory / signature
    pending.mkdir(exist_ok=True)
    existing = get_financial_df(data_dir, table)
    known = set()
    if "symbol" in existing.columns:
        if "source" in existing.columns:
            existing_source = existing.filter(pl.col("source") == route.name)
        else:
            existing_source = existing
        known = set(existing_source["symbol"].to_list())

    # Persist each batch independently so resuming does not require another upstream call.
    frames = [pl.read_parquet(path, glob=False) for path in sorted(pending.glob("*.parquet"))]
    done = {symbol for frame in frames for symbol in frame["symbol"].to_list()}
    retry = (
        previous.get("signature") == signature and previous.get("state") == "partial"
        and not previous.get("retry")
    )
    if retry:
        done.update(set(symbols).intersection(known) - set(previous["missing"]))

    def status(state: str) -> None:
        missing = [s for s in symbols if s not in done]
        info = {"source": route.name, "requested": len(symbols), "succeeded": len(done),
                "missing": missing, "state": state, "signature": signature, "retry": retry}
        atomic_write_text(directory / "status.json", json.dumps(info))

    remaining = [symbol for symbol in symbols if symbol not in done]
    # AKShare must revisit older periods to observe corrections, including after a source switch.
    if route.name == "akshare":
        known.clear()
    try:
        route.check()
        for latest_only in (False, True):
            group = [s for s in remaining if (s in known) == latest_only]
            for start in range(0, len(group), _BATCH_SIZE):
                batch = group[start : start + _BATCH_SIZE]
                received = []
                size = 1 if route.name == "akshare" else _BATCH_SIZE
                for offset in range(0, len(batch), size):
                    route.check()
                    chunk = batch[offset : offset + size]
                    if table == "profiles":
                        df = _profile(route, chunk[0])
                    else:
                        df = _fetch_table(table, chunk, capset, latest_only, route=route)
                    if not df.is_empty():
                        received.append(df)
                route.check()
                if received:
                    frame = pl.concat(received, how="diagonal_relaxed")
                    atomic_write_parquet(frame, pending / f"{len(frames):06}.parquet")
                    frames.append(frame)
                    done.update(frame["symbol"].to_list())
                status("running")
        rows = 0
        if frames:
            frame = pl.concat(frames, how="diagonal_relaxed")
            if table == "profiles":
                merged = pl.concat([existing, frame], how="diagonal_relaxed").unique("symbol", keep="last")
                with route.guard():
                    rows = _write_table(table, merged, data_dir)
            else:
                rows = publish_versions(data_dir, table, route.name, frame, guard=route.guard)
        with route.guard():
            status("complete" if symbols and len(done) == len(symbols) else "partial")
        for path in pending.glob("*.parquet"):
            path.unlink()
        return rows
    except (OSError, pl.exceptions.PolarsError):
        done.clear()
        status("failed")
        raise
    except FinancialSyncAbortedError:
        done.clear()
        status("failed")
        for path in pending.glob("*.parquet"):
            path.unlink()
        raise
    except ProviderRequestError:
        logger.warning("财务 %s 已停止，来源或配置已变化", table)
        done.clear()
        status("cancelled")
        for path in pending.glob("*.parquet"):
            path.unlink()
        return 0


def _sync(data_dir: Path, capset: CapabilitySet, table: str | None, *, route: _Route | None = None,
          on_success=None) -> dict[str, int]:
    if not _job_lock.acquire(blocking=False):
        return {"_skipped": 1}
    try:
        route = route or _Route.capture()
        symbols = _get_symbols(data_dir)
        result = {}
        for name in ([table] if table else FINANCIAL_TABLES):
            if name not in FINANCIAL_TABLES:
                return {}
            route.check()
            result[name] = _sync_history_table_for_symbols(name, symbols, data_dir, capset, route)
            if result[name] and on_success:
                on_success(name)
            if name == "shares" and route.name == "akshare" and hasattr(route.provider, "get_profile"):
                _sync_history_table_for_symbols("profiles", symbols, data_dir, capset, route)
        return result
    except ProviderRequestError as exc:
        logger.warning("财务同步停止: %s", exc)
        return {}
    finally:
        _job_lock.release()


def sync_metrics(data_dir: Path, capset: CapabilitySet) -> int:
    return _sync(data_dir, capset, "metrics").get("metrics", 0)


def sync_income(data_dir: Path, capset: CapabilitySet) -> int:
    return _sync(data_dir, capset, "income").get("income", 0)


def sync_balance_sheet(data_dir: Path, capset: CapabilitySet) -> int:
    return _sync(data_dir, capset, "balance_sheet").get("balance_sheet", 0)


def sync_cash_flow(data_dir: Path, capset: CapabilitySet) -> int:
    return _sync(data_dir, capset, "cash_flow").get("cash_flow", 0)


def sync_shares(data_dir: Path, capset: CapabilitySet) -> int:
    return _sync(data_dir, capset, "shares").get("shares", 0)


def sync_all(data_dir: Path, capset: CapabilitySet) -> dict[str, int]:
    return _sync(data_dir, capset, None)


def get_financial_df(data_dir: Path, table: str) -> pl.DataFrame:
    """读取本地财务 Parquet。"""
    path = data_dir / "financials" / table / "part.parquet"
    if not path.exists():
        return pl.DataFrame()
    try:
        from app.services.financial_versions import legacy_metrics

        frame = pl.read_parquet(path, glob=False)
        if table == "metrics" and "_ratios_decimal" in frame.columns:
            return legacy_metrics(frame)
        return frame
    except (OSError, pl.exceptions.PolarsError) as e:
        logger.warning("读取 financials/%s 失败: %s", table, e)
        return pl.DataFrame()


# ================================================================
# 调度器
# ================================================================

class FinancialScheduler:
    """独立调度器: 每周同步 metrics, 财务表支持手动同步。"""

    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._running = False
        self._cancel = threading.Event()
        self._data_dir: Path | None = None
        self._capset: CapabilitySet | None = None
        self._lock = threading.Lock()
        self._last_sync: dict[str, str] = {}  # {table: iso_timestamp}
        # 手动同步(run_now)是否正在进行。前端据此显示"同步中"并防重复点击。
        self._is_syncing = False

    def start(self, data_dir: Path, capset: CapabilitySet, *, auto_schedule: bool = False) -> None:
        """初始化调度器，并按需启动周期同步后台任务。

        auto_schedule=False (默认): 仅初始化 (设置数据目录/能力 + 恢复 last_sync),
            供 /api/financials/sync/* 手动同步使用, 不启动自动调度。
        auto_schedule=True: 额外启动每周一次的 metrics 自动同步 (启动后 60s 首跑)。
        """
        self._cancel = threading.Event()
        self._data_dir = data_dir
        self._capset = capset
        # 从持久化恢复上次同步时间: 重启后前端仍能显示真实最后同步时间,而非"尚未同步"
        try:
            restored = dict(preferences.get_financial_sync_times())
            # 老用户迁移兜底: 若某表在 preferences 无记录但 parquet 已存在(升级前同步过),
            # 用 parquet 文件的修改时间作为同步时间并补写持久化。
            for table in FINANCIAL_TABLES:
                if table in restored:
                    continue
                parquet = data_dir / "financials" / table / "part.parquet"
                if parquet.exists():
                    mtime = datetime.fromtimestamp(parquet.stat().st_mtime, tz=UTC).isoformat()
                    restored[table] = mtime
                    preferences.set_financial_sync_time(table, mtime)
                    logger.info("FinancialScheduler backfilled last_sync for %s from parquet mtime", table)
            self._last_sync = restored
            if self._last_sync:
                logger.info("FinancialScheduler restored last_sync: %s", list(self._last_sync.keys()))
        except Exception as e:  # noqa: BLE001
            logger.warning("restore financial_sync_times failed: %s", e)

        if not auto_schedule or not financial_available(capset):
            # 仅初始化 (手动同步用), 不启动周期任务。
            logger.info("FinancialScheduler initialized (auto-schedule disabled; manual sync only)")
            return

        self._running = True
        self._task = asyncio.create_task(self._run_loop())
        logger.info("FinancialScheduler started (auto-schedule enabled)")

    def _record_sync(self, table: str) -> None:
        """记录一张表的同步完成时间: 更新内存 + 持久化到 preferences.json。

        持久化确保即使重启,前端 /status 仍返回真实的最后同步时间,
        不会错误地显示"尚未同步"。
        """
        ts = datetime.now(UTC).isoformat()
        self._last_sync[table] = ts
        try:
            preferences.set_financial_sync_time(table, ts)
        except Exception as e:  # noqa: BLE001
            logger.warning("persist financial_sync_time(%s) failed: %s", e)

    def update_capabilities(self, capset: CapabilitySet) -> None:
        self._capset = capset

    def stop(self) -> None:
        self._cancel.set()
        self._running = False
        if self._task:
            self._task.cancel()
            self._task = None
        logger.info("FinancialScheduler stopped")

    async def _run_loop(self) -> None:
        """每周执行一次 metrics 同步。"""
        try:
            while self._running:
                # 首次启动等 60s, 之后每 7 天执行一次
                await asyncio.sleep(60)
                if not self._running:
                    break
                self.trigger("metrics")

                # 等待下一次 (7天)
                for _ in range(7 * 24 * 60):  # 每分钟检查一次 _running
                    if not self._running:
                        break
                    await asyncio.sleep(60)

        except asyncio.CancelledError:
            pass

    def _run_body(self, table: str | None, route: _Route) -> dict[str, int]:
        return _sync(self._data_dir, self._capset, table, route=route, on_success=self._record_sync)

    def run_now(self, table: str | None = None) -> dict[str, int]:
        """同步执行一次同步(阻塞调用线程)。

        ⚠ 全量同步需数分钟,务必在后台线程调用,不要直接在 HTTP 请求线程里阻塞,
        否则请求会长时间 pending 直至被浏览器/代理超时掐断(表现为"点击无反应")。
        HTTP 接口应调用 trigger() 立即返回,再让前端轮询 /status.syncing 看进度。

        用 _is_syncing 标志防并发:若已有同步在进行,本次直接跳过,
        避免重复请求拖慢服务端 / 触发上游限流。
        """
        if self._data_dir is None:
            return {}
        try:
            route = _Route.capture(self._cancel)
        except ProviderRequestError:
            return {}
        with self._lock:
            if self._is_syncing:
                logger.info("financial sync skipped: already running")
                return {"_skipped": 1}
            self._is_syncing = True
        try:
            return self._run_body(table, route)
        finally:
            with self._lock:
                self._is_syncing = False

    def trigger(self, table: str | None = None) -> dict[str, int]:
        """触发一次同步(非阻塞,立即返回)。

        在后台线程执行同步体,HTTP 请求无需等待。
        返回 {"started": True/False}:
          - False = 能力不足或已有同步在进行(被防并发跳过)
          - True  = 已在后台开始,前端应轮询 /status.syncing 观察进度

        ⚠ _is_syncing 在此处置 True(持锁),确保 trigger 返回时前端轮询
        /status 已能看到 syncing=True,无竞态窗口;同时防止快速重复点击
        启动多个后台线程。后台线程复用 _run_body 执行真正的同步逻辑。
        """
        if self._data_dir is None:
            return {"started": False, "reason": "调度器尚未初始化"}
        try:
            route = _Route.capture(self._cancel)
        except ProviderRequestError as exc:
            return {"started": False, "reason": str(exc)}
        with self._lock:
            if self._is_syncing:
                logger.info("financial sync trigger skipped: already running")
                return {"started": False, "reason": "already running"}
            # 持锁置位:保证 trigger 返回前 syncing 已为 True
            self._is_syncing = True

        def _bg() -> None:
            try:
                self._run_body(table, route)
            except Exception as e:
                logger.exception("background financial sync failed: %s", e)
            finally:
                with self._lock:
                    self._is_syncing = False

        t = threading.Thread(target=_bg, name="financial-sync", daemon=True)
        try:
            t.start()
        except RuntimeError:
            with self._lock:
                self._is_syncing = False
            raise
        logger.info("financial sync triggered in background: table=%s", table or "all")
        return {"started": True}

    @property
    def is_syncing(self) -> bool:
        """手动同步是否正在进行(供 /status 返回,前端据此显示"同步中")。"""
        with self._lock:
            return self._is_syncing

    @property
    def last_sync(self) -> dict[str, str]:
        return dict(self._last_sync)


# 全局单例
financial_scheduler = FinancialScheduler()
