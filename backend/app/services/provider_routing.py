"""Persist the workspace's routing generation before any market job starts."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import time
import uuid
from contextlib import ExitStack, contextmanager
from pathlib import Path
from threading import Event, RLock

from app.services import legacy_market, minute_adjust, preferences
from app.services.fs_utils import atomic_write_text
from app.services.heavy_job_limiter import shared_heavy_job_limiter

logger = logging.getLogger(__name__)
routing_lock = RLock()
publishing = Event()


@contextmanager
def _publication():
    with routing_lock:
        publishing.set()
        try:
            yield
        finally:
            publishing.clear()



_HISTORY = {"kline_daily_enriched": "stock", "kline_etf_enriched": "etf"}
_MINUTE_TABLES = ("kline_minute", "kline_etf_minute")
_FACTORS = ("adj_factor", "adj_factor_etf")


def needs_minute_migration(root: Path) -> bool:
    return not minute_adjust.minute_basis_is_raw(root) and any(
        next((root / table).rglob("*.parquet"), None) for table in _MINUTE_TABLES
    )


def refresh_gxquotes_gateway() -> None:
    """Reload the saved gateway under routing_lock before publishing runtime capabilities."""
    from app.data_providers import custom

    custom.refresh_plugin("gxquotes")
    if preferences.load().get("last_fetch_ms") and preferences.get_realtime_data_provider() == "gxquotes":
        preferences.save({"last_fetch_ms": 0})


def invalidate_market_caches(state) -> None:
    """Drop live frames and status, retaining historical data and the user's polling switches."""
    from app.api import indices

    with indices._index_minute_cache_lock:
        indices._index_minute_cache.clear()
    for name in ("quote_service", "minute_refresh", "depth_service"):
        reset = getattr(getattr(state, name, None), "reset_source_cache", None)
        if reset:
            reset()
    repo = getattr(state, "repo", None)
    if repo is not None:
        repo.clear_cache()
        repo.refresh_cache(background=True)


def _legacy_workspace(root: Path) -> bool:
    # DataStore creates empty table directories on every fresh installation.
    # Only persisted user/market data counts, never empty directories or a new auth file.
    from app import secrets_store

    if set(secrets_store.load()).intersection(legacy_market.RETIRED_SECRETS):
        return True
    if any((root / name).is_file() for name in (
        "user_data/preferences.json", "user_data/watchlist.parquet", "capabilities.json",
    )):
        return True
    if any((root / "plugins").glob("*/state.json")):
        return True
    return any(
        next((root / table).rglob("*.parquet"), None)
        for table in (*_MINUTE_TABLES, *_HISTORY, "kline_daily", "kline_etf_daily", "kline_index_daily",
                      "instruments", "adj_factor", "financials")
    )


_unversioned_root: Path | None = None


def routing_version(saved: dict) -> int:
    from app.config import settings

    return legacy_market.checked_version(saved, _unversioned_root == settings.data_dir)


def migration_pending(saved: dict | None = None) -> bool:
    from app.data_providers.capabilities import DEFAULT_ROUTES

    saved = preferences.load() if saved is None else saved
    return routing_version(saved) < 3 or any(legacy_market.is_retired(saved.get(k)) for k in DEFAULT_ROUTES)


def ensure_market_ready() -> None:
    if migration_pending():
        from app.data_providers.base import ProviderRequestError
        raise ProviderRequestError("旧行情配置待迁移，请先在数据源设置中确认迁移")


def migration_preview(root: Path) -> dict:
    from app.data_providers.capabilities import DEFAULT_ROUTES
    from app.plugins.gxquotes import gateway

    path = root / "user_data" / "preferences.json"
    saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    version = legacy_market.checked_version(saved, root == _unversioned_root)
    market_pending = version < 3 or any(legacy_market.is_retired(saved.get(k)) for k in DEFAULT_ROUTES)
    target = legacy_market.plan_routes(
        saved, legacy=version == 1, factors_verified=bool(DEFAULT_ROUTES["adj_factor_provider"]),
    )
    from app.config import settings

    if root.resolve() == settings.data_dir.resolve():
        url, origin = gateway.configured_gateway()
    else:
        secrets = root / "user_data" / "secrets.json"
        values = json.loads(secrets.read_text(encoding="utf-8")) if secrets.exists() else {}
        if not isinstance(values, dict):
            raise ValueError("行情网关配置损坏")
        local = str(values.get(gateway.SECRET) or "").strip()
        url = local or os.getenv("KLINE_API_BASE_URL", settings.kline_api_base_url).strip()
        origin = "local" if local else ("env" if url else "none")
    blockers = []
    if market_pending and "gxquotes" in target.values():
        try:
            gateway.validate_url(url)
        except (ValueError, RuntimeError, gateway.httpx.InvalidURL):
            blockers.append("请先配置可用的 GXQuotes 网关")
    if any(legacy_market.fuyao_replacement(k, saved.get(k)) for k in legacy_market.IFIND_FIELDS):
        from app.data_providers import custom

        required = {"adj_factor" if key == "adj_factor_provider" else "financial"
                    for key in ("adj_factor_provider", "financial_data_provider")
                    if legacy_market.fuyao_replacement(key, saved.get(key))}
        if not any(p["name"] == "ifind" and p.get("origin") == "builtin" and p.get("available")
                   and required.issubset(p.get("datasets", [])) for p in custom.list_plugins()):
            blockers.append("请先配置内置 iFinD 并确认所需数据能力可用")
    state = [version, {k: saved[k] for k in (*DEFAULT_ROUTES, legacy_market.CALENDAR_KEY) if k in saved}, target,
             url, origin, minute_adjust.minute_basis_is_raw(root), blockers]
    revision = hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()
    calendar_only = not market_pending and legacy_market.CALENDAR_KEY in target
    return {"pending": market_pending or calendar_only, "calendar_only": calendar_only,
            "revision": revision, "target": target, "blockers": blockers}


def initialize_routes(root: Path) -> dict:
    """Recover before activation. A preview never overwrites original user choices."""
    global _unversioned_root
    with routing_lock, preferences.mutation():
        path = root / "user_data" / "preferences.json"
        saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        legacy_market.checked_version(saved, False)
        _recover_interrupted(root)
        _unversioned_root = None
        if "provider_routes_version" not in saved:
            if _legacy_workspace(root):
                _unversioned_root = root
            else:
                minute_adjust.mark_minute_basis_raw(root)
                preferences.save({"provider_routes_version": 3})
        elif not migration_pending(saved):
            prepare_empty_minutes(root)
        return migration_preview(root)


class MigrationBlockedError(Exception):
    """The user can resolve the issue without losing the original routes."""


def prepare_empty_minutes(root: Path) -> None:
    if (
        "gxquotes" in (preferences.get_minute_data_provider(), preferences.get_full_minute_data_provider())
        and not minute_adjust.minute_basis_is_raw(root) and not needs_minute_migration(root)
    ):
        minute_adjust.mark_minute_basis_raw(root)


def _sync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _sync_table(table: Path) -> None:
    for folder, _, names in os.walk(table, topdown=False):
        for name in names:
            # Windows _commit requires a writable file descriptor.
            with (Path(folder) / name).open("r+b" if os.name == "nt" else "rb") as stream:
                os.fsync(stream.fileno())
        _sync_directory(Path(folder))


def _move(source: Path, target: Path) -> None:
    source.rename(target)
    _sync_directory(target.parent)
    _sync_directory(source.parent)


def _finish_publication(root: Path, job: Path) -> None:
    """Preferences are committed. Cleanup is idempotent and retried before startup."""
    from app import secrets_store

    try:
        _sync_directory(root / "user_data")
        secrets_store.clear(*legacy_market.RETIRED_SECRETS, durable=True)
        (root / "capabilities.json").unlink(missing_ok=True)
        _sync_directory(root)
        (job / "publishing").unlink(missing_ok=True)
        _sync_directory(job)
    except (OSError, ValueError):
        logger.warning("迁移已发布，重启时将重试旧配置清理")


def _recover_interrupted(root: Path) -> None:
    base = root / "provider_migrations"
    if base.is_symlink():
        raise MigrationBlockedError("迁移目录不能使用符号链接")
    for job in [base / "gxquotes-v2", *sorted(base.glob("gxquotes-v3-*"))]:
        if job.is_symlink() or (job / "previous").is_symlink():
            raise MigrationBlockedError("迁移目录不能使用符号链接")
        marker = job / "publishing"
        if not marker.is_file():
            continue
        saved = preferences.load()
        if job.name == "gxquotes-v2" and saved.get("provider_routes_version") in (2, 3):
            marker.unlink()
            continue
        if saved.get("provider_migration_id") == job.name and saved.get("provider_routes_version") == 3:
            _finish_publication(root, job)
            continue
        for table in (*_MINUTE_TABLES, *_HISTORY, *_FACTORS):
            old = job / "previous" / table
            if old.is_symlink():
                raise MigrationBlockedError("原分区备份不能使用符号链接")
            if old.is_dir():
                live = root / table
                if live.exists():
                    _move(live, job / f"aborted-{table}-{uuid.uuid4().hex}")
                _move(old, live)
                if table in _HISTORY:
                    from app.enriched_generation import bump_enriched_generation
                    bump_enriched_generation(root, _HISTORY[table])
        marker.unlink()
        job.rename(job.with_name("aborted-" + str(time.time_ns())))


@contextmanager
def _pause_writers(state):
    # Lock order follows the background workers. Do not hold preferences while
    # draining an in-flight quote that may be saving its last successful timestamp.
    with ExitStack() as guard:
        guard.enter_context(shared_heavy_job_limiter.slot("exclusive", timeout=1))
        quotes = getattr(state, "quote_service", None)
        for service, lock_name in ((quotes, "_fetch_lock"),
                                   (getattr(state, "minute_refresh", None), "_round_lock"),
                                   (state.repo, "_write_lock")):
            if service is not None:
                lock = getattr(service, lock_name)
                if not lock.acquire(timeout=5):
                    raise MigrationBlockedError("行情写入任务仍在运行，请等待本轮结束后重试")
                guard.callback(lock.release)
        yield


def _stage_minutes(root: Path, job: Path) -> None:
    staged = job / "stage"
    for table in _MINUTE_TABLES:
        src = root / table
        src.mkdir(parents=True, exist_ok=True)
        # The legacy converter only knows date=<day>/part.parquet. Failing here
        # prevents it from marking an older symbol-partitioned store as raw.
        if src.is_symlink() or any(
            p.is_symlink() or (p.suffix == ".parquet" and (
                p.name != "part.parquet" or p.parent.parent != src or not p.parent.name.startswith("date=")
            )) for p in src.rglob("*")
        ):
            raise MigrationBlockedError("发现不支持的旧分钟分区，请先整理为按日分区")
        shutil.copytree(src, staged / table)
    try:
        result = minute_adjust.migrate_minute_to_raw(staged, daily_data_dir=root, strict_anchors=True)
    except ValueError as error:
        raise MigrationBlockedError("分钟库日期或价格校验失败，请检查原分区") from error
    if not result["marked"]:
        raise MigrationBlockedError("分钟库迁移未通过，请补齐股票、ETF 的日线与收盘分钟后重试")


def _stage_raw_history(root: Path, job: Path) -> list[str]:
    import polars as pl

    from app.indicators.pipeline import stage_raw_daily_history

    tables = []
    for table, asset in _HISTORY.items():
        old = root / table
        if not next(old.rglob("*.parquet"), None):
            continue
        output = job / ("rebuild-" + asset)
        rebuilt = output / "kline_daily_enriched"
        try:
            stage_raw_daily_history(root, output, asset)
            # Refuse orphaned dates and symbols instead of silently shrinking history.
            for part in old.rglob("*.parquet"):
                replacement = rebuilt / part.relative_to(old)
                before = pl.read_parquet(part, columns=["symbol"], glob=False)
                after = pl.read_parquet(replacement, columns=["symbol"], glob=False)
                if before.join(after, on="symbol", how="anti").height:
                    raise ValueError("缺少原始记录")
        except Exception as exc:
            raise MigrationBlockedError("原价日线重建失败，请检查空间和股票、ETF 原始日线，或保留复权因子") from exc
        target = job / "stage" / table
        target.parent.mkdir(parents=True, exist_ok=True)
        rebuilt.rename(target)
        tables.append(table)
    return tables


def factor_history_present(root: Path) -> bool:
    return any(next((root / name).rglob("*.parquet"), None) for name in (*_FACTORS, *_HISTORY))


def factor_switch_requires_migration(root: Path, updates: dict) -> bool:
    return ("adj_factor_provider" in updates
            and updates["adj_factor_provider"].lower() != preferences.get_adj_factor_provider()
            and factor_history_present(root))


def migrate_routes(state, expected_revision: str, *, route_updates: dict | None = None) -> dict[str, str]:
    """Publish a confirmed preview with the preferences file as the commit point."""
    with _publication(), ExitStack() as maintenance:
        quotes = getattr(state, "quote_service", None)
        if quotes and not quotes.is_paused():
            maintenance.enter_context(quotes.paused())
        before = preferences.load().get("provider_migration_id")
        try:
            return _publish_routes(state, expected_revision, route_updates)
        finally:
            if preferences.load().get("provider_migration_id") != before:
                # Quote/minute reset methods take their own non-reentrant worker locks.
                invalidate_market_caches(state)


def _publish_routes(state, expected_revision: str, route_updates: dict | None) -> dict[str, str]:
    from app.data_providers.capabilities import DEFAULT_ROUTES, build_capability_matrix

    root = state.repo.store.data_dir
    with _pause_writers(state), preferences.mutation():
        _recover_interrupted(root)
        preview = migration_preview(root)
        upgrading = route_updates is None
        calendar_only = preview["calendar_only"]
        if (preview["pending"] != upgrading and not calendar_only) or expected_revision != preview["revision"]:
            raise MigrationBlockedError("行情源设置已变更，请刷新后重新确认")
        if upgrading and preview["blockers"]:
            raise MigrationBlockedError(preview["blockers"][0])
        target = {**preview["target"], **(route_updates or {})}
        if not upgrading:
            target.pop(legacy_market.CALENDAR_KEY, None)
        market_upgrade = upgrading and not calendar_only
        rows = build_capability_matrix(target)["capabilities"] if market_upgrade else []
        if any(r["effective"] == "gxquotes" and not r["usable"] for r in rows):
            raise MigrationBlockedError("请先配置并验证内置 GXQuotes 网关，再迁移行情源")

        from app.plugins.gxquotes import gateway

        config = gateway.configured_gateway()
        if market_upgrade and "gxquotes" in target.values():
            try:
                gateway.probe(config[0], public_only=config[1] != "env")
            except Exception:  # noqa: BLE001 — never expose upstream addresses or credentials
                raise MigrationBlockedError("GXQuotes 网关测试失败，原行情源已保留") from None

        job = root / "provider_migrations" / ("gxquotes-v3-" + uuid.uuid4().hex)
        previous = job / "previous"
        previous.mkdir(parents=True)
        try:
            prefs = preferences.load()
            keys = {*DEFAULT_ROUTES, legacy_market.CALENDAR_KEY, "provider_routes_version", "last_fetch_ms"}
            snapshot = {k: prefs[k] for k in keys if k in prefs}
            atomic_write_text(previous / "routes.json", json.dumps(snapshot), durable=True)
            atomic_write_text(job / "publishing", job.name, durable=True)
            _sync_directory(job.parent)
            _sync_directory(root)
            tables = []
            if market_upgrade and not minute_adjust.minute_basis_is_raw(root):
                _stage_minutes(root, job)
                tables.extend(_MINUTE_TABLES)
            # Never combine historical factors from different origins. Keep the old
            # partitions as private backups and publish raw prices until backfill.
            old_factor = (prefs.get("adj_factor_provider", legacy_market.RETIRED_ID if routing_version(prefs) == 1 else "")
                          if upgrading else preferences.get_adj_factor_provider())
            if (not upgrading or market_upgrade) and (old_factor or "") != target["adj_factor_provider"]:
                tables.extend(_stage_raw_history(root, job))
                for name in _FACTORS:
                    if (root / name).is_symlink():
                        raise MigrationBlockedError("因子目录不能使用符号链接")
                    if (root / name).is_dir():
                        (job / "stage" / name).mkdir(parents=True)
                        tables.append(name)
            if config != gateway.configured_gateway():
                raise MigrationBlockedError("迁移期间网关配置已变更，请重试")
            if migration_preview(root)["revision"] != expected_revision:
                raise MigrationBlockedError("行情源设置已变更，请刷新后重新确认")
            for table in tables:
                _sync_table(job / "stage" / table)
                _move(root / table, previous / table)
                _move(job / "stage" / table, root / table)
                if table in _HISTORY:
                    from app.enriched_generation import bump_enriched_generation
                    bump_enriched_generation(root, _HISTORY[table])
            # Implicit defaults remain implicit. Research jobs require an explicit selection.
            if upgrading and calendar_only:
                updates = {legacy_market.CALENDAR_KEY: target[legacy_market.CALENDAR_KEY]}
            else:
                routes = (route_updates if route_updates is not None else
                          {k: v for k, v in target.items() if k in prefs or v != DEFAULT_ROUTES.get(k)})
                updates = {**routes, "last_fetch_ms": 0}
            preferences.save({**updates, "provider_routes_version": 3, "provider_migration_id": job.name})
        except Exception:
            # A failed directory sync can leave the new file visible. Never roll back
            # its partitions or remove the recovery journal until persistence is certain.
            preferences._invalidate_cache()
            saved = json.loads((root / "user_data/preferences.json").read_text(encoding="utf-8")) if (
                root / "user_data/preferences.json"
            ).is_file() else {}
            if saved.get("provider_migration_id") != job.name:
                _recover_interrupted(root)
                raise
            logger.warning("行情配置已切换，正在重试目录持久化")
            _sync_directory(root / "user_data")
        try:
            rebuild = getattr(state.repo, "rebuild_views", None)
            if rebuild:
                rebuild()
        except Exception:
            logger.warning("已发布新行情，重启时将重建视图并重试清理")
        else:
            _finish_publication(root, job)
    return target
