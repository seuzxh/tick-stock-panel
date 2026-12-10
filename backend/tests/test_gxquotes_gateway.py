"""GXQuotes gateway and upgrade boundaries, with no live gateway traffic."""

import socket

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import secrets_store
from app.api.auth import require_management
from app.data_providers.custom import loader, packages

PATH = "/api/settings/gxquotes/gateway"


def _secrets_archive(url):
    import io
    import json
    import zipfile

    from app.services.config_backup import BACKUP_FORMAT

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"format": BACKUP_FORMAT, "version": 1}))
        archive.writestr("user_data/secrets.json", json.dumps({"gxquotes_gateway_url": url}))
    return buf.getvalue()


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(packages.settings, "data_dir", tmp_path)
    monkeypatch.setattr(packages.settings, "kline_api_base_url", "")
    monkeypatch.delenv("KLINE_API_BASE_URL", raising=False)
    monkeypatch.setattr(loader, "_PROVIDERS", {})
    monkeypatch.setattr(loader, "_PLUGIN_STATUS", {})
    monkeypatch.setattr(secrets_store, "_cache", None)
    loader.load_bundled_manifest("gxquotes")
    yield
    for provider in loader._PROVIDERS.values():
        provider.close()


def test_pending_conflict_never_executes_or_removes(isolated, monkeypatch):
    monkeypatch.setenv("KLINE_API_BASE_URL", "https://gateway.invalid")
    monkeypatch.setattr(packages, "manifest", lambda *a: pytest.fail("inspected pending"))
    state = dict(schema=1, active="0.5.0", pending="0.6.0", enabled=True)
    packages.write_state("gxquotes", state)
    loader._load_builtin_plugins()
    assert "冲突" in loader._PLUGIN_STATUS["gxquotes"]["status"]
    assert "gxquotes" not in loader.names()
    packages.write_state("gxquotes", {**state, "remove": True})
    packages.discover()
    assert packages.read_state("gxquotes")["remove"]


@pytest.fixture
def api(isolated, monkeypatch):
    from app.api import gxquotes

    app = FastAPI()
    app.include_router(gxquotes.router)
    monkeypatch.setattr(gxquotes, "detect_capabilities", lambda: "refreshed")
    with TestClient(app) as client:
        assert (
            client.put(
                PATH, json={"url": "test"}, headers={"authorization": "Bearer x"}
            ).status_code
            == 403
        )
        app.dependency_overrides[require_management] = lambda: None
        yield client


def test_gateway_lifecycle(api, monkeypatch, caplog):
    from app.plugins.gxquotes.provider import Provider

    assert api.get(PATH).json()["source"] == "none"
    calls = []
    monkeypatch.setattr(
        Provider, "get_realtime_symbols", lambda self, symbols: calls.append(symbols) or [{}]
    )
    monkeypatch.setenv("KLINE_API_BASE_URL", "http://env.invalid")
    data = {"url": "https://privatepath.invalid/secret"}
    assert api.post(PATH + "/test", json=data).json()["ok"]
    assert api.get(PATH).json()["source"] == "env"
    response = api.put(PATH, json=data)
    assert response.json()["source"] == "local" and response.json()["available"]
    assert calls == [["600519.SH"]] * 2
    assert api.app.state.capabilities == "refreshed"
    handle = loader.get_provider("gxquotes")
    before = loader.minute_config_fingerprint("gxquotes")
    assert api.delete(PATH).json()["source"] == "env"
    assert loader.get_provider("gxquotes") is handle
    assert before != loader.minute_config_fingerprint("gxquotes")
    assert "secret" not in response.text + caplog.text
    monkeypatch.delenv("KLINE_API_BASE_URL")
    assert not api.delete(PATH).json()["available"]
    assert "gxquotes" not in loader.names()


@pytest.mark.parametrize("previous", ["", "https://old.invalid"])
def test_secrets_only_restore_activates_gateway_and_resets_live_state(api, monkeypatch, previous):
    from types import SimpleNamespace

    from app.api import config_backup
    from app.data_providers.runtime import Cap
    from app.services import preferences

    api.app.include_router(config_backup.router)
    if previous:
        monkeypatch.setenv("KLINE_API_BASE_URL", previous)
        loader.refresh_plugin("gxquotes")
    preferences.save({"provider_routes_version": 3, "realtime_data_provider": "gxquotes", "last_fetch_ms": 123})
    live = {"old": 1}
    refreshed = []
    api.app.state.quote_service = SimpleNamespace(reset_source_cache=live.clear)
    api.app.state.financial_scheduler = SimpleNamespace(update_capabilities=refreshed.append)
    restored = "https://new.invalid/private"
    response = api.post("/api/config-backup/apply", data={"categories": "secrets"},
                        files={"file": ("backup.zip", _secrets_archive(restored))})
    assert response.status_code == 200 and restored not in response.text
    assert loader.get_provider("gxquotes")._client._url == restored + "/reqxml"
    assert not live and preferences.load()["last_fetch_ms"] == 0
    assert api.app.state.capabilities.has(Cap.KLINE_DAILY_BATCH)
    assert refreshed == [api.app.state.capabilities]


@pytest.mark.parametrize("url", [None, 123, "https://user:private@new.invalid", "https://api.tickflow.org"])
def test_bad_gateway_restore_keeps_local_selection(isolated, url):
    from app.services import config_backup

    secrets_store.save({"gxquotes_gateway_url": "https://old.invalid"})
    config_backup.apply_archive(_secrets_archive(url))
    assert secrets_store.load()["gxquotes_gateway_url"] == "https://old.invalid"


@pytest.mark.parametrize(
    "url",
    [
        "file:///secret",
        "http://a:b@host",
        "http://host?token=secret",
        "http://[::1]",
        "http://127.1",
        "http://169.254.169.254",
        "http://x.invalid",
    ],
)
def test_bad_gateway_never_connects(api, monkeypatch, url):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("127.0.0.1", 80))])
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda *a: pytest.fail("connected"))
    response = api.put(PATH, json={"url": url})
    assert response.status_code == 400 and url not in response.text
    assert api.get(PATH).json()["source"] == "none"


def test_known_package_never_runs_and_respects_disabled(isolated, monkeypatch):
    import subprocess
    import sys
    from pathlib import Path
    from zipfile import ZipFile

    root = Path(__file__).resolve().parents[2]
    out = packages.settings.data_dir / "legacy.zip"
    subprocess.run(
        [sys.executable, str(root / "scripts/build_gxquotes_plugin.py"), "--output", str(out)],
        check=True,
    )
    folder = packages.version_dir("gxquotes", "0.5.0")
    with ZipFile(out) as archive:
        archive.extractall(folder)
    monkeypatch.setenv("KLINE_API_BASE_URL", "https://env.invalid")
    monkeypatch.setattr(packages, "import_module", lambda *a: pytest.fail("external code ran"))
    state = dict(schema=1, active="0.5.0", enabled=True)
    packages.write_state("gxquotes", state)
    loader._load_builtin_plugins()
    assert loader.is_builtin("gxquotes")
    assert loader.provider_has_dataset("gxquotes", "trade_detail"), loader._PLUGIN_STATUS["gxquotes"]["status"]
    assert loader.plugin_manifest("gxquotes")["entry"].startswith("app.plugins.")
    packages.write_state("gxquotes", {**state, "enabled": False})
    loader.refresh_plugin("gxquotes")
    assert "停用" in loader._PLUGIN_STATUS["gxquotes"]["status"]
    assert "gxquotes" not in loader.names()
    packages.write_state("gxquotes", state)
    (folder / "provider.py").write_text("# modified")
    loader.refresh_plugin("gxquotes")
    assert "冲突" in loader._PLUGIN_STATUS["gxquotes"]["status"]
    assert (folder / "provider.py").read_text() == "# modified"


def test_probe_pins_ip_preserves_tls_and_rejects_redirect(api, monkeypatch, caplog):
    from app.plugins.gxquotes.gateway import SECRET

    seen = []
    secrets_store.save({SECRET: "https://old.invalid"})
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("8.8.8.8", 443))])

    def send(self, request):
        seen.append((request.url.host, request.headers["host"], request.extensions["sni_hostname"]))
        return httpx.Response(302, headers={"Location": "http://127.0.0.1"}, request=request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", send)
    response = api.put(PATH, json={"url": "https://hidden.invalid/secret"})
    assert response.status_code == 400
    assert seen == [("8.8.8.8", "hidden.invalid", "hidden.invalid")]
    assert "hidden.invalid" not in response.text + caplog.text
    assert secrets_store.load()[SECRET] == "https://old.invalid"


def test_bad_input_and_failed_write_remain_private(api, monkeypatch, caplog):
    from app.plugins.gxquotes import gateway

    candidate = "https://private.invalid/secret"
    assert api.put(PATH, json=[candidate]).status_code == 400
    monkeypatch.setattr(gateway, "probe", lambda *a, **k: None)

    def denied(*args):
        raise OSError(candidate)

    monkeypatch.setattr(secrets_store, "save", denied)
    response = api.put(PATH, json={"url": candidate})
    assert response.status_code == 500
    assert candidate not in response.text + caplog.text
    assert api.get(PATH).json()["source"] == "none"


def test_dotenv_and_explicit_probe_without_candidate(api, monkeypatch):
    from app.plugins.gxquotes import gateway

    monkeypatch.setattr(packages.settings, "kline_api_base_url", "https://env.invalid")
    loader.refresh_plugin("gxquotes")
    calls = []
    monkeypatch.setattr(gateway, "probe", lambda url, **kw: calls.append((url, kw)))
    assert api.get(PATH).json()["available"]
    assert calls == []
    assert api.post(PATH + "/test", json={}).json()["ok"]
    assert calls == [("https://env.invalid", {"public_only": False})]


def test_rebinding_cannot_bypass_saved_gateway(api, monkeypatch):
    addresses = iter(["8.8.8.8", "169.254.169.254"])
    seen = []

    def resolve(*args, **kwargs):
        return [(2, 1, 6, "", (next(addresses), 443))]

    def send(self, request):
        seen.append(request.url.host)
        payload = dict(
            StockCode=["600519"],
            MarketSN=[1],
            QuoteLast=[10_500_000],
            PreClose=[10_000_000],
            Open=[10_000_000],
            High=[11_000_000],
            Low=[9_000_000],
            Volume=[10000],
            HQDateTime=[20261130093100],
        )
        return httpx.Response(200, json=payload, request=request)

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", send)
    response = api.put(PATH, json={"url": "https://rebind.invalid"})
    assert response.json()["available"]
    assert loader.get_provider("gxquotes").get_realtime_symbols(["600519.SH"]) is None
    assert seen == ["8.8.8.8"]


def test_discovery_performs_no_gateway_io(isolated, monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: pytest.fail("DNS"))
    monkeypatch.setattr(httpx.Client, "send", lambda *a, **kw: pytest.fail("HTTP"))
    loader.load_bundled_manifest("gxquotes")
    assert not loader._PLUGIN_STATUS["gxquotes"]["available"]
    monkeypatch.setenv("KLINE_API_BASE_URL", "https://env.invalid")
    loader.load_bundled_manifest("gxquotes")
    assert loader._PLUGIN_STATUS["gxquotes"]["available"]
