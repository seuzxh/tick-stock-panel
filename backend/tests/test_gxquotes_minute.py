"""GXQuotes 分钟协议、插件与宿主入口的离线契约测试。"""
import importlib.util
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest

from app.data_providers.base import ProviderRequestError

PLUGIN = Path(__file__).resolve().parents[2] / "examples/gxquotes-minute"


@pytest.fixture
def module(monkeypatch):
    spec = importlib.util.spec_from_file_location("gxquotes_minute_test", PLUGIN / "provider.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setenv("GXQUOTES_BASE_URL", "https://quotes.invalid")
    monkeypatch.setattr(mod, "_now", lambda: datetime(2026, 11, 28, 10))
    mod.real_throttle = mod._throttle
    monkeypatch.setattr(mod, "_throttle", lambda: None)
    return mod


def bar(at=20261127093100, **overrides):
    return dict(Time=at, OpenPrice=10000000, HighPrice=12000000,
                LowPrice=9000000, ClosePrice=11000000, PeriodVolume=235,
                PeriodTurnover=25850000, **overrides)


def page(rows, locator=None):
    result = {"ErrorNo": 0, "Min1KLine": [rows]}
    if locator is not None:
        result["501.locator"] = [[locator]]
    return result


def source(module, responses):
    provider = module.Provider()
    provider._client.close()
    calls = []
    iterator = iter(responses)

    def handle(request):
        calls.append(dict(request.url.params))
        result = next(iterator)
        if isinstance(result, Exception):
            raise result
        if isinstance(result, int):
            return httpx.Response(result)
        return httpx.Response(200, json=result)

    provider._client = httpx.Client(transport=httpx.MockTransport(handle))
    return provider, calls


def fetch(provider, **kwargs):
    return provider.get_minute(["600519.SH"], datetime(2026, 11, 27, 9, 31),
                               datetime(2026, 11, 27, 15), **kwargs)


def test_mapping_and_raw_request(module):
    provider, calls = source(module, [page([bar()])])
    with provider._client:
        df = fetch(provider)
    assert df.row(0, named=True) == dict(symbol="600519.SH", datetime=datetime(2026, 11, 27, 9, 31),
                                        open=10., high=12., low=9., close=11., volume=2.35, amount=2585.)
    assert calls[0]["cqtype"] == "0"
    assert calls[0]["market"] == "1" and calls[0]["code"] == "600519"
    assert calls[0]["Action"] == "10002" and calls[0]["501.count"] == "-1500"
    assert provider.config.datasets == {"minute": {}}


def test_pages_overlap_sort_and_timezone(module):
    provider, calls = source(module, [page([bar(20261127093200)], "older"),
                                     page([bar(), bar(20261127093200)])])
    with provider._client:
        df = provider.get_minute(["000001.SZ"], datetime(2026, 11, 27, 1, 31, tzinfo=UTC),
                                 datetime(2026, 11, 27, 1, 32, tzinfo=UTC))
    assert df["datetime"].to_list() == [datetime(2026, 11, 27, 9, 31), datetime(2026, 11, 27, 9, 32)]
    assert calls[1]["501.locator"] == "older" and calls[0]["market"] == "0"


@pytest.mark.parametrize("response", [{}, {"ErrorNo": -2300}, page([{"Time": 20261127093100}]),
                                       page([bar(20261127123000)]), page([bar(20261127093101)])])
def test_malformed_or_business_error_is_not_empty(module, response):
    provider, _ = source(module, [response])
    with provider._client, pytest.raises(ProviderRequestError):
        fetch(provider)


def test_empty_is_typed_not_fabricated(module):
    provider, _ = source(module, [page([])])
    with provider._client:
        df = fetch(provider)
    assert df.is_empty() and df.columns == list(module.SCHEMA)


@pytest.mark.parametrize("bad", [429, 503, httpx.ReadTimeout("private endpoint")])
def test_failure_and_next_call_recovery(module, bad):
    provider, calls = source(module, [bad, page([bar()])])
    with provider._client:
        with pytest.raises(ProviderRequestError) as error:
            fetch(provider)
        assert "private" not in str(error.value)
        assert fetch(provider).height == 1
    assert len(calls) == 2


def test_missing_history_and_stuck_locator_fail(module):
    for pages in ([page([bar(20261127093200)])],
                  [page([bar(20261127093300)], "a"), page([bar(20261127093200)], "a")]):
        provider, _ = source(module, pages)
        with provider._client, pytest.raises(ProviderRequestError, match=r"覆盖|分页"):
            fetch(provider)


def test_unclosed_bar_and_lunch_are_not_filled(module, monkeypatch):
    monkeypatch.setattr(module, "_now", lambda: datetime(2026, 11, 27, 13, 1, 30))
    provider, _ = source(module, [page([bar(20261127113000), bar(20261127130100), bar(20261127130200)])])
    with provider._client:
        df = provider.get_minute(["600519.SH"], datetime(2026, 11, 27, 11, 30), datetime(2026, 11, 27, 15))
    assert df["datetime"].to_list() == [datetime(2026, 11, 27, 11, 30), datetime(2026, 11, 27, 13, 1)]


@pytest.mark.parametrize("kwargs", [{"asset_type": "index"}, {"asset_type": "etf"}, {"freq": "5m"}])
def test_unsupported_calls_fail_before_network(module, kwargs):
    provider, calls = source(module, [])
    with provider._client, pytest.raises(ProviderRequestError, match="仅支持"):
        fetch(provider, **kwargs)
    assert not calls


def test_host_entry_propagates_error_without_tickflow(module, monkeypatch):
    from app.services import kline_sync

    provider, _ = source(module, [429, page([bar()])])
    monkeypatch.setattr(kline_sync, "_selected_minute_provider_name", lambda: provider.name)
    monkeypatch.setattr(kline_sync, "_resolve_minute_provider", lambda _: (provider, False, None))
    monkeypatch.setattr(kline_sync, "get_client", lambda: pytest.fail("跨源请求"))
    with provider._client:
        with pytest.raises(ProviderRequestError):
            kline_sync.sync_minute_batch(["600519.SH"], start_time=datetime(2026, 11, 27, 9, 31),
                                        end_time=datetime(2026, 11, 27, 15))
        df = kline_sync.sync_minute_batch(["600519.SH"], start_time=datetime(2026, 11, 27, 9, 31),
                                          end_time=datetime(2026, 11, 27, 15))
    assert df.height == 1


def test_midnight_window_stops_at_first_session_bar(module):
    provider, calls = source(module, [page([bar()])])
    with provider._client:
        df = provider.get_minute(["600519.SH"], datetime(2026, 11, 27), datetime(2026, 11, 27, 15))
    assert df.height == 1 and len(calls) == 1


def test_empty_late_page_must_not_publish_partial_history(module):
    provider, _ = source(module, [page([bar(20261127093200)], "a"), page([])])
    with provider._client, pytest.raises(ProviderRequestError, match="覆盖"):
        fetch(provider)


def test_plugin_archive_loads_without_network_and_missing_config_is_visible(module, monkeypatch, tmp_path):
    import io
    from zipfile import ZipFile

    from app.data_providers.custom import loader, packages

    monkeypatch.setattr(packages, "root", lambda: tmp_path / "plugins")
    monkeypatch.setattr(loader, "data_sources_dir", lambda: tmp_path / "sources")
    out = io.BytesIO()
    with ZipFile(out, "w") as archive:
        for filename in ("plugin.yaml", "provider.py"):
            archive.writestr(filename, (PLUGIN / filename).read_bytes())
    preview, files = packages.inspect_archive(out.getvalue())
    assert not preview["errors"]
    doc = preview["manifest"]
    assert doc["datasets"] == ["minute"]
    target = packages.version_dir(doc["name"], doc["version"])
    target.mkdir(parents=True)
    for filename, content in files.items():
        (target / filename).write_bytes(content)
    provider, reason = packages.build_provider(doc)
    assert provider.name == "gxquotes_minute" and reason == "已就绪"
    provider.close()
    monkeypatch.delenv("GXQUOTES_BASE_URL")
    provider, reason = packages.build_provider(doc)
    assert provider is None and "GXQUOTES_BASE_URL" in reason


def test_callback_cancellation_prevents_second_symbol(module):
    provider, calls = source(module, [page([bar()])])

    def cancel(current, total):
        if current:
            raise RuntimeError("cancel")

    with provider._client, pytest.raises(RuntimeError, match="cancel"):
        list(provider.iter_minute(["600519.SH", "000001.SZ"], datetime(2026, 11, 27, 9, 31),
                                  datetime(2026, 11, 27, 15), on_chunk_done=cancel))
    assert len(calls) == 1


def test_missing_amount_remains_null_and_invalid_price_is_rejected(module):
    row = bar()
    del row["PeriodTurnover"]
    provider, _ = source(module, [page([row])])
    with provider._client:
        assert fetch(provider)["amount"].to_list() == [None]
    for key, value in [("OpenPrice", -1), ("ClosePrice", 20000000), ("PeriodVolume", True)]:
        row = bar()
        row[key] = value
        provider, _ = source(module, [page([row])])
        with provider._client, pytest.raises(ProviderRequestError):
            fetch(provider)


def test_conflicting_duplicates_fail(module):
    row = bar()
    row["PeriodVolume"] = 500
    provider, _ = source(module, [page([bar(), row])])
    with provider._client, pytest.raises(ProviderRequestError, match="冲突"):
        fetch(provider)


def test_page_budget_is_bounded(module):
    provider, calls = source(module, [page([bar(20261127093200)], str(i)) for i in range(20)])
    with provider._client, pytest.raises(ProviderRequestError, match="上限"):
        fetch(provider)
    assert len(calls) == 20


@pytest.mark.parametrize("symbol", ["000001.SH", "399001.SZ", "510300.SH", "920001.BJ", "600519", "BAD"])
def test_unverified_assets_rejected(module, symbol):
    provider, calls = source(module, [])
    with provider._client, pytest.raises(ProviderRequestError, match="仅支持"):
        provider.get_minute([symbol], None, None)
    assert not calls


def test_rate_limit_shared_between_calls(module, monkeypatch):
    clock, waits = [1.0], []

    def sleep(seconds):
        waits.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(module.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(module.time, "sleep", sleep)
    module.real_throttle()
    module.real_throttle()
    assert sum(waits) == pytest.approx(0.1)


def test_old_day_is_not_relabelled_as_today(module):
    provider, _ = source(module, [page([bar()])])
    with provider._client:
        df = provider.get_minute(["600519.SH"], datetime(2026, 11, 28), datetime(2026, 11, 28, 10))
    assert df.is_empty()


def test_persistence_failure_recovery_and_idempotence(module, monkeypatch, tmp_path):
    from polars.testing import assert_frame_equal

    from app.services import kline_sync
    from app.tickflow.capabilities import CapabilitySet
    from app.tickflow.repository import DataStore, KlineRepository

    provider, _ = source(module, [page([bar()]), 503, page([bar()]), page([bar()]),
                                 page([bar()]), page([bar()])])
    monkeypatch.setattr(kline_sync, "_selected_minute_provider_name", lambda: provider.name)
    monkeypatch.setattr(kline_sync, "_resolve_minute_provider", lambda _: (provider, False, None))
    monkeypatch.setattr(kline_sync, "get_client", lambda: pytest.fail("跨源请求"))
    repo = KlineRepository(DataStore(tmp_path))
    day = date(2026, 11, 27)
    symbols = ["600519.SH", "000001.SZ"]
    with provider._client:
        with pytest.raises(ProviderRequestError):
            kline_sync.sync_and_persist_minute(symbols, repo, CapabilitySet(),
                                             asset_type="stock", date_range=(day, day))
        first = repo.get_minute(symbols[0], day)
        assert first.height == 1 and repo.get_minute(symbols[1], day).is_empty()
        for _ in range(2):
            kline_sync.sync_and_persist_minute(symbols, repo, CapabilitySet(),
                                             asset_type="stock", date_range=(day, day))
        assert_frame_equal(repo.get_minute(symbols[0], day), first)
        assert repo.get_minute(symbols[1], day).height == 1
