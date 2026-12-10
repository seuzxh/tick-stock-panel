from datetime import UTC, date, datetime
from types import SimpleNamespace

import polars as pl
import pytest

from app.api.financials import financial_status
from app.data_providers import registry
from app.data_providers.runtime import CapabilitySet
from app.services import financial_sync as sync
from app.services import preferences
from app.services.financial_versions import load_versions, publish_versions, select_known


def test_revised_report_stays_out_of_earlier_backtest():
    frame = pl.DataFrame({"symbol":["600519.SH"], "period_end":[date(2025,9,30)],
        "announce_date":[date(2025,10,30)], "revision_date":[date(2026,10,31)],
        "observed_at":[datetime(2026,11,1,tzinfo=UTC)], "net_income":[20.]})
    assert select_known(frame, datetime(2025,11,1,tzinfo=UTC)).is_empty()
    assert select_known(frame, datetime(2026,11,2,tzinfo=UTC))["net_income"].to_list() == [20.]


def test_unproven_version_is_excluded():
    f = pl.DataFrame({"symbol":["000001.SZ"],"period_end":[date(2024,12,31)],"float_shares":[1]})
    assert select_known(f, datetime(2025,4,1,tzinfo=UTC)).is_empty()


def _sample(value=0.12, observed_at=datetime(2025, 4, 1, tzinfo=UTC)):
    return pl.DataFrame({
        "symbol": ["000001.SZ"], "period_end": [date(2024, 12, 31)],
        "announce_date": [date(2025, 3, 31)], "observed_at": [observed_at],
        "roe": [value], "operating_cash_to_revenue": [0.25], "inventory_turnover": [3.0],
    })


@pytest.mark.parametrize(("revision", "utc_hour"), [
    ("2025-04-02", 16), ("2025-04-02T18:00:00+08:00", 10),
    ("2025-04-02 18:00:00", 10), ("2025-04-02T10:00:00Z", 10),
])
def test_date_only_and_exact_revision_times(revision, utc_hour):
    frame = _sample().with_columns(pl.lit(revision).alias("revision_date"))
    assert select_known(frame, datetime(2025, 4, 2, utc_hour - 1, 59, tzinfo=UTC)).is_empty()
    assert select_known(frame, datetime(2025, 4, 2, utc_hour, tzinfo=UTC)).height == 1


@pytest.mark.parametrize("column", ["observed_at", "announce_date", "revision_date", "period_end"])
def test_malformed_time_never_weakens_version_boundary(column):
    frame = _sample().with_columns(pl.lit("invalid").alias(column))
    assert select_known(frame, datetime(2026, 4, 2, tzinfo=UTC)).is_empty()


def test_publication_keeps_first_observation_and_ratio_units(tmp_path):
    publish_versions(tmp_path, "metrics", "akshare", _sample())
    later = datetime(2025, 5, 1, tzinfo=UTC)
    publish_versions(tmp_path, "metrics", "akshare", _sample(observed_at=later))
    publish_versions(tmp_path, "metrics", "akshare", _sample(0.15, later))
    evidence = load_versions(tmp_path, "metrics")
    assert evidence.height == 2
    assert select_known(evidence, datetime(2025, 4, 5, tzinfo=UTC))["roe"].item() == 0.12
    assert select_known(evidence, later)["roe"].item() == 0.15
    row = sync.get_financial_df(tmp_path, "metrics").row(0, named=True)
    assert (row["roe"], row["operating_cash_to_revenue"], row["inventory_turnover"]) == (15., 25., 3.)
    publish_versions(tmp_path, "metrics", "custom", _sample(1.25, later))
    assert load_versions(tmp_path, "metrics").height == 3
    assert sync.get_financial_df(tmp_path, "metrics")["roe"].item() == 1.25


def _setup(tmp_path, monkeypatch, get_financials, symbols=("000001.SZ",)):
    path = tmp_path / "instruments/instruments.parquet"
    path.parent.mkdir(exist_ok=True)
    pl.DataFrame({"symbol": symbols}).write_parquet(path)
    provider = SimpleNamespace(name="akshare", get_financials=get_financials)
    monkeypatch.setattr(preferences, "get_financial_provider", lambda: provider.name)
    monkeypatch.setattr(registry, "require_provider", lambda dataset: provider)
    return provider


def test_partial_timeout_retries_only_gaps_and_keeps_last_success(tmp_path, monkeypatch):
    calls = []

    def fetch(table, symbols, *, latest_only):
        calls.append(symbols)
        if symbols == ["600519.SH"] and len(calls) == 2:
            raise TimeoutError
        return _sample().with_columns(pl.lit(symbols[0]).alias("symbol"))

    _setup(tmp_path, monkeypatch, fetch, ["000001.SZ", "600519.SH"])
    publish_versions(tmp_path, "metrics", "akshare", _sample(0.32).with_columns(pl.lit("600519.SH").alias("symbol")))
    assert sync.sync_metrics(tmp_path, CapabilitySet()) == 2
    assert sync.get_financial_df(tmp_path, "metrics")["roe"].to_list() == [12., 32.]
    state = SimpleNamespace(repo=SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path)))
    request = SimpleNamespace(app=SimpleNamespace(state=state))
    status = financial_status(request)["tables"]["metrics"]
    assert status["missing"] == ["600519.SH"]
    assert status["source"] == "akshare" and status["succeeded"] == 1
    assert sync.sync_metrics(tmp_path, CapabilitySet()) == 2
    assert calls == [["000001.SZ"], ["600519.SH"], ["600519.SH"]]
    assert financial_status(request)["tables"]["metrics"]["missing"] == []


@pytest.mark.parametrize("change", ["route", "config"])
def test_queue_pins_source_before_background_execution(tmp_path, monkeypatch, change):
    from unittest.mock import Mock

    fetch = Mock(return_value=_sample())
    provider = _setup(tmp_path, monkeypatch, fetch)
    scheduler = sync.FinancialScheduler()
    scheduler.start(tmp_path, CapabilitySet())
    assert scheduler._task is None
    tasks = []
    monkeypatch.setattr(sync.threading, "Thread", lambda **kw: SimpleNamespace(start=lambda: tasks.append(kw["target"])))
    assert scheduler.trigger("metrics")["started"]
    if change == "route":
        provider.name = "other"
    else:
        monkeypatch.setattr(preferences, "data_source_stamp", lambda: ("changed",))
    tasks[0]()
    assert not scheduler.is_syncing
    assert sync.get_financial_df(tmp_path, "metrics").is_empty()
    assert not scheduler.last_sync
    fetch.assert_not_called()


def test_changed_configuration_during_fetch_retains_prior_version(tmp_path, monkeypatch):
    def fetch(*args, **kwargs):
        monkeypatch.setattr(preferences, "data_source_stamp", lambda: ("changed",))
        return _sample(0.27)

    _setup(tmp_path, monkeypatch, fetch)
    publish_versions(tmp_path, "metrics", "akshare", _sample())
    assert sync.sync_metrics(tmp_path, CapabilitySet()) == 0
    assert sync.get_financial_df(tmp_path, "metrics")["roe"].item() == 12.
    assert load_versions(tmp_path, "metrics").height == 1


def test_shares_are_known_only_after_effect_announcement_and_observation(tmp_path):
    from app.share_capital import apply_historical_float_shares, load_share_history

    shares = pl.DataFrame({
        "symbol": ["000001.SZ"] * 4,
        "period_end": [date(2025, 3, 1), date(2025, 3, 1), date(2025, 4, 9), date(2025, 3, 1)],
        "announce_date": [date(2025, 3, 31)] * 4,
        "observed_at": [datetime(2025, 4, d, tzinfo=UTC) for d in (1, 5, 1, 12)],
        "float_shares": [10, 20, 30, 40],
    })
    publish_versions(tmp_path, "shares", "akshare", shares)
    rows = pl.DataFrame({
        "symbol": ["000001.SZ"] * 6, "date": [date(2025, 4, d) for d in (1, 2, 6, 9, 10, 13)],
        "float_shares": [99] * 6,
    })
    result = apply_historical_float_shares(rows, load_share_history(tmp_path), today=date(2026, 1, 1))
    assert result["float_shares"].to_list() == [None, 10, 20, 20, 30, 30]


def test_fresh_catalog_uses_only_successful_stock_profiles_and_effective_shares(tmp_path, monkeypatch):
    from app.plugins.akshare.financials import normalize
    from app.services import instrument_sync

    row = normalize("shares", "000001.SZ", {
        "变动日期": "2024-12-31", "公告日期": "2025-03-15",
        "总股本": "1940591.8198", "已流通股份": "1940557.1850", "境外上市外资股-H股": 0, "境内上市外资股-B股": 0,
    })
    provider = _setup(tmp_path, monkeypatch, lambda *a, **kw: pl.DataFrame([
        row, {**row, "period_end": date(2099, 1, 1), "float_shares": 1},
    ]))
    provider.get_profile = lambda symbol: {
        "symbol": symbol, "asset_type": "stock", "listing_date": date(1991, 4, 3),
        "business_segments": [{"period_end": date(2025, 3, 31), "revenue_ratio": 0.2}],
    }
    assert sync.sync_shares(tmp_path, CapabilitySet()) == 2
    del provider.get_profile
    catalog = [
        {"symbol": symbol, "type": kind, "listing_date": None, "total_shares": None, "float_shares": None}
        for symbol, kind in [("000001.SZ", "stock"), ("000001.SH", "index")]
    ]
    monkeypatch.setattr(instrument_sync, "_fetch_instruments_via_provider", lambda: catalog)
    assert instrument_sync.sync_instruments(tmp_path) == 2
    stock, index = pl.read_parquet(tmp_path / "instruments/instruments.parquet").to_dicts()
    assert str(stock["listing_date"]) == "1991-04-03"
    assert (stock["total_shares"], stock["float_shares"]) == (19405918198, 19405571850)
    assert index["listing_date"] is index["total_shares"] is index["float_shares"] is None


def test_backtest_reader_uses_first_observed_versions_not_latest_report(tmp_path):
    from app.backtest.fundamentals import attach_fundamental_factors, load_fundamental_snapshot

    publish_versions(tmp_path, "metrics", "akshare", _sample())
    publish_versions(tmp_path, "metrics", "akshare", _sample(0.15, datetime(2025, 5, 1, tzinfo=UTC)))
    panel = pl.DataFrame({
        "symbol": ["000001.SZ"] * 3, "date": [date(2025, 4, 1), date(2025, 4, 2), date(2025, 5, 2)],
    })
    result = attach_fundamental_factors(panel, load_fundamental_snapshot(tmp_path), ["roe_latest"])
    assert result["roe_latest"].to_list() == [None, 12., 15.]


def test_staged_versions_are_invisible_when_view_publication_fails(tmp_path, monkeypatch):
    from app import market_repository

    publish_versions(tmp_path, "metrics", "akshare", _sample())
    replace = market_repository.replace_with_retry

    def fail_latest(src, dst):
        if dst == tmp_path / "financials/metrics/part.parquet":
            raise OSError("write failed")
        replace(src, dst)

    monkeypatch.setattr(market_repository, "replace_with_retry", fail_latest)
    with pytest.raises(OSError):
        publish_versions(tmp_path, "metrics", "akshare", _sample(0.99))
    assert load_versions(tmp_path, "metrics")["roe"].to_list() == [0.12]
    assert sync.get_financial_df(tmp_path, "metrics")["roe"].item() == 12.


def test_matrix_uses_the_same_first_observation_as_daily_panels(tmp_path):
    import numpy as np

    from app.backtest.fundamentals import build_fundamental_matrices, load_fundamental_snapshot

    publish_versions(tmp_path, "metrics", "akshare", _sample())
    market = SimpleNamespace(shape=(2, 1), symbols=["000001.SZ"], timestamp_labels=["2025-04-01", "2025-04-02"])
    matrix = build_fundamental_matrices(market, load_fundamental_snapshot(tmp_path), ["roe_latest"])
    assert np.isnan(matrix["roe_latest"][0, 0])
    assert matrix["roe_latest"][1, 0] == 12.


def test_source_change_does_not_treat_repeated_content_as_unselected(tmp_path):
    publish_versions(tmp_path, "metrics", "akshare", _sample())
    publish_versions(tmp_path, "metrics", "custom", _sample(0.5))
    publish_versions(tmp_path, "metrics", "akshare", _sample())
    assert load_versions(tmp_path, "metrics").height == 2
    assert sync.get_financial_df(tmp_path, "metrics")["roe"].item() == 12.


def test_checkpoint_survives_interrupted_job(tmp_path, monkeypatch):
    calls = []

    def fetch(table, symbols, *, latest_only):
        calls.append(symbols)
        if len(calls) == 2:
            raise KeyboardInterrupt
        return _sample().with_columns(pl.lit(symbols[0]).alias("symbol"))

    monkeypatch.setattr(sync, "_BATCH_SIZE", 1)
    _setup(tmp_path, monkeypatch, fetch, ["000001.SZ", "600519.SH"])
    with pytest.raises(KeyboardInterrupt):
        sync.sync_metrics(tmp_path, CapabilitySet())
    assert sync.get_financial_df(tmp_path, "metrics").is_empty()
    assert sync.sync_metrics(tmp_path, CapabilitySet()) == 2
    assert calls == [["000001.SZ"], ["600519.SH"], ["600519.SH"]]


def test_scheduler_stop_prevents_inflight_publication(tmp_path, monkeypatch):
    scheduler = sync.FinancialScheduler()

    def fetch(*args, **kwargs):
        scheduler.stop()
        return _sample()

    _setup(tmp_path, monkeypatch, fetch)
    monkeypatch.setattr(preferences, "set_financial_sync_time", lambda *args: None)
    scheduler.start(tmp_path, CapabilitySet())
    scheduler.run_now("metrics")
    assert sync.get_financial_df(tmp_path, "metrics").is_empty()
    assert not scheduler.last_sync


def test_provider_configuration_replaced_in_place_is_detected(tmp_path, monkeypatch):
    def fetch(*args, **kwargs):
        provider.config.datasets["financial"] = "other"
        return _sample()

    provider = _setup(tmp_path, monkeypatch, fetch)
    provider.config = SimpleNamespace(datasets={"financial": "old"})
    assert sync.sync_metrics(tmp_path, CapabilitySet()) == 0
    assert sync.get_financial_df(tmp_path, "metrics").is_empty()


def test_repeated_fetch_does_not_move_first_observation_in_latest_view(tmp_path):
    publish_versions(tmp_path, "metrics", "akshare", _sample())
    publish_versions(tmp_path, "metrics", "akshare", _sample(observed_at=datetime(2026, 1, 1, tzinfo=UTC)))
    assert sync.get_financial_df(tmp_path, "metrics")["observed_at"].item() == datetime(2025, 4, 1, tzinfo=UTC)


def test_persistent_gap_does_not_starve_updates_for_successful_symbols(tmp_path, monkeypatch):
    calls = []

    def fetch(table, symbols, *, latest_only):
        if symbols == ["600519.SH"]:
            return pl.DataFrame()
        calls.append(symbols)
        return _sample(0.12 if len(calls) == 1 else 0.15)

    _setup(tmp_path, monkeypatch, fetch, ["000001.SZ", "600519.SH"])
    for _ in range(3):
        sync.sync_metrics(tmp_path, CapabilitySet())
    assert sync.get_financial_df(tmp_path, "metrics")["roe"].item() == 15.
    assert sync.table_coverage(tmp_path, "metrics")["missing"] == ["600519.SH"]


def test_full_sync_publishes_each_table_and_restores_offline_status(tmp_path, monkeypatch):
    def fetch(table, symbols, *, latest_only):
        return _sample().with_columns(pl.lit(table).alias("table"))

    _setup(tmp_path, monkeypatch, fetch)
    monkeypatch.setattr(preferences, "get_financial_sync_times", lambda: {})
    monkeypatch.setattr(preferences, "set_financial_sync_time", lambda *args: None)
    scheduler = sync.FinancialScheduler()
    scheduler.start(tmp_path, CapabilitySet())
    assert scheduler.run_now() == dict.fromkeys(sync.FINANCIAL_TABLES, 1)
    assert set(scheduler.last_sync) == set(sync.FINANCIAL_TABLES)
    monkeypatch.setattr(preferences, "get_financial_provider", lambda: "")
    for table in sync.FINANCIAL_TABLES:
        assert sync.get_financial_df(tmp_path, table)["table"].item() == table
        assert sync.table_coverage(tmp_path, table)["state"] == "complete"


def test_late_stale_revision_never_supersedes_newer_report(tmp_path):
    from app.services.financial_versions import daily_versions

    for month, revision, ratio in ((5, "2025-05-01", .15), (6, "2025-04-01", .12)):
        sample = _sample(ratio, datetime(2025, month, 5, tzinfo=UTC))
        publish_versions(tmp_path, "metrics", "akshare", sample.with_columns(pl.lit(revision).alias("revision_date")))
    evidence = load_versions(tmp_path, "metrics")
    assert select_known(evidence, datetime(2025, 7, 1, tzinfo=UTC))["roe"].item() == .15
    assert daily_versions(evidence)["roe"].to_list() == [.15]
    assert pl.read_parquet(tmp_path / "financials/metrics/part.parquet")["roe"].item() == .15
    assert sync.get_financial_df(tmp_path, "metrics")["roe"].item() == 15.


def test_first_publication_race_does_not_read_latest_as_raw(tmp_path, monkeypatch):
    from app.services import financial_versions as versions

    stale = versions._paths(tmp_path, "metrics")
    publish_versions(tmp_path, "metrics", "akshare", _sample())
    monkeypatch.setattr(versions, "_paths", lambda *_: stale)
    rows = load_versions(tmp_path, "metrics")
    assert rows.is_empty() or "content_digest" in rows.columns


def test_absent_evidence_does_not_create_a_null_event():
    from app.services.financial_versions import daily_versions

    assert daily_versions(pl.DataFrame()).is_empty()
