from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import polars as pl
import pytest

from app.data_providers import capabilities, custom
from app.services import daily_bootstrap, preferences
from app.services.daily_health import DailyIntegrityError
from app.services.minute_adjust import mark_minute_basis_raw
from app.tickflow.repository import DataStore, KlineRepository


@pytest.mark.parametrize("method", ["get_minute", "get_minute_batch", "get_minute_range", "get_minute_by_dates"])
def test_minute_read_rejects_missing_adjustment(tmp_path, monkeypatch, method):
    monkeypatch.setattr(preferences, "get_adj_factor_provider", lambda: "tickflow")
    mark_minute_basis_raw(tmp_path)
    part = tmp_path / "kline_minute/date=2026-11-27"
    part.mkdir(parents=True)
    pl.DataFrame({"symbol": ["600519.SH"], "datetime": [datetime(2026, 11, 27, 10)],
                  "close": [11.]}).write_parquet(part / "part.parquet")
    repo = KlineRepository(DataStore(tmp_path))
    with pytest.raises(DailyIntegrityError, match="除权因子不可用"):
        day = date(2026, 11, 27)
        args = {"get_minute": ("600519.SH", day),
                "get_minute_batch": (["600519.SH"], day),
                "get_minute_range": (["600519.SH"], day, day),
                "get_minute_by_dates": (["600519.SH"], [day])}
        getattr(repo, method)(*args[method])


def test_index_bootstrap_preserves_asset_type(tmp_path, monkeypatch):
    monkeypatch.setattr(preferences, "get_adj_factor_provider", lambda: "tickflow")
    frame = pl.DataFrame({"symbol": ["000001.SH"], "date": [date(2026, 11, 27)],
                         "open": [10.], "high": [12.], "low": [9.], "close": [11.],
                         "volume": [100.], "amount": [110000.]})
    repo = Mock(store=SimpleNamespace(data_dir=tmp_path))
    repo.get_daily_asset.return_value = pl.DataFrame()
    monkeypatch.setattr(daily_bootstrap.kline_sync, "iter_daily_frames", lambda *a, **kw: iter([frame]))
    result = daily_bootstrap._ensure_history(repo, Mock(), "000001.SH", "index",
        date(2026, 11, 27), date(2026, 11, 27), preferences.data_source_stamp())
    assert result["close"].item() == 11.
    assert repo.append_daily_asset.call_args.args[0] == "index"


@pytest.mark.parametrize("tier", ["none", "starter", "expert"])
def test_matrix_rejects_legacy_base_sources(monkeypatch, tier):
    monkeypatch.setattr(capabilities, "_declared_sources", lambda: [])
    result = capabilities.build_capability_matrix({}, tickflow_tier=tier)
    for item in result["capabilities"]:
        if item["id"] in {"daily", "adj_factor"}:
            assert not item["usable"]
            assert not item["tf_available"]


@pytest.mark.parametrize("factor_source", ["tickflow", "gxquotes"])
def test_pipeline_keeps_raw_daily_and_index_when_factors_missing(tmp_path, monkeypatch, factor_source):
    from app.jobs import daily_pipeline as pipeline
    from app.services import instrument_sync, kline_sync
    from app.tickflow.capabilities import CapabilitySet

    monkeypatch.setattr(preferences, "get_daily_data_provider", lambda: "gxquotes")
    monkeypatch.setattr(preferences, "get_adj_factor_provider", lambda: factor_source)
    monkeypatch.setattr(custom, "provider_has_dataset", lambda name, dataset: dataset == "daily")
    monkeypatch.setattr(custom, "get_provider", lambda name: SimpleNamespace(complete_instrument_types=()))
    monkeypatch.setattr(preferences, "get_pipeline_pull_index", lambda: True)
    monkeypatch.setattr(preferences, "get_pipeline_pull_etf", lambda: False)
    monkeypatch.setattr(preferences, "get_pipeline_pull_a_share", lambda: True)
    repo = KlineRepository(DataStore(tmp_path))
    monkeypatch.setattr(pipeline, "_resolve_universe", lambda *a: ["600519.SH"])
    forbidden = Mock(side_effect=AssertionError("unavailable stage called"))
    monkeypatch.setattr(instrument_sync, "sync_instruments", forbidden)
    monkeypatch.setattr(kline_sync, "sync_adj_factor", forbidden)
    monkeypatch.setattr(pipeline, "run_pipeline", forbidden)
    monkeypatch.setattr(pipeline.index_sync, "sync_index_instruments", forbidden)
    daily = Mock(return_value=1)
    index = Mock(return_value=1)
    monkeypatch.setattr(kline_sync, "sync_and_persist_daily_batch", daily)
    monkeypatch.setattr(pipeline.index_sync, "sync_and_persist_index_daily", index)
    result = pipeline.run_now(repo, CapabilitySet())
    daily.assert_called_once()
    index.assert_called_once()
    forbidden.assert_not_called()
    assert {"sync_instruments", "sync_adj", "compute_enriched", "sync_index_instruments"} <= set(result["skipped_stages"])
    assert result["index_daily_rows"] == 1
    assert "除权因子" in result["skip_reasons"]["regime"]
    assert "除权因子" in result["skip_reasons"]["mainline"]


@pytest.mark.parametrize("error_type,status", [(DailyIntegrityError, 409)])
def test_daily_api_exposes_unavailable_reason(monkeypatch, error_type, status):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api import kline
    from app.main import daily_integrity_error_handler
    repo = Mock()
    repo.resolve_asset_type.return_value = "index"
    repo.get_daily_asset.return_value = pl.DataFrame()
    monkeypatch.setattr(kline, "_get_asset_info", lambda *a: {})
    monkeypatch.setattr(daily_bootstrap, "ensure_history", Mock(side_effect=error_type("除权因子不可用")))
    app = FastAPI()
    app.state.repo = repo
    app.include_router(kline.router)
    app.add_exception_handler(DailyIntegrityError, daily_integrity_error_handler)
    response = TestClient(app).get("/api/kline/daily", params={"symbol": "000001.SH"})
    assert response.status_code == status
    assert "除权因子不可用" in response.text


def test_premarket_unavailable_catalogue_is_explicit_skip(tmp_path, monkeypatch):
    from app.jobs import daily_pipeline
    monkeypatch.setattr(preferences, "get_daily_data_provider", lambda: "gxquotes")
    monkeypatch.setattr(custom, "get_provider", lambda name: SimpleNamespace(complete_instrument_types=()))
    repo = KlineRepository(DataStore(tmp_path))
    result = daily_pipeline.run_instruments_sync(repo)
    assert result["instruments_rows"] == 0
    assert result["skipped_stages"] == ["sync_instruments"]
    assert result["skip_reasons"]["sync_instruments"]


def test_capability_reason_explains_retired_source(monkeypatch):
    monkeypatch.setattr(capabilities, "_declared_sources", lambda: [])
    monkeypatch.setattr(preferences, "get_daily_data_provider", lambda: "tickflow")
    allowed, reason = capabilities.capability_gate("daily", "expert")
    assert not allowed
    assert "GXQuotes" in reason
