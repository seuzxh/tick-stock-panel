"""iFinD calendar integration through the existing provider and key-save paths."""

import json
from datetime import date, timedelta

import httpx
import pytest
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


def test_bundled_calendar_has_no_quote_dataset_or_startup_request(monkeypatch):
    monkeypatch.setattr(loader, "_PROVIDERS", {})
    monkeypatch.setattr(loader, "_PLUGIN_STATUS", {})
    monkeypatch.setattr(IFindClient, "_send", lambda *_: pytest.fail("startup made network request"))

    loader.load_bundled_manifest("ifind")
    assert custom.is_custom_provider("ifind")
    assert custom.get_provider("ifind").config.datasets == {}
    [status] = custom.list_plugins()
    assert status["available"] is True and status["datasets"] == []
    matrix = build_capability_matrix({"daily_data_provider": "gxquotes"})
    assert all(
        entry["name"] != "ifind"
        for row in matrix["capabilities"]
        for entry in row["candidates"] + row["pending"]
    )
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
        assert accepted["plugin"]["datasets"] == []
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
    source = {
        "name": "ifind", "display_name": "User Quote Fixture",
        "datasets": {"realtime": {
            "url": "https://example.invalid",
            "field_map": {"code": "symbol", "price": "last_price", "hi": "high", "lo": "low",
                          "open": "open", "prev": "prev_close", "vol": "volume"},
        }},
    }
    path = custom.save_config("ifind", source)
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


def test_ifind_external_collision_preserves_package_state_and_blocks_bundled_calendar(monkeypatch):
    from app.data_providers.custom import packages

    monkeypatch.setattr(loader, "_PROVIDERS", {})
    monkeypatch.setattr(loader, "_PLUGIN_STATUS", {})
    state = {"schema": 1, "pending": "1.0.0", "remove": True}
    packages.write_state("ifind", state)
    before = packages.read_state("ifind")

    loader.load_bundled_manifest("ifind")
    packages.discover()

    assert not custom.is_custom_provider("ifind")
    status = next(item for item in custom.list_plugins() if item["name"] == "ifind")
    assert status["available"] is False and "外部插件冲突" in status["status"]
    assert not status["api_key_env"]
    assert "外部插件冲突" in (status["install_hint"] or status["status"])
    assert packages.read_state("ifind") == before
    assert custom.probe_plugin_key("ifind", "fixture-candidate")[0] is False

    secrets_store.save({"ifind_api_key": "existing-external-fixture-key"})
    app = FastAPI()
    app.include_router(settings_api.router)
    with TestClient(app) as client:
        save = client.post("/api/settings/plugin-key", json={"plugin": "ifind", "api_key": "candidate"})
        assert save.json()["ok"] is False
        assert "外部插件冲突" in save.json()["error"]
        assert client.delete("/api/settings/plugin-key/ifind").status_code == 400
    assert packages.read_state("ifind") == before
    assert secrets_store.load()["ifind_api_key"] == "existing-external-fixture-key"
