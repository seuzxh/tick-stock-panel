from __future__ import annotations

import importlib.util
import sys
from datetime import date, datetime
from pathlib import Path

import polars as pl
import pytest
from app.data_providers.base import ProviderRequestError

_PACKAGE_DIR = Path(__file__).parents[2] / "examples" / "gxquotes-data-source"
_SPEC = importlib.util.spec_from_file_location(
    "gxquotes_example",
    _PACKAGE_DIR / "provider.py",
    submodule_search_locations=[str(_PACKAGE_DIR)],
)
gxquotes_example = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = gxquotes_example
_SPEC.loader.exec_module(gxquotes_example)
GXQuotesClient = sys.modules["gxquotes_example.client"].GXQuotesClient
GXQuotesError = sys.modules["gxquotes_example.client"].GXQuotesError
Provider = gxquotes_example.Provider


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.requests = []

    def get(self, url, params):
        self.requests.append((url, params))
        payload = self.payloads.pop(0)
        if isinstance(payload, Exception):
            raise payload
        return FakeResponse(payload)

    def close(self):
        pass


def kline(day=20261127, close=1_400_000_000):
    return {
        "Time": day * 1_000_000,
        "OpenPrice": close - 10_000_000,
        "HighPrice": close + 20_000_000,
        "LowPrice": close - 30_000_000,
        "ClosePrice": close,
        "PeriodVolume": 3_980_835,
        "PeriodTurnover": 55_000_000_000,
    }


def daily_payload(*rows):
    return {"ErrorNo": 0, "DayKLine": [list(rows)]}


def test_daily_maps_raw_prices_share_volume_and_dates():
    session = FakeSession([daily_payload(kline())])
    provider = Provider(client=GXQuotesClient("https://gateway.invalid", session=session))

    frame = provider.get_daily(
        ["600519.SH"], datetime(2026, 11, 27), datetime(2026, 11, 27)
    )

    assert frame.schema == {
        "symbol": pl.String,
        "date": pl.Date,
        "open": pl.Float64,
        "high": pl.Float64,
        "low": pl.Float64,
        "close": pl.Float64,
        "volume": pl.Float64,
        "amount": pl.Float64,
    }
    row = frame.to_dicts()[0]
    assert row == {
        "symbol": "600519.SH",
        "date": date(2026, 11, 27),
        "open": 1390.0,
        "high": 1420.0,
        "low": 1370.0,
        "close": 1400.0,
        "volume": 39_808.35,
        "amount": 5_500_000.0,
    }
    url, params = session.requests[0]
    assert url == "https://gateway.invalid/reqxml"
    assert params["Action"] == 10002
    assert params["code"] == "600519"
    assert params["market"] == 1
    assert params["cqtype"] == 0
    assert params["begindate"] == 20261127
    assert params["enddate"] == 20261127


def test_daily_splits_history_by_year_and_deduplicates():
    session = FakeSession([
        daily_payload(kline(20251231)),
        daily_payload(kline(20261127)),
    ])
    provider = Provider(client=GXQuotesClient("https://gateway.invalid", session=session))
    progress = []

    frames = list(provider.iter_daily(
        ["600519.SH"],
        datetime(2025, 12, 31),
        datetime(2026, 11, 27),
        on_chunk_done=lambda cur, total: progress.append((cur, total)),
    ))

    assert [day for frame in frames for day in frame["date"].to_list()] == [date(2025, 12, 31), date(2026, 11, 27)]
    assert [call[1]["begindate"] for call in session.requests] == [20251231, 20260101]
    assert [call[1]["enddate"] for call in session.requests] == [20251231, 20261127]
    assert progress == [(1, 1)]
    repeated = pl.concat(frames).unique(subset=["symbol", "date"], keep="last")
    assert repeated.height == 2


def test_daily_empty_and_malformed_responses_are_distinct():
    empty_session = FakeSession([daily_payload()])
    provider = Provider(client=GXQuotesClient("https://gateway.invalid", session=empty_session))
    frame = provider.get_daily(["000001.SZ"], datetime(2026, 11, 21), datetime(2026, 11, 22))
    assert frame.is_empty()
    assert frame.schema["date"] == pl.Date

    malformed = Provider(client=GXQuotesClient(
        "https://gateway.invalid", session=FakeSession([{"ErrorNo": 0, "DayKLine": [[{"Time": 1}]]}])
    ))
    with pytest.raises(ProviderRequestError, match="日K响应"):
        malformed.get_daily(["000001.SZ"], datetime(2026, 11, 27), datetime(2026, 11, 27))


def test_gateway_errors_do_not_expose_url_or_fall_back():
    session = FakeSession([{"ErrorNo": -2300, "ErrorMessage": "bad code"}])
    provider = Provider(client=GXQuotesClient("https://secret-gateway.invalid", session=session))
    with pytest.raises(ProviderRequestError) as caught:
        provider.get_daily(["600519.SH"], datetime(2026, 11, 27), datetime(2026, 11, 27))
    assert "-2300" in str(caught.value)
    assert "secret-gateway" not in str(caught.value)


def test_symbol_resolution_preserves_ambiguity_and_formats_candidate():
    session = FakeSession([{
        "ErrorNo": "2",
        "BinData": "000001|平安银行|000001|上证指数|",
        "StockLabel": "深A|指数|",
        "MarketNo": "0|1|",
    }])
    provider = Provider(client=GXQuotesClient("https://gateway.invalid", session=session))

    result = provider.resolve_instrument("000001")

    assert result["status"] == "ambiguous"
    assert result["candidates"] == [
        {"symbol": "000001.SZ", "name": "平安银行", "type": "stock"},
        {"symbol": "000001.SH", "name": "上证指数", "type": "index"},
    ]
    session.payloads.append({"ErrorNo": "2", "BinData": "000001|平安银行|000001|上证指数|", "StockLabel": "深A|指数|", "MarketNo": "0|1|"})
    with pytest.raises(ProviderRequestError, match="请选择市场"):
        provider.resolve_instrument("000001", require_unique=True)


def test_unverified_catalogue_and_adjustment_are_explicitly_unavailable():
    provider = Provider(client=GXQuotesClient("https://gateway.invalid", session=FakeSession([])))
    assert set(provider.config.datasets) == {"daily"}
    with pytest.raises(ProviderRequestError, match="全量标的目录"):
        provider.get_instruments("stock")
    with pytest.raises(ProviderRequestError, match="ETF"):
        provider.get_daily(["510300.SH"], datetime(2026, 1, 1), datetime(2026, 1, 2), asset_type="etf")
    assert not hasattr(provider, "get_adj_factors")
    with pytest.raises(GXQuotesError, match="结束日期"):
        provider.client.daily("600519.SH", date(2026, 1, 2), date(2026, 1, 1))


def test_daily_filters_outside_window_and_deduplicates():
    session = FakeSession([daily_payload(kline(20261126), kline(), kline())])
    provider = Provider(client=GXQuotesClient("https://gateway.invalid", session=session))
    frame = provider.get_daily(["600519.SH"], date(2026, 11, 27), date(2026, 11, 27))
    assert frame.height == 1
    assert frame["date"].item() == date(2026, 11, 27)


def test_timeout_is_sanitized():
    import httpx

    provider = Provider(client=GXQuotesClient(
        "https://gateway.invalid", session=FakeSession([httpx.ReadTimeout("private-url")])
    ))
    with pytest.raises(ProviderRequestError, match="连接或响应解析失败") as exc:
        provider.get_daily(["600519.SH"], date(2026, 11, 27), date(2026, 11, 27))
    assert "private-url" not in str(exc.value)


@pytest.mark.parametrize("asset", ["stock", "index", "etf"])
def test_missing_daily_capability_never_falls_back(monkeypatch, asset):
    from unittest.mock import Mock

    from app.data_providers import custom
    from app.services import kline_sync, preferences

    monkeypatch.setattr(preferences, "get_daily_data_provider", lambda: "gxquotes")
    monkeypatch.setattr(custom, "provider_has_dataset", lambda *args: False)
    legacy = Mock(side_effect=AssertionError("legacy source called"))
    monkeypatch.setattr(kline_sync, "sync_daily_batch", legacy)
    with pytest.raises(kline_sync.DailySourceUnavailableError):
        list(kline_sync.iter_daily_frames(
            ["600519.SH"], Mock(), start_time=datetime(2026, 1, 1),
            end_time=datetime(2026, 1, 2), asset_type=asset,
        ))
    legacy.assert_not_called()


@pytest.mark.parametrize("asset", ["stock", "etf"])
def test_missing_adjustment_never_falls_back(monkeypatch, asset):
    from unittest.mock import Mock

    from app.data_providers import custom
    from app.services import kline_sync, preferences

    monkeypatch.setattr(preferences, "get_adj_factor_provider", lambda: "gxquotes")
    monkeypatch.setattr(custom, "provider_has_dataset", lambda *args: False)
    legacy = Mock(side_effect=AssertionError("legacy source called"))
    monkeypatch.setattr(kline_sync, "get_client", legacy)
    with pytest.raises(ProviderRequestError, match="除权因子"):
        kline_sync.fetch_adj_factor_single("600519.SH", asset_type=asset)
    with pytest.raises(ProviderRequestError, match="除权因子"):
        kline_sync.sync_adj_factor(["600519.SH"], Mock(), Mock(), asset_type=asset)
    legacy.assert_not_called()


def test_catalogue_failure_preserves_file_and_never_falls_back(monkeypatch, tmp_path):
    from unittest.mock import Mock

    from app.data_providers import custom
    from app.services import instrument_sync, preferences

    monkeypatch.setattr(preferences, "get_daily_data_provider", lambda: "gxquotes")
    monkeypatch.setattr(custom, "is_custom_provider", lambda name: True)
    provider = Provider(client=GXQuotesClient("https://gateway.invalid", session=FakeSession([])))
    monkeypatch.setattr(custom, "get_provider", lambda name: provider)
    legacy = Mock(side_effect=AssertionError("legacy source called"))
    monkeypatch.setattr(instrument_sync, "get_client", legacy)
    target = tmp_path / "instruments" / "instruments.parquet"
    target.parent.mkdir()
    target.write_bytes(b"existing")
    with pytest.raises(ProviderRequestError, match="保留原维表"):
        instrument_sync.sync_instruments(tmp_path)
    assert target.read_bytes() == b"existing"
    legacy.assert_not_called()
