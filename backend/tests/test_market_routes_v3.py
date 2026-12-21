import json
from pathlib import Path

import pytest

from app.config import settings
from app.plugins.gxquotes.gateway import GatewayError, validate_url
from app.services import preferences, provider_routing
from app.services.legacy_market import is_retired_url, plan_routes


@pytest.mark.parametrize("version", [1, 2])
def test_only_retired_and_implicit_routes_change(version):
    saved = dict(provider_routes_version=version, realtime_data_provider="desk",
                 financial_data_provider="", daily_data_provider="  TickFlow ")
    routes = plan_routes(saved, legacy=True, factors_verified=True)
    assert len(routes) == 9 and routes["daily_data_provider"] == "gxquotes"
    assert routes["realtime_data_provider"] == "desk" and routes["financial_data_provider"] == ""
    assert routes["adj_factor_provider"] == ("baostock" if version == 1 else "")


def test_retired_endpoint_and_credential_boundaries(monkeypatch):
    from app import secrets_store
    from app.data_providers.custom.provider import _token_from_env
    from app.services.config_backup import _filter_retired, _validate_preferences

    for url in ("https://FUYAO.aicubes.cn.:443", "https://sub.fuyao.aicubes.cn", "https://fuyao%2eaicubes.cn"):
        assert is_retired_url(url)
        with pytest.raises(GatewayError):
            validate_url(url)
    assert not is_retired_url("https://fuyao.aicubes.cn.example.org")
    monkeypatch.setenv("FUYAO_API_KEY", "unused")
    assert not _token_from_env("FUYAO_API_KEY")
    assert not secrets_store.get_env_backed_secret("alias_api_key", "FUYAO_API_KEY")
    data = {"FUYAO_API_KEY": "retired", "unrelated": True}
    _filter_retired(data)
    assert data == {"unrelated": True}
    assert _validate_preferences(b'{"trading_calendar_provider":"fuyao"}') == {"trading_calendar_provider": "ifind"}


def test_new_install_without_factor_proof():
    result = plan_routes({}, legacy=False, factors_verified=False)
    assert list(result.values()).count("gxquotes") == 7
    assert result["financial_data_provider"] == "akshare"
    assert result["adj_factor_provider"] == ""


@pytest.mark.parametrize("url", ["https://api.tickflow.org", "https://TICKFLOW.ORG./v1", "https://api.tickflow.org:443/"])
def test_retired_endpoint_is_blocked(url):
    assert is_retired_url(url)
    assert not is_retired_url("https://tickflow.org.example.net")
    with pytest.raises(GatewayError):
        validate_url(url)


@pytest.mark.parametrize("saved", [[], {"provider_routes_version": 4}, {"provider_routes_version": True}])
def test_reject_damaged_workspace(tmp_path: Path, monkeypatch, saved):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    p = tmp_path / "user_data/preferences.json"
    p.parent.mkdir()
    p.write_text(json.dumps(saved))
    preferences._invalidate_cache()
    with pytest.raises(ValueError):
        provider_routing.initialize_routes(tmp_path)
    assert json.loads(p.read_text()) == saved


def test_pending_workspace_blocks_catalog_and_manual_pipeline(monkeypatch, tmp_path):
    from unittest.mock import Mock

    from app.data_providers.base import ProviderRequestError
    from app.data_providers.custom.managed import ManagedProvider
    from app.jobs import daily_pipeline

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    preferences.save({"provider_routes_version": 1, "instruments_data_provider": "desk"})
    probe = Mock()
    with pytest.raises(ProviderRequestError):
        ManagedProvider(probe).get_instruments("stock")
    probe.get_instruments.assert_not_called()
    with pytest.raises(ProviderRequestError):
        daily_pipeline.run_now(Mock(), Mock())


def test_preview_reads_supplied_root_strictly(tmp_path):
    p = tmp_path / "user_data/preferences.json"
    p.parent.mkdir()
    p.write_text(json.dumps({"provider_routes_version": 2, "daily_data_provider": "desk"}))
    assert provider_routing.migration_preview(tmp_path)["target"]["daily_data_provider"] == "desk"
    p.write_text("{")
    with pytest.raises(ValueError):
        provider_routing.migration_preview(tmp_path)


def test_dns_alias_cannot_reach_retired_endpoint(monkeypatch):
    import socket

    import httpx

    from app.data_providers.base import ProviderRequestError
    from app.data_providers.custom.provider import _check_destination
    from app.plugins.gxquotes.gateway import PublicTransport

    request = httpx.Request("GET", "https://alias.invalid")
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: [(2, 1, 6, "api.tickflow.org.", ("8.8.8.8", 443))])
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda *a: pytest.fail("connected"))
    with pytest.raises(ProviderRequestError):
        _check_destination(request)
    with PublicTransport() as transport, pytest.raises(GatewayError):
        transport.handle_request(request)


def test_preview_revision_tracks_supplied_gateway(tmp_path):
    from app.plugins.gxquotes.gateway import SECRET

    folder = tmp_path / "user_data"
    folder.mkdir()
    (folder / "preferences.json").write_text('{"provider_routes_version": 1}')
    before = provider_routing.migration_preview(tmp_path)
    (folder / "secrets.json").write_text(json.dumps({SECRET: "https://quotes.example.org"}))
    after = provider_routing.migration_preview(tmp_path)
    assert before["revision"] != after["revision"]
    assert not after["blockers"]


def test_probe_rejects_retired_url_before_opening():
    from types import SimpleNamespace as NS

    from fastapi import HTTPException

    from app.api.settings import test_data_source

    with pytest.raises(HTTPException) as caught:
        test_data_source(NS(provider="desk", config=NS(name="desk", datasets={"daily": NS(url="https://api.tickflow.org")})))
    assert caught.value.status_code == 422


def test_research_clients_refuse_pending_workspace(monkeypatch, tmp_path):
    from types import SimpleNamespace as NS

    from app.services.engine_jobs import routed_daily

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    preferences.save({"provider_routes_version": 2})
    with pytest.raises(routed_daily.TiveloError):
        routed_daily.check_workspace(NS(data_dir=tmp_path.resolve()))
