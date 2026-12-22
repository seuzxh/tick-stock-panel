"""Exercise iFinD's official HTTP contracts and real workbench factor consumers offline."""

import json
import traceback
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from threading import Event
from types import SimpleNamespace

import httpx
import polars as pl
import pytest

from app.backtest.price_basis import BackwardAdjustment
from app.data_providers import custom, rate_limits
from app.data_providers.base import ProviderRequestError
from app.indicators.pipeline import _apply_adj_factor
from app.jobs import daily_pipeline
from app.market_repository import DataStore, KlineRepository
from app.plugins.ifind import provider
from app.plugins.ifind.client import IFindClient
from app.services import adj_factor_store, daily_bootstrap, kline_sync, minute_adjust, preferences

_BASE = "https://quantapi.51ifind.com/api/v1/"
_FACTOR = "ths_af2_stock"
_LISTED = "ths_listed_date_stock"
_SCHEMA = {"symbol": pl.String, "trade_date": pl.Date, "ex_factor": pl.Float64}
_CURRENT = date(2026, 12, 11)
_SH, _SZ, _NEW = "600519.SH", "300492.SZ", "688795.SH"


def _day(iso):
    return date.fromisoformat(iso)


@pytest.fixture
def upstream(monkeypatch):
    """The external boundary is HTTP only. All validation and rate scheduling remain real."""
    monkeypatch.setattr(provider, "cn_today", lambda: _CURRENT)
    monkeypatch.setattr(rate_limits, "_next_slot", {})
    clock = SimpleNamespace(elapsed=0.0)

    def sleep(seconds):
        clock.elapsed += seconds

    monkeypatch.setattr(rate_limits, "time", SimpleNamespace(monotonic=lambda: clock.elapsed, sleep=sleep))
    calls = []

    def connect(days, data, *, listed=None, alter=None):
        def handle(request):
            assert request.method == "POST"
            url = str(request.url)
            assert url.startswith(_BASE)
            endpoint = url.removeprefix(_BASE)
            if endpoint == "get_access_token":
                assert request.headers["refresh_token"] == "fixture-refresh"
                return httpx.Response(200, json={"data": {"access_token": "fixture-access"}})
            assert request.headers["access_token"] == "fixture-access"
            body = json.loads(request.content)
            calls.append((endpoint, body, clock.elapsed))

            if endpoint == "get_trade_dates":
                start, end = body["startdate"], body["enddate"]
                assert body == {
                    "marketcode": "212001", "startdate": start, "enddate": end,
                    "functionpara": {"mode": "1", "dateType": "0", "period": "D", "dateFormat": "0"},
                }
                tables = {"time": [day for day in days if start <= day <= end]}
            elif endpoint == "basic_data_service":
                assert set(body) == {"codes", "indipara"}
                assert body["indipara"] == [{"indicator": _LISTED, "indiparams": []}]
                tables = [
                    {"thscode": s, "table": {_LISTED: [(listed or {}).get(s, "20010827")]}}
                    for s in reversed(body["codes"].split(","))
                ]
            else:
                assert endpoint == "date_sequence"
                start, end = body["startdate"], body["enddate"]
                assert set(body) == {"codes", "startdate", "enddate", "functionpara", "indipara"}
                assert body["functionpara"] == {"Interval": "D", "Days": "Tradedays", "Fill": "Blank"}
                assert body["indipara"] == [{"indicator": _FACTOR, "indiparams": []}]
                tables = []
                for s in reversed(body["codes"].split(",")):
                    factors: Mapping = data[s]
                    times = [day for day in days if start <= day <= end]
                    tables.append({"thscode": s, "time": times, "table": {_FACTOR: [factors.get(day) for day in times]}})
            payload = {"errorcode": 0, "errmsg": "", "tables": tables}
            if alter:
                payload = alter(endpoint, body, payload)
            return payload if isinstance(payload, httpx.Response) else httpx.Response(200, json=payload)

        return IFindClient(transport=httpx.MockTransport(handle), refresh_token="fixture-refresh")

    return SimpleNamespace(connect=connect, calls=calls)


@pytest.mark.parametrize(("symbol", "dates", "event", "before", "after", "ratio", "old", "reference"), [
    (_SH, ("2025-06-24", "2025-06-25", "2025-06-26", "2025-06-27"), "2025-06-26",
     8.365215168468119, 8.529162123327106, 1.01959865365771, 1435.86, 1408.26),
    ("300346.SZ", ("2022-05-09", "2022-05-10", "2022-05-11"), "2022-05-10",
     8.469764220283558, 11.028404718494684, 1.30209111277072, 34.87, 26.78),
    (_SZ, ("2025-06-10", "2025-06-11", "2025-06-12"), "2025-06-11",
     1.7600966476824236, 2.465467241787535, 1.40075673971307, 88.85, 63.43),
    ("600030.SH", ("2022-01-18", "2022-01-19", "2022-01-20", "2022-01-21", "2022-01-24",
                   "2022-01-25", "2022-01-26", "2022-01-27", "2022-01-28"), "2022-01-27",
     5.657342548999028, 6.000565559606894, 1.06066859265374, 25.70, 24.23),
])
def test_verified_samples_feed_real_forward_and_backward_price_projections(
    upstream, tmp_path, symbol, dates, event, before, after, ratio, old, reference,
):
    values = {symbol: {d: before if d < event else after for d in dates}}
    with upstream.connect(dates, values) as client:
        result = provider.Provider(client=client).get_adj_factors([symbol], _day(dates[1]), _day(dates[-1]))
    assert result.schema == _SCHEMA
    assert result.rows() == [(symbol, _day(event), pytest.approx(ratio, rel=1e-13))]
    # The vendor's pre_close independently verifies the event; use it as the
    # synthetic event-day raw close to make continuity visible in both modes.
    raw = pl.DataFrame({"symbol": [symbol, symbol], "date": [_day(dates[0]), _day(event)], "close": [old, reference]})
    forward = _apply_adj_factor(raw, result)
    assert forward["close"].to_list() == pytest.approx([reference, reference], rel=1e-13)
    assert forward["ex_rights"].to_list() == [None, True]
    kline_sync._merge_adj_factor_store(tmp_path / "adj_factor" / "all.parquet", result, provider="ifind")
    backward = BackwardAdjustment(tmp_path, "stock").panel(forward)
    assert backward["close"].to_list() == pytest.approx([old, old], rel=1e-13)


def test_inclusive_range_uses_last_market_day_before_utc_converted_start(upstream):
    dates = ("2025-01-27", "2025-02-05", "2025-02-06")
    data = {_SH: dict(zip(dates, (8, 10, 10), strict=True)), _SZ: dict.fromkeys(dates, 4)}
    with upstream.connect(dates, data) as client:
        result = provider.Provider(client=client).get_adj_factors(
            [_SH, _SZ, _SH], datetime(2025, 2, 4, 16, tzinfo=UTC), _day(dates[-1]),
        )
    assert result.rows() == [(_SH, _day(dates[1]), 1.25)]
    [request] = [body for endpoint, body, _ in upstream.calls if endpoint == "date_sequence"]
    assert request["startdate"] == "2025-01-27"
    assert set(request["codes"].split(",")) == {_SH, _SZ}


@pytest.mark.parametrize("bounds", [("2025-12-03", "2025-12-09"), (None, "2025-12-09")])
def test_listing_unit_baseline_is_not_an_event_even_for_all_history(upstream, bounds):
    dates = ("2025-12-03", "2025-12-04", "2025-12-05", "2025-12-08", "2025-12-09")
    data = {_NEW: dict(zip(dates, (None, None, 1, 1, 1.25), strict=True))}
    with upstream.connect(dates, data, listed={_NEW: "20251205"}) as client:
        start, end = bounds
        result = provider.Provider(client=client).get_adj_factors([_NEW], _day(start) if start else None, _day(end))
    assert result.rows() == [(_NEW, _day(dates[-1]), 1.25)]
    assert [body["startdate"] for endpoint, body, _ in upstream.calls if endpoint == "date_sequence"] == ["2025-12-05"]


def test_mixed_listing_windows_allow_only_prelisting_blanks(upstream):
    dates = ("2025-12-03", "2025-12-04", "2025-12-05", "2025-12-08", "2025-12-09")
    data = {_SH: dict.fromkeys(dates, 3), _NEW: dict(zip(dates, (None, None, 1, 1, 1.25), strict=True))}
    with upstream.connect(dates, data, listed={_NEW: "20251205"}) as client:
        result = provider.Provider(client=client).get_adj_factors([_SH, _NEW], _day(dates[1]), _day(dates[-1]))
    assert result.rows() == [(_NEW, _day(dates[-1]), 1.25)]


@pytest.mark.parametrize("bounds", [
    ("2025-12-06", "2025-12-07"), ("2025-12-02", "2025-12-04"), ("2025-12-08", "2025-12-09"),
])
def test_closed_prelisting_and_verified_stable_windows_return_typed_empty(upstream, bounds):
    dates = ("2025-12-02", "2025-12-03", "2025-12-04", "2025-12-05", "2025-12-08", "2025-12-09")
    data = {_NEW: dict.fromkeys(dates[3:], 1)}
    with upstream.connect(dates, data, listed={_NEW: "20251205"}) as client:
        result = provider.Provider(client=client).get_adj_factors([_NEW], *map(_day, bounds))
    assert result.is_empty() and result.schema == _SCHEMA
    assert [body["startdate"] for endpoint, body, _ in upstream.calls if endpoint == "date_sequence"] == (
        ["2025-12-05"] if bounds[0] == "2025-12-08" else []
    )


def test_descending_and_tiny_lexical_changes_are_events_despite_float_rounding(upstream):
    dates = ("2025-06-24", "2025-06-25", "2025-06-26", "2025-06-27")
    data = {_SH: dict(zip(dates, (2, 1, "micro", "micro"), strict=True))}

    def alter(endpoint, body, payload):
        if endpoint == "date_sequence":
            return httpx.Response(200, content=json.dumps(payload).replace('"micro"', "1.00000000000000001"))
        return payload

    with upstream.connect(dates, data, alter=alter) as client:
        result = provider.Provider(client=client).get_adj_factors([_SH], _day(dates[1]), _day(dates[-1]))
    assert result.rows() == [(_SH, _day(dates[1]), 0.5), (_SH, _day(dates[2]), 1.0)]


@pytest.mark.parametrize("value", [None, False, True, 0, -1, "nan", "2", [], "1e1000", "1e-1000"])
def test_invalid_cumulative_values_and_unrepresentable_ratios_are_not_empty_success(upstream, value):
    dates = ("2025-06-24", "2025-06-25")
    data = {_SH: {dates[0]: 1, dates[1]: value}}

    def alter(endpoint, body, payload):
        if endpoint == "date_sequence" and value in ("nan", "1e1000", "1e-1000"):
            raw = {"nan": "NaN", "1e1000": "1e1000", "1e-1000": "1e-1000"}[value]
            return httpx.Response(200, content=json.dumps(payload).replace(f'"{value}"', raw))
        return payload

    with (
        upstream.connect(dates, data, alter=alter) as client,
        pytest.raises(ProviderRequestError) as error,
    ):
        provider.Provider(client=client).get_adj_factors([_SH], _day(dates[1]), _day(dates[-1]))
    assert error.value.__cause__ is None and error.value.__context__ is None


@pytest.mark.parametrize("case", [
    "missing_group", "duplicate_group", "bad_code", "missing_values", "uneven",
    "missing_day", "missing_anchor", "bad_date", "out_of_range", "conflicting", "quota",
])
def test_malformed_or_permission_truncated_series_is_not_absence(upstream, case):
    dates = ("2025-06-24", "2025-06-25", "2025-06-26")
    data = {_SH: dict.fromkeys(dates, 2)}

    def alter(endpoint, body, payload):
        if endpoint != "date_sequence":
            return payload
        tables = payload["tables"]
        group = tables[0]
        times, values = group["time"], group["table"][_FACTOR]
        if case == "missing_group":
            tables.clear()
        elif case == "duplicate_group":
            tables.append(group)
        elif case == "bad_code":
            group["thscode"] = "private-bad-code"
        elif case == "missing_values":
            group["table"].clear()
        elif case == "uneven":
            values.pop()
        elif case in {"missing_day", "missing_anchor"}:
            index = 0 if case == "missing_anchor" else 1
            times.pop(index)
            values.pop(index)
        elif case == "bad_date":
            times[0] = "private-bad-date"
        elif case == "out_of_range":
            times[0] = "2025-06-23"
        elif case == "conflicting":
            times.append(times[0])
            values.append(3)
        else:
            return {"errorcode": -4400, "errmsg": "private-quota-detail"}
        return payload

    with upstream.connect(dates, data, alter=alter) as client, pytest.raises(ProviderRequestError) as error:
        provider.Provider(client=client).get_adj_factors([_SH], _day(dates[1]), _day(dates[-1]))
    assert "private-" not in "".join(traceback.format_exception(error.value))
    assert error.value.__context__ is None


def test_identical_duplicates_and_unordered_time_axes_are_safe(upstream):
    dates = ("2025-06-24", "2025-06-25", "2025-06-26")
    data = {_SH: dict(zip(dates, (2, 3, 3), strict=True))}

    def alter(endpoint, body, payload):
        if endpoint == "date_sequence":
            [group] = payload["tables"]
            group["time"] = [dates[2], dates[0], dates[0], dates[1]]
            group["table"][_FACTOR] = [3, 2, 2, 3]
        return payload

    with upstream.connect(dates, data, alter=alter) as client:
        result = provider.Provider(client=client).get_adj_factors([_SH], _day(dates[1]), _day(dates[-1]))
    assert result.rows() == [(_SH, _day(dates[1]), 1.5)]


@pytest.mark.parametrize("listing", [None, 20251205, "2025-12-05", "20250230", "20261212"])
def test_unverified_listing_date_cannot_exempt_a_missing_anchor(upstream, listing):
    dates = ("2025-12-05", "2025-12-08")
    with (
        upstream.connect(dates, {_NEW: dict.fromkeys(dates, 1)}, listed={_NEW: listing}) as client,
        pytest.raises(ProviderRequestError),
    ):
        provider.Provider(client=client).get_adj_factors([_NEW], None, _day(dates[-1]))
    assert not any(endpoint == "date_sequence" for endpoint, _, _ in upstream.calls)


@pytest.mark.parametrize("values", [(2, 2), (None, 1), (1, None)])
def test_listing_requires_exact_unit_value_and_no_postlisting_gap(upstream, values):
    dates = ("2025-12-05", "2025-12-08")
    with (
        upstream.connect(dates, {_NEW: dict(zip(dates, values, strict=True))}, listed={_NEW: "20251205"}) as client,
        pytest.raises(ProviderRequestError),
    ):
        provider.Provider(client=client).get_adj_factors([_NEW], None, _day(dates[-1]))


def test_all_history_does_not_clamp_permission_truncation_to_five_years(upstream):
    dates = ("2001-08-27", "2001-08-28", "2025-06-24")

    def alter(endpoint, body, payload):
        return {"errorcode": -4400, "errmsg": "restricted"} if endpoint == "date_sequence" else payload

    with (
        upstream.connect(dates, {_SH: dict.fromkeys(dates, 1)}, alter=alter) as client,
        pytest.raises(ProviderRequestError, match=r"范围|权限|覆盖"),
    ):
        provider.Provider(client=client).get_adj_factors([_SH], end_time=_day(dates[-1]))
    [request] = [body for endpoint, body, _ in upstream.calls if endpoint == "date_sequence"]
    assert request["startdate"] == "2001-08-27"


@pytest.mark.parametrize("failure", [None, "conflicting_overlap", "second_window_http"])
def test_bounded_date_windows_share_verified_anchors_before_publication(upstream, tmp_path, monkeypatch, failure):
    start = _day("2024-01-02")
    all_days = [start + timedelta(days=i) for i in range(500)]
    dates = tuple(d.isoformat() for d in all_days if d.weekday() < 5)
    events = ("2024-06-24", "2025-01-02")
    data = {_SH: {day: 1 if day < events[0] else 2 if day < events[1] else 3 for day in dates}}
    ds_calls = []

    def alter(endpoint, body, payload):
        if endpoint == "date_sequence":
            ds_calls.append((body["startdate"], body["enddate"]))
            if len(ds_calls) == 2:
                if failure == "second_window_http":
                    return httpx.Response(503, content="fixture-private-response")
                if failure == "conflicting_overlap":
                    payload["tables"][0]["table"][_FACTOR][0] = 1.2
        return payload

    path = _old_store(tmp_path, _day(events[0]))
    original = path.read_bytes()
    with upstream.connect(dates, data, listed={_SH: "20240102"}, alter=alter) as client:
        repo = _route(provider.Provider(client=client), tmp_path, monkeypatch)
        if failure:
            with pytest.raises(ProviderRequestError):
                kline_sync.sync_adj_factor([_SH], repo, None, end_time=_day(dates[-1]))
            assert path.read_bytes() == original
            assert not list(tmp_path.glob(".factor-history/**/*"))
        else:
            assert kline_sync.sync_adj_factor([_SH], repo, None, end_time=_day(dates[-1])) == (2, [_SH])
            result = adj_factor_store.load_selected_factors(path, "ifind").select(list(_SCHEMA))
            assert result.rows() == [(_SH, _day(events[0]), 2.0), (_SH, _day(events[1]), 1.5)]
    assert len(ds_calls) > 1
    assert ds_calls[1][0] == "2025-01-01"
    assert all(old[1] == new[0] for old, new in pairwise(ds_calls))


def test_cancel_during_factor_fetch_does_not_release_partial_results(upstream):
    dates = ("2025-06-24", "2025-06-25")
    cancel = Event()

    def alter(endpoint, body, payload):
        if endpoint == "date_sequence":
            cancel.set()
        return payload

    with upstream.connect(dates, {_SH: {dates[0]: 2, dates[1]: 3}}, alter=alter) as client:
        feed = provider.Provider(client=client, cancel=cancel)
        with pytest.raises(ProviderRequestError, match="取消"):
            feed.get_adj_factors([_SH], _day(dates[1]), _day(dates[-1]))
        assert feed.trading_days(_day(dates[0]), _day(dates[1])) == set(map(_day, dates))


@pytest.mark.parametrize(("symbol", "asset"), [
    ("920001.BJ", "stock"), ("510300.SH", "stock"), ("510300.SH", "etf"), ("000001.SH", "index"),
    ("600519.SZ", "stock"), ("600519", "stock"), ("600519.sh", "stock"),
])
def test_unsupported_market_or_asset_is_rejected_without_partial_fetch(upstream, symbol, asset):
    with upstream.connect((), {}) as client, pytest.raises(ProviderRequestError):
        provider.Provider(client=client).get_adj_factors([_SH, symbol], _day("2025-06-25"), asset_type=asset)
    assert upstream.calls == []


def _route(feed, tmp_path, monkeypatch):
    monkeypatch.setattr(preferences, "get_adj_factor_provider", lambda: "ifind")
    monkeypatch.setattr(custom, "provider_has_dataset", lambda name, dataset: name == "ifind" and dataset == "adj_factor")
    monkeypatch.setattr(custom, "get_provider", lambda name: feed if name == "ifind" else None)
    monkeypatch.setattr(custom, "is_builtin", lambda name: name == "ifind")
    return SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))


def _old_store(tmp_path, day):
    path = tmp_path / "adj_factor" / "all.parquet"
    previous = pl.DataFrame({"symbol": [_SH], "trade_date": [day], "ex_factor": [1.9], "dividend": [20.0]})
    kline_sync._merge_adj_factor_store(path, previous, provider="old")
    return path


def test_mixed_stock_universe_reports_uncovered_markets_and_syncs_supported_stocks(upstream, tmp_path, monkeypatch):
    dates = ("2025-06-24", "2025-06-25")
    codes = [_SH, "920001.BJ", _SZ]
    monkeypatch.setattr(daily_pipeline, "cn_today", lambda: _day(dates[1]))
    monkeypatch.setattr(daily_pipeline, "_resolve_universe", lambda *args: codes)
    monkeypatch.setattr(daily_pipeline, "_refresh_single_view", lambda *args: None)
    monkeypatch.setattr(daily_pipeline, "_invalidate", lambda *args: None)
    data = {_SH: {dates[0]: 2, dates[1]: 3}, _SZ: {dates[0]: 1, dates[1]: 1}}
    with upstream.connect(dates, data) as client:
        repo = _route(provider.Provider(client=client), tmp_path, monkeypatch)
        repo.earliest_daily_date = lambda: _day(dates[1])
        result = daily_pipeline.run_adj_factor_sync(repo, None)
    assert result["adj_factor_gaps"] == {"stock": ["920001.BJ"]}
    assert result["universe_size"] == 3 and result["adj_written"] == 1
    path = tmp_path / "adj_factor" / "all.parquet"
    assert adj_factor_store.load_selected_factors(path, "ifind").select(list(_SCHEMA)).rows() == [
        (_SH, _day(dates[1]), 1.5),
    ]


def test_final_callback_cancel_leaves_old_file_and_client_lifecycle_intact(upstream, tmp_path, monkeypatch):
    dates = ("2025-06-24", "2025-06-25")
    path = _old_store(tmp_path, _day(dates[1]))
    original = path.read_bytes()
    cancel = Event()

    def notify(current, total):
        assert (current, total) == (1, 1)
        cancel.set()

    with upstream.connect(dates, {_SH: {dates[0]: 2, dates[1]: 3}}) as client:
        feed = provider.Provider(client=client, cancel=cancel)
        repo = _route(feed, tmp_path, monkeypatch)
        with pytest.raises(ProviderRequestError, match="取消"):
            kline_sync.sync_adj_factor([_SH], repo, None, _day(dates[1]), _day(dates[1]), on_chunk_done=notify)
        assert feed.trading_days(_day(dates[0]), _day(dates[1])) == set(map(_day, dates))
    assert path.read_bytes() == original
    assert not list(tmp_path.glob(".factor-history/**/*"))


def test_ifind_factor_publication_drops_results_after_route_change(upstream, tmp_path, monkeypatch):
    dates = ("2025-06-24", "2025-06-25")
    path = _old_store(tmp_path, _day(dates[1]))
    original = path.read_bytes()

    def alter(endpoint, body, payload):
        if endpoint == "date_sequence":
            monkeypatch.setattr(preferences, "get_adj_factor_provider", lambda: "old")
        return payload

    with upstream.connect(dates, {_SH: {dates[0]: 2, dates[1]: 3}}, alter=alter) as client:
        repo = _route(provider.Provider(client=client), tmp_path, monkeypatch)
        with pytest.raises(ProviderRequestError, match="变化"):
            kline_sync.sync_adj_factor([_SH], repo, None, _day(dates[1]), _day(dates[1]))
    assert path.read_bytes() == original
    assert not list(tmp_path.glob(".factor-history/**/*"))


def test_later_batch_failure_leaves_old_source_authoritative(upstream, tmp_path, monkeypatch):
    dates = ("2025-06-24", "2025-06-25")
    symbols = [f"{600000 + i}.SH" for i in range(101)]
    data = {symbol: dict(zip(dates, (3, 6), strict=True)) for symbol in symbols}
    ds_batches = []

    def alter(endpoint, body, payload):
        if endpoint == "date_sequence":
            ds_batches.append(body["codes"].split(","))
            if len(ds_batches) == 2:
                return {"errorcode": -4400, "errmsg": "private-rejection"}
        return payload

    path = _old_store(tmp_path, _day(dates[-1]))
    before = path.read_bytes()
    progress = []
    with upstream.connect(dates, data, alter=alter) as client, pytest.raises(ProviderRequestError):
        repo = _route(provider.Provider(client=client), tmp_path, monkeypatch)
        kline_sync.sync_adj_factor(symbols, repo, None, _day(dates[-1]), _day(dates[-1]),
                                   on_chunk_done=lambda current, total: progress.append((current, total)))
    assert len(ds_batches) == 2 and set(ds_batches[0]).isdisjoint(ds_batches[1])
    assert len(ds_batches[0]) < len(symbols)
    assert path.read_bytes() == before
    assert not list(tmp_path.glob(".factor-history/**/*"))
    assert len(progress) == 1 and progress[0][0] == 1 and progress[0][1] > 1
    slots = [call[2] for call in upstream.calls if call[0] in {"date_sequence", "basic_data_service"}]
    assert all(after - before >= 0.125 - 1e-10 for before, after in pairwise(slots))


def test_source_switch_does_not_carry_old_amounts_and_minute_projection_honors_decline(upstream, tmp_path, monkeypatch):
    dates = ("2025-06-24", "2025-06-25")
    path = _old_store(tmp_path, _day(dates[-1]))
    minutes = pl.DataFrame({"symbol": [_SH, _SH], "datetime": [datetime(2025, 6, 24, 10), datetime(2025, 6, 25, 10)],
                            "close": [10.0, 20.0], "amount": [1_000.0, 2_000.0], "volume": [100.0, 100.0]})
    monkeypatch.setattr(preferences, "get_adj_factor_provider", lambda: "old")
    old_forward = minute_adjust.apply_minute_adjustment(minutes, tmp_path).sort("datetime")
    assert old_forward["close"].to_list() == pytest.approx([5.263157894736842, 20.0])
    with upstream.connect(dates, {_SH: {dates[0]: 2, dates[1]: 1}}) as client:
        repo = _route(provider.Provider(client=client), tmp_path, monkeypatch)
        assert minute_adjust.apply_minute_adjustment(minutes, tmp_path).equals(minutes)
        result = kline_sync.sync_adj_factor([_SH], repo, None, _day(dates[-1]), _day(dates[-1]))
        assert kline_sync.sync_adj_factor([_SH], repo, None, _day(dates[-1]), _day(dates[-1])) == (0, [])
    assert result == (1, [_SH])
    selected = adj_factor_store.load_selected_factors(path, "ifind")
    assert selected["ex_factor"].to_list() == [0.5]
    assert all(selected[column].to_list() == [None] for column in kline_sync.ADJ_DETAIL_COLS)
    assert adj_factor_store.load_selected_factors(path, "old").is_empty()
    [backup] = tmp_path.glob(".factor-history/adj_factor/*/all.parquet")
    assert adj_factor_store.load_selected_factors(backup, "old")["dividend"].to_list() == [20.0]
    forward = minute_adjust.apply_minute_adjustment(minutes, tmp_path).sort("datetime")
    assert forward["close"].to_list() == [20.0, 20.0]
    assert forward["amount"].to_list() == [2_000.0, 2_000.0]
    assert forward["volume"].to_list() == [100.0, 100.0]


def test_single_detail_passes_loaded_raw_start_only_to_ifind(upstream, tmp_path, monkeypatch):
    dates = ("2025-06-24", "2025-06-25")
    with upstream.connect(dates, {_SH: {dates[0]: 2, dates[1]: 3}}) as client:
        _route(provider.Provider(client=client), tmp_path, monkeypatch)
        result = kline_sync.fetch_adj_factor_single(_SH, start_time=_day(dates[1]))
    assert result.rows() == [(_SH, _day(dates[-1]), 1.5)]
    monkeypatch.setattr(preferences, "get_adj_factor_provider", lambda: "old")
    monkeypatch.setattr(custom, "provider_has_dataset", lambda *_: True)

    def legacy(symbols, *, start_time, end_time, asset_type):
        assert start_time is None and end_time is None
        return result

    monkeypatch.setattr(custom, "get_provider", lambda _: SimpleNamespace(get_adj_factors=legacy))
    assert kline_sync.fetch_adj_factor_single(_SH, start_time=_day(dates[1])).equals(result)
    monkeypatch.setattr(preferences, "get_adj_factor_provider", lambda: "ifind")
    monkeypatch.setattr(custom, "is_builtin", lambda _: False)
    assert kline_sync.fetch_adj_factor_single(_SH, start_time=_day(dates[1])).equals(result)


@pytest.mark.parametrize("denied", [False, True])
def test_watchlist_bootstrap_uses_loaded_raw_horizon_before_publishing(upstream, tmp_path, monkeypatch, denied):
    dates = ("2025-06-24", "2025-06-25", "2025-06-26")
    anchor, before, after = map(_day, dates)
    raw = pl.DataFrame({
        "symbol": [_SH, _SH], "date": [before, after], "open": [10.0, 8.0], "high": [10.0, 8.0],
        "low": [10.0, 8.0], "close": [10.0, 8.0], "volume": [100.0, 100.0], "amount": [1_000.0, 800.0],
    })
    monkeypatch.setattr(kline_sync, "iter_daily_frames", lambda *args, **kwargs: iter((raw,)))
    repo = KlineRepository(DataStore(tmp_path))

    def alter(endpoint, body, payload):
        if denied and endpoint == "date_sequence":
            return {"errorcode": -4400, "errmsg": "private-quota-detail"}
        return payload

    with upstream.connect(dates, {_SH: dict(zip(dates, (4, 4, 5), strict=True))}, alter=alter) as client:
        _route(provider.Provider(client=client), tmp_path, monkeypatch)
        args = (repo, None, _SH, "stock", anchor - timedelta(days=60), after, preferences.data_source_stamp())
        if denied:
            with pytest.raises(ProviderRequestError):
                daily_bootstrap._ensure_history(*args)
            assert not list(tmp_path.rglob("*.parquet"))
        else:
            result = daily_bootstrap._ensure_history(*args)
            assert result["close"].to_list() == [8.0, 8.0]
            stored = repo.get_backtest_raw_daily([_SH], before, after).sort("date")
            assert stored["raw_close"].to_list() == [10.0, 8.0]
    [request] = [body for endpoint, body, _ in upstream.calls if endpoint == "date_sequence"]
    assert request["startdate"] == anchor.isoformat()


@pytest.mark.parametrize("builtin", [True, False])
@pytest.mark.parametrize("empty", [True, False])
def test_same_name_switch_isolates_store_cache_and_backs_up(tmp_path, monkeypatch, builtin, empty):
    """Changing ifind implementation must not merge old events or hit its warm cache."""
    day = date(2025, 6, 25)
    path = tmp_path / "adj_factor" / "all.parquet"
    path.parent.mkdir()
    old_id = "ifind" if builtin else "ifind:af2-price.v1"
    previous = pl.DataFrame({"symbol": [_SH], "trade_date": [day], "ex_factor": [2.0], "dividend": [7.0]})
    previous.write_parquet(path, metadata={adj_factor_store.PROVIDER_KEY: old_id})
    original = path.read_bytes()
    monkeypatch.setattr(preferences, "get_adj_factor_provider", lambda: "ifind")
    monkeypatch.setattr(custom, "is_builtin", lambda _: not builtin)
    minutes = pl.DataFrame({"symbol": [_SH], "datetime": [datetime(2025, 6, 24, 10)], "close": [10.0]})
    assert minute_adjust.apply_minute_adjustment(minutes, tmp_path)["close"].to_list() == [5.0]
    monkeypatch.setattr(custom, "is_builtin", lambda _: builtin)
    assert adj_factor_store.load_selected_factors(path).is_empty()
    assert minute_adjust.apply_minute_adjustment(minutes, tmp_path).equals(minutes)
    starts = []
    new = pl.DataFrame(schema=_SCHEMA) if empty else pl.DataFrame(
        {"symbol": [_SH], "trade_date": [day + timedelta(days=1)], "ex_factor": [1.25]})

    def fetch(symbols, *, start_time, **kwargs):
        starts.append(start_time)
        return new

    feed = SimpleNamespace(get_adj_factors=fetch)
    monkeypatch.setattr(custom, "provider_has_dataset", lambda *_: True)
    monkeypatch.setattr(custom, "get_provider", lambda _: feed)
    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path), earliest_daily_date=lambda: date(2025, 1, 1))
    assert kline_sync.sync_adj_factor([_SH], repo, None, day, day) == (new.height, [_SH])
    assert starts == [datetime(2025, 1, 1)]
    selected = adj_factor_store.load_selected_factors(path)
    assert selected.height == new.height
    assert selected["dividend"].null_count() == new.height
    [backup] = tmp_path.glob(".factor-history/adj_factor/*/all.parquet")
    assert backup.read_bytes() == original
    assert ":" not in str(backup.relative_to(tmp_path))
    expected = 10.0 if empty else 8.0
    assert minute_adjust.apply_minute_adjustment(minutes, tmp_path)["close"].to_list() == [expected]


def test_paper_external_ifind_is_supported_and_atomic_replacement_is_pinned(tmp_path, monkeypatch):
    from app.strategy import paper

    day = date(2025, 6, 25)
    path = tmp_path / "adj_factor" / "all.parquet"
    path.parent.mkdir()
    frame = pl.DataFrame({"symbol": [_SH], "trade_date": [day], "ex_factor": [1.1]})
    frame.write_parquet(path, metadata={adj_factor_store.PROVIDER_KEY: "ifind"})
    monkeypatch.setattr(preferences, "get_adj_factor_provider", lambda: "ifind")
    monkeypatch.setattr(custom, "is_builtin", lambda _: False)
    assert paper._factor_on(tmp_path, _SH, "stock", day.isoformat()) == 1.1
    read_metadata = pl.read_parquet_metadata

    def replace_after_check(source):
        metadata = read_metadata(source)
        replacement = path.with_suffix(".tmp")
        frame.with_columns(pl.lit(1.25).alias("ex_factor")).write_parquet(
            replacement, metadata={adj_factor_store.PROVIDER_KEY: "ifind:af2-price.v1"})
        replacement.replace(path)
        return metadata

    monkeypatch.setattr(pl, "read_parquet_metadata", replace_after_check)
    assert paper._factor_on(tmp_path, _SH, "stock", day.isoformat()) == 1.1
    assert paper._factor_on(tmp_path, _SH, "stock", day.isoformat()) is None


def test_unavailable_builtin_factor_aborts_bootstrap_before_any_publication(tmp_path, monkeypatch):
    day = date(2025, 6, 25)
    raw = pl.DataFrame({"symbol": [_SH], "date": [day], "open": [10.0], "high": [10.0],
                        "low": [10.0], "close": [10.0], "volume": [100.0], "amount": [1000.0]})
    monkeypatch.setattr(kline_sync, "iter_daily_frames", lambda *a, **k: iter((raw,)))
    monkeypatch.setattr(preferences, "get_adj_factor_provider", lambda: "ifind")
    monkeypatch.setattr(custom, "is_builtin", lambda _: True)
    monkeypatch.setattr(custom, "provider_has_dataset", lambda *_: False)
    repo = KlineRepository(DataStore(tmp_path))
    args = (repo, None, _SH, "stock", day, day, preferences.data_source_stamp())
    with pytest.raises(ProviderRequestError):
        daily_bootstrap._ensure_history(*args)
    assert not list(tmp_path.rglob("*.parquet"))
    monkeypatch.setattr(custom, "provider_has_dataset", lambda *_: True)
    monkeypatch.setattr(custom, "get_provider", lambda _: SimpleNamespace(get_adj_factors=lambda *a, **k: pl.DataFrame()))
    assert daily_bootstrap._ensure_history(*args).height == 1


@pytest.mark.parametrize(("name", "builtin", "symbol", "asset", "strict"), [
    ("ifind", False, _SH, "stock", True), ("old", False, _SH, "stock", True),
    ("", False, _SH, "stock", True), ("ifind", True, "920001.BJ", "stock", True),
    ("ifind", True, "510300.SH", "etf", True), ("ifind", True, "000001.SH", "index", True),
    ("ifind", True, _SH, "stock", False),
])
def test_unavailable_factor_retains_other_uncovered_semantics(monkeypatch, name, builtin, symbol, asset, strict):
    monkeypatch.setattr(preferences, "get_adj_factor_provider", lambda: name)
    monkeypatch.setattr(custom, "is_builtin", lambda _: builtin)
    monkeypatch.setattr(custom, "provider_has_dataset", lambda *_: False)
    assert kline_sync.fetch_adj_factor_single(symbol, asset_type=asset, strict=strict).is_empty()


def test_paper_cannot_read_replacement_after_provenance_check(tmp_path, monkeypatch):
    from app.strategy import paper

    day = date(2025, 6, 25)
    path = tmp_path / "adj_factor" / "all.parquet"
    path.parent.mkdir()
    frame = pl.DataFrame({"symbol": [_SH], "trade_date": [day], "ex_factor": [1.1]})
    frame.write_parquet(path, metadata={adj_factor_store.PROVIDER_KEY: "old"})
    monkeypatch.setattr(preferences, "get_adj_factor_provider", lambda: "old")
    read_metadata = pl.read_parquet_metadata

    def replace_after_check(source):
        metadata = read_metadata(source)
        replacement = path.with_suffix(".tmp")
        frame.with_columns(pl.lit(1.25).alias("ex_factor")).write_parquet(
            replacement, metadata={adj_factor_store.PROVIDER_KEY: "ifind:af2-price.v1"})
        replacement.replace(path)
        return metadata

    monkeypatch.setattr(pl, "read_parquet_metadata", replace_after_check)
    assert paper._factor_on(tmp_path, _SH, "stock", day.isoformat()) == 1.1


def test_live_hfq_panel_ignores_foreign_factors_but_offline_keeps_bound_data(tmp_path, monkeypatch):
    from app.backtest.engine import BacktestEngine

    day = date(2025, 6, 25)
    path = _old_store(tmp_path, day)
    monkeypatch.setattr(preferences, "get_adj_factor_provider", lambda: "ifind")
    monkeypatch.setattr(custom, "is_builtin", lambda _: True)
    panel = pl.DataFrame({"symbol": [_SH, _SH], "date": [day - timedelta(days=1), day], "close": [10.0, 8.0]})
    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path), get_instruments_asset=lambda _: pl.DataFrame())
    engine = BacktestEngine(repo)
    monkeypatch.setattr(engine, "data_generation_await", lambda _: None)
    monkeypatch.setattr(engine, "assert_data_generation", lambda *a: None)
    monkeypatch.setattr(engine, "load_panel", lambda *a, **k: panel)
    monkeypatch.setattr(engine, "_prepare_panel_features", lambda frame, *a, **k: frame)
    plan = SimpleNamespace(base_columns={"symbol", "date", "close"})
    result = engine.load_panel_for_backtest([_SH], day - timedelta(days=1), day, plan, price_basis="hfq")
    assert result["close"].to_list() == [10.0, 8.0]
    assert BackwardAdjustment(tmp_path, "stock").panel(panel)["close"].to_list() == [19.0, 15.2]
    pl.DataFrame({"symbol": [_SH], "trade_date": [day], "ex_factor": [1.25]}).write_parquet(
        path, metadata={adj_factor_store.PROVIDER_KEY: "ifind:af2-price.v1"})
    result = engine.load_panel_for_backtest([_SH], day - timedelta(days=1), day, plan, price_basis="hfq")
    assert result["close"].to_list() == [12.5, 10.0]


def test_chart_history_version_changes_for_same_name_implementation(tmp_path, monkeypatch):
    repo = KlineRepository(DataStore(tmp_path))
    day = date(2025, 6, 25)
    monkeypatch.setattr(preferences, "get_adj_factor_provider", lambda: "ifind")
    monkeypatch.setattr(custom, "is_builtin", lambda _: False)
    external = repo.chart_history_version("1m", "stock", _SH, day, day)
    monkeypatch.setattr(custom, "is_builtin", lambda _: True)
    assert repo.chart_history_version("1m", "stock", _SH, day, day) != external
