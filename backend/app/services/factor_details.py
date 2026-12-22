"""Explicitly reconcile implemented distributions against existing price events."""

import hashlib
import json
import math
import uuid
from decimal import Decimal

import polars as pl

from app.data_providers import custom
from app.parquet import parquet_glob
from app.services import adj_factor_store, kline_sync, pipeline_jobs, preferences
from app.services.heavy_job_limiter import shared_heavy_job_limiter
from app.services.shared_work import WorkBusyError
from app.strategy import paper


def _version(path):
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return stat.st_ino, stat.st_size, stat.st_mtime_ns


def _match(event, stored):
    reference = event.pop('reference_price')
    close, cash = event['prev_close'], event['dividend']
    event['cash_adjusted_close'] = None
    if close and cash is not None:
        adjusted = (Decimal(str(close)) - Decimal(str(cash))) / (1 + Decimal(str(event['bonus'] or 0)))
        event['cash_adjusted_close'] = float(adjusted)
    if stored is None or not reference or not close:
        return False
    ratio = stored['ex_factor']
    if not ratio or not math.isclose(ratio, close / reference, rel_tol=1e-10):
        return False
    return all(stored.get(k) is None or stored[k] == event[k] for k in kline_sync.ADJ_DETAIL_COLS)


def reconcile(repo, symbol: str, year: int, account: str | None, expected_revision: str | None) -> dict:
    source = kline_sync.pin_history_source('adj_factor')
    try:
        if source.name != 'ifind' or source.provider is not custom.get_bundled_provider('ifind'):
            raise ValueError
    except ValueError:
        raise WorkBusyError('请先选择并配置内置 iFinD 复权因子来源') from None
    if account is not None:
        paper.validate_account_id(account)
    root = repo.store.data_dir
    path = root / 'adj_factor' / 'all.parquet'
    if path.is_symlink() or path.parent.is_symlink():
        raise WorkBusyError('因子文件或目录不能是符号链接')
    version = _version(path)
    events = source.provider.get_factor_details(symbol, year)
    estimates = paper.preview_entitlements(root, account, symbol, events) if account else [None] * len(events)
    identity = adj_factor_store.IFIND_PRICE_ID
    factors = adj_factor_store.load_selected_factors(path, identity) if events else pl.DataFrame()
    existing = {}
    if not factors.is_empty():
        for row in factors.filter(pl.col('symbol') == symbol).iter_rows(named=True):
            if row['trade_date'] in existing:
                raise WorkBusyError('本地因子日期重复，请先检查因子数据')
            existing[row['trade_date']] = row
    changes = []
    for event, estimate in zip(events, estimates, strict=True):
        stored = existing.get(event['trade_date'])
        event['entitlement'] = estimate
        event['matched'] = _match(event, stored)
        if event['matched'] and any(stored.get(k) != event[k] for k in kline_sync.ADJ_DETAIL_COLS):
            changes.append({**{k: stored[k] for k in ('symbol', 'trade_date', 'ex_factor')},
                            **{k: event[k] for k in kline_sync.ADJ_DETAIL_COLS}})
    revision = None
    if changes:
        state = [symbol, year, account, source.generation, source.stamp, version, events, changes]
        revision = hashlib.sha256(json.dumps(state, default=str, sort_keys=True, allow_nan=False).encode()).hexdigest()
    result = dict(symbol=symbol, year=year, events=events, written=0, revision=revision)
    if expected_revision is not None and expected_revision != revision:
        raise WorkBusyError('事件或本地因子已变化，请重新查询后确认')
    if expected_revision is None:
        with source.publication():
            if _version(path) != version:
                raise WorkBusyError('本地因子已更新，请重新查询')
        return result

    owner = 'factor-details-' + uuid.uuid4().hex
    if not pipeline_jobs.try_acquire_run_slot(owner):
        raise WorkBusyError('数据任务正在运行，请稍后重新查询')
    try:
        with shared_heavy_job_limiter.slot('exclusive', timeout=0):
            keys = ['symbol', 'trade_date', 'ex_factor']
            updates = pl.DataFrame(changes, schema={
                'symbol': pl.String, 'trade_date': pl.Date, 'ex_factor': pl.Float64,
                **dict.fromkeys(kline_sync.ADJ_DETAIL_COLS, pl.Float64),
            })
            # A detail correction cannot add/remove a price event or rewrite its ratio.
            prepared = kline_sync._align_adj_factor_frame(factors).update(updates, on=keys, how='left')
            with source.publication(), preferences.mutation():
                if _version(path) != version or not adj_factor_store.matches_provider(path, identity):
                    raise WorkBusyError('本地因子已更新，请重新查询')
                kline_sync._atomic_write_parquet(prepared, path, metadata={adj_factor_store.PROVIDER_KEY: identity})
            result.update(written=len(changes), revision=None)
            if not repo.refresh_view('adj_factor', parquet_glob(path.parent)):
                raise WorkBusyError('明细已写入，但因子视图刷新失败，请刷新数据视图后核对')
        return result
    finally:
        pipeline_jobs.release_run_slot(owner)
