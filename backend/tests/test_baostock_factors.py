"""BaoStock cumulative factors must become independent, dated stock events."""

from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace

import polars as pl
import pytest

from app.data_providers import custom
from app.data_providers.base import ProviderRequestError
from app.indicators import pipeline
from app.plugins.baostock import session
from app.plugins.baostock.provider import Provider
from app.services import index_sync, kline_sync, minute_adjust, preferences

SH, SZ = "600519.SH", "000001.SZ"
START, END = date(2024, 6, 19), date(2024, 12, 20)


def row(day, factor, code="sh.600519"):
    return {"code": code, "dividOperateDate": day, "backAdjustFactor": factor,
            "foreAdjustFactor": "0.9876", "adjustFactor": "0.9876"}


def test_inclusive_start_requires_previous_anchor():
    from app.plugins.baostock.factors import event_ratio

    assert event_ratio(Decimal("5"), Decimal("6.25")) == Decimal("1.25")
    for bad in (None, Decimal(0), Decimal("-1"), Decimal("NaN"), Decimal("Infinity")):
        with pytest.raises(ValueError):
            event_ratio(bad, Decimal("6.25"))
        with pytest.raises(ValueError):
            event_ratio(Decimal("5"), bad)


def test_ordered_unique_events_with_independent_anchors_and_progress(monkeypatch):
    def fetch(method, *, code, start_date, end_date, cancel):
        assert method == "query_adjust_factor" and not cancel.is_set()
        assert start_date < "2023-06-14" and end_date == END.isoformat()
        if code == "sz.000001":
            return [row("2023-06-14", "104.876880", code), row("2024-06-14", "112.368136", code),
                    row("2024-10-10", "114.825855", code)]
        assert code == "sh.600519"
        return [row("2024-12-20", "7.224927"), row("2023-12-20", "6.969311"),
                row("2024-06-19", "7.113689"), row("2024-06-19", "7.113689")]

    monkeypatch.setattr(session, "query", fetch)
    progress = []
    frame = Provider().get_adj_factors(
        [SH, SZ, SH], datetime(2024, 6, 18, 16, tzinfo=UTC), END,
        on_chunk_done=lambda cur, total: progress.append((cur, total)),
    )
    assert progress == [(1, 2), (2, 2)]
    assert frame.filter(pl.col("symbol") == SH).rows() == [
        (SH, START, pytest.approx(1.020716251578, abs=1e-12)),
        (SH, END, pytest.approx(1.015637175030, abs=1e-12)),
    ]
    assert frame.filter(pl.col("symbol") == SZ).rows() == [
        (SZ, date(2024, 10, 10), pytest.approx(1.021872027850, abs=1e-12)),
    ]


def test_first_unit_value_is_baseline_and_equal_successive_values_are_valid(monkeypatch):
    monkeypatch.setattr(session, "query", lambda *a, **kw: [
        row("2001-08-27", "1.000000"), row("2023-06-30", "6.889798"), row("2023-07-03", "6.889798"),
    ])
    frame = Provider().get_adj_factors([SH], None, None)
    assert frame.rows() == [(SH, date(2023, 6, 30), 6.889798), (SH, date(2023, 7, 3), 1.0)]


@pytest.mark.parametrize("records", [[], [row("2023-12-20", "6.969311")]])
def test_success_empty_is_typed_and_per_symbol(monkeypatch, records):
    monkeypatch.setattr(session, "query", lambda *a, **kw: records)
    frame = Provider().get_adj_factors([SH], START, END)
    assert frame.is_empty()
    assert frame.schema == {"symbol": pl.String, "trade_date": pl.Date, "ex_factor": pl.Float64}


@pytest.mark.parametrize("records", [
    [row("2024-06-19", "7.113689")],
    [row("2023-12-20", "6.969311"), row("2023-12-20", "6.99"), row("2024-06-19", "7.113689")],
    [row("2023-12-20", "6.969311"), row("2024-06-19", "NaN")],
    [row("2023-12-20", "0"), row("2024-06-19", "7.113689")],
    [row("2024-06-19", "1", "sz.000001")], [row("invalid", "1")], [{}],
    [row("2023-12-20", "1"), row("2024-06-19", "1e999")],
])
def test_unreliable_events_never_become_successful_absence(monkeypatch, records):
    monkeypatch.setattr(session, "query", lambda *a, **kw: records)
    with pytest.raises(ProviderRequestError):
        Provider().get_adj_factors([SH], START, END)


@pytest.mark.parametrize(("symbol", "asset"), [
    ("510300.SH", "etf"), ("000001.SH", "index"), ("510300.SH", "stock"),
    ("399001.SZ", "stock"), ("920001.BJ", "stock"), ("600519.SZ", "stock"), ("600519", "stock"),
])
def test_unsupported_batch_fails_before_network(monkeypatch, symbol, asset):
    monkeypatch.setattr(session, "query", lambda *a, **kw: pytest.fail("unexpected network"))
    with pytest.raises(ProviderRequestError):
        Provider().get_adj_factors([SH, symbol], START, END, asset_type=asset)


@pytest.mark.parametrize("error", [TimeoutError("private"), ProviderRequestError("数据源请求超时")])
def test_failed_symbol_never_publishes_partial_result(monkeypatch, error):
    def fetch(method, **kw):
        if kw["code"] == "sz.000001":
            raise error
        return [row("2023-12-20", "6.969311"), row("2024-06-19", "7.113689")]

    monkeypatch.setattr(session, "query", fetch)
    with pytest.raises(ProviderRequestError) as exc:
        Provider().get_adj_factors([SH, SZ], START, END)
    assert "private" not in str(exc.value)


@pytest.fixture
def routed(monkeypatch, tmp_path):
    provider = Provider()
    monkeypatch.setattr(preferences, "get_adj_factor_provider", lambda: "baostock")
    monkeypatch.setattr(custom, "provider_has_dataset", lambda name, ds: ds in provider.config.datasets)
    monkeypatch.setattr(custom, "get_provider", lambda _: provider)
    return SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))


@pytest.mark.parametrize("old", [None, "different"])
def test_switch_preserves_foreign_history_and_invalidates_minute_projection(routed, tmp_path, monkeypatch, old):
    path = tmp_path / "adj_factor" / "all.parquet"
    path.parent.mkdir()
    pl.DataFrame({"symbol": [SZ], "trade_date": [END], "ex_factor": [2.]}).write_parquet(
        path, metadata={"tsp.factor_provider": old} if old else None,
    )
    previous = path.read_bytes()
    raw = pl.DataFrame({"symbol": [SH, SZ], "datetime": [datetime(2024, 6, 18)] * 2, "close": [10., 10.]})
    assert pipeline._load_factors(path).is_empty()
    assert minute_adjust.apply_minute_adjustment(raw, tmp_path).equals(raw)
    assert not minute_adjust._load_factor_frames(tmp_path, "stock", positive_only=True)[0].is_empty()

    monkeypatch.setattr(session, "query", lambda *a, **kw: [
        row("2023-12-20", "5"), row("2024-06-19", "6.25"),
    ])
    assert kline_sync.sync_adj_factor([SH], routed, None, START, END) == (1, sorted([SH, SZ]))
    assert [p for p in tmp_path.rglob("*") if p.is_file() and p.read_bytes() == previous]
    assert pipeline._load_factors(path)["symbol"].to_list() == [SH]
    assert minute_adjust.apply_minute_adjustment(raw, tmp_path)["close"].to_list() == [8., 10.]
    assert kline_sync.sync_adj_factor([SH], routed, None, START, END) == (0, [])
    monkeypatch.setattr(preferences, "get_adj_factor_provider", lambda: "different")
    assert pipeline._load_factors(path).is_empty()
    assert minute_adjust.apply_minute_adjustment(raw, tmp_path).equals(raw)


def test_inflight_route_change_never_overwrites_existing_events(routed, tmp_path, monkeypatch):
    def fetch(method, **kw):
        monkeypatch.setattr(preferences, "get_adj_factor_provider", lambda: "different")
        return [row("2023-12-20", "5"), row("2024-06-19", "6.25")]

    monkeypatch.setattr(session, "query", fetch)
    with pytest.raises(ProviderRequestError, match="变化"):
        kline_sync.sync_adj_factor([SH], routed, None, START, END)
    assert not list(tmp_path.rglob("*.parquet"))


def test_etf_gap_is_explicit_and_existing_partition_is_untouched(routed, tmp_path):
    path = tmp_path / "adj_factor_etf" / "all.parquet"
    path.parent.mkdir()
    pl.DataFrame({"symbol": ["510300.SH"], "trade_date": [END], "ex_factor": [2.]}).write_parquet(
        path, metadata={"tsp.factor_provider": "other"},
    )
    previous = path.read_bytes()
    with pytest.raises(ProviderRequestError, match="etf"):
        kline_sync.sync_adj_factor(["510300.SH"], routed, None, START, END, asset_type="etf")
    assert index_sync._load_etf_factors(routed).is_empty()
    assert index_sync.etf_adj_factor_window_start(path, datetime(2024, 1, 1)) == datetime(2024, 1, 1)
    assert path.read_bytes() == previous


def test_mixed_universe_reports_gaps_and_syncs_supported_stocks(routed, monkeypatch):
    from app.jobs import daily_pipeline

    monkeypatch.setattr(daily_pipeline, "_resolve_universe", lambda *a: [SH, "920001.BJ"])
    monkeypatch.setattr(daily_pipeline, "_refresh_single_view", lambda *a: None)
    monkeypatch.setattr(daily_pipeline, "_invalidate", lambda *a: None)
    routed.earliest_daily_date = lambda: START
    monkeypatch.setattr(session, "query", lambda *a, **kw: [
        row("2023-12-20", "5"), row("2024-06-19", "6.25"),
    ])
    result = daily_pipeline.run_adj_factor_sync(routed, None)
    assert result["adj_factor_gaps"] == {"stock": ["920001.BJ"]}
    assert result["adj_written"] == 1
    assert result["universe_size"] == 2
    assert kline_sync.adj_factor_symbols(["510300.SH"], "etf") == ([], ["510300.SH"])


def test_replaced_provider_handle_discards_inflight_results(routed, monkeypatch):
    def fetch(method, **kw):
        monkeypatch.setattr(custom, "get_provider", lambda _: Provider())
        return [row("2023-12-20", "5"), row("2024-06-19", "6.25")]

    monkeypatch.setattr(session, "query", fetch)
    with pytest.raises(ProviderRequestError, match="变化"):
        kline_sync.sync_adj_factor([SH], routed, None, START, END)
    assert not list(routed.store.data_dir.rglob("*.parquet"))


def test_reloaded_provider_discards_inflight_events_on_same_handle(routed, monkeypatch):
    from app.data_providers.custom.managed import ManagedProvider

    handle = ManagedProvider(Provider())
    monkeypatch.setattr(custom, "get_provider", lambda _: handle)

    def fetch(method, **kw):
        handle.replace(Provider())
        return [row("2023-12-20", "5"), row("2024-06-19", "6.25")]

    monkeypatch.setattr(session, "query", fetch)
    with pytest.raises(ProviderRequestError, match="变化"):
        kline_sync.sync_adj_factor([SH], routed, None, START, END)
    assert not list(routed.store.data_dir.rglob("*.parquet"))


def test_no_event_after_switch_retires_old_projection(routed, tmp_path, monkeypatch):
    path = tmp_path / "adj_factor" / "all.parquet"
    path.parent.mkdir()
    pl.DataFrame({"symbol": [SH], "trade_date": [END], "ex_factor": [2.]}).write_parquet(
        path, metadata={"tsp.factor_provider": "old"},
    )
    monkeypatch.setattr(session, "query", lambda *a, **kw: [])
    assert kline_sync.sync_adj_factor([SH], routed, None, START, END) == (0, [SH])
    assert pl.read_parquet(path).is_empty()
    assert pl.read_parquet_metadata(path)["tsp.factor_provider"] == "baostock"


def test_unsupported_daily_detail_preserves_raw_without_network(routed, monkeypatch, caplog):
    monkeypatch.setattr(session, "query", lambda *a, **kw: pytest.fail("unexpected network"))
    assert kline_sync.fetch_adj_factor_single("510300.SH", asset_type="etf", strict=True).is_empty()
    assert "etf" in caplog.text and "原价" in caplog.text


def test_failed_replacement_keeps_authoritative_file_and_no_temp_files(routed, tmp_path, monkeypatch):
    path = tmp_path / "adj_factor" / "all.parquet"
    path.parent.mkdir()
    pl.DataFrame({"symbol": [SH], "trade_date": [END], "ex_factor": [2.]}).write_parquet(
        path, metadata={"tsp.factor_provider": "old"},
    )
    previous = path.read_bytes()
    monkeypatch.setattr(session, "query", lambda *a, **kw: [
        row("2023-12-20", "5"), row("2024-06-19", "6.25"),
    ])

    def fail(*args):
        raise PermissionError("busy")

    monkeypatch.setattr(kline_sync, "replace_with_retry", fail)
    with pytest.raises(PermissionError):
        kline_sync.sync_adj_factor([SH], routed, None, START, END)
    assert path.read_bytes() == previous
    assert not list(path.parent.glob("*.tmp"))


@pytest.fixture
def daily_job(routed, monkeypatch, tmp_path):
    from app.jobs import daily_pipeline
    from app.services import data_integrity

    monkeypatch.setattr(daily_pipeline.settings, "data_dir", tmp_path)
    monkeypatch.setattr(preferences, "load", lambda: {
        "pipeline_pull_a_share": False, "pipeline_pull_index": False, "pipeline_pull_etf": True,
        "pipeline_regime_enabled": False, "minute_sync_enabled": False,
    })
    monkeypatch.setattr(daily_pipeline, "cn_today", lambda: END)
    monkeypatch.setattr(daily_pipeline, "_resolve_universe", lambda *a: [SH, "920001.BJ"])
    monkeypatch.setattr(daily_pipeline.instrument_sync, "sync_instruments", lambda *_: 0)
    monkeypatch.setattr(daily_pipeline, "_invalidate", lambda *_: None)
    monkeypatch.setattr(daily_pipeline, "_refresh_views", lambda *_: None)
    monkeypatch.setattr(daily_pipeline, "_refresh_single_view", lambda *_: None)
    monkeypatch.setattr(data_integrity, "scan_recent_integrity", lambda *a, **kw: [])
    monkeypatch.setattr(kline_sync, "daily_available", lambda *_: True)
    monkeypatch.setattr(index_sync, "sync_etf_instruments", lambda *_: 1)
    monkeypatch.setattr(index_sync, "sync_and_persist_etf_daily", lambda *a, **kw: 1)
    monkeypatch.setattr(index_sync, "sync_etf_adj_factor", lambda *a, **kw: pytest.fail("no ETF coverage"))
    routed.latest_daily_date = lambda: END
    routed.get_etf_instruments = lambda: pl.DataFrame({"symbol": ["510300.SH"]})
    routed.refresh_index_views = lambda: None
    return daily_pipeline


def test_daily_pipeline_keeps_raw_etf_and_reports_stock_and_etf_gaps(routed, daily_job, monkeypatch):
    monkeypatch.setattr(session, "query", lambda *a, **kw: [row("2024-06-19", "5"), row("2024-12-20", "6.25")])
    result = daily_job.run_now(routed, None)
    assert result["adj_factor_gaps"] == {"stock": ["920001.BJ"], "etf": ["510300.SH"]}
    assert result["adj_factor_symbols"] == 1
    assert result["etf_daily_rows"] == 1
    assert result["etf_adj_factor_symbols"] == 0


@pytest.mark.parametrize(("origin", "price"), [("baostock", 8.), ("foreign", 10.)])
def test_factor_failure_finishes_repair_and_other_assets_before_reporting_failure(
    routed, daily_job, monkeypatch, tmp_path, origin, price,
):
    path = tmp_path / "adj_factor/all.parquet"
    path.parent.mkdir()
    pl.DataFrame({"symbol": [SH], "trade_date": [END], "ex_factor": [1.25]}).write_parquet(
        path, metadata={"tsp.factor_provider": origin},
    )
    previous = path.read_bytes()
    for day in (START, END):
        raw = tmp_path / f"kline_daily/date={day}/part.parquet"
        raw.parent.mkdir(parents=True)
        pl.DataFrame(dict(symbol=[SH], date=[day], open=[10.], high=[11.], low=[9.], close=[10.],
                          volume=[100.], amount=[1000.])).write_parquet(raw)
    repaired = tmp_path / f"kline_daily_enriched/date={START}/part.parquet"
    repaired.parent.mkdir(parents=True)
    repaired.write_bytes(b"damaged")

    def fail(*args, **kwargs):
        raise TimeoutError("private")

    monkeypatch.setattr(session, "query", fail)
    monkeypatch.setattr(kline_sync, "sync_and_persist_daily_batch", lambda *a, **kw: 2)
    progress = []
    with pytest.raises(daily_job.PipelineStageError, match="复权因子") as error:
        daily_job.run_now(routed, None, override_start_date=START,
                          on_progress=lambda stage, pct, message, **kwargs: progress.append((stage, message)))
    assert "private" not in str(error.value)
    assert pl.read_parquet(repaired).select("close", "raw_close").row(0) == (price, 10.)
    assert path.read_bytes() == previous
    assert any("ETF 日K完成" in message for _, message in progress)
    assert progress[-1][0] == "done"


def test_price_only_event_never_resizes_paper_holdings(routed, tmp_path):
    from app.strategy.paper import _factor_on

    path = tmp_path / "adj_factor" / "all.parquet"
    path.parent.mkdir()
    pl.DataFrame({"symbol": [SH], "trade_date": [START], "ex_factor": [1.020716]}).write_parquet(
        path, metadata={"tsp.factor_provider": "baostock"},
    )
    assert _factor_on(tmp_path, SH, "stock", START.isoformat()) is None


def test_first_capture_includes_local_daily_history(routed, tmp_path, monkeypatch):
    from datetime import datetime
    old_day = date(2020, 6, 1)
    routed.earliest_daily_date = lambda: old_day
    seen = []

    def capture(symbols, **options):
        seen.append(options["start_time"])
        return pl.DataFrame()

    monkeypatch.setattr(custom.get_provider("baostock"), "get_adj_factors", capture)
    kline_sync.sync_adj_factor([SH], routed, None, datetime(2024, 5, 1), datetime(2024, 12, 20))
    assert seen[0].date() == old_day


def test_minute_history_version_includes_selected_provider(routed, tmp_path, monkeypatch):
    from app.market_repository import DataStore, KlineRepository

    repo = KlineRepository(DataStore(tmp_path))
    before = repo.chart_history_version("minute", "stock", SH, START, END)
    monkeypatch.setattr(preferences, "get_adj_factor_provider", lambda: "other")
    assert repo.chart_history_version("minute", "stock", SH, START, END) != before
