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
    monkeypatch.setattr(preferences, '_allowed_data_providers', lambda: {'tickflow'})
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
