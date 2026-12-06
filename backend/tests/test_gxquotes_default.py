"""Isolation tests for fresh installs, legacy routing and the TickFlow probe."""
import json
from types import SimpleNamespace

import pytest

from app.api import settings as api
from app.config import Settings, settings
from app.data_providers import custom
from app.services import minute_adjust, preferences
from app.tickflow import policy
from app.data_providers.runtime import Cap, CapabilitySet


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    preferences._invalidate_cache()
    monkeypatch.setattr(custom, "list_plugins", lambda: [])
    monkeypatch.setattr(custom, "list_sources", lambda: [])
    monkeypatch.setattr(custom, "provider_has_dataset", lambda *_: False)
    monkeypatch.setattr(policy, "_detect_tickflow_caps", lambda *_: pytest.fail("unexpected TickFlow probe"))
    yield
    preferences._invalidate_cache()


def test_new_default_and_unconfigured_capabilities():
    matrix = api.get_capability_matrix()
    assert not matrix["legacy_routes"]
    for cap in matrix["capabilities"]:
        default = "" if cap["id"] in {"adj_factor", "financial"} else "gxquotes"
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


def test_no_probe_even_if_tickflow_previously_configured(monkeypatch):
    monkeypatch.setattr(policy.secrets_store, "get_tickflow_key", lambda: "sample")
    monkeypatch.setattr(custom, "provider_has_dataset", lambda name, _: name == "gxquotes")
    grants = policy.detect_capabilities()
    assert grants.has(Cap.KLINE_DAILY_BATCH) and grants.has(Cap.INTRADAY_UNIVERSE)
    assert not grants.has(Cap.ADJ_FACTOR) and not grants.has(Cap.FINANCIAL)
    assert not policy.tickflow_selected()


def test_explicit_single_tickflow_route_cannot_unlock_other_routes(monkeypatch):
    calls = []
    def probe(force):
        calls.append(force)
        grants = CapabilitySet()
        for cap in Cap:
            grants.grant(cap)
        return grants

    monkeypatch.setattr(policy, "_detect_tickflow_caps", probe)
    assert not policy.detect_capabilities(force=True).all()
    preferences.save({"adj_factor_provider": "tickflow"})
    assert policy.tickflow_selected()
    assert set(policy.detect_capabilities().all()) == {Cap.ADJ_FACTOR}
    assert calls == [True, False]


def test_startup_fresh_then_restart(tmp_path):
    from app.services.provider_routing import initialize_routes

    initialize_routes(tmp_path)
    assert minute_adjust.minute_basis_is_raw(tmp_path)
    assert preferences.get_daily_data_provider() == "gxquotes"
    preferences.save({"realtime_data_provider": "other"})
    initialize_routes(tmp_path)
    assert not api.get_capability_matrix()["legacy_routes"]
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
    assert api.get_capability_matrix()["legacy_routes"]
    assert preferences.get_daily_data_provider() == "tickflow"
    if trace.endswith("preferences.json"):
        assert preferences.get_realtime_data_provider() == "other"
        assert preferences.get_adj_factor_provider() == ""
    assert "daily_data_provider" not in preferences.load()


def test_partial_route_change_preserves_unrelated_sources():
    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    result = api.update_data_providers(api.DataProvidersIn(daily_data_provider="other"), req)
    assert result["daily_data_provider"] == "other"
    assert result["realtime_data_provider"] == "gxquotes"
    assert result["financial_data_provider"] == ""
    assert not req.app.state.capabilities.all()



def test_persisted_legacy_key_is_an_upgrade_trace(tmp_path):
    from app.services.provider_routing import initialize_routes

    (tmp_path / "user_data").mkdir(exist_ok=True)
    (tmp_path / "user_data/secrets.json").write_text('{"tickflow_api_key":"prior"}')
    initialize_routes(tmp_path)
    assert preferences.get_daily_data_provider() == "tickflow"
