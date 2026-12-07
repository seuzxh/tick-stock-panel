"""Publish and read verified auction partitions; readers never contact a provider."""
from __future__ import annotations

import hashlib
import io
import json
import tempfile
import threading
from contextlib import suppress
from copy import deepcopy
from datetime import date, datetime, time
from functools import lru_cache
from pathlib import Path

import polars as pl

from app.market_time import CN_TZ, cn_now
from app.services.ext_data import (
    ExtConfigStore,
    _invalidate_ext_derived,
    apply_config_mapping,
    cast_df_to_schema,
    empty_ext_dataframe,
)
from app.services.fs_utils import atomic_write_text

CONFIG_ID = 'ext_auction_scan'
COLLECTOR_ID = 'auction_scan.market_925'
RULE_VERSION = 'auction-925-v1'
RULE_TEXT = 'GXQuotes 09:25 竞价扫描 · 参考价较昨收涨幅 ≥5% 且竞价量比 ≥10（竞价量×240/此前完整5个交易日日均量，量单位：手）'


def _window(stamp: datetime, day: date) -> bool:
    stamp = stamp.astimezone(CN_TZ)
    return stamp.date() == day and time(9, 25) <= stamp.time() < time(9, 30)


def _valid_metadata(meta: dict, day: date, *, fixed_rule: bool = True) -> bool:
    try:
        boards = meta['boards']
        return bool(
            meta['source'] == 'gxquotes' and meta['rule_version'] == RULE_VERSION
            and meta['semantics_verified'] is True and meta['trade_date'] == day.isoformat()
            and meta['failed_batches'] == 0 and meta['total_batches'] > 0
            and 0 < meta['sample_count'] <= meta['universe_count']
            and meta['sample_count'] / meta['universe_count'] >= .95
            and meta['coverage'] == meta['sample_count'] / meta['universe_count']
            and boards and all(b['expected'] > 0 and .95 <= b['received'] / b['expected'] <= 1
                               for b in boards.values())
            and sum(b['expected'] for b in boards.values()) == meta['universe_count']
            and sum(b['received'] for b in boards.values()) == meta['sample_count']
            and _window(datetime.fromisoformat(meta['collected_at']), day)
            and (not fixed_rule or (meta['min_open_gap_pct'] == .05 and meta['min_auction_vol_ratio'] == 10))
        )
    except (KeyError, TypeError, ValueError, ZeroDivisionError, AttributeError):
        return False


_ROW_SCHEMA = {
    "symbol": pl.String, "trade_date": pl.String, "name": pl.String,
    "auction_price": pl.Float64, "prev_close": pl.Float64, "auction_volume": pl.Float64,
    "auction_vol_ratio": pl.Float64, "open_gap_pct": pl.Float64, "collected_at": pl.String,
}


def _matching_metadata(directory: Path, payload: bytes) -> dict | None:
    marker = json.loads((directory / 'complete.json').read_text(encoding='utf-8'))
    day = date.fromisoformat(directory.name.removeprefix('date='))
    # v1 compatibility is read-only; new publications prepare at most two records.
    records = marker.get('records', []) if marker.get('format_version') == 2 else [marker]
    checksum = hashlib.sha256(payload).hexdigest()
    for record in records:
        if (isinstance(record, dict) and _valid_metadata(record, day)
                and record.get('parquet_sha256') == checksum):
            return record
    return None


def publish_scan(result, config, data_dir: Path, day: date, *, keep_strategy_cache=False) -> int:
    """Prepare checksum records, then atomically commit the canonical Parquet.

    The prepared marker accepts the previous and candidate byte digests. Before
    the one Parquet replacement every reader sees the old accepted data; after
    it every reader sees the new data. A crash on either side preserves a complete
    accepted partition. Candidate files are not included in Parquet globs.
    """
    from app.market_repository import replace_with_retry
    from app.services.trading_day import is_trading_day

    meta = dict(result.completion_metadata or {})
    if (result.partial_errors or result.skipped_reason or not result.replace_partition
            or not _valid_metadata(meta, day, fixed_rule=config.id == CONFIG_ID)):
        raise ValueError('竞价扫描未通过完整性验收，拒绝发布')
    if config.mode != 'timeseries' or (config.pull and config.pull.time_field):
        raise ValueError('竞价扫描需要无盘中时间字段的每日分区配置')
    if not _window(cn_now(), day) or is_trading_day(cn_now()) is not True:
        raise ValueError('竞价扫描已离开当日交易发布窗口')
    rows = list(result.rows)
    if any(r.get('trade_date') != day.isoformat() for r in rows):
        raise ValueError('竞价扫描行日期与分区不一致')
    store = ExtConfigStore(Path(data_dir))
    if store.get(config.id) is None:
        raise ValueError('竞价扩展表配置不存在')
    frame = pl.DataFrame(rows, infer_schema_length=None) if rows else empty_ext_dataframe(config)
    if rows:
        frame = apply_config_mapping(frame, config, Path(data_dir))
    frame = cast_df_to_schema(frame, config.fields)
    # User-editable mappings and field types must not change accepted values or
    # identities. In particular, never let generic de-duplication hide lost hits.
    if (any(frame.schema.get(key) != dtype for key, dtype in _ROW_SCHEMA.items())
            or frame.height != len(rows) or frame['symbol'].n_unique() != len(rows)
            or (rows and sorted(frame.select(list(rows[0])).to_dicts(), key=lambda r: r['symbol'])
                != sorted(rows, key=lambda r: r['symbol']))):
        raise ValueError('扩展表映射或字段配置改变了已验收竞价结果')
    directory = Path(data_dir) / 'ext_data' / config.id / 'timeseries' / f'date={day}'
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / 'part.parquet'
    previous = None
    if path.exists():
        # Unmarked historical data is never promoted to a success record.
        with suppress(OSError, ValueError, TypeError, AttributeError):
            previous = _matching_metadata(directory, path.read_bytes())
    with tempfile.NamedTemporaryFile(dir=directory, prefix='auction-', suffix='.tmp', delete=False) as stream:
        candidate = Path(stream.name)
    try:
        frame.write_parquet(candidate)
        meta.update(row_count=frame.height, parquet_sha256=hashlib.sha256(candidate.read_bytes()).hexdigest())
        records = [meta]
        if previous and previous['parquet_sha256'] != meta['parquet_sha256']:
            records.insert(0, previous)
        if not _window(cn_now(), day):
            raise ValueError('竞价扫描写入时已离开发布窗口')
        atomic_write_text(directory / 'complete.json', json.dumps(
            {'format_version': 2, 'trade_date': day.isoformat(), 'records': records}, ensure_ascii=False,
        ))
        if not _window(cn_now(), day):
            raise ValueError('竞价扫描提交时已离开发布窗口')
        replace_with_retry(candidate, path)
    finally:
        candidate.unlink(missing_ok=True)
    _invalidate_ext_derived(Path(data_dir), keep_strategy_cache=keep_strategy_cache)
    return frame.height


def _signature(path: Path) -> tuple:
    st = path.stat()
    return st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino


# One small proof per partition, replaced when either file changes. This cache
# does not compete with the bounded payload cache when listing a long history.
_PROOF_LOCK = threading.Lock()
_PROOFS: dict[Path, tuple[tuple, dict | None]] = {}


def _partition_proof(directory: Path, signature: tuple) -> dict | None:
    with _PROOF_LOCK:
        cached = _PROOFS.get(directory)
        if cached and cached[0] == signature:
            return cached[1]
    try:
        proof = _matching_metadata(directory, (directory / 'part.parquet').read_bytes())
    except (OSError, ValueError, TypeError, AttributeError):
        proof = None
    with _PROOF_LOCK:
        _PROOFS[directory] = (signature, proof)
    return proof


@lru_cache(maxsize=128)
def _read_partition(directory: Path, signature: tuple) -> dict | None:
    del signature
    try:
        day = date.fromisoformat(directory.name.removeprefix('date='))
        payload = (directory / 'part.parquet').read_bytes()
        meta = _matching_metadata(directory, payload)
        if meta is None:
            return None
        frame = pl.read_parquet(io.BytesIO(payload))
        if any(frame.schema.get(key) != dtype for key, dtype in _ROW_SCHEMA.items()) or frame.height != meta.get('row_count'):
            return None
        rows = frame.to_dicts()
        if any(r['trade_date'] != day.isoformat() for r in rows):
            return None
        rows.sort(key=lambda r: (-r['open_gap_pct'], -r['auction_vol_ratio'], r['symbol']))
        return {'rows': rows, 'metadata': meta}
    except (OSError, ValueError, TypeError, KeyError, AttributeError, pl.exceptions.PolarsError):
        return None


def get_auction_scan(data_dir: Path, target: date | None = None, *, include_dates: bool = True) -> dict:
    root = Path(data_dir) / 'ext_data' / CONFIG_ID / 'timeseries'
    accepted = {}
    directories = (root.glob('date=*') if include_dates else
                   [root / f'date={target.isoformat()}'] if target else [])
    for directory in directories:
        try:
            signature = (_signature(directory / 'part.parquet'), _signature(directory / 'complete.json'))
        except OSError:
            continue
        if _partition_proof(directory, signature) is not None:
            accepted[directory.name[5:]] = (directory, signature)
    dates = sorted(accepted, reverse=True)
    chosen = target.isoformat() if target else (dates[0] if dates else None)
    config = ExtConfigStore(Path(data_dir)).get(CONFIG_ID)
    enabled = bool(config and config.pull and config.pull.enabled)
    status = config.pull.last_status if config and config.pull else None
    payload = dict(state='not_collected' if target else 'source_unavailable',
                   trade_date=chosen, dates=dates, rows=[], message='',
                   source='gxquotes', rule=RULE_TEXT, enabled=enabled)
    record = _read_partition(*accepted[chosen]) if chosen in accepted else None
    if record is not None:
        payload.update(state='success' if record['rows'] else 'empty',
                       rows=deepcopy(record['rows']), metadata=deepcopy(record['metadata']),
                       message=f'{chosen} 完整扫描，命中 {len(record["rows"])} 只。')
        return payload
    if status in ('error', 'partial'):
        message = '最近一次采集失败或不完整，未发布；不代表当日零命中。'
    elif status == 'skipped':
        message = '最近一次调度已跳过，未发布；请在交易日 09:25–09:30 窗口内验收。'
    elif not enabled:
        message = '自动采集未启用；GXQuotes 竞价价量映射待现场验收。'
    else:
        message = 'GXQuotes 竞价价量映射待现场验收，尚无已验收扫描。'
    payload['message'] = (f'{chosen} 未采集到已验收完整扫描。' if target else '') + message
    return payload


def build_recap_context(data_dir: Path, target: date) -> str:
    """No fallback to another date, legacy list, or an unverified partition."""
    try:
        scan = get_auction_scan(data_dir, target, include_dates=False)
        if scan['state'] not in ('success', 'empty'):
            return ''
        lines = [f"{scan['trade_date']} {RULE_TEXT}"]
        if scan['state'] == 'empty':
            lines.append('当日完整扫描已验收，零命中。')
        else:
            lines.append(f"完整扫描命中 {len(scan['rows'])} 只。")
            for row in scan['rows']:
                lines.append(
                    f"{row['symbol']} {row.get('name') or ''}：09:25 参考价 {row['auction_price']:g} 元，"
                    f"竞价量 {row['auction_volume']:g} 手，参考价较昨收涨幅 {row['open_gap_pct']:.2%}，"
                    f"竞价量比 {row['auction_vol_ratio']:g} 倍"
                )
        return '\n'.join(lines)
    except (OSError, ValueError, TypeError, KeyError):
        return ''
