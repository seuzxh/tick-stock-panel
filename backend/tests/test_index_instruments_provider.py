"""指数与 ETF 清单不得隐式跨源或用不完整结果覆盖维表。"""
from types import SimpleNamespace
from unittest.mock import Mock

import polars as pl
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import indices
from app.data_providers import custom
from app.services import index_sync, preferences
from app.tickflow import client as tickflow_client


@pytest.fixture
def context(monkeypatch):
    monkeypatch.setattr(preferences, 'configured_daily_data_provider', lambda: 'gxquotes')
    # 模拟旧偏好 getter 因插件不可用而回退。
    monkeypatch.setattr(preferences, 'get_daily_data_provider', lambda: 'tickflow')
    provider = SimpleNamespace(
        complete_instrument_types=('index', 'etf'),
        get_instruments=Mock(side_effect=lambda kind: [
            {'symbol': '000001.SH' if kind == 'index' else '510300.SH', 'name': kind},
        ]),
    )
    monkeypatch.setattr(custom, 'get_provider', Mock(return_value=provider))
    tickflow = Mock(side_effect=AssertionError('unexpected TickFlow request'))
    monkeypatch.setattr(tickflow_client, 'get_client', tickflow)
    repo = Mock()
    return SimpleNamespace(provider=provider, repo=repo, tickflow=tickflow)


def test_selected_source_and_deduplication(context):
    context.provider.get_instruments.side_effect = lambda kind: [
        {'symbol': '399001.SZ', 'name': '深证成指'},
        {'symbol': '000001.SH', 'name': '上证指数'},
        {'symbol': '000001.SH', 'name': '上证指数'},
    ]
    for _ in range(2):
        assert index_sync.sync_index_instruments(context.repo, pull_etf=False) == 2
    frame = context.repo.save_index_instruments.call_args.args[0]
    assert frame.to_dicts() == [
        {'symbol': '000001.SH', 'name': '上证指数', 'code': '000001', 'asset_type': 'index'},
        {'symbol': '399001.SZ', 'name': '深证成指', 'code': '399001', 'asset_type': 'index'},
    ]
    context.tickflow.assert_not_called()


@pytest.mark.parametrize('result', [None, [], {}, ['bad'], [{'name': 'missing'}],
    [{'symbol': '000001', 'name': 'bad market'}],
    [{'symbol': '000001.SH', 'name': ''}],
    [{'symbol': '000001.SH', 'name': 'a'}, {'symbol': '000001.SH', 'name': 'b'}],
    [{'symbol': '000001.SH', 'name': 'a', 'asset_type': 'stock'}],
    [{'symbol': '510300.SH', 'name': 'a', 'type': ''}],
    [{'symbol': '510300.SH', 'name': 'a', 'type': 'index'}],
])
def test_invalid_response_keeps_old_table(context, result):
    context.provider.get_instruments.side_effect = None
    context.provider.get_instruments.return_value = result
    with pytest.raises(index_sync.InstrumentCatalogUnavailableError):
        index_sync.sync_etf_instruments(context.repo)
    context.repo.save_etf_instruments.assert_not_called()
    context.repo.refresh_index_views.assert_not_called()
    context.tickflow.assert_not_called()


def test_unverified_ranking_is_not_a_catalog(context):
    del context.provider.complete_instrument_types
    with pytest.raises(index_sync.InstrumentCatalogUnavailableError, match='完整'):
        index_sync.sync_index_instruments(context.repo)
    context.provider.get_instruments.assert_not_called()
    context.tickflow.assert_not_called()


def test_partial_fetch_failure_writes_neither_table_and_retry_succeeds(context):
    context.provider.get_instruments.side_effect = [
        [{'symbol': '000001.SH', 'name': '上证指数'}], RuntimeError('secret-url'),
    ]
    with pytest.raises(index_sync.InstrumentCatalogUnavailableError) as error:
        index_sync.sync_index_instruments(context.repo)
    assert 'secret-url' not in str(error.value)
    context.repo.save_index_instruments.assert_not_called()
    context.repo.save_etf_instruments.assert_not_called()
    context.provider.get_instruments.side_effect = lambda kind: [
        {'symbol': '000001.SH' if kind == 'index' else '510300.SH', 'name': kind},
    ]
    assert index_sync.sync_index_instruments(context.repo) == 2
    context.tickflow.assert_not_called()


def test_missing_provider_is_not_tickflow(context, monkeypatch):
    monkeypatch.setattr(custom, 'get_provider', Mock(side_effect=ValueError('missing')))
    with pytest.raises(index_sync.InstrumentCatalogUnavailableError):
        index_sync.sync_etf_instruments(context.repo)
    context.tickflow.assert_not_called()


def test_missing_method_is_unavailable(context):
    del context.provider.get_instruments
    with pytest.raises(index_sync.InstrumentCatalogUnavailableError):
        index_sync.sync_etf_instruments(context.repo)


def test_both_disabled_is_noop(context):
    assert index_sync.sync_index_instruments(context.repo, False, False) == 0
    context.provider.get_instruments.assert_not_called()
    context.repo.refresh_index_views.assert_not_called()


@pytest.mark.parametrize('endpoint', ['/sync_instruments', '/sync_daily'])
def test_api_unavailable_returns_identifiable_error(context, endpoint):
    context.provider.complete_instrument_types = ()
    app = FastAPI()
    app.include_router(indices.router)
    app.state.repo = context.repo
    app.state.capabilities = Mock()
    with TestClient(app) as client:
        result = client.post('/api/index' + endpoint)
    assert result.status_code == 503
    assert 'INSTRUMENT_CATALOG_UNAVAILABLE' in result.json()['detail']
    assert 'gxquotes' in result.json()['detail']
    context.tickflow.assert_not_called()


def test_api_success_contract(context):
    app = FastAPI()
    app.include_router(indices.router)
    app.state.repo = context.repo
    with TestClient(app) as client:
        result = client.post('/api/index/sync_instruments')
    assert result.json() == {'status': 'ok', 'count': 2}


def test_empty_local_directory_does_not_trigger_tickflow(context):
    context.repo.get_etf_instruments.return_value = pl.DataFrame()
    context.provider.complete_instrument_types = ()
    with pytest.raises(index_sync.InstrumentCatalogUnavailableError):
        index_sync.sync_and_persist_etf_daily(context.repo, Mock())
    context.tickflow.assert_not_called()


def test_repository_repeat_and_failure_preserve_catalog(context, tmp_path):
    from app.tickflow.repository import DataStore, KlineRepository

    repo = KlineRepository(DataStore(tmp_path))
    assert index_sync.sync_index_instruments(repo) == 2
    index_before = repo.get_index_instruments().to_dicts()
    etf_before = repo.get_etf_instruments().to_dicts()
    assert index_sync.sync_index_instruments(repo) == 2
    assert repo.get_index_instruments().to_dicts() == index_before
    assert repo.get_etf_instruments().to_dicts() == etf_before
    files_before = {p: p.read_bytes() for p in tmp_path.rglob('*.parquet')}
    context.provider.get_instruments.side_effect = lambda kind: []
    with pytest.raises(index_sync.InstrumentCatalogUnavailableError):
        index_sync.sync_index_instruments(repo)
    assert {p: p.read_bytes() for p in tmp_path.rglob('*.parquet')} == files_before
    assert repo.get_index_instruments().to_dicts() == index_before
    assert repo.get_etf_instruments().to_dicts() == etf_before


@pytest.mark.parametrize('provider_name', ['tickflow', 'fuyao', 'tdxquant', '', 'unknown'])
@pytest.mark.parametrize('asset_type', ['index', 'etf'])
def test_legacy_selection_is_rejected_before_any_request(context, monkeypatch, provider_name, asset_type):
    monkeypatch.setattr(preferences, 'configured_daily_data_provider', lambda: provider_name)
    with pytest.raises(index_sync.InstrumentCatalogUnavailableError, match='仅支持 GXQuotes'):
        index_sync.sync_index_instruments(context.repo, asset_type == 'index', asset_type == 'etf')
    custom.get_provider.assert_not_called()
    context.tickflow.assert_not_called()
    context.repo.save_index_instruments.assert_not_called()
    context.repo.save_etf_instruments.assert_not_called()


@pytest.mark.parametrize('asset_type', ['index', 'etf'])
def test_optional_null_type_uses_requested_asset_type(context, asset_type):
    context.provider.get_instruments.side_effect = lambda kind: [
        {'symbol': '000001.SH' if kind == 'index' else '510300.SH',
         'name': kind, 'type': None, 'asset_type': None},
    ]
    assert index_sync.sync_index_instruments(context.repo, asset_type == 'index', asset_type == 'etf') == 1


def test_single_etf_does_not_fetch_index(context):
    assert index_sync.sync_etf_instruments(context.repo) == 1
    context.provider.get_instruments.assert_called_once_with('etf')
    context.repo.save_index_instruments.assert_not_called()


def test_pipeline_skips_unverified_catalog_and_continues_index(context, tmp_path, monkeypatch):
    from datetime import date

    from app.jobs import daily_pipeline
    from app.services import data_integrity
    from app.tickflow.capabilities import CapabilitySet

    monkeypatch.setattr(daily_pipeline.settings, 'data_dir', tmp_path)
    monkeypatch.setattr(preferences, 'load', lambda: {
        'pipeline_pull_a_share': False, 'pipeline_pull_etf': True,
        'pipeline_regime_enabled': False, 'minute_sync_enabled': False,
    })
    monkeypatch.setattr(preferences, 'get_daily_data_provider', lambda: 'gxquotes')
    monkeypatch.setattr(custom, 'provider_has_dataset', lambda name, dataset: dataset == 'daily')
    monkeypatch.setattr(daily_pipeline.instrument_sync, 'sync_instruments', lambda *_: 0)
    monkeypatch.setattr(daily_pipeline, '_resolve_universe', lambda *_: [])
    monkeypatch.setattr(daily_pipeline, 'run_pipeline', lambda **kwargs: 0)
    monkeypatch.setattr(daily_pipeline, '_invalidate', lambda *_: None)
    monkeypatch.setattr(daily_pipeline, '_refresh_views', lambda *_: None)
    monkeypatch.setattr(daily_pipeline, '_refresh_single_view', lambda *_: None)
    monkeypatch.setattr(data_integrity, 'scan_recent_integrity', lambda *_, **__: [])
    monkeypatch.setattr(daily_pipeline.kline_sync, '_resolve_minute_provider', lambda *_: (None, True, None))
    context.provider.complete_instrument_types = ()
    repo = SimpleNamespace(
        store=SimpleNamespace(data_dir=tmp_path), latest_daily_date=lambda: date(2026, 11, 27),
        refresh_index_views=Mock(),
    )
    sync_index = Mock(return_value=1)
    monkeypatch.setattr(daily_pipeline.index_sync, 'sync_and_persist_index_daily', sync_index)
    result = daily_pipeline.run_now(repo, CapabilitySet(set()))
    assert 'sync_index_instruments' in result['skipped_stages']
    assert '使用现有维表' in result['skip_reasons']['sync_index_instruments']
    assert result['index_daily_rows'] == 1
    sync_index.assert_called_once()
    context.provider.get_instruments.assert_not_called()
    context.tickflow.assert_not_called()
