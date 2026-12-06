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
