"""Isolation tests for fresh installs, legacy routing and the TickFlow probe."""
import json
from types import SimpleNamespace

import pytest

from app.api import settings as api
from app.config import Settings, settings
from app.data_providers import custom
from app.services import minute_adjust, preferences
from app.data_providers import runtime as policy
from app.data_providers.runtime import Cap


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    preferences._invalidate_cache()
    monkeypatch.setattr(custom, "list_plugins", lambda: [])
    monkeypatch.setattr(custom, "list_sources", lambda: [])
    monkeypatch.setattr(custom, "provider_has_dataset", lambda *_: False)
    yield
    preferences._invalidate_cache()


def test_new_default_and_unconfigured_capabilities():
    from app.data_providers.capabilities import DEFAULT_ROUTES
    matrix = api.get_capability_matrix()
    assert not matrix["migration"]["pending"]
    for cap in matrix["capabilities"]:
        default = {"adj_factor": DEFAULT_ROUTES["adj_factor_provider"], "financial": "akshare"}.get(cap["id"], "gxquotes")
        assert cap["default"] == cap["current"] == cap["effective"] == default
        assert not cap["usable"]
        if not default:
            assert cap["current_display"] == "待配置"
    assert not policy.detect_capabilities().all()


def test_gateway_env_is_not_exported(monkeypatch):
    monkeypatch.setenv("KLINE_API_BASE_URL", "https://example.org")
    cfg = Settings(_env_file=None)
    assert cfg.kline_api_base_url == "https://example.org"
    assert "kline_api_base_url" not in cfg.model_dump()
    assert "https://example.org" not in repr(cfg)


def test_retired_route_is_never_activated():
    preferences.save({"adj_factor_provider": "tickflow"})
    assert preferences.get_adj_factor_provider() == ""
    assert api.get_capability_matrix()["migration"]["pending"]
    assert not policy.detect_capabilities().has(Cap.ADJ_FACTOR)


def test_startup_fresh_then_restart(tmp_path):
    from app.services.provider_routing import initialize_routes

    initialize_routes(tmp_path)
    assert minute_adjust.minute_basis_is_raw(tmp_path)
    assert preferences.get_daily_data_provider() == "gxquotes"
    preferences.save({"realtime_data_provider": "other"})
    initialize_routes(tmp_path)
    assert not api.get_capability_matrix()["migration"]["pending"]
    assert preferences.get_realtime_data_provider() == "other"
    assert preferences.get_daily_data_provider() == "gxquotes"


@pytest.mark.parametrize("trace", ["user_data/preferences.json", "kline_daily/date=2026-11-30/part.parquet",
                                   "plugins/gxquotes/state.json", "user_data/watchlist.parquet"])
def test_startup_preserves_legacy_routes(tmp_path, trace):
    from app.services.provider_routing import initialize_routes

    path = tmp_path / trace
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"realtime_data_provider": "other", "adj_factor_provider": None}))
    initialize_routes(tmp_path)
    initialize_routes(tmp_path)
    assert api.get_capability_matrix()["migration"]["pending"]
    assert preferences.get_daily_data_provider() == ""
    if trace.endswith("preferences.json"):
        assert preferences.get_realtime_data_provider() == "other"
        assert preferences.get_adj_factor_provider() == ""
    assert "daily_data_provider" not in preferences.load()


def test_partial_route_change_preserves_unrelated_sources():
    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    result = api.update_data_providers(api.DataProvidersIn(daily_data_provider="other"), req)
    assert result["daily_data_provider"] == "other"
    assert result["realtime_data_provider"] == "gxquotes"
    assert result["financial_data_provider"] == "akshare"
    assert not req.app.state.capabilities.all()



def test_persisted_legacy_key_is_an_upgrade_trace(tmp_path):
    from app.services.provider_routing import initialize_routes

    (tmp_path / "user_data").mkdir(exist_ok=True)
    (tmp_path / "user_data/secrets.json").write_text('{"tickflow_api_key":"prior"}')
    initialize_routes(tmp_path)
    assert preferences.get_daily_data_provider() == ""
