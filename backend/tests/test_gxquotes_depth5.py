"""Unverified depth must remain unavailable, including cached sealed orders."""
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock

import polars as pl
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.services import preferences
from app.services.depth_service import DepthService


@pytest.fixture
def service(monkeypatch, tmp_path):
    svc = DepthService()
    svc.set_repo(SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path)))
    monkeypatch.setattr(svc, '_has_capability', lambda: True)
    monkeypatch.setattr(svc, '_notify_depth_updated', MagicMock())
    return svc


def test_missing_gxquotes_route_is_preserved(monkeypatch):
    monkeypatch.setattr(preferences, 'load', lambda: {'depth5_data_provider': 'gxquotes'})
    assert preferences.get_depth5_data_provider() == 'gxquotes'


def test_unavailable_source_hides_memory_and_disk(service, monkeypatch):
    d = date(2026, 11, 27)
    service._seal_locked({'A': {'ask_volumes': [0], 'bid_volumes': [2.35]}}, ['A'], [], d, True)
    monkeypatch.setattr(service, '_has_capability', lambda: False)
    assert service.get_sealed_map(d, False) == {}
    assert service.is_sealed_ready(d) is False
    service._sealed_date = None
    assert service.get_sealed_map(d, False) == {}
    assert service.is_sealed_ready(d) is False
    assert service.run_once()['ok'] is False


@pytest.mark.parametrize('response', [{}, None, [], {'A': None}, RuntimeError('offline')])
def test_failure_and_recovery(service, monkeypatch, response):
    d = date(2026, 11, 27)
    enriched = pl.DataFrame({'symbol': ['A'], 'signal_limit_up': [True]})
    service._repo.get_enriched_latest = lambda: (enriched, d)
    good = {'A': {'ask_volumes': [0], 'bid_volumes': [2.35], 'timestamp': 1795762800000}}
    monkeypatch.setattr(service, '_call_depth_batch', MagicMock(side_effect=[good, response, good]))
    assert service.run_once()['ok'] is True
    assert service.get_sealed_map(d, False)['A']['vol'] == 2.35
    assert service.run_once()['ok'] is False
    assert service.get_sealed_map(d, False) == {}
    assert service.is_sealed_ready(d) is False
    assert service.run_once()['ok'] is True
    assert service.get_sealed_map(d, False)['A']['sealed'] is True


def test_api_uses_active_source_gate(service, monkeypatch):
    from app.api.settings import router

    app = FastAPI()
    app.include_router(router)
    app.state.depth_service = service
    # A TickFlow subscription must not grant a missing GXQuotes dataset.
    app.state.capabilities = SimpleNamespace(require=MagicMock())
    monkeypatch.setattr('app.data_providers.capabilities.capability_gate', lambda cap: (False, '五档盘口 ← gxquotes(当前源不可用)'))
    fetch = MagicMock()
    monkeypatch.setattr(service, 'run_once', fetch)
    response = TestClient(app).post('/api/settings/preferences/limit-ladder-monitor/run')
    assert response.status_code == 503
    assert '不可用' in response.json()['detail']
    fetch.assert_not_called()


def test_unverified_gxquotes_never_calls_tickflow(monkeypatch):
    from app.data_providers.capabilities import build_capability_matrix

    monkeypatch.setattr(preferences, 'load', lambda: {'depth5_data_provider': 'gxquotes'})
    monkeypatch.setattr('app.data_providers.custom.list_plugins', lambda: [])
    monkeypatch.setattr('app.data_providers.custom.list_sources', lambda: [])
    monkeypatch.setattr('app.tickflow.policy.base_tier_name', lambda: 'expert')
    get_provider = MagicMock(side_effect=AssertionError('must not request TickFlow'))
    monkeypatch.setattr('app.data_providers.registry.get_provider', get_provider)
    svc = DepthService()
    assert svc.run_once()['ok'] is False
    assert svc._call_depth_batch(['000001.SZ']) == {}
    svc.boot_check()
    svc.finalize()
    assert svc.get_sealed_map(date(2026, 11, 27), False) == {}
    matrix = build_capability_matrix({'depth5_data_provider': 'gxquotes'}, 'expert')
    assert next(row for row in matrix['capabilities'] if row['id'] == 'depth5')['usable'] is False
    get_provider.assert_not_called()


@pytest.mark.parametrize('ok', [True, False])
def test_api_reports_result_and_invalidates_overview(service, monkeypatch, ok):
    from app.api.settings import router

    app = FastAPI()
    app.include_router(router)
    app.state.depth_service = service
    monkeypatch.setattr('app.data_providers.capabilities.capability_gate', lambda cap: (True, '五档盘口'))
    result = {'ok': ok, 'count': int(ok), 'msg': '已修正' if ok else '五档盘口不可用'}
    monkeypatch.setattr(service, 'run_once', lambda: result)
    invalidate = MagicMock()
    monkeypatch.setattr('app.api.overview.invalidate_overview_cache', invalidate)
    response = TestClient(app).post('/api/settings/preferences/limit-ladder-monitor/run')
    assert response.status_code == 200
    assert response.json() == result
    invalidate.assert_called_once()


def test_empty_limit_list_is_success_and_preserves_history(service, monkeypatch):
    old = date(2026, 11, 26)
    today = date(2026, 11, 27)
    service._seal_locked({'A': {'ask_volumes': [0], 'bid_volumes': [2.35]}}, ['A'], [], old, True)
    service._repo.get_enriched_latest = lambda: (pl.DataFrame({'symbol': ['A'], 'signal_limit_up': [False]}), today)
    fetch = MagicMock(side_effect=AssertionError('no targets'))
    monkeypatch.setattr(service, '_call_depth_batch', fetch)
    assert service.run_once() == {'ok': True, 'count': 0, 'msg': '已修正 0 只'}
    assert service.get_sealed_map(old, False)['A']['vol'] == 2.35
    fetch.assert_not_called()


def test_fractional_lots_survive_restart(service, monkeypatch):
    d = date(2026, 11, 27)
    service._seal_locked({'A': {'ask_volumes': [0.25], 'bid_volumes': [2.35]}}, ['A'], [], d, True)
    restarted = DepthService()
    restarted.set_repo(service._repo)
    monkeypatch.setattr(restarted, '_has_capability', lambda: True)
    restarted._restore_from_parquet(d)
    assert restarted.get_sealed_map(d, False)['A']['vol'] == 2.35
    assert restarted.get_sealed_map(d, True)['A']['vol'] == 0.25


@pytest.mark.parametrize('source', ['tickflow', 'fuyao', 'gxquotes', 'missing', ''])
def test_depth_disabled_even_if_old_source_or_plugin_claims_support(monkeypatch, source):
    from app.data_providers import capabilities as caps
    monkeypatch.setattr(preferences, 'load', lambda: {'depth5_data_provider': source})
    monkeypatch.setattr(caps, '_declared_sources', lambda: [{'name': source, 'display': source, 'datasets': {'depth5'}, 'available': True, 'kind': 'plugin', 'status': 'ok'}])
    matrix = caps.build_capability_matrix({'depth5_data_provider': source}, 'expert')
    row = next(c for c in matrix['capabilities'] if c['id'] == 'depth5')
    assert row['effective'] == 'gxquotes'
    assert row['usable'] is False
    assert row['candidates'] == []
    assert caps.capability_gate('depth5', 'expert')[0] is False
    lookup = MagicMock(side_effect=AssertionError('no legacy calls'))
    monkeypatch.setattr('app.data_providers.registry.get_provider', lookup)
    monkeypatch.setattr('app.data_providers.custom.get_provider', lookup)
    assert DepthService()._call_depth_batch(['A']) == {}
    lookup.assert_not_called()


def test_empty_enriched_preserves_history(service, monkeypatch):
    d = date(2026, 11, 26)
    service._seal_locked({'A': {'ask_volumes': [0], 'bid_volumes': [2.35]}}, ['A'], [], d, True)
    service._repo.get_enriched_latest = lambda: (pl.DataFrame(), date(2026, 11, 27))
    fetch = MagicMock()
    monkeypatch.setattr(service, '_call_depth_batch', fetch)
    assert service.run_once()['ok'] is False
    assert service._fetch_unavailable is False
    assert service.get_sealed_map(d, False)['A']['vol'] == 2.35
    fetch.assert_not_called()


@pytest.mark.parametrize('path,body', [
    ('limit-ladder-monitor', {'enabled': True}),
    ('depth-polling-interval', {'interval': 30}),
    ('depth-finalize-time', {'hour': 15, 'minute': 10}),
])
def test_depth_settings_reject_before_write(monkeypatch, path, body):
    from app.api.settings import router
    app = FastAPI()
    app.include_router(router)
    save = MagicMock()
    monkeypatch.setattr(preferences, 'save', save)
    response = TestClient(app).put('/api/settings/preferences/' + path, json=body)
    assert response.status_code == 503
    assert 'GXQuotes' in response.json()['detail']
    save.assert_not_called()


def test_monitor_can_be_disabled(monkeypatch):
    from app.api.settings import router
    app = FastAPI()
    app.include_router(router)
    save = MagicMock()
    monkeypatch.setattr(preferences, 'save', save)
    response = TestClient(app).put('/api/settings/preferences/limit-ladder-monitor', json={'enabled': False})
    assert response.status_code == 200
    save.assert_called_once_with({'limit_ladder_monitor_enabled': False})


def test_legacy_integer_parquet_remains_readable(service, monkeypatch):
    d = date(2026, 11, 27)
    service._seal_locked({'A': {'ask_volumes': [0], 'bid_volumes': [2]}}, ['A'], [], d, True)
    path = service._repo.store.data_dir / 'depth5' / f'date={d}' / 'part.parquet'
    legacy = pl.read_parquet(path).with_columns(pl.col('ask1_vol', 'bid1_vol').cast(pl.Int64))
    legacy.write_parquet(path)
    restarted = DepthService()
    restarted.set_repo(service._repo)
    monkeypatch.setattr(restarted, '_has_capability', lambda: True)
    restarted._restore_from_parquet(d)
    assert restarted.get_sealed_map(d, False)['A']['vol'] == 2


def test_persist_failure_preserves_valid_memory(service, monkeypatch):
    d = date(2026, 11, 27)
    service._repo.get_enriched_latest = lambda: (pl.DataFrame({'symbol': ['A'], 'signal_limit_up': [True]}), d)
    monkeypatch.setattr(service, '_call_depth_batch', lambda _: {'A': {'ask_volumes': [0], 'bid_volumes': [2.35]}})
    monkeypatch.setattr(service, '_persist', MagicMock(side_effect=OSError('disk unavailable')))
    with pytest.raises(OSError, match='disk unavailable'):
        service._fetch_and_seal(persist=True)
    assert service.is_sealed_ready(d)
    assert service.get_sealed_map(d, False)['A']['vol'] == 2.35
    assert service._fetch_unavailable is False


def test_depth_preview_rejects_before_provider_lookup(monkeypatch):
    from app.api.settings import router
    app = FastAPI()
    app.include_router(router)
    lookup = MagicMock()
    monkeypatch.setattr('app.data_providers.custom.get_provider', lookup)
    response = TestClient(app).post('/api/settings/data-sources/test', json={'provider': 'tickflow', 'dataset': 'depth5', 'symbols': ['A']})
    assert response.status_code == 503
    lookup.assert_not_called()


def test_missing_limit_columns_is_not_ready(service):
    service._repo.get_enriched_latest = lambda: (pl.DataFrame({'symbol': ['A']}), date(2026, 11, 27))
    assert service.run_once()['ok'] is False
    assert not service._sealed_ready


def test_ladder_monitor_rejects_even_with_tickflow_permission(monkeypatch):
    from fastapi import HTTPException

    from app.api import monitor_rules as api
    save = MagicMock()
    monkeypatch.setattr(api.monitor_rules, 'save_one', save)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(repo=MagicMock(), capabilities=MagicMock())))
    with pytest.raises(HTTPException) as exc:
        api.save_rule(api.RuleModel(id='depth', name='封单', type='ladder'), request)
    assert exc.value.status_code == 503
    assert 'GXQuotes' in exc.value.detail
    save.assert_not_called()
