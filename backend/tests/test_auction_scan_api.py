"""Read-only accepted partition contract; all fixtures are synthetic."""
import hashlib
import json
from datetime import date, datetime
from types import SimpleNamespace

import polars as pl
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.market_recap import router
from app.custom.auction_scan import build_default_auction_scan_config
from app.extensions.contracts import ExtCollectorResult
from app.market_time import CN_TZ
from app.services.ext_data import ExtConfigStore, rows_to_parquet

DAY = date(2026, 4, 15)


def result(rows=True):
    records = ({'symbol': '000001.SZ', 'trade_date': DAY.isoformat(), 'name': '示例',
                'auction_price': 10.5, 'prev_close': 10.0, 'auction_volume': 1000.0,
                'auction_vol_ratio': 10.0, 'open_gap_pct': .05,
                'collected_at': '2026-04-15T09:25:05+08:00'},) if rows else ()
    return ExtCollectorResult(rows=records, completion_metadata={
        'source': 'gxquotes', 'rule_version': 'auction-925-v1', 'semantics_verified': True,
        'trade_date': DAY.isoformat(), 'sample_count': 1, 'universe_count': 1,
        'coverage': 1.0, 'failed_batches': 0, 'total_batches': 1,
        'boards': {'深主板': {'expected': 1, 'received': 1}},
        'collected_at': '2026-04-15T09:25:05+08:00',
        'min_open_gap_pct': .05, 'min_auction_vol_ratio': 10.0,
    })


@pytest.fixture
def env(tmp_path, monkeypatch):
    from app.data_providers import custom
    from app.services import trading_day
    monkeypatch.setattr(custom, 'get_provider', lambda *a: pytest.fail('reader must never call provider'))
    monkeypatch.setattr(trading_day, 'is_trading_day', lambda *a: True)
    cfg = build_default_auction_scan_config()
    ExtConfigStore(tmp_path).create(cfg)
    app = FastAPI()
    app.include_router(router)
    app.state.repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    return tmp_path, cfg, TestClient(app)


def publish(env, monkeypatch, rows=True):
    from app.services import auction_scan_context as svc
    root, cfg, _ = env
    monkeypatch.setattr(svc, 'cn_now', lambda: datetime(2026, 4, 15, 9, 25, 6, tzinfo=CN_TZ))
    svc.publish_scan(result(rows), cfg, root, DAY)
    return root / 'ext_data/ext_auction_scan/timeseries/date=2026-04-15'


def test_unavailable_and_invalid_date_are_distinct(env):
    _, _, client = env
    body = client.get('/api/market-recap/auction-scan').json()
    assert body['state'] == 'source_unavailable'
    assert body['dates'] == [] and body['rows'] == []
    assert client.get('/api/market-recap/auction-scan?date=wrong').status_code == 400


@pytest.mark.parametrize('rows, state', [(True, 'success'), (False, 'empty')])
def test_published_partition_visible_while_disabled_and_exact_date(env, monkeypatch, rows, state):
    path = publish(env, monkeypatch, rows)
    marker = json.loads((path / 'complete.json').read_text())['records'][-1]
    assert marker['parquet_sha256'] == hashlib.sha256((path / 'part.parquet').read_bytes()).hexdigest()
    _, _, client = env
    body = client.get('/api/market-recap/auction-scan').json()
    assert body['state'] == state
    assert body['trade_date'] == '2026-04-15'
    assert body['dates'] == ['2026-04-15']
    assert len(body['rows']) == int(rows)
    missing = client.get('/api/market-recap/auction-scan?date=2026-04-14').json()
    assert missing['state'] == 'not_collected'
    assert missing['trade_date'] == '2026-04-14' and missing['rows'] == []
    if not rows:
        assert pl.read_parquet(path / 'part.parquet').schema['auction_price'] == pl.Float64


@pytest.mark.parametrize('damage', ['no_marker', 'checksum', 'source', 'rule', 'date', 'partial', 'threshold'])
def test_unaccepted_partition_never_listed(env, monkeypatch, damage):
    path = publish(env, monkeypatch)
    marker_path = path / 'complete.json'
    marker = json.loads(marker_path.read_text())
    if damage == 'no_marker':
        marker_path.unlink()
    elif damage == 'checksum':
        (path / 'part.parquet').write_bytes(b'not parquet')
    else:
        key, value = {'source': ('source', 'other'), 'rule': ('rule_version', 'unknown'),
                      'date': ('trade_date', '2026-04-14'), 'partial': ('failed_batches', 1),
                      'threshold': ('min_open_gap_pct', .01)}[damage]
        marker['records'][-1][key] = value
        marker_path.write_text(json.dumps(marker))
    body = env[2].get('/api/market-recap/auction-scan').json()
    assert body['dates'] == [] and body['rows'] == []
    assert body['state'] == 'source_unavailable'


def test_legacy_unmarked_partition_is_not_accepted(env):
    root, cfg, client = env
    rows_to_parquet(list(result().rows), cfg, root, DAY)
    assert client.get('/api/market-recap/auction-scan').json()['dates'] == []


def test_repeat_publish_replaces_hits_with_typed_empty(env, monkeypatch):
    publish(env, monkeypatch)
    publish(env, monkeypatch, False)
    body = env[2].get('/api/market-recap/auction-scan').json()
    assert body['state'] == 'empty' and body['rows'] == []
    assert body['dates'] == ['2026-04-15']


def test_marker_failure_restores_previous_success(env, monkeypatch):
    from app.services import auction_scan_context as svc
    path = publish(env, monkeypatch)
    before = (path / 'part.parquet').read_bytes()
    def fail(*args, **kwargs):
        raise OSError('simulated disk failure')
    monkeypatch.setattr(svc, 'atomic_write_text', fail)
    with pytest.raises(OSError):
        svc.publish_scan(result(False), env[1], env[0], DAY)
    assert (path / 'part.parquet').read_bytes() == before
    assert env[2].get('/api/market-recap/auction-scan').json()['state'] == 'success'


def test_partial_result_does_not_replace_previous_success(env, monkeypatch):
    from app.services import auction_scan_context as svc
    path = publish(env, monkeypatch)
    before = (path / 'part.parquet').read_bytes()
    with pytest.raises(ValueError):
        svc.publish_scan(ExtCollectorResult(rows=(), partial_errors=('failed',)), env[1], env[0], DAY)
    assert (path / 'part.parquet').read_bytes() == before


def test_publish_rechecks_window_after_worker_finishes(env, monkeypatch):
    from app.services import auction_scan_context as svc
    publish(env, monkeypatch)
    monkeypatch.setattr(svc, 'cn_now', lambda: datetime(2026, 4, 15, 9, 30, tzinfo=CN_TZ))
    with pytest.raises(ValueError, match='窗口'):
        svc.publish_scan(result(False), env[1], env[0], DAY)
    assert env[2].get('/api/market-recap/auction-scan').json()['state'] == 'success'


@pytest.mark.parametrize('rows', [True, False])
def test_ai_context_reads_only_same_day_accepted_data(env, monkeypatch, rows):
    from app.services import auction_scan_context as svc
    publish(env, monkeypatch, rows)
    assert svc.build_recap_context(env[0], date(2026, 4, 14)) == ''
    text = svc.build_recap_context(env[0], DAY)
    assert 'GXQuotes' in text and '09:25' in text and '≥5%' in text and '≥10' in text
    assert '2026-04-15' in text and '同花顺' not in text and '回测' not in text
    assert ('10.5' in text and '1000' in text) if rows else '零命中' in text


def test_ai_suppresses_unmarked_partial_and_failed_scan(env, monkeypatch):
    from app.services import auction_scan_context as svc
    path = publish(env, monkeypatch)
    (path / 'complete.json').unlink()
    assert svc.build_recap_context(env[0], DAY) == ''


def test_write_that_crosses_window_restores_previous_partition(env, monkeypatch):
    from app.services import auction_scan_context as svc
    path = publish(env, monkeypatch)
    before = (path / 'part.parquet').read_bytes()
    original = pl.DataFrame.write_parquet
    def slow_write(*args, **kwargs):
        outcome = original(*args, **kwargs)
        monkeypatch.setattr(svc, 'cn_now', lambda: datetime(2026, 4, 15, 9, 30, tzinfo=CN_TZ))
        return outcome
    monkeypatch.setattr(pl.DataFrame, 'write_parquet', slow_write)
    with pytest.raises(ValueError, match='窗口'):
        svc.publish_scan(result(False), env[1], env[0], DAY)
    assert (path / 'part.parquet').read_bytes() == before


def test_interrupted_publish_preserves_previous_accepted_bytes(env, monkeypatch):
    from app.services import auction_scan_context as svc
    path = publish(env, monkeypatch)
    before = (path / 'part.parquet').read_bytes()
    def crash(*args, **kwargs):
        raise KeyboardInterrupt('simulated process death')
    monkeypatch.setattr(svc, 'atomic_write_text', crash)
    with pytest.raises(KeyboardInterrupt):
        svc.publish_scan(result(False), env[1], env[0], DAY)
    assert (path / 'part.parquet').read_bytes() == before
    assert env[2].get('/api/market-recap/auction-scan').json()['state'] == 'success'


def test_reader_keeps_previous_result_during_marker_prepare(env, monkeypatch):
    from app.services import auction_scan_context as svc
    publish(env, monkeypatch)
    original = svc.atomic_write_text
    observed = []
    def observe(*args, **kwargs):
        observed.append(env[2].get('/api/market-recap/auction-scan').json()['state'])
        original(*args, **kwargs)
        observed.append(env[2].get('/api/market-recap/auction-scan').json()['state'])
    monkeypatch.setattr(svc, 'atomic_write_text', observe)
    svc.publish_scan(result(False), env[1], env[0], DAY)
    assert observed == ['success', 'success']
    assert env[2].get('/api/market-recap/auction-scan').json()['state'] == 'empty'


def test_collector_output_cannot_be_changed_by_user_mapping(env, monkeypatch):
    from app.services import auction_scan_context as svc
    path = publish(env, monkeypatch)
    before = (path / 'part.parquet').read_bytes()
    env[1].symbol_map = {'type': 'mapped', 'col': 'trade_date'}
    with pytest.raises(ValueError):
        svc.publish_scan(result(), env[1], env[0], DAY)
    assert (path / 'part.parquet').read_bytes() == before


def test_explicit_ai_day_does_not_walk_history(env, monkeypatch):
    from pathlib import Path

    from app.services import auction_scan_context as svc
    publish(env, monkeypatch)
    def no_glob(*args, **kwargs):
        pytest.fail('explicit AI day must not enumerate unrelated partitions')
    monkeypatch.setattr(Path, 'glob', no_glob)
    assert '10.5' in svc.build_recap_context(env[0], DAY)


@pytest.mark.parametrize('after_commit', [False, True])
def test_process_death_at_single_commit_point(env, monkeypatch, after_commit):
    from app import market_repository
    from app.services import auction_scan_context as svc
    path = publish(env, monkeypatch)
    before = (path / 'part.parquet').read_bytes()
    replace = market_repository.replace_with_retry
    def crash(source, destination):
        if after_commit:
            replace(source, destination)
        raise KeyboardInterrupt('process death')
    monkeypatch.setattr(market_repository, 'replace_with_retry', crash)
    with pytest.raises(KeyboardInterrupt):
        svc.publish_scan(result(False), env[1], env[0], DAY)
    body = env[2].get('/api/market-recap/auction-scan').json()
    assert body['state'] == ('empty' if after_commit else 'success')
    assert pl.read_parquet(path / 'part.parquet').height == (0 if after_commit else 1)
    if not after_commit:
        assert (path / 'part.parquet').read_bytes() == before


def test_long_history_keeps_proof_cache_separate_from_row_cache(env, monkeypatch):
    from datetime import timedelta
    from pathlib import Path

    from app.services import auction_scan_context as svc
    path = publish(env, monkeypatch, False)
    payload = (path / 'part.parquet').read_bytes()
    template = json.loads((path / 'complete.json').read_text())['records'][-1]
    for offset in range(1, 131):
        day = DAY - timedelta(days=offset)
        directory = path.parent / f'date={day}'
        directory.mkdir()
        (directory / 'part.parquet').write_bytes(payload)
        meta = {**template, 'trade_date': day.isoformat(), 'collected_at': f'{day}T09:25:05+08:00'}
        (directory / 'complete.json').write_text(json.dumps({'format_version': 2, 'records': [meta]}))
    reads = []
    original = Path.read_bytes
    def read(path):
        if path.name == 'part.parquet':
            reads.append(path)
        return original(path)
    monkeypatch.setattr(Path, 'read_bytes', read)
    assert len(svc.get_auction_scan(env[0])['dates']) == 131
    count = len(reads)
    assert len(svc.get_auction_scan(env[0])['dates']) == 131
    assert len(reads) == count
