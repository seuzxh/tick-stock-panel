import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import polars as pl
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.financials import router
from app.backtest.fundamentals import load_fundamental_snapshot
from app.data_providers import custom
from app.services import financial_sync as sync
from app.services import preferences
from app.share_capital import load_share_history
from app.tickflow.capabilities import Cap, CapabilitySet


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(preferences, "set_financial_sync_time", lambda *args: None)
    monkeypatch.setattr(preferences, "load", lambda: {"financial_data_provider": "gxquotes"})
    monkeypatch.setattr(custom, "provider_has_dataset", lambda *args: True)
    provider = Mock()
    monkeypatch.setattr(custom, "get_provider", provider)
    from app.tickflow import client
    tickflow = Mock(side_effect=AssertionError("unexpected TickFlow call"))
    monkeypatch.setattr(client, "get_client", tickflow)
    capset = CapabilitySet()
    capset.grant(Cap.FINANCIAL)
    scheduler = sync.FinancialScheduler()
    scheduler._data_dir = tmp_path
    scheduler._capset = capset
    app = FastAPI()
    app.include_router(router)
    app.state.capabilities = capset
    app.state.financial_scheduler = scheduler
    app.state.repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    return TestClient(app), scheduler, provider, tickflow


@pytest.mark.parametrize("table", [*sync.FINANCIAL_TABLES, "all"])
def test_sync_rejected_before_background_start(isolated, table):
    client, scheduler, provider, tickflow = isolated
    for _ in range(2):
        response = client.post(f"/api/financials/sync/{table}")
        assert response.status_code == 503
        assert "财务数据不可用" in response.json()["detail"]
    assert not scheduler.is_syncing
    assert scheduler.last_sync == {}
    provider.assert_not_called()
    tickflow.assert_not_called()


def test_status_and_reads_hide_legacy_data(isolated, tmp_path):
    client, _, provider, tickflow = isolated
    for table in sync.FINANCIAL_TABLES:
        path = tmp_path / "financials" / table / "part.parquet"
        path.parent.mkdir(parents=True)
        pl.DataFrame({"symbol": ["600000.SH"], "period_end": ["2024-12-31"],
                      "announce_date": ["2025-04-01"], "float_shares": [100.0]}).write_parquet(path)
        assert sync.get_financial_df(tmp_path, table).is_empty()
    assert load_fundamental_snapshot(tmp_path) is None
    assert load_share_history(tmp_path).is_empty()
    status = client.get("/api/financials/status").json()
    assert status["available"] is False
    assert status["tables"] == {}
    for endpoint in ["metrics", "income", "balance-sheet", "cash-flow", "shares"]:
        assert client.get(f"/api/financials/{endpoint}").status_code == 503
    provider.assert_not_called()
    tickflow.assert_not_called()


@pytest.mark.parametrize("table", sync.FINANCIAL_TABLES)
def test_direct_sync_preserves_files_and_times(isolated, tmp_path, table):
    _, scheduler, provider, tickflow = isolated
    path = tmp_path / "financials" / table / "part.parquet"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"legacy data must remain untouched")
    before = path.stat().st_mtime_ns
    for _ in range(2):
        with pytest.raises(RuntimeError, match="财务数据不可用"):
            getattr(sync, f"sync_{table}")(tmp_path, scheduler._capset)
    with pytest.raises(RuntimeError, match="财务数据不可用"):
        scheduler.run_now(table)
    assert scheduler.trigger(table)["started"] is False
    assert path.read_bytes() == b"legacy data must remain untouched"
    assert path.stat().st_mtime_ns == before
    assert scheduler.last_sync == {}
    assert not scheduler.is_syncing
    provider.assert_not_called()
    tickflow.assert_not_called()


def test_missing_provider_never_uses_tickflow(isolated, monkeypatch):
    client, _, _, tickflow = isolated
    monkeypatch.setattr(preferences, "load", lambda: {"financial_data_provider": "removed"})
    monkeypatch.setattr(custom, "provider_has_dataset", lambda *args: False)
    assert client.post("/api/financials/sync/all").status_code == 503
    tickflow.assert_not_called()


def test_capability_matrix_rejects_unverified_declaration(isolated, monkeypatch):
    from app.data_providers.capabilities import build_capability_matrix, resolve_capability_sources

    monkeypatch.setattr(custom, "list_plugins", lambda: [])
    monkeypatch.setattr(custom, "list_sources", lambda: [
        {"name": "gxquotes", "datasets": ["financial", "daily"]},
    ])
    matrix = build_capability_matrix({"financial_data_provider": "gxquotes"}, "expert")
    row = next(row for row in matrix["capabilities"] if row["id"] == "financial")
    assert row["effective"] == "gxquotes"
    assert row["usable"] is False
    assert "gxquotes" not in [c["name"] for c in row["candidates"]]
    row = next(row for row in resolve_capability_sources("expert") if row["id"] == "financial")
    assert row["usable"] is False


def test_cached_shares_hidden_after_switch(isolated, tmp_path):
    from app.tickflow.repository import KlineRepository

    repo = SimpleNamespace(
        store=SimpleNamespace(data_dir=tmp_path),
        _historical_shares_cache=pl.DataFrame({"symbol": ["600000.SH"]}),
        _historical_shares_mtime_ns=123,
    )
    assert KlineRepository.get_historical_shares(repo).is_empty()
    assert repo._historical_shares_cache is None


def test_scheduler_start_does_not_restore_old_times(isolated, tmp_path):
    _, scheduler, provider, tickflow = isolated
    scheduler.start(tmp_path, scheduler._capset, auto_schedule=True)
    assert scheduler._task is None
    assert scheduler.last_sync == {}
    provider.assert_not_called()
    tickflow.assert_not_called()


@pytest.mark.asyncio
async def test_running_schedule_rechecks_source(isolated, monkeypatch, caplog):
    _, scheduler, provider, tickflow = isolated
    scheduler._running = True
    calls = 0

    async def sleep(_seconds):
        nonlocal calls
        calls += 1
        if calls > 1:
            raise asyncio.CancelledError

    monkeypatch.setattr(sync.asyncio, "sleep", sleep)
    await scheduler._run_loop()
    assert "财务数据不可用" in caplog.text
    assert scheduler.last_sync == {}
    provider.assert_not_called()
    tickflow.assert_not_called()


@pytest.mark.parametrize("result", ["normal", "empty", "error"])
def test_supported_source_sync_outcomes(isolated, monkeypatch, tmp_path, result):
    client, scheduler, provider_factory, tickflow = isolated
    monkeypatch.setattr(preferences, "load", lambda: {"financial_data_provider": "verified-test"})
    inst = tmp_path / "instruments" / "instruments.parquet"
    inst.parent.mkdir()
    pl.DataFrame({"symbol": ["600000.SH"]}).write_parquet(inst)
    frame = pl.DataFrame({"symbol": ["600000.SH"], "period_end": ["2024-12-31"],
                          "announce_date": ["2025-04-01"], "roe": [10.0],
                          "bps": [5.0], "revenue_yoy": [8.0],
                          "debt_to_asset_ratio": [0.5], "gross_margin": [0.3],
                          "net_income_yoy": [0.1], "net_margin": [0.2]})
    provider = provider_factory.return_value
    provider.get_financials.return_value = frame
    assert scheduler.run_now("metrics") == {"metrics": 1}
    assert client.get("/api/financials/metrics").json()["data"] == frame.to_dicts()
    assert load_fundamental_snapshot(tmp_path) is not None
    path = tmp_path / "financials" / "metrics" / "part.parquet"
    before = path.read_bytes(), path.stat().st_mtime_ns
    timestamps = scheduler.last_sync
    if result == "error":
        provider.get_financials.side_effect = ValueError("private payload")
        with pytest.raises(RuntimeError, match="所选数据源请求异常"):
            scheduler.run_now("metrics")
    else:
        provider.get_financials.return_value = frame if result == "normal" else pl.DataFrame()
        assert scheduler.run_now("metrics") == {"metrics": 1 if result == "normal" else 0}
    if result != "normal":
        assert (path.read_bytes(), path.stat().st_mtime_ns) == before
        assert scheduler.last_sync == timestamps
    assert not scheduler.is_syncing
    assert pl.read_parquet(path).height == 1
    tickflow.assert_not_called()


def test_switch_to_gxquotes_during_fetch_prevents_write(isolated, monkeypatch, tmp_path):
    _, scheduler, provider_factory, tickflow = isolated
    selected = {"financial_data_provider": "verified-test"}
    monkeypatch.setattr(preferences, "load", lambda: selected)

    def fetch(*args, **kwargs):
        selected["financial_data_provider"] = "gxquotes"
        return pl.DataFrame({"symbol": ["600000.SH"], "period_end": ["2024-12-31"]})

    provider_factory.return_value.get_financials.side_effect = fetch
    with pytest.raises(RuntimeError, match="财务数据不可用"):
        sync._sync_history_table_for_symbols("income", ["600000.SH"], tmp_path, scheduler._capset)
    assert not (tmp_path / "financials").exists()
    tickflow.assert_not_called()


def test_capability_lookup_failure_fails_closed(isolated, monkeypatch):
    client, _, _, tickflow = isolated
    monkeypatch.setattr(preferences, "load", lambda: {"financial_data_provider": "broken"})
    monkeypatch.setattr(custom, "provider_has_dataset", Mock(side_effect=ValueError("private payload")))
    response = client.post("/api/financials/sync/all")
    assert response.status_code == 503
    assert "private payload" not in response.text
    tickflow.assert_not_called()
