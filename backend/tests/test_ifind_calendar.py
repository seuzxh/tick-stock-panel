"""iFinD calendar integration through the existing provider and key-save paths."""

import json
import shutil
from datetime import date, timedelta

import httpx
import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import secrets_store
from app.api import settings as settings_api
from app.config import settings
from app.data_providers import custom
from app.data_providers.capabilities import build_capability_matrix
from app.data_providers.custom import loader
from app.plugins.ifind.client import IFindClient, IFindError

START = date(2026, 9, 24)
HOLIDAY = date(2026, 9, 25)
_IFIND_BUILTIN_MANIFEST = loader.plugins_dir() / "ifind" / "plugin.yaml"
_HTTP_SOURCE = {
    "name": "ifind", "display_name": "User Quote Fixture",
    "datasets": {"realtime": {
        "url": "https://example.invalid",
        "field_map": {"code": "symbol", "price": "last_price", "hi": "high", "lo": "low",
                      "open": "open", "prev": "prev_close", "vol": "volume"},
    }},
}


@pytest.fixture(autouse=True)
def isolated_configuration(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setenv("IFIND_API_KEY", "existing-fixture-key")


def _client(payload, seen):
    def handle(request):
        if request.url.path.endswith("/get_access_token"):
            seen.append(("refresh", request.headers["refresh_token"]))
            return httpx.Response(200, json={"data": {"access_token": "access-fixture"}})
        assert request.url.path.endswith("/get_trade_dates")
        assert request.headers["access_token"] == "access-fixture"
        seen.append(("calendar", json.loads(request.content)))
        if payload is None:
            raise httpx.ReadTimeout("fixture timeout", request=request)
        return httpx.Response(200, json=payload)

    return httpx.MockTransport(handle)


def _response(days):
    return {"errorcode": 0, "tables": {"time": days}}


def test_closed_interval_and_exact_trading_day_requests():
    from app.plugins.ifind import provider

    seen = []
    with IFindClient(transport=_client(_response([START.isoformat()]), seen)) as client:
        calendar = provider.Provider(client=client)
        assert calendar.trading_days(START, HOLIDAY) == {START}
        assert calendar.trading_day_on(START) is True
    assert seen == [
        ("refresh", "existing-fixture-key"),
        ("calendar", {
            "marketcode": "212001", "startdate": START.isoformat(), "enddate": HOLIDAY.isoformat(),
            "functionpara": {"mode": "1", "dateType": "0", "period": "D", "dateFormat": "0"},
        }),
        ("calendar", {
            "marketcode": "212001", "startdate": START.isoformat(), "enddate": START.isoformat(),
            "functionpara": {"mode": "1", "dateType": "0", "period": "D", "dateFormat": "0"},
        }),
    ]


def test_explicit_empty_list_proves_holiday():
    from app.plugins.ifind import provider

    with IFindClient(transport=_client(_response([]), [])) as client:
        calendar = provider.Provider(client=client)
        assert calendar.trading_days(START, HOLIDAY) == set()
        assert calendar.trading_day_on(HOLIDAY) is False


@pytest.mark.parametrize("payload", [
    {"errorcode": 0}, {"errorcode": 0, "tables": []}, {"errorcode": 0, "tables": {}},
    _response(None), _response([None]), _response(["2026-02-30"]),
    _response(["20260924"]), _response(["2026-09-24T00:00:00"]), _response(["2026-09-23"]),
    _response(["2026-09-24", "2026-09-24"]),
    {"errorcode": -1, "tables": {"time": []}},
])
def test_malformed_or_failed_calendar_is_not_closed(payload):
    from app.plugins.ifind import provider

    with IFindClient(transport=_client(payload, [])) as client:
        calendar = provider.Provider(client=client)
        with pytest.raises(IFindError) as thrown:
            calendar.trading_days(START, HOLIDAY)
        assert thrown.value.__context__ is None
        assert calendar.trading_day_on(START) is None


def test_timeout_is_not_closed():
    from app.plugins.ifind import provider

    with IFindClient(transport=_client(None, [])) as client:
        calendar = provider.Provider(client=client)
        with pytest.raises(IFindError, match="超时"):
            calendar.trading_days(START, HOLIDAY)
        assert calendar.trading_day_on(START) is None


def test_bundled_ifind_exposes_verified_datasets_without_startup_request(monkeypatch):
    monkeypatch.setattr(loader, "_PROVIDERS", {})
    monkeypatch.setattr(loader, "_PLUGIN_STATUS", {})
    monkeypatch.setattr(IFindClient, "_send", lambda *_: pytest.fail("startup made network request"))

    loader.load_bundled_manifest("ifind")
    assert custom.is_custom_provider("ifind")
    assert set(custom.get_provider("ifind").config.datasets) == {"adj_factor", "financial"}
    [status] = custom.list_plugins()
    assert status["available"] is True and status["datasets"] == ["adj_factor", "financial"]
    matrix = build_capability_matrix({"daily_data_provider": "gxquotes"})
    assert {
        row["id"]
        for row in matrix["capabilities"]
        if any(entry["name"] == "ifind" for entry in row["candidates"] + row["pending"])
    } == {"adj_factor", "financial"}
    monkeypatch.delenv("IFIND_API_KEY")
    loader.load_bundled_manifest("ifind")
    assert not custom.is_custom_provider("ifind")
    assert custom.list_plugins()[0]["available"] is False


def test_key_save_probes_candidate_then_preserves_previous_on_failure(monkeypatch):
    from app.plugins.ifind import provider

    monkeypatch.setattr(loader, "_PROVIDERS", {})
    monkeypatch.setattr(loader, "_PLUGIN_STATUS", {})
    secrets_store.save({"ifind_api_key": "saved-fixture-key"})
    today = date(2026, 12, 11)
    monkeypatch.setattr(provider, "cn_today", lambda: today, raising=False)
    seen = []

    def handle(request):
        assert secrets_store.get_env_backed_secret("ifind_api_key", "IFIND_API_KEY") == "saved-fixture-key"
        if request.url.path.endswith("/get_access_token"):
            candidate = request.headers["refresh_token"]
            seen.append(candidate)
            return httpx.Response(200, json={"data": {"access_token": f"access-{candidate}"}})
        params = json.loads(request.content)
        start, end = date.fromisoformat(params["startdate"]), date.fromisoformat(params["enddate"])
        assert params["marketcode"] == "212001"
        assert end == today - timedelta(days=1)
        assert 0 <= (end - start).days < 30
        if request.headers["access_token"] == "access-rejected-fixture-key":
            return httpx.Response(200, json={"errorcode": -1, "errmsg": "fixture-untrusted-detail"})
        return httpx.Response(200, json=_response([start.isoformat()]))

    monkeypatch.setattr(
        provider, "IFindClient", lambda **kwargs: IFindClient(transport=httpx.MockTransport(handle), **kwargs)
    )

    app = FastAPI()
    app.include_router(settings_api.router)
    with TestClient(app) as client:
        def save(candidate):
            return client.post("/api/settings/plugin-key", json={"plugin": "ifind", "api_key": candidate}).json()

        rejected = save("rejected-fixture-key")
        assert rejected["ok"] is False
        assert "fixture-untrusted-detail" not in rejected["error"]
        assert secrets_store.load()["ifind_api_key"] == "saved-fixture-key"

        accepted = save("valid-fixture-key")
        assert accepted["ok"] and accepted["plugin_available"]
        assert accepted["plugin"]["datasets"] == ["adj_factor", "financial"]
        assert secrets_store.load()["ifind_api_key"] == "valid-fixture-key"
        assert "access-valid-fixture-key" not in secrets_store.file_path().read_text()

    assert seen == ["rejected-fixture-key", "valid-fixture-key"]


@pytest.mark.parametrize("configured", [False, True])
def test_ifind_yaml_collision_keeps_user_provider_and_blocks_calendar_keys(monkeypatch, configured):
    from datetime import datetime

    from app.services import preferences, trading_day

    monkeypatch.setattr(loader, "_PROVIDERS", {})
    monkeypatch.setattr(loader, "_PLUGIN_STATUS", {})
    monkeypatch.setattr(loader, "_LOAD_ERRORS", [])
    if not configured:
        monkeypatch.delenv("IFIND_API_KEY")
    path = custom.data_sources_dir() / "ifind.yaml"
    path.parent.mkdir()
    path.write_text(yaml.safe_dump(_HTTP_SOURCE))
    original = path.read_bytes()
    custom.load_all(include_plugins=False)
    user_provider = custom.get_provider("ifind")
    loader.load_bundled_manifest("ifind")

    assert custom.get_provider("ifind") is user_provider
    custom.load_all(discover_external=False)
    assert custom.provider_has_dataset("ifind", "realtime")
    assert custom.list_sources()[0]["display_name"] == "User Quote Fixture"
    assert custom.get_config_dict("ifind")["display_name"] == "User Quote Fixture"
    assert not custom.is_builtin("ifind")
    assert path.read_bytes() == original
    assert any("冲突" in " ".join(error["errors"]) for error in custom.errors())

    secrets_store.save({"ifind_api_key": "existing-user-fixture-key"})
    monkeypatch.setattr(IFindClient, "_send", lambda *_: pytest.fail("conflict attempted a network probe"))
    app = FastAPI()
    app.include_router(settings_api.router)
    with TestClient(app) as client:
        save = client.post("/api/settings/plugin-key", json={"plugin": "ifind", "api_key": "candidate"})
        assert save.json()["ok"] is False
        assert "冲突" in save.json()["error"]
        clear = client.delete("/api/settings/plugin-key/ifind")
        assert clear.status_code == 400
    assert secrets_store.load()["ifind_api_key"] == "existing-user-fixture-key"

    unrelated = custom.get_provider("ifind")
    monkeypatch.setattr(unrelated, "trading_day_on", lambda day: False, raising=False)
    monkeypatch.setattr(unrelated, "trading_days", lambda start, end: set(), raising=False)
    preferences.save({"trading_calendar_provider": "ifind"})
    assert trading_day.is_trading_day(datetime(2026, 9, 24, 10)) is None
    assert trading_day.trading_calendar(START, HOLIDAY) is None


@pytest.fixture
def ifind_settings_client(monkeypatch, tmp_path):
    shipped = tmp_path / "shipped" / "ifind"
    shipped.mkdir(parents=True)
    shutil.copyfile(_IFIND_BUILTIN_MANIFEST, shipped / "plugin.yaml")
    monkeypatch.setattr(loader, "plugins_dir", lambda: shipped.parent)
    monkeypatch.setattr(loader, "_PROVIDERS", {})
    monkeypatch.setattr(loader, "_PLUGIN_STATUS", {})
    monkeypatch.setattr(loader, "_LOAD_ERRORS", [])
    monkeypatch.setattr(IFindClient, "_send", lambda *_: pytest.fail("unexpected calendar request"))
    app = FastAPI()
    app.include_router(settings_api.router)
    with TestClient(app) as client:
        yield client


@pytest.mark.parametrize("suffix", [".yaml", ".yml"])
def test_repair_corrupt_ifind_http_config_through_settings(ifind_settings_client, suffix):
    path = custom.data_sources_dir() / f"ifind{suffix}"
    path.parent.mkdir()
    path.write_text("datasets: [")
    custom.load_all()
    with pytest.raises(ValueError):
        custom.get_bundled_provider("ifind")

    result = ifind_settings_client.post("/api/settings/data-sources", json=_HTTP_SOURCE)
    assert result.status_code == 200, result.json()
    assert result.json()["custom"][0]["display_name"] == "User Quote Fixture"
    assert not result.json()["plugins"]
    assert custom.provider_has_dataset("ifind", "realtime")
    assert "User Quote Fixture" in path.read_text()
    with pytest.raises(ValueError):
        custom.get_bundled_provider("ifind")
    key = {"plugin": "ifind", "api_key": "candidate"}
    assert not ifind_settings_client.post("/api/settings/plugin-key", json=key).json()["ok"]
    assert ifind_settings_client.delete("/api/settings/plugin-key/ifind").status_code == 400


@pytest.mark.parametrize("suffix", [".yaml", ".yml"])
def test_delete_corrupt_ifind_http_config_only_without_route_reference(ifind_settings_client, suffix):
    from app.services import preferences

    path = custom.data_sources_dir() / f"ifind{suffix}"
    path.parent.mkdir()
    path.write_text("datasets: [")
    preferences.save({"realtime_data_provider": "ifind"})
    custom.load_all()

    result = ifind_settings_client.delete("/api/settings/data-sources/ifind")
    assert result.status_code == 409
    assert path.is_file()
    preferences.save({"realtime_data_provider": "gxquotes"})
    result = ifind_settings_client.delete("/api/settings/data-sources/ifind")
    assert result.status_code == 200, result.json()
    assert not path.exists()
    assert set(custom.get_bundled_provider("ifind").config.datasets) == {"adj_factor", "financial"}
    assert ifind_settings_client.post("/api/settings/data-sources", json=_HTTP_SOURCE).status_code == 400
    assert ifind_settings_client.delete("/api/settings/data-sources/ifind").status_code == 400


@pytest.mark.parametrize("action", ["save", "delete"])
@pytest.mark.parametrize("case", ["routed", "not_loaded", "loaded_before_corruption", "symlink"])
def test_ifind_settings_cannot_mutate_another_http_source_file(ifind_settings_client, action, case):
    from app.services import preferences

    path = custom.data_sources_dir() / "ifind.yml"
    path.parent.mkdir()
    source = {
        "name": "legacyfeed",
        "datasets": {"daily": {
            "url": "https://example.invalid",
            "field_map": {"code": "symbol", "day": "date", "open": "open", "hi": "high",
                          "lo": "low", "close": "close", "vol": "volume", "amount": "amount"},
        }},
    }
    storage = path
    if case == "symlink":
        storage = path.with_name("legacyfeed.yml")
        # With no name in the YAML, the two filenames imply different source identities.
        source.pop("name")
        path.symlink_to(storage)
    storage.write_text(yaml.safe_dump(source))
    if case in ("routed", "loaded_before_corruption"):
        preferences.save({"daily_data_provider": "legacyfeed"})
        custom.load_all()
        assert custom.provider_has_dataset("legacyfeed", "daily")
        if case == "loaded_before_corruption":
            storage.write_text("datasets: [")
    original = storage.read_bytes()

    if action == "save":
        result = ifind_settings_client.post("/api/settings/data-sources", json=_HTTP_SOURCE)
    else:
        result = ifind_settings_client.delete("/api/settings/data-sources/ifind")

    assert result.status_code == 400, result.json()
    assert storage.read_bytes() == original
    if case == "symlink":
        assert path.is_symlink()
    if case in ("routed", "loaded_before_corruption"):
        assert preferences.get_daily_data_provider() == "legacyfeed"
        assert custom.provider_has_dataset("legacyfeed", "daily")


@pytest.mark.parametrize("problem", ["pending_remove", "bad_state", "symlink"])
def test_ifind_external_collision_preserves_package_state_and_blocks_bundled_calendar(monkeypatch, problem, tmp_path):
    from app.data_providers.custom import packages

    monkeypatch.setattr(loader, "_PROVIDERS", {})
    monkeypatch.setattr(loader, "_PLUGIN_STATUS", {})
    directory = packages.root() / "ifind"
    if problem == "symlink":
        outside = tmp_path / "outside"
        outside.mkdir()
        directory.parent.mkdir()
        directory.symlink_to(outside, target_is_directory=True)
    else:
        directory.mkdir(parents=True)
    state_path = directory / "state.json"
    text = '{"schema": 1, "pending": "1.0.0", "remove": true}' if problem == "pending_remove" else "{"
    state_path.write_text(text)

    loader.load_bundled_manifest("ifind")
    packages.discover()

    assert not custom.is_custom_provider("ifind")
    status = next(item for item in custom.list_plugins() if item["name"] == "ifind")
    assert status["available"] is False and "外部插件冲突" in status["status"]
    assert not status["api_key_env"]
    assert "外部插件冲突" in (status["install_hint"] or status["status"])
    assert state_path.read_text() == text
    assert custom.probe_plugin_key("ifind", "fixture-candidate")[0] is False

    secrets_store.save({"ifind_api_key": "existing-external-fixture-key"})
    app = FastAPI()
    app.include_router(settings_api.router)
    with TestClient(app) as client:
        save = client.post("/api/settings/plugin-key", json={"plugin": "ifind", "api_key": "candidate"})
        assert save.json()["ok"] is False
        assert "外部插件冲突" in save.json()["error"]
        assert client.delete("/api/settings/plugin-key/ifind").status_code == 400
    assert state_path.read_text() == text
    assert secrets_store.load()["ifind_api_key"] == "existing-external-fixture-key"
