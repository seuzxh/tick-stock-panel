"""Publish and read verified auction partitions; readers never contact a provider."""
from __future__ import annotations

import hashlib
import io
import json
from copy import deepcopy
from datetime import date, datetime, time
from functools import lru_cache
from pathlib import Path

import polars as pl

from app.market_time import CN_TZ, cn_now
from app.services.ext_data import ExtConfigStore, rows_to_parquet
from app.services.fs_utils import atomic_write_text

CONFIG_ID = 'ext_auction_scan'
COLLECTOR_ID = 'auction_scan.market_925'
RULE_VERSION = 'auction-925-v1'
RULE_TEXT = 'GXQuotes 09:25 竞价扫描 · 高开 ≥5% 且竞价量比 ≥10（竞价量×240/此前完整5个交易日日均量，量单位：手）'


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


def publish_scan(result, config, data_dir: Path, day: date, *, keep_strategy_cache=False) -> int:
    """Called within ext_data's serialized IO worker after full validation.

    Parquet is atomically replaced first, then the checksum-bound marker. Readers
    reject a mismatch during this short interval. A marker write failure restores
    the previous bytes; a process crash leaves unmarked/mismatched data invisible.
    """
    from app.services.trading_day import is_trading_day

    meta = dict(result.completion_metadata or {})
    if (result.partial_errors or result.skipped_reason or not result.replace_partition
            or not _valid_metadata(meta, day, fixed_rule=config.id == CONFIG_ID)):
        raise ValueError('竞价扫描未通过完整性验收，拒绝发布')
    if config.mode != 'timeseries' or (config.pull and config.pull.time_field):
        raise ValueError('竞价扫描需要无盘中时间字段的每日分区配置')
    if not _window(cn_now(), day) or is_trading_day(cn_now()) is not True:
        raise ValueError('竞价扫描已离开当日交易发布窗口')
    if any(r.get('trade_date') != day.isoformat() for r in result.rows):
        raise ValueError('竞价扫描行日期与分区不一致')
    # ConfigStore validates identifiers before any filesystem access.
    store = ExtConfigStore(Path(data_dir))
    if store.get(config.id) is None:
        raise ValueError('竞价扩展表配置不存在')
    directory = Path(data_dir) / 'ext_data' / config.id / 'timeseries' / f'date={day}'
    path = directory / 'part.parquet'
    previous = path.read_bytes() if path.exists() else None
    try:
        count = rows_to_parquet(
            list(result.rows), config, Path(data_dir), day, allow_empty=True,
            replace_partition=True, keep_strategy_cache=keep_strategy_cache,
        )
        if not _window(cn_now(), day):
            raise ValueError('竞价扫描写入时已离开发布窗口')
        meta.update(row_count=count, parquet_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        atomic_write_text(directory / 'complete.json', json.dumps(meta, ensure_ascii=False))
    except Exception:
        if previous is not None:
            from app.market_repository import replace_with_retry
            temporary = path.with_name('part.restore.tmp')
            temporary.write_bytes(previous)
            replace_with_retry(temporary, path)
        else:
            path.unlink(missing_ok=True)
        raise
    return count


def _signature(path: Path) -> tuple:
    st = path.stat()
    return st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino


@lru_cache(maxsize=128)
def _read_partition(directory: Path, signature: tuple) -> dict | None:
    del signature  # Both file signatures invalidate cached checksums and rows.
    try:
        day = date.fromisoformat(directory.name.removeprefix('date='))
        meta = json.loads((directory / 'complete.json').read_text(encoding='utf-8'))
        if not isinstance(meta, dict) or not _valid_metadata(meta, day):
            return None
        payload = (directory / 'part.parquet').read_bytes()
        if hashlib.sha256(payload).hexdigest() != meta.get('parquet_sha256'):
            return None
        # Parse exactly the bytes hashed, never re-open the path after validation.
        frame = pl.read_parquet(io.BytesIO(payload))
        required = {'symbol', 'trade_date', 'auction_price', 'prev_close', 'auction_volume',
                    'auction_vol_ratio', 'open_gap_pct', 'collected_at'}
        if not required <= set(frame.columns) or frame.height != meta.get('row_count'):
            return None
        rows = frame.to_dicts()
        if any(r['trade_date'] != day.isoformat() for r in rows):
            return None
        rows.sort(key=lambda r: (-r['open_gap_pct'], -r['auction_vol_ratio'], r['symbol']))
        return {'rows': rows, 'metadata': meta}
    except (OSError, ValueError, TypeError, KeyError, pl.exceptions.PolarsError):
        return None


def get_auction_scan(data_dir: Path, target: date | None = None) -> dict:
    root = Path(data_dir) / 'ext_data' / CONFIG_ID / 'timeseries'
    accepted = {}
    if root.exists():
        for directory in root.glob('date=*'):
            try:
                signature = (_signature(directory / 'part.parquet'), _signature(directory / 'complete.json'))
            except OSError:
                continue
            record = _read_partition(directory, signature)
            if record is not None:
                accepted[directory.name[5:]] = record
    dates = sorted(accepted, reverse=True)
    chosen = target.isoformat() if target else (dates[0] if dates else None)
    config = ExtConfigStore(Path(data_dir)).get(CONFIG_ID)
    enabled = bool(config and config.pull and config.pull.enabled)
    status = config.pull.last_status if config and config.pull else None
    payload = dict(state='not_collected' if target else 'source_unavailable',
                   trade_date=chosen, dates=dates, rows=[], message='',
                   source='gxquotes', rule=RULE_TEXT, enabled=enabled)
    if chosen in accepted:
        record = accepted[chosen]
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
        scan = get_auction_scan(data_dir, target)
        if scan['state'] not in ('success', 'empty'):
            return ''
        lines = [f"{scan['trade_date']} {RULE_TEXT}"]
        if scan['state'] == 'empty':
            lines.append('当日完整扫描已验收，零命中。')
        else:
            lines.append(f"完整扫描命中 {len(scan['rows'])} 只。")
            for row in scan['rows']:
                lines.append(
                    f"{row['symbol']} {row.get('name') or ''}：竞价价 {row['auction_price']:g} 元，"
                    f"竞价量 {row['auction_volume']:g} 手，高开 {row['open_gap_pct']:.2%}，"
                    f"竞价量比 {row['auction_vol_ratio']:g} 倍"
                )
        return '\n'.join(lines)
    except (OSError, ValueError, TypeError, KeyError):
        return ''
