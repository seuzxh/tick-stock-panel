# ruff: noqa: F401, F811
from datetime import date

import httpx
import polars as pl
import pytest
from test_ifind_financial import SH, income_report, mock_http, response

from app.data_providers import registry
from app.data_providers.runtime import CapabilitySet
from app.plugins.ifind import provider
from app.services import financial_sync as sync
from app.services import preferences
from app.services.financial_versions import legacy_metrics, load_versions

VALUATION_DAY = date(2026, 12, 10)
METRICS = {
    "ths_roe_wgt_stock": ("roe", 16.75),
    "ths_net_interest_of_ta_stock": ("roa", 3.25),
    "ths_gross_selling_rate_stock": ("gross_margin", 89.5552),
    "ths_net_sales_rate_stock": ("net_margin", 52.2734),
    "ths_asset_liab_ratio_stock": ("debt_to_asset_ratio", 19.0448),
    "ths_or_yoy_stock": ("revenue_yoy", 15.712),
    "ths_np_atsopc_yoy_stock": ("net_income_yoy", 15.38),
    "ths_ncf_from_oa_to_revenue_stock": ("operating_cash_to_revenue", 54.1042),
    "ths_inventory_turnover_stock": ("inventory_turnover", 0.2737),
}
CLOSE = "ths_close_price_stock"
PB = "ths_pb_mrq_stock"


def metric_group(symbol):
    return {"thscode": symbol, "table": {code: [value] for code, (_, value) in METRICS.items()}}


def valuation_group(symbol, close=100.0, pb=5.0):
    return {"thscode": symbol, "table": {CLOSE: [close], PB: [pb]}}


def use_valuation_calendar(monkeypatch):
    monkeypatch.setattr(
        provider.Provider, "trading_days",
        lambda self, start, end: {VALUATION_DAY} if start <= VALUATION_DAY <= end else set(),
    )


def test_latest_metrics_use_income_period_and_same_day_price_pb(mock_http, monkeypatch):
    use_valuation_calendar(monkeypatch)

    def respond(_request, symbols, period):
        first = _request_body_indicator(_request)
        if first == "ths_revenue_stock":
            return response(income_report(SH, period))
        if first == "ths_roe_wgt_stock":
            return response(metric_group(SH))
        return response(valuation_group(SH))

    with mock_http.connect(respond) as client:
        frame = provider.Provider(client=client).get_financials("metrics", [SH])

    row = frame.row(0, named=True)
    assert row["symbol"] == SH
    assert row["period_end"] == "2026-09-30"
    assert row["announce_date"] == "2026-10-01"
    assert row["eps_basic"] == 68.64
    assert row["bps"] == 20.0
    assert row["bps_valuation_date"] == "2026-12-10"
    for _, (field, value) in METRICS.items():
        assert row[field] == value
    requests = [body["indipara"] for body in mock_http.calls]
    metric_params = {
        item["indicator"]: item["indiparams"]
        for indicators in requests if indicators[0]["indicator"] == "ths_roe_wgt_stock"
        for item in indicators
    }
    assert metric_params["ths_roe_wgt_stock"] == ["20260930", "1"]
    assert metric_params["ths_net_interest_of_ta_stock"] == ["20260930"]
    valuation = next(body for body in mock_http.calls if body["indipara"][0]["indicator"] == CLOSE)
    assert valuation["indipara"] == [
        {"indicator": CLOSE, "indiparams": ["20261210", "0", "20261210"]},
        {"indicator": PB, "indiparams": ["20261210"]},
    ]


@pytest.mark.parametrize(("close", "pb", "expected"), [
    (100.0, 0.0, None),
    (0.0, 5.0, None),
    (None, 5.0, None),
    (100.0, None, None),
    ("bad", 5.0, None),
    (100.0, -2.0, -50.0),
])
def test_bps_failures_are_null_without_replacing_report_metrics(
    mock_http, monkeypatch, close, pb, expected,
):
    use_valuation_calendar(monkeypatch)

    def respond(request, symbols, period):
        first = _request_body_indicator(request)
        if first == "ths_revenue_stock":
            return response(income_report(SH, period))
        if first == "ths_roe_wgt_stock":
            return response(metric_group(SH))
        return response(valuation_group(SH, close=close, pb=pb))

    with mock_http.connect(respond) as client:
        frame = provider.Provider(client=client).get_financials("metrics", [SH])

    row = frame.row(0, named=True)
    assert row["bps"] == expected
    assert row["roe"] == 16.75
    assert row["eps_basic"] == 68.64


def _request_body_indicator(request):
    import json

    return json.loads(request.content)["indipara"][0]["indicator"]


def test_metrics_publish_through_existing_versions(mock_http, monkeypatch, tmp_path):
    use_valuation_calendar(monkeypatch)

    def respond(request, symbols, period):
        first = _request_body_indicator(request)
        if first == "ths_revenue_stock":
            return response(income_report(SH, period))
        if first == "ths_roe_wgt_stock":
            return response(metric_group(SH))
        return response(valuation_group(SH))

    catalog = tmp_path / "instruments" / "instruments.parquet"
    catalog.parent.mkdir()
    pl.DataFrame({"symbol": [SH]}).write_parquet(catalog)
    with mock_http.connect(respond) as client:
        adapter = provider.Provider(client=client)
        monkeypatch.setattr(registry, "require_provider", lambda _: adapter)
        monkeypatch.setattr(preferences, "get_financial_provider", lambda: adapter.name)
        assert sync.sync_metrics(tmp_path, CapabilitySet()) == 1

    evidence = load_versions(tmp_path, "metrics")
    assert evidence.height == 1
    row = legacy_metrics(evidence).row(0, named=True)
    assert row["period_end"] == "2026-09-30"
    assert row["roe"] == 16.75
    assert row["bps"] == 20.0
    assert row["source"] == "ifind"
    assert row["observed_at"] is not None


def test_permission_rejection_stops_all_outer_batches(mock_http, monkeypatch, tmp_path):
    symbols = [f"600{index:03d}.SH" for index in range(101)]
    catalog = tmp_path / "instruments" / "instruments.parquet"
    catalog.parent.mkdir()
    pl.DataFrame({"symbol": symbols}).write_parquet(catalog)

    def respond(_request, _symbols, _period):
        return httpx.Response(403, json={"errorcode": 0})

    with mock_http.connect(respond) as client:
        adapter = provider.Provider(client=client)
        monkeypatch.setattr(registry, "require_provider", lambda _: adapter)
        monkeypatch.setattr(preferences, "get_financial_provider", lambda: adapter.name)
        assert sync.sync_income(tmp_path, CapabilitySet()) == 0

    assert len(mock_http.calls) == 1
    assert sync.table_coverage(tmp_path, "income")["state"] == "failed"


def test_second_batch_refusal_stops_all_tables_and_preserves_snapshot(mock_http, monkeypatch, tmp_path):
    symbols = [f"600{index:03d}.SH" for index in range(101)]
    catalog = tmp_path / "instruments" / "instruments.parquet"
    catalog.parent.mkdir()
    pl.DataFrame({"symbol": symbols}).write_parquet(catalog)
    previous = tmp_path / "financials/metrics/part.parquet"
    previous.parent.mkdir(parents=True)
    pl.DataFrame({"symbol": ["000001.SZ"], "period_end": ["2024-12-31"], "bps": [2.0]}).write_parquet(previous)
    original = previous.read_bytes()

    def respond(request, batch, period):
        if len(mock_http.calls) == 1:
            return response(*(income_report(symbol, period) for symbol in batch))
        return {"errorcode": -4400}

    with mock_http.connect(respond) as client:
        adapter = provider.Provider(client=client)
        monkeypatch.setattr(registry, "require_provider", lambda _: adapter)
        monkeypatch.setattr(preferences, "get_financial_provider", lambda: adapter.name)
        assert sync.sync_all(tmp_path, CapabilitySet()) == {}
    assert len(mock_http.calls) == 2
    assert previous.read_bytes() == original
    assert sync.table_coverage(tmp_path, "metrics")["state"] == "failed"
