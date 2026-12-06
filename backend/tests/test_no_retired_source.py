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
    from app.config import settings
    from app.data_providers.capabilities import current_routing
    from app.main import app
    from app.services import preferences

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "kline_api_base_url", "")
    preferences._invalidate_cache()
    hosts = []

    def record(host, *args, **kwargs):
        hosts.append(str(host).lower().rstrip("."))
        raise OSError("offline")

    monkeypatch.setattr(socket, "getaddrinfo", record)
    original_connect = socket.socket.connect

    def deny_network(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            record(address[0])
        return original_connect(sock, address)

    monkeypatch.setattr(socket.socket, "connect", deny_network)
    monkeypatch.setattr("app.api.auth._client_ip", lambda request: "127.0.0.1")
    monkeypatch.setattr(settings, "auth_password", "")
    with TestClient(app) as client:
        assert set(client.get("/health").json()) == {"status", "version", "memory"}
        response = client.post("/api/capabilities/redetect")
        assert response.status_code == 200
        assert set(response.json()) == {"label", "capabilities"}
        assert all("tickflow" not in v for v in current_routing().values())
    assert not any(h == "tickflow.org" or h.endswith(".tickflow.org") for h in hosts)
    preferences._invalidate_cache()


if __name__ == "__main__":
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("DATA_DIR", sys.argv[2])
        patch.setenv("TSP_ENV_FILE", str(Path(sys.argv[2]) / "unused.env"))
        patch.setenv("TICKFLOW_API_KEY", "obsolete-test-value")
        patch.delenv("KLINE_API_BASE_URL", raising=False)
        _check_startup(Path(sys.argv[2]), patch)
