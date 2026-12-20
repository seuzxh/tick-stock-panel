"""Distribution and network regression checks for retired market integrations."""

import importlib.util
import socket
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]


def test_distribution_dependencies():
    lock = tomllib.loads((ROOT / "backend/uv.lock").read_text(encoding="utf-8"))
    assert "tickflow" not in {p["name"] for p in lock["package"]}
    assert not (ROOT / "tiers.yaml").exists()
    assert not (ROOT / "backend/app/tickflow").exists()
    assert importlib.util.find_spec("tickflow") is None


@pytest.mark.parametrize(
    "text",
    [
        "import tickflow",
        "from app.plugins.fuyao import Provider",
        "URL = 'https://fuyao.aicubes.cn/api'",
        'key = "FUYAO_API_KEY"',
        'name = "fu" + "yao"',
        "URL = 'https://api.tickflow.org'",
        "from tickflow import Client",
        'importlib.import_module("tick" + "flow")',
    ],
)
def test_scan_detects_reintroduced_provider(tmp_path, text):
    target = tmp_path / "backend/app"
    target.mkdir(parents=True)
    (target / "bad.py").write_text(text, encoding="utf-8")
    scan = ROOT / "scripts/check_retired_market_source.py"
    result = subprocess.run([sys.executable, str(scan), "--root", str(tmp_path)])
    assert result.returncode == 1


@pytest.mark.parametrize("name", ["mkdocs.yml", "scripts/docs/redirects.json"])
def test_scan_allows_archived_document_links_only(tmp_path, name):
    target = tmp_path / name
    target.parent.mkdir(parents=True, exist_ok=True)
    content = (ROOT / name).read_text(encoding="utf-8")
    target.write_text(content, encoding="utf-8")
    scan = ROOT / "scripts/check_retired_market_source.py"
    result = subprocess.run([sys.executable, str(scan), "--root", str(tmp_path)])
    assert result.returncode == 0

    # An archived page reference must not exempt additional retired endpoints.
    line = next(line for line in content.splitlines() if "tickflow" in line.lower())
    target.write_text(content.replace(line, line + " https://api.tickflow.org"), encoding="utf-8")
    result = subprocess.run([sys.executable, str(scan), "--root", str(tmp_path)])
    assert result.returncode == 1


def test_start_and_redetect_are_offline(tmp_path):
    # Lifespan shutdown closes the process-wide notification and job executors.
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import runpy, sys; runpy.run_path(sys.argv[1], run_name='__main__')",
            str(Path(__file__).resolve()),
            str(tmp_path),
        ],
        cwd=ROOT / "backend",
        timeout=60,
        check=True,
    )


def _check_startup(tmp_path, monkeypatch):
    import json
    from datetime import datetime
    from io import BytesIO
    from types import SimpleNamespace
    from urllib.parse import urlsplit
    from zipfile import ZipFile

    import httpx
    from tivelo_contracts.errors import ErrorCode, TiveloError

    from app.config import settings
    from app.data_providers.base import ProviderRequestError
    from app.data_providers.capabilities import current_routing
    from app.data_providers.custom import loader
    from app.jobs import daily_pipeline
    from app.main import app
    from app.plugins.gxquotes.client import Client, GatewayError
    from app.services import auth, config_backup, kline_sync, preferences
    from app.services.engine_jobs import preparation
    from app.services.engine_jobs.preparation_models import RoutedDailyInput

    phase = "startup"
    attempts = []

    def record(host, protocol):
        attempts.append((phase, protocol, str(host).casefold().rstrip(".")))

    def deny_dns(host, *args, **kwargs):
        record(host, "DNS")
        raise OSError("offline")

    original_connect = socket.socket.connect
    original_send = httpx.Client._send_single_request

    def deny_network(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6) and address[0] not in (
            "127.0.0.1",
            "::1",
        ):
            record(address[0], "TCP")
            raise OSError("offline")
        return original_connect(sock, address)

    def mock_response(request):
        record(request.url.host, "HTTP")
        return httpx.Response(503, request=request)

    def send(client, request):
        if isinstance(client, TestClient) and request.url.host == "testserver":
            return original_send(client, request)
        return mock_response(request)

    async def async_send(client, request):
        return mock_response(request)

    monkeypatch.setattr(socket, "getaddrinfo", deny_dns)
    monkeypatch.setattr(socket.socket, "connect", deny_network)
    monkeypatch.setattr(httpx.Client, "_send_single_request", send)
    monkeypatch.setattr(httpx.AsyncClient, "_send_single_request", async_send)
    if importlib.util.find_spec("requests"):
        import requests

        def deny_request(adapter, request, **kwargs):
            record(urlsplit(request.url).hostname, "requests")
            raise requests.ConnectionError("offline")

        monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", deny_request)

    assert settings.data_dir.resolve() == tmp_path.resolve()
    auth.set_password("test-local-pass")
    with TestClient(app) as client:
        assert set(client.get("/health").json()) == {"status", "version", "memory"}
        assert client.post("/api/capabilities/redetect").status_code == 401
        assert (
            client.post("/api/auth/login", json={"password": "test-local-pass"}).status_code == 200
        )
        phase = "redetect"
        response = client.post("/api/capabilities/redetect")
        assert response.status_code == 200
        assert set(response.json()) == {"label", "capabilities"}
        assert all("tickflow" not in v for v in current_routing().values())
        phase = "reload"
        monkeypatch.setenv("KLINE_API_BASE_URL", "https://api.tickflow.org")
        assert client.post("/api/settings/data-sources/reload").status_code == 200
        assert "gxquotes" not in loader.names()

        # Recreate a workspace with retired routes. Both scheduled and on-demand
        # operations must refuse it, before opening a plugin or using cached grants.
        preferences.save({"provider_routes_version": 1, "daily_data_provider": "tickflow"})
        phase = "scheduled"
        reached = []

        def pipeline(**kwargs):
            with pytest.raises(ProviderRequestError):
                daily_pipeline.run_now(app.state.repo, app.state.capabilities, **kwargs)
            reached.append(True)
            raise ProviderRequestError("expected migration gate")

        daily_pipeline._scheduled_pipeline_task(pipeline)
        assert reached == [True]
        phase = "backfill"
        with pytest.raises(kline_sync.DailySourceUnavailableError):
            list(
                kline_sync.iter_daily_frames(
                    ["600519.SH"],
                    app.state.capabilities,
                    start_time=datetime(2025, 1, 1),
                    end_time=datetime(2025, 2, 1),
                )
            )
        phase = "freeze"
        source = RoutedDailyInput.model_construct(expected_provider="tickflow")
        capture = SimpleNamespace(versions=(), datasets=(source,))
        with pytest.raises(TiveloError) as caught:
            preparation.freeze(
                SimpleNamespace(data_dir=tmp_path), SimpleNamespace(prepare=None, capture=capture)
            )
        assert caught.value.code == ErrorCode.SOURCE_UNAVAILABLE
        phase = "restore"
        # Import an archive created before route migration. A modern export would
        # strip the obsolete values before the restore code could examine them.
        preferences.save({"provider_routes_version": 3, "daily_data_provider": ""})
        archive = BytesIO()
        with ZipFile(archive, "w") as backup:
            backup.writestr(
                "manifest.json", json.dumps({"format": config_backup.BACKUP_FORMAT, "version": 1})
            )
            backup.writestr(
                "user_data/preferences.json",
                json.dumps(
                    {
                        "daily_data_provider": "tickflow",
                        "stock_preview_daily_bars": 120,
                    }
                ),
            )
            backup.writestr(
                "user_data/secrets.json",
                json.dumps(
                    {
                        "tickflow_api_key": "obsolete",
                        "ai_api_key": "restored-test-value",
                        "gxquotes_gateway_url": "https://api.tickflow.org",
                    }
                ),
            )
        result = client.post(
            "/api/config-backup/apply",
            files={"file": ("legacy.zip", archive.getvalue(), "application/zip")},
            data={"allow_overwrite": "true", "categories": "preferences,secrets"},
        )
        assert result.status_code == 200, result.text
        saved = json.loads((tmp_path / "user_data/preferences.json").read_text(encoding="utf-8"))
        assert saved["daily_data_provider"] == "gxquotes"
        assert saved["stock_preview_daily_bars"] == 120
        secrets = json.loads((tmp_path / "user_data/secrets.json").read_text(encoding="utf-8"))
        assert secrets["ai_api_key"] == "restored-test-value"
        assert not {"tickflow_api_key", "gxquotes_gateway_url"}.intersection(secrets)

        # Positive controls demonstrate that the recorder sees original hosts
        # before proxy forwarding and every retry, without external connections.
        phase = "probe"
        with httpx.Client(proxy="http://proxy.invalid") as via_proxy:
            assert via_proxy.get("https://control.invalid/").status_code == 503
        with (
            Client("https://retry.invalid", retries=2, interval=0) as gateway,
            pytest.raises(GatewayError),
        ):
            gateway.request({"Action": 10000})
        phase = "shutdown"
    assert [a for a in attempts if a[0] == "probe"] == [
        ("probe", "HTTP", "control.invalid"),
        *[("probe", "HTTP", "retry.invalid")] * 3,
    ]
    assert not any(h == "tickflow.org" or h.endswith(".tickflow.org") for _, _, h in attempts)
    assert not [a for a in attempts if a[0] != "probe"], attempts


if __name__ == "__main__":
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("DATA_DIR", sys.argv[2])
        patch.setenv("TSP_ENV_FILE", str(Path(sys.argv[2]) / "unused.env"))
        patch.setenv("TICKFLOW_API_KEY", "obsolete-test-value")
        patch.delenv("KLINE_API_BASE_URL", raising=False)
        _check_startup(Path(sys.argv[2]), patch)
