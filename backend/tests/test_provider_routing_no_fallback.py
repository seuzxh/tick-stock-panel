"""L1/L3: unavailable selections survive reads; referenced sources cannot be removed."""
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import settings as api
from app.api.auth import require_management
from app.data_providers import custom
from app.data_providers.capabilities import CAPABILITY_REGISTRY, _current_routing
from app.services import preferences

FIELDS = [c['field'] for c in CAPABILITY_REGISTRY]


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(preferences, '_path', lambda: tmp_path / 'preferences.json')
    preferences._invalidate_cache()
    monkeypatch.setattr(custom, 'names', lambda: set())
    monkeypatch.setattr(custom, 'list_plugins', lambda: [])
    monkeypatch.setattr(custom, 'list_sources', lambda: [])
    monkeypatch.setattr(custom, 'is_builtin', lambda name: True)
    monkeypatch.setattr(api, 'detect_capabilities', lambda: set())
    monkeypatch.setattr(api, 'list_data_sources', lambda: {})
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[require_management] = lambda: None
    with TestClient(app) as instance:
        yield instance
    preferences._invalidate_cache()


@pytest.mark.parametrize('value', ['missing_source', 'same_as_daily', '', None])
def test_invalid_selection_survives_reads_and_restart(client, value):
    preferences.save(dict.fromkeys(FIELDS, value))
    expected = str(value or '').lower()
    assert set(_current_routing().values()) == {expected}
    preferences._invalidate_cache()
    assert set(_current_routing().values()) == {expected}
    assert preferences.load() == dict.fromkeys(FIELDS, value)
    caps = client.get('/api/settings/capability-matrix').json()['capabilities']
    assert all(c['effective'] == expected and not c['usable'] for c in caps)


def test_unset_and_explicit_tickflow_keep_legacy_default(client):
    assert set(_current_routing().values()) == {'tickflow'}
    preferences.save(dict.fromkeys(FIELDS, 'tickflow'))
    assert set(_current_routing().values()) == {'tickflow'}


@pytest.mark.parametrize('field', FIELDS)
@pytest.mark.parametrize('path,operation', [('data-sources', 'delete_config'), ('plugins', 'uninstall_plugin')])
def test_source_removal_obeys_active_routes(client, monkeypatch, field, path, operation):
    preferences.save({field: 'MISSING_SOURCE'})
    action = Mock(return_value=(True, 'ok'))
    reload = Mock()
    monkeypatch.setattr(custom, operation, action)
    monkeypatch.setattr(custom, 'load_all', reload)
    suffix = '/install' if path == 'plugins' else ''
    response = client.delete(f'/api/settings/{path}/missing_source{suffix}')
    if field == 'financial_data_provider':
        # 停用的财务路由不阻止清理旧源，也不重置其他偏好。
        assert response.status_code == 200
        action.assert_called_once_with('missing_source')
        reload.assert_called_once()
    else:
        assert response.status_code == 409
        assert '先切换' in response.json()['detail']
        action.assert_not_called()
        reload.assert_not_called()
    assert preferences.load() == {field: 'MISSING_SOURCE'}


@pytest.mark.parametrize('path,operation', [('data-sources', 'delete_config'), ('plugins', 'uninstall_plugin')])
def test_unreferenced_removal_preserves_other_routes(client, monkeypatch, path, operation):
    preferences.save(dict.fromkeys(FIELDS, 'another_source'))
    action = Mock(return_value=(True, 'ok'))
    monkeypatch.setattr(custom, operation, action)
    monkeypatch.setattr(custom, 'load_all', lambda: None)
    suffix = '/install' if path == 'plugins' else ''
    assert client.delete(f'/api/settings/{path}/unused{suffix}').status_code == 200
    action.assert_called_once_with('unused')
    assert set(_current_routing().values()) == {'another_source'}


def test_partial_apply_preserves_undeclared_routes(client):
    preferences.save(dict.fromkeys(FIELDS, 'old_source'))
    response = client.put('/api/settings/preferences/data-providers', json={'daily_data_provider': 'new_source'})
    assert response.status_code == 200
    assert response.json() == dict.fromkeys(FIELDS, 'old_source') | {'daily_data_provider': 'new_source'}


def test_delete_failure_keeps_routes_and_does_not_reload(client, monkeypatch):
    preferences.save({'daily_data_provider': 'other'})
    monkeypatch.setattr(custom, 'delete_config', Mock(side_effect=ValueError('无法删除配置')))
    reload = Mock()
    monkeypatch.setattr(custom, 'load_all', reload)
    response = client.delete('/api/settings/data-sources/unused')
    assert response.status_code == 400
    assert preferences.load() == {'daily_data_provider': 'other'}
    reload.assert_not_called()


def test_uninstall_failure_keeps_routes(client, monkeypatch):
    preferences.save({'daily_data_provider': 'other'})
    monkeypatch.setattr(custom, 'uninstall_plugin', lambda name: (False, '卸载失败'))
    monkeypatch.setattr(custom, 'load_all', lambda: None)
    response = client.delete('/api/settings/plugins/unused/install')
    assert response.status_code == 200
    assert response.json()['uninstall_ok'] is False
    assert preferences.load() == {'daily_data_provider': 'other'}


def test_unavailable_depth_route_never_requests_tickflow(client, monkeypatch):
    from app.data_providers import registry
    from app.services.depth_service import DepthService

    preferences.save({'depth5_data_provider': 'missing_source'})
    tickflow = Mock(side_effect=AssertionError('must not request TickFlow'))
    monkeypatch.setattr(registry, 'get_provider', tickflow)
    monkeypatch.setattr(custom, 'provider_has_dataset', lambda name, dataset: False)
    assert DepthService._call_depth_batch(object(), ['600000.SH']) == {}
    tickflow.assert_not_called()
