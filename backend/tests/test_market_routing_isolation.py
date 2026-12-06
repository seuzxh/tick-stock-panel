"""A stale permission snapshot must never override an explicit route."""
from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import polars as pl
import pytest

from app.api import financials, indices
from app.data_providers import custom
from app.indicators import pipeline
from app.services import financial_sync, kline_sync, minute_adjust, preferences


SYMBOL = "600000.SH"


@pytest.fixture
def isolated(monkeypatch):
    monkeypatch.setattr(preferences, "get_daily_data_provider", lambda: "gxquotes")
    monkeypatch.setattr(preferences, "get_full_minute_data_provider", lambda: "gxquotes")
    monkeypatch.setattr(preferences, "get_adj_factor_provider", lambda: "")
    monkeypatch.setattr(preferences, "get_financial_provider", lambda: "")
    monkeypatch.setattr(custom, "provider_has_dataset", lambda *_: False)
    yield SimpleNamespace(has=lambda _: True, limits=lambda _: None)



def test_unconfigured_extras_ignore_old_permissions(isolated):
    assert kline_sync.sync_adj_factor([SYMBOL], None, isolated) == (0, [])
    assert kline_sync.fetch_adj_factor_single(SYMBOL, capset=isolated, strict=True).is_empty()
    assert financial_sync._fetch_table("shares", [SYMBOL], isolated).is_empty()
    assert not financials._financial_allowed(isolated)


def test_no_legacy_minute_burst(isolated):
    assert not hasattr(kline_sync, "fetch_intraday_full_market_burst")
    assert not hasattr(kline_sync, "fetch_intraday_universe_increment")


def test_missing_daily_does_not_fetch_or_write(isolated, tmp_path):
    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    missing = []
    failed = []
    with pytest.raises(kline_sync.DailySourceUnavailableError):
        kline_sync.sync_and_persist_daily_batch([SYMBOL], repo, isolated, zero_row_out=missing, failed_out=failed)
    assert missing == [] and failed == [SYMBOL]
    with pytest.raises(kline_sync.DailySourceUnavailableError):
        list(kline_sync.iter_daily_frames([SYMBOL], isolated, start_time=datetime(2025, 1, 1),
                                          end_time=datetime(2025, 2, 1)))


def test_empty_index_cold_cache_uses_only_selected_provider(isolated, monkeypatch):
    provider = SimpleNamespace(get_daily=Mock(return_value=pl.DataFrame()))
    monkeypatch.setattr(custom, "provider_has_dataset", lambda *args: True)
    monkeypatch.setattr(custom, "get_provider", lambda _: provider)
    repo = SimpleNamespace(get_index_instruments=pl.DataFrame, get_index_daily=lambda *_: pl.DataFrame())
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(repo=repo, capabilities=isolated)))
    response = indices.get_index_daily(request, "000001.SH", 10, None, "2025-02-01")
    assert response["rows"] == []
    assert provider.get_daily.call_args.kwargs["asset_type"] == "index"


def test_raw_basis_preserves_but_ignores_old_factors(isolated, tmp_path):
    path = tmp_path / "adj_factor" / "all.parquet"
    path.parent.mkdir()
    pl.DataFrame({"symbol": [SYMBOL], "trade_date": [date(2025, 1, 2)], "ex_factor": [2.0]}).write_parquet(path)
    raw = pl.DataFrame({"symbol": [SYMBOL], "datetime": [datetime(2025, 1, 1, 10)], "close": [20.]})
    assert pipeline._load_factors(path).is_empty()
    assert minute_adjust.apply_minute_adjustment(raw, tmp_path)["close"].item() == 20.
    assert pl.read_parquet(path)["ex_factor"].item() == 2.


def test_reset_live_state():
    from app.services.depth_service import DepthService
    from app.services.minute_refresh import MinuteRefreshService
    from app.services.quote_service import QuoteService

    quotes = QuoteService()
    quotes._index_quotes_cache = pl.DataFrame({"symbol": [SYMBOL]})
    quotes._volume_delta = {SYMBOL: (1, 2)}
    quotes._fetched_at = 123.
    quotes._final_sync_done.add((date.today(), "close"))
    quotes.reset_source_cache()
    assert quotes._index_quotes_cache is None and not quotes._volume_delta
    assert not quotes._fetched_at and not quotes._final_sync_done
    depth = DepthService()
    depth._sealed_cache = {SYMBOL: {}}
    depth._sealed_ready = True
    depth.reset_source_cache()
    assert not depth._sealed_ready and not depth._sealed_cache
    refresh = MinuteRefreshService(None)
    refresh._state.last_round_at = 123.
    refresh.reset_source_cache()
    assert refresh._state.last_round_at is None


@pytest.mark.parametrize("folder", ["kline_minute", "kline_etf_minute"])
def test_legacy_minute_partitions_block_raw_writes(isolated, tmp_path, monkeypatch, folder):
    from app.services.minute_refresh import MinuteRefreshService
    from app.services.shared_work import WorkBusyError

    old = tmp_path / folder / "part.parquet"
    old.parent.mkdir()
    pl.DataFrame({"close": [15.]}).write_parquet(old)
    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    monkeypatch.setattr(preferences, "get_minute_data_provider", lambda: "gxquotes")
    monkeypatch.setattr(custom, "get_provider", lambda _: SimpleNamespace(config=SimpleNamespace(
        datasets={"minute": {}, "full_minute": {}})))
    with pytest.raises(WorkBusyError, match="迁移"):
        kline_sync.sync_and_persist_minute([SYMBOL], repo, isolated, asset_type="stock")
    with pytest.raises(WorkBusyError, match="迁移"):
        kline_sync.reload_minute_day(repo, isolated, date.today(), {}, on_chunk_done=Mock(), before_write=Mock())
    refresh = MinuteRefreshService(repo)
    refresh._run_round()
    assert "迁移" in refresh._state.last_error
    assert pl.read_parquet(old)["close"].item() == 15.


@pytest.mark.parametrize("change", ["credentials", "provider", "gateway"])
def test_full_minute_discards_inflight_old_source(isolated, tmp_path, monkeypatch, change):
    from threading import Lock

    from app.services.minute_refresh import MinuteRefreshService

    provider = SimpleNamespace(config=SimpleNamespace(datasets={"full_minute": {}}))
    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path), _write_lock=Lock())
    refresh = MinuteRefreshService(repo)
    monkeypatch.setattr(custom, "get_provider", lambda _: provider)
    monkeypatch.setattr(refresh, "_select_mode", lambda: "full")
    monkeypatch.setattr(refresh, "_universe", lambda: [SYMBOL])

    def fetch(*_):
        if change == "gateway":
            monkeypatch.setattr(custom, "minute_config_fingerprint", lambda _: b"updated")
        elif change == "credentials":
            monkeypatch.setattr(preferences, "data_source_stamp", lambda: ("changed",))
        else:
            monkeypatch.setattr(custom, "get_provider", lambda _: SimpleNamespace(config=provider.config))
        return pl.DataFrame({"symbol": [SYMBOL]}), 1

    monkeypatch.setattr(kline_sync, "fetch_intraday_custom_batch", fetch)
    write = Mock()
    monkeypatch.setattr(kline_sync, "_write_minute_partition", write)
    refresh._run_round()
    write.assert_not_called()
    assert refresh._state.last_round_at is None
    assert "已变化" in refresh._state.last_error


def test_legacy_watchlist_cannot_open_an_unselected_client(isolated, monkeypatch):
    from app.services import watchlist

    monkeypatch.setattr(preferences, "get_realtime_data_provider", lambda: "gxquotes")
    monkeypatch.setattr(custom, "get_provider", Mock(side_effect=AssertionError("unexpected provider")))
    assert watchlist.fetch_quotes([SYMBOL], isolated) == []


def test_raw_incremental_history_removes_old_adjustments(isolated, tmp_path):
    day = date.today()
    folder = tmp_path / "kline_daily_enriched" / f"date={day}"
    folder.mkdir(parents=True)
    pl.DataFrame({"symbol": [SYMBOL], "date": [day], "open": [9.0], "close": [10.0],
                  "high": [11.0], "low": [8.0], "raw_close": [20.0], "raw_high": [22.0],
                  "raw_low": [16.0], "volume": [10.0], "amount": [200.0]}).write_parquet(folder / "part.parquet")
    frame = pipeline._load_recent_history(folder.parent, [SYMBOL], 60)
    assert frame.select("open", "high", "low", "close").row(0) == (18., 22., 16., 20.)


@pytest.mark.parametrize("dataset", ["instruments","daily","adj_factor","financial","minute",
                                     "realtime","full_minute","depth5","trade_detail"])
def test_unavailable_provider_never_opens(monkeypatch, dataset):
    from unittest.mock import Mock

    from app.data_providers import custom
    from app.data_providers.base import ProviderRequestError
    from app.data_providers.registry import require_provider

    opened = Mock(side_effect=AssertionError)
    monkeypatch.setattr(custom, "provider_has_dataset", lambda *args: False)
    monkeypatch.setattr(custom, "get_provider", opened)
    with pytest.raises(ProviderRequestError):
        require_provider(dataset)
    opened.assert_not_called()


def test_watchlist_stays_local(tmp_path, monkeypatch):
    from app.config import settings
    from app.services.market_pools import get_pool

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    assert get_pool("watchlist") == []


def test_mixed_history_watchlist_uses_only_stocks(monkeypatch, tmp_path):
    from app.config import settings
    from app.services import extend_history, market_pools

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(market_pools, "get_pool", lambda _: [SYMBOL, "510300.SH", "000001.SH"])
    repo = SimpleNamespace(get_index_symbol_set=lambda: {"000001.SH"}, get_etf_symbol_set=lambda: {"510300.SH"})
    assert extend_history._resolve_universe(None, repo) == [SYMBOL]
