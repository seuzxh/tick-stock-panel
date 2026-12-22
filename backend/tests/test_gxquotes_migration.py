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
from app.data_providers.runtime import CapabilitySet
from app.plugins.gxquotes import gateway
from app.services import minute_adjust, preferences, provider_routing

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


def test_retired_routes_require_bundled_ifind_then_publish_together(client, monkeypatch):
    from app import secrets_store

    preferences.save(dict.fromkeys([
        "realtime_data_provider", "daily_data_provider", "adj_factor_provider",
        "financial_data_provider", "trading_calendar_provider",
    ], " FuYao "))
    secrets_store.save({"fuyao_api_key": "obsolete", "other": "keep"})
    plugins = custom.list_plugins()
    entry = {"name": "ifind", "origin": "external", "available": True, "datasets": ["financial", "adj_factor"]}
    monkeypatch.setattr(custom, "list_plugins", lambda: [*plugins, entry])
    preview = api.get_capability_matrix()["migration"]
    assert preview["pending"] and any("iFinD" in s for s in preview["blockers"])
    assert client.post(URL, json=_body()).status_code == 409
    assert secrets_store.load()["fuyao_api_key"] == "obsolete"
    entry["origin"] = "builtin"
    preview = api.get_capability_matrix()["migration"]
    assert not preview["blockers"]
    target = preview["target"]
    assert target["daily_data_provider"] == target["realtime_data_provider"] == "gxquotes"
    assert target["adj_factor_provider"] == target["financial_data_provider"] == target["trading_calendar_provider"] == "ifind"
    assert client.post(URL, json={"expected_revision": preview["revision"]}).status_code == 200
    assert all(preferences.load()[key] == target[key] for key in (
        "adj_factor_provider", "financial_data_provider", "trading_calendar_provider", "daily_data_provider",
    ))
    assert secrets_store.load() == {"other": "keep"}
    assert not provider_routing.migration_pending()


def test_calendar_only_upgrade_does_not_require_gateway_or_change_quotes(client, monkeypatch):
    preferences.save({"provider_routes_version": 3, "trading_calendar_provider": "fuyao"})
    plugins = custom.list_plugins()
    monkeypatch.setattr(custom, "list_plugins", lambda: [*plugins, {
        "name": "ifind", "origin": "builtin", "available": True, "datasets": ["financial", "adj_factor"],
    }])
    monkeypatch.setattr(gateway, "configured_gateway", lambda: ("", "none"))
    assert not provider_routing.migration_pending()
    assert client.post(URL, json=_body()).status_code == 200
    gateway.probe.assert_not_called()
    assert preferences.get_trading_calendar_provider() == "ifind"
    assert preferences.load()["realtime_data_provider"] == "another"


def test_calendar_only_preview_expires_after_explicit_choice(client):
    preferences.save({"provider_routes_version": 3, "trading_calendar_provider": "fuyao"})
    preview = api.get_capability_matrix()["migration"]
    assert preview["pending"] and preview["target"]["trading_calendar_provider"] == "ifind"
    preferences.save({"trading_calendar_provider": ""})
    assert client.post(URL, json={"expected_revision": preview["revision"]}).status_code == 409
    assert preferences.get_trading_calendar_provider() == ""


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


def _body():
    return {"expected_revision": provider_routing.migration_preview(settings.data_dir)["revision"]}


@pytest.mark.parametrize("version", [1, 2])
def test_migration_publishes_verified_stock_etf_together(tmp_path, client, version, monkeypatch):
    preferences.save({"provider_routes_version": version})
    target = provider_routing.migration_preview(tmp_path)["target"]
    parts = [_sample(tmp_path), _sample(tmp_path, etf=True)]
    from market_upgrade_fixture import reopen, seed

    snapshot, dataset = seed(tmp_path)
    preserved = {p: p.read_bytes() for p in tmp_path.rglob("*.parquet") if p not in parts}
    original = [p.read_bytes() for p in parts]
    old_routes = preferences.load()
    with monkeypatch.context() as patch:
        patch.setattr(preferences, "save", Mock(side_effect=OSError("disk full")))
        assert client.post(URL, json=_body()).status_code == 500
    assert preferences.load() == old_routes
    reopen(tmp_path, version, snapshot, dataset)
    preferences._invalidate_cache()
    assert [p.read_bytes() for p in parts] == original
    assert all(p.read_bytes() == prior for p, prior in preserved.items())
    response = client.post(URL, json=_body())
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["realtime_data_provider"] == "another"
    for field in capabilities.DEFAULT_ROUTES:
        if field != "realtime_data_provider":
            assert result[field] == target[field]
    assert preferences.load()["dashboard_layout"] == ["untouched"]
    assert not api.get_capability_matrix()["migration"]["pending"]
    assert minute_adjust.minute_basis_is_raw(tmp_path)
    for p, prior in zip(parts, original, strict=True):
        df = pl.read_parquet(p).sort("close")
        assert df["close"].to_list() == [10., 12.]
        assert df["amount"].to_list() == [2000., 5000.]
        backup = next((tmp_path / "provider_migrations").glob("gxquotes-v3-*/previous")) / p.relative_to(tmp_path)
        assert backup.read_bytes() == prior
    reopen(tmp_path, 3, snapshot, dataset)
    preferences._invalidate_cache()
    assert preferences.get_daily_data_provider() == "gxquotes"
    assert preferences.load()["provider_routes_version"] == 3
    assert preferences.load()["realtime_data_provider"] == "another"
    assert all(p.read_bytes() == prior for p, prior in preserved.items())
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
    for _ in range(2):
        provider_routing.initialize_routes(tmp_path)
        assert preferences.load() == old
    assert not minute_adjust.minute_basis_is_raw(tmp_path)
    assert original == [p.read_bytes() for p in parts]


def test_no_direct_switch_past_legacy_minutes(tmp_path, client):
    _sample(tmp_path)
    r = client.put("/api/settings/preferences/data-providers", json={"daily_data_provider": "gxquotes"})
    assert r.status_code == 409
    assert preferences.get_daily_data_provider() == ""


def test_empty_workspace_legacy_switch_marks_raw(tmp_path, client):
    assert client.post(URL, json=_body()).status_code == 200
    assert minute_adjust.minute_basis_is_raw(tmp_path)


def test_windows_empty_workspace_migration_syncs_stage(tmp_path, client, monkeypatch):
    import os

    def windows_fsync(descriptor):
        os.write(descriptor, b"")  # Windows rejects _commit on a read-only descriptor.
        os.fsync(descriptor)

    monkeypatch.setattr(provider_routing, "os", SimpleNamespace(
        name="nt", walk=os.walk, fsync=windows_fsync, getenv=os.getenv,
    ))
    response = client.post(URL, json=_body())
    assert response.status_code == 200, response.text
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
    assert preferences.get_daily_data_provider() == ""


def test_retry_after_interruption_while_staging(tmp_path, client, monkeypatch):
    part = _sample(tmp_path)
    original = part.read_bytes()
    with monkeypatch.context() as patch:
        patch.setattr(provider_routing, "_stage_minutes", Mock(side_effect=KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            provider_routing.migrate_routes(client.app.state, _body()["expected_revision"])
    provider_routing.initialize_routes(tmp_path)
    assert part.read_bytes() == original
    assert preferences.get_daily_data_provider() == ""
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
    assert preferences.get_daily_data_provider() == ""
    assert not (tmp_path / "provider_migrations").exists()


@pytest.mark.parametrize("asset", ["stock", "etf"])
@pytest.mark.parametrize("upgrade", [True, False])
def test_factor_changes_rebuild_daily_prices(tmp_path, client, asset, upgrade):
    if not upgrade:
        preferences.save({"provider_routes_version": 3, "adj_factor_provider": "previous"})
        minute_adjust.mark_minute_basis_raw(tmp_path)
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
    response = (client.post(URL, json=_body()) if upgrade else client.put(
        "/api/settings/preferences/data-providers", json={"adj_factor_provider": "baostock"},
    ))
    assert response.status_code == 200, response.text
    assert pl.read_parquet(tmp_path / table / part)["close"].item() == 20.
    old = next((tmp_path / "provider_migrations").glob("gxquotes-v3-*/previous")) / table / part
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
    assert preferences.get_adj_factor_provider() == ""
    assert pl.read_parquet(orphan)["close"].item() == 99.
    assert client.post(URL, json={**_body(), "keep_tickflow_extras": True}).status_code == 422


def test_changed_gateway_during_staging_aborts_switch(tmp_path, client, monkeypatch):
    part = _sample(tmp_path)
    before = part.read_bytes()
    body = _body()
    original = provider_routing._stage_minutes

    def switch_gateway(root, job):
        original(root, job)
        monkeypatch.setattr(gateway, "configured_gateway", lambda: ("https://next.invalid", "env"))

    monkeypatch.setattr(provider_routing, "_stage_minutes", switch_gateway)
    response = client.post(URL, json=body)
    assert response.status_code == 409
    assert "网关配置已变更" in response.json()["detail"]
    assert part.read_bytes() == before
    assert preferences.get_daily_data_provider() == ""


def test_success_is_durable_when_credential_cleanup_interrupted(tmp_path, client, monkeypatch):
    from app import secrets_store

    parts = [_sample(tmp_path), _sample(tmp_path, etf=True)]
    secrets_store.save({"tickflow_api_key": "obsolete", "ai_api_key": "retain-me"})
    (tmp_path / "capabilities.json").write_text("old")
    with monkeypatch.context() as patch:
        patch.setattr(secrets_store, "clear", Mock(side_effect=OSError("busy")))
        assert client.post(URL, json=_body()).status_code == 200
    published = [p.read_bytes() for p in parts]
    for _ in range(2):
        provider_routing.initialize_routes(tmp_path)
        assert [p.read_bytes() for p in parts] == published
        assert preferences.load()["provider_routes_version"] == 3
        assert secrets_store.load() == {"ai_api_key": "retain-me"}
        assert not (tmp_path / "capabilities.json").exists()


def test_second_rename_failure_restores_first_publication(tmp_path, client, monkeypatch):
    paths = [_sample(tmp_path), _sample(tmp_path, etf=True)]
    before = [p.read_bytes() for p in paths]
    rename = Path.rename

    def interrupt(path, dest):
        if path == tmp_path / "kline_etf_minute":
            raise OSError("simulated rename failure")
        return rename(path, dest)

    monkeypatch.setattr(Path, "rename", interrupt)
    assert client.post(URL, json=_body()).status_code == 500
    for _ in range(2):
        provider_routing.initialize_routes(tmp_path)
        assert [p.read_bytes() for p in paths] == before
    assert provider_routing.migration_pending()


def test_restart_mid_rollback_after_aborted_dir_moved(tmp_path, client):
    part = _sample(tmp_path)
    before = part.read_bytes()
    job = tmp_path / "provider_migrations/gxquotes-v3-test"
    previous = job / "previous/kline_minute"
    previous.parent.mkdir(parents=True)
    (tmp_path / "kline_minute").rename(previous)
    (job / "aborted-kline_minute").mkdir()
    (job / "aborted-kline_minute/part.parquet").write_bytes(b"partial")
    (tmp_path / "kline_minute").mkdir()
    (job / "publishing").touch()
    for _ in range(2):
        provider_routing.initialize_routes(tmp_path)
        assert part.read_bytes() == before


def test_committed_workspace_survives_view_refresh_failure(tmp_path, client):
    _sample(tmp_path)
    client.app.state.repo.rebuild_views = Mock(side_effect=OSError("temp failure"))
    assert client.post(URL, json=_body()).status_code == 200
    for _ in range(2):
        provider_routing.initialize_routes(tmp_path)
        assert minute_adjust.minute_basis_is_raw(tmp_path)
        assert not provider_routing.migration_pending()


def test_publication_retains_journal_until_prefs_sync(tmp_path, client, monkeypatch):
    _sample(tmp_path)
    import os

    if os.name == "nt":
        pytest.skip("directory fsync is POSIX only")
    user_dir = (tmp_path / "user_data").stat()
    fsync = os.fsync

    def interrupt(descriptor):
        if os.path.samestat(os.fstat(descriptor), user_dir):
            raise OSError("directory busy")
        fsync(descriptor)

    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", interrupt)
        assert client.post(URL, json=_body()).status_code == 500
    marker = next((tmp_path / "provider_migrations").glob("*/publishing"))
    provider_routing.initialize_routes(tmp_path)
    assert not marker.exists()
    assert not provider_routing.migration_pending()


@pytest.mark.parametrize(("table", "view"), [("kline_daily", "kline_daily"), ("kline_daily_enriched", "kline_enriched")])
def test_rebuild_rejects_failed_nonempty_view(tmp_path, table, view):
    from types import SimpleNamespace

    from app.market_repository import KlineRepository

    directory = tmp_path / table
    directory.mkdir()
    (directory / "part.parquet").touch()
    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path), refresh_view=Mock(return_value=False))
    with pytest.raises(OSError, match=view):
        KlineRepository.rebuild_views(repo)


def test_reset_runs_under_publication_barrier_after_writer_locks_release(tmp_path, client):
    _sample(tmp_path)
    lock = Lock()
    calls = []

    from contextlib import contextmanager

    @contextmanager
    def paused():
        calls.append("pause")
        try:
            yield
        finally:
            calls.append("resume")

    def reset():
        assert provider_routing.publishing.is_set()
        assert lock.acquire(blocking=False)
        lock.release()
        calls.append(True)

    client.app.state.quote_service = SimpleNamespace(
        _fetch_lock=lock, is_paused=lambda: False, paused=paused, reset_source_cache=reset,
    )
    assert client.post(URL, json=_body()).status_code == 200
    assert calls == ["pause", True, "resume"]
