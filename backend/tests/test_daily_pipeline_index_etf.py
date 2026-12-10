"""Index failures must be reported without preventing ETF daily synchronization."""

from datetime import date
from types import SimpleNamespace

import polars as pl
import pytest

from app.data_providers.runtime import CapabilitySet
from app.jobs import daily_pipeline
from app.services import data_integrity, preferences


@pytest.mark.parametrize("partial", [False, True])
def test_index_failure_does_not_skip_etf(tmp_path, monkeypatch, partial):
    monkeypatch.setattr(daily_pipeline.settings, "data_dir", tmp_path)
    monkeypatch.setattr(preferences, "load", lambda: {
        "pipeline_pull_a_share": False,
        "pipeline_pull_index": True,
        "pipeline_pull_etf": True,
        "pipeline_regime_enabled": False,
        "minute_sync_enabled": False,
        "adj_factor_provider": "",
    })
    monkeypatch.setattr(daily_pipeline.instrument_sync, "sync_instruments", lambda *_: 0)
    monkeypatch.setattr(daily_pipeline, "_resolve_universe", lambda *_: [])
    monkeypatch.setattr(daily_pipeline, "_invalidate", lambda *_: None)
    monkeypatch.setattr(daily_pipeline, "_refresh_views", lambda *_: None)
    monkeypatch.setattr(daily_pipeline, "_refresh_single_view", lambda *_: None)
    monkeypatch.setattr(daily_pipeline.kline_sync, "daily_available", lambda *_: True)
    monkeypatch.setattr(daily_pipeline.kline_sync, "adj_factor_available", lambda *_: False)
    monkeypatch.setattr(daily_pipeline.kline_sync, "_resolve_minute_provider", lambda *_: (None, "unavailable"))
    monkeypatch.setattr(data_integrity, "scan_recent_integrity", lambda *_, **__: [])
    from app.services import integrity_check
    monkeypatch.setattr(integrity_check, "repair_known_data", lambda *_, **__: None)
    monkeypatch.setattr(daily_pipeline.index_sync, "sync_index_instruments", lambda *_, **__: 2)
    monkeypatch.setattr(daily_pipeline.index_sync, "sync_etf_instruments", lambda *_: 1)

    def fail_index(*_args, **_kwargs):
        if partial:
            _kwargs["rejected_out"].append({"symbol": "000013.SH", "date": date(2025, 12, 11)})
            return 1
        raise ValueError("index source error")

    etf_calls = []
    monkeypatch.setattr(daily_pipeline.index_sync, "sync_and_persist_index_daily", fail_index)
    monkeypatch.setattr(
        daily_pipeline.index_sync, "sync_and_persist_etf_daily",
        lambda *_args, **_kwargs: etf_calls.append(True) or 5,
    )
    repo = SimpleNamespace(
        store=SimpleNamespace(data_dir=tmp_path),
        latest_daily_date=lambda: date(2026, 12, 9),
        get_etf_instruments=lambda: pl.DataFrame(),
        refresh_index_views=lambda: None,
    )
    progress = []
    with pytest.raises(daily_pipeline.PipelineStageError,
                       match="跳过 1 条" if partial else "index source error"):
        daily_pipeline.run_now(
            repo, CapabilitySet(set()),
            on_progress=lambda stage, _pct, msg, **_kw: progress.append((stage, msg)),
        )
    assert etf_calls == [True]
    assert any(("指数日K部分完成" if partial else "指数同步失败") in msg
               for _, msg in progress)
    assert any("ETF 日K完成" in msg for _, msg in progress)
