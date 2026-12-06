"""Legacy installations must never see a partly converted minute store."""
from datetime import datetime
from pathlib import Path
from threading import Lock
from types import SimpleNamespace
from unittest.mock import Mock

import polars as pl
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import settings as api
from app.api.auth import require_management
from app.config import settings
from app.data_providers import capabilities, custom
from app.plugins.gxquotes import gateway
from app.services import minute_adjust, preferences, provider_routing
from app.data_providers.runtime import CapabilitySet

URL = "/api/settings/gxquotes/migrate"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    preferences._invalidate_cache()
    preferences.save({"realtime_data_provider": "another", "dashboard_layout": ["untouched"]})
    provider_routing.initialize_routes(tmp_path)
    monkeypatch.setattr(custom, "provider_has_dataset", lambda name, dataset: name == "gxquotes")
    monkeypatch.setattr(custom, "list_plugins", lambda: [{
        "name": "gxquotes", "available": True, "datasets": [c["id"] for c in capabilities.CAPABILITY_REGISTRY
                                                              if c["default"] == "gxquotes"],
    }])
    monkeypatch.setattr(gateway, "probe", Mock())
    monkeypatch.setattr(gateway, "configured_gateway", lambda: ("https://sample.invalid", "env"))
    monkeypatch.setattr(api, "detect_capabilities", CapabilitySet)
    app = FastAPI()
    app.state.repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path), _write_lock=Lock(),
                                    clear_cache=Mock(), refresh_cache=Mock())
    app.include_router(api.router)
    app.dependency_overrides[require_management] = lambda: None
    with TestClient(app) as instance:
        yield instance
    preferences._invalidate_cache()


def _sample(root: Path, *, etf=False, daily=True, partial=False):
    asset = "etf_" if etf else ""
    part = root / f"kline_{asset}minute/date=2026-12-04/part.parquet"
    part.parent.mkdir(parents=True, exist_ok=True)
    symbols = ["510300.SH", "510500.SH"] if etf else ["600519.SH", "000001.SZ"]
    pl.DataFrame({
        "symbol": symbols, "datetime": [datetime(2026, 12, 4, 15)] * 2,
        "open": [5., 6.], "high": [6., 7.], "low": [4., 5.], "close": [5., 6.],
        "amount": [2000., 5000.], "volume": [1., 2.],
    }).write_parquet(part)
    if daily:
        target = root / f"kline_{asset}daily/date=2026-12-04/part.parquet"
        target.parent.mkdir(parents=True, exist_ok=True)
        frame = pl.DataFrame({"symbol": symbols, "close": [10., 12.]})
        (frame.head(1) if partial else frame).write_parquet(target)
    return part


def _body(keep=False):
    return {"expected_routes": capabilities.current_routing(), "keep_tickflow_extras": keep}


@pytest.mark.parametrize("keep", [False, True])
def test_migration_publishes_verified_stock_etf_together(tmp_path, client, keep):
    parts = [_sample(tmp_path), _sample(tmp_path, etf=True)]
    original = [p.read_bytes() for p in parts]
    response = client.post(URL, json=_body(keep))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["realtime_data_provider"] == "another"
    for field, default in capabilities.DEFAULT_ROUTES.items():
        if field != "realtime_data_provider":
            assert result[field] == (default or ("tickflow" if keep else ""))
    assert preferences.load()["dashboard_layout"] == ["untouched"]
    assert not api.get_capability_matrix()["legacy_routes"]
    assert minute_adjust.minute_basis_is_raw(tmp_path)
    for p, prior in zip(parts, original, strict=True):
        df = pl.read_parquet(p).sort("close")
        assert df["close"].to_list() == [10., 12.]
        assert df["amount"].to_list() == [2000., 5000.]
        backup = tmp_path / "provider_migrations/gxquotes-v2/previous" / p.relative_to(tmp_path)
        assert backup.read_bytes() == prior
    provider_routing.initialize_routes(tmp_path)
    assert preferences.get_daily_data_provider() == "gxquotes"
    assert client.post(URL, json=_body()).status_code == 409


@pytest.mark.parametrize("mode", ["no_anchor", "partial", "stale", "unavailable", "write_failed", "old_layout"])
def test_failures_keep_original_prices_and_routes(tmp_path, client, monkeypatch, mode):
    parts = [_sample(tmp_path), _sample(tmp_path, etf=True, daily=mode != "no_anchor", partial=mode == "partial")]
    original = [p.read_bytes() for p in parts]
    body = _body()
    if mode == "stale":
        preferences.save({"daily_data_provider": "someone_else"})
    if mode == "unavailable":
        monkeypatch.setattr(custom, "list_plugins", lambda: [])
    if mode == "write_failed":
        monkeypatch.setattr(preferences, "save", Mock(side_effect=OSError("disk full")))
    if mode == "old_layout":
        (tmp_path / "kline_minute/old.parquet").write_bytes(b"legacy")
    old = preferences.load()
    response = client.post(URL, json=body)
    assert response.status_code in (409, 500), response.text
    assert preferences.load() == old
    assert not minute_adjust.minute_basis_is_raw(tmp_path)
    assert original == [p.read_bytes() for p in parts]


def test_no_direct_switch_past_legacy_minutes(tmp_path, client):
    _sample(tmp_path)
    r = client.put("/api/settings/preferences/data-providers", json={"daily_data_provider": "gxquotes"})
    assert r.status_code == 409
    assert preferences.get_daily_data_provider() == "tickflow"


def test_empty_workspace_legacy_switch_marks_raw(tmp_path, client):
    assert client.post(URL, json=_body()).status_code == 200
    assert minute_adjust.minute_basis_is_raw(tmp_path)


def test_recover_interrupted_publish_on_next_launch(tmp_path, client):
    part = _sample(tmp_path)
    original = part.read_bytes()
    job = tmp_path / "provider_migrations/gxquotes-v2"
    previous = job / "previous/kline_minute"
    previous.parent.mkdir(parents=True)
    (tmp_path / "kline_minute").rename(previous)
    part.parent.mkdir(parents=True)
    part.write_bytes(b"interrupted")
    (job / "publishing").touch()
    provider_routing.initialize_routes(tmp_path)
    assert part.read_bytes() == original
    assert preferences.get_daily_data_provider() == "tickflow"


def test_retry_after_interruption_while_staging(tmp_path, client, monkeypatch):
    part = _sample(tmp_path)
    original = part.read_bytes()
    with monkeypatch.context() as patch:
        patch.setattr(provider_routing, "_stage_minutes", Mock(side_effect=KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            provider_routing.migrate_routes(client.app.state, _body()["expected_routes"], False)
    provider_routing.initialize_routes(tmp_path)
    assert part.read_bytes() == original
    assert preferences.get_daily_data_provider() == "tickflow"
    assert client.post(URL, json=_body()).status_code == 200


def test_corrupt_preferences_cannot_trigger_rollback(tmp_path, client):
    part = _sample(tmp_path)
    original = part.read_bytes()
    job = tmp_path / "provider_migrations/gxquotes-v2"
    previous = job / "previous/kline_minute"
    previous.mkdir(parents=True)
    (job / "publishing").touch()
    (tmp_path / "user_data/preferences.json").write_text("{")
    with pytest.raises(ValueError):
        provider_routing.initialize_routes(tmp_path)
    assert part.read_bytes() == original
    assert previous.exists()


def test_migration_verifies_configured_gateway_before_writes(tmp_path, client, monkeypatch):
    probe = Mock(side_effect=RuntimeError("secret"))
    monkeypatch.setattr(gateway, "probe", probe)
    response = client.post(URL, json=_body())
    assert response.status_code == 409 and "secret" not in response.text
    probe.assert_called_once_with("https://sample.invalid", public_only=False)
    assert preferences.get_daily_data_provider() == "tickflow"
    assert not (tmp_path / "provider_migrations").exists()


@pytest.mark.parametrize("asset", ["stock", "etf"])
def test_disabled_factors_rebuild_legacy_daily_prices(tmp_path, client, asset):
    raw, table = (("kline_daily", "kline_daily_enriched") if asset == "stock"
                  else ("kline_etf_daily", "kline_etf_enriched"))
    symbol = "600519.SH" if asset == "stock" else "510300.SH"
    part = "date=2026-12-04/part.parquet"
    frame = pl.DataFrame({"symbol": [symbol], "date": [datetime(2026, 12, 4).date()],
                          "open": [19.], "high": [22.], "low": [18.], "close": [20.],
                          "volume": [100.], "amount": [200000.]})
    for name in (raw, table):
        (tmp_path / name / part).parent.mkdir(parents=True)
    frame.write_parquet(tmp_path / raw / part)
    frame.with_columns(pl.lit(10.).alias("close"), pl.lit(20.).alias("raw_close")).write_parquet(tmp_path / table / part)
    response = client.post(URL, json=_body())
    assert response.status_code == 200, response.text
    assert pl.read_parquet(tmp_path / table / part)["close"].item() == 20.
    old = tmp_path / "provider_migrations/gxquotes-v2/previous" / table / part
    assert pl.read_parquet(old)["close"].item() == 10.


def test_missing_raw_daily_history_keeps_adjusted_and_minute_tables(tmp_path, client):
    part = _sample(tmp_path)
    before = part.read_bytes()
    orphan = tmp_path / "kline_daily_enriched/date=2026-12-03/part.parquet"
    orphan.parent.mkdir(parents=True)
    pl.DataFrame({"symbol": ["600519.SH"], "close": [99.]}).write_parquet(orphan)
    response = client.post(URL, json=_body())
    assert response.status_code == 409
    assert "原价日线" in response.json()["detail"]
    assert part.read_bytes() == before and not minute_adjust.minute_basis_is_raw(tmp_path)
    assert preferences.get_adj_factor_provider() == "tickflow"
    assert pl.read_parquet(orphan)["close"].item() == 99.
    assert client.post(URL, json=_body(keep=True)).status_code == 200


def test_changed_gateway_during_staging_aborts_switch(tmp_path, client, monkeypatch):
    part = _sample(tmp_path)
    before = part.read_bytes()
    monkeypatch.setattr(gateway, "configured_gateway", Mock(side_effect=[
        ("https://first.invalid", "env"), ("https://next.invalid", "env"),
    ]))
    response = client.post(URL, json=_body())
    assert response.status_code == 409
    assert "网关配置已变更" in response.json()["detail"]
    assert part.read_bytes() == before
    assert preferences.get_daily_data_provider() == "tickflow"
