"""Selection and availability are independent for all nine datasets."""
import pytest

from app.api import settings as api
from app.config import settings
from app.data_providers import custom
from app.data_providers.capabilities import (
    CAPABILITY_REGISTRY, DEFAULT_ROUTES, build_capability_matrix, capability_gate, resolve_capability_sources,
)
from app.data_providers.runtime import detect_capabilities
from app.services import preferences


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    preferences._invalidate_cache()
    monkeypatch.setattr(custom, "list_sources", lambda: [])
    monkeypatch.setattr(custom, "list_plugins", lambda: [])
    yield
    preferences._invalidate_cache()


def test_distinct_routable_fields():
    assert len(CAPABILITY_REGISTRY) == len(DEFAULT_ROUTES) == 9
    assert {cap["id"] for cap in CAPABILITY_REGISTRY} == {
        "instruments", "daily", "minute", "adj_factor", "realtime", "depth5",
        "financial", "full_minute", "trade_detail",
    }
    assert list(DEFAULT_ROUTES.values()).count("gxquotes") == 7
    assert DEFAULT_ROUTES["financial_data_provider"] == "akshare"
    for row in build_capability_matrix({})["capabilities"]:
        assert row["current"] == row["effective"] == row["default"]
        assert not row["candidates"] and not row["pending"] and not row["usable"]


@pytest.mark.parametrize("spec", CAPABILITY_REGISTRY, ids=lambda cap: cap["id"])
@pytest.mark.parametrize("selected", ["ok", "pending", "missing", "", "tickflow", "custom"])
def test_matrix_and_runtime_grant_only_selected_declared_source(monkeypatch, spec, selected):
    capability, field = spec["id"], spec["field"]
    plugins = [
        {"name": "ok", "display_name": "Online", "available": True, "datasets": [capability]},
        {"name": "pending", "status": "未配置", "available": False, "datasets": [capability]},
        {"name": "unrelated", "available": True, "datasets": []},
        {"name": "tickflow", "available": True, "datasets": [capability]},
    ]
    monkeypatch.setattr(custom, "list_plugins", lambda: plugins)
    monkeypatch.setattr(custom, "list_sources", lambda: [{"name": "custom", "datasets": [capability]}])
    preferences.save({"provider_routes_version": 3, field: selected})
    matrix = api.get_capability_matrix()
    rows = {row["id"]: row for row in matrix["capabilities"]}
    row = rows[capability]
    assert row["current"] == row["effective"] == ("" if selected == "tickflow" else selected)
    assert [c["name"] for c in row["candidates"]] == ["ok", "custom"]
    assert [c["note"] for c in row["pending"]] == ["未配置"]
    assert row["current_display"] == {"ok": "Online", "": "待配置", "tickflow": "待配置"}.get(selected, selected)
    usable = selected in {"ok", "custom"}
    assert row["usable"] == usable == capability_gate(capability)[0]
    assert bool(detect_capabilities().all()) == usable
    assert sum(c["usable"] for c in resolve_capability_sources()) == int(usable)
    assert all(not v["candidates"] for k, v in rows.items() if k != capability)


def test_no_legacy_settings_routes():
    removed = {"tickflow-key", "switch_endpoint", "endpoints", "test_endpoint"}
    assert not {route.path.split("/")[-1] for route in api.router.routes} & removed


def test_redetection_reloads_only_local_readiness(monkeypatch):
    from types import SimpleNamespace

    from app.api import routes

    plugins = []
    monkeypatch.setattr(custom, "list_plugins", lambda: plugins)
    from app.data_providers.custom import loader, packages

    monkeypatch.setattr(loader, "_PROVIDERS", {})
    monkeypatch.setattr(loader, "_PLUGIN_STATUS", {})
    monkeypatch.setattr(packages, "discover", lambda: pytest.fail("external plugin discovery"))
    monkeypatch.setattr(loader, "load_bundled_manifest", lambda name: name == "gxquotes" and plugins.append({
        "name": "gxquotes", "datasets": ["daily"], "available": True,
    }))
    assert routes.capabilities() == {"label": "已就绪 0/9", "capabilities": {}}
    state = SimpleNamespace()
    result = routes.redetect(SimpleNamespace(app=SimpleNamespace(state=state)))
    assert result["label"] == "已就绪 1/9"
    assert set(result) == {"label", "capabilities"}
    assert result["capabilities"] == state.capabilities.to_dict()
    assert "kline.daily.batch" in result["capabilities"]
    preferences.save({"provider_routes_version": 2})
    matrix = api.get_capability_matrix()
    assert matrix["migration"]["pending"]
    assert not any(row["usable"] for row in matrix["capabilities"])
    assert routes.capabilities()["capabilities"] == {}
