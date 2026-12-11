"""Offline reference data contracts and isolated share reconciliation."""

from datetime import date
from types import SimpleNamespace

import polars as pl
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import settings
from app.data_providers import custom
from app.data_providers.base import ProviderRequestError
from app.plugins.baostock import reference
from app.plugins.baostock.provider import Provider
from app.services import financial_versions as versions

DAY = date(2026, 12, 4)
SHARES = {
    "code": "sh.600519", "statDate": "2024-12-31", "pubDate": "2025-04-03",
    "totalShare": "1256197800.0000", "liqaShare": "1256197800.00",
}


def test_missing_calendar_is_unknown(monkeypatch):
    monkeypatch.setattr(reference, "query", lambda *a, **kw: [])
    assert reference.trading_day_on(DAY) is None


def test_calendar_holiday(monkeypatch):
    monkeypatch.setattr(reference, "query", lambda *a, **kw: [
        {"calendar_date": "2026-10-01", "is_trading_day": "0"}])
    assert reference.trading_day_on(date(2026, 10, 1)) is False


@pytest.mark.parametrize(("flags", "expected"), [
    (["1"], True), (["0", "1"], None), (["0", ""], None), (["2"], None), ([], None),
])
def test_calendar_requires_matching_day_and_unambiguous_flag(monkeypatch, flags, expected):
    def query(method, **kw):
        assert method == "query_trade_dates"
        assert kw["start_date"] == kw["end_date"] == "2026-12-04"
        return [{"calendar_date": "2026-12-05", "is_trading_day": "0"}] + [
            {"calendar_date": DAY.isoformat(), "is_trading_day": flag} for flag in flags
        ]

    monkeypatch.setattr(reference, "query", query)
    assert Provider().trading_day_on(DAY) is expected


@pytest.mark.parametrize("exc", [TimeoutError(), ProviderRequestError("unavailable")])
def test_calendar_timeout_is_unknown(monkeypatch, exc):
    def fail(*args, **kwargs):
        raise exc

    monkeypatch.setattr(reference, "query", fail)
    assert reference.trading_day_on(DAY) is None


@pytest.mark.parametrize(("pool", "method"), [
    ("CSI300", "query_hs300_stocks"), ("CSI500", "query_zz500_stocks"), ("SSE50", "query_sz50_stocks"),
])
def test_constituents_require_dated_stock_identity(monkeypatch, pool, method):
    def query(name, **kw):
        assert name == method
        assert kw["date"] == "2026-12-04"
        return [{"updateDate": "2026-11-30", "code": "sh.600519"}] * 2

    monkeypatch.setattr(reference, "query", query)
    assert reference.constituents(pool, DAY) == ["600519.SH"]


@pytest.mark.parametrize(("stamp", "code"), [
    ("2026-12-05", "sh.600519"), ("2026-12-03", "sh.600519"), ("", "sh.600519"),
    ("2026-12-04", "sh.000001"), ("2026-12-04", "600519.SH"),
])
def test_bad_member_never_publishes_partial_pool(monkeypatch, stamp, code):
    monkeypatch.setattr(reference, "query", lambda *a, **kw: [
        {"updateDate": "2026-11-30", "code": "sz.000001"}, {"updateDate": stamp, "code": code},
    ])
    assert reference.constituents("CSI300", DAY) == []


def test_pool_caches_only_verified_snapshot(tmp_path, monkeypatch):
    from app.services import market_pools

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(market_pools, "cn_today", lambda: DAY)
    responses = iter([[], [{"updateDate": "2026-11-30", "code": "sz.000001"}]])
    monkeypatch.setattr(reference, "query", lambda *a, **kw: next(responses))
    assert market_pools.get_pool("CSI500") == []
    assert market_pools.get_pool("CSI500") == ["000001.SZ"]
    assert market_pools.get_pool("CSI500") == ["000001.SZ"]


@pytest.mark.parametrize("field,value", [
    ("statDate", "2024-09-30"), ("pubDate", ""), ("pubDate", "2024-10-01"),
    ("code", "sz.000001"), ("totalShare", "NaN"), ("liqaShare", "1256197800.10"),
    ("liqaShare", "1256197801"),
])
def test_quarter_rejects_mismatched_or_invalid_evidence(monkeypatch, field, value):
    monkeypatch.setattr(reference, "query", lambda *a, **kw: [{**SHARES, field: value}])
    assert reference.quarter_shares("600519.SH", 2024, 4) == {}


@pytest.mark.parametrize(("local", "expected"), [
    ({}, "incomparable"), ({"float_shares": 1256197799}, "incomparable"),
    ({"announce_date": date(2025, 4, 2)}, "incomparable"),
    ({"disclosure_type": "quarterly_report", "total_shares": 1256197801}, "conflict"),
    ({"period_end": date(2024, 9, 30)}, "missing"),
])
def test_explicit_share_check_preserves_both_sources(tmp_path, monkeypatch, local, expected):
    from app.api import financials

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(custom, "get_provider", lambda name: Provider())
    calls = []

    def query(method, **kw):
        calls.append((method, kw["code"], kw["year"], kw["quarter"]))
        return [SHARES]

    monkeypatch.setattr(reference, "query", query)
    row = {"symbol": "600519.SH", "asset_type": "stock", "period_end": date(2024, 12, 31),
           "announce_date": date(2025, 4, 3), "total_shares": 1256197800, "float_shares": 1256197800, **local}
    versions.publish_versions(tmp_path, "shares", "akshare", pl.DataFrame([row]))
    original = versions.load_versions(tmp_path, "shares")
    app = FastAPI()
    app.include_router(financials.router)
    app.state.repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    client = TestClient(app)
    assert client.get("/api/financials/shares").json()["data"][0]["float_shares"] == row["float_shares"]
    assert calls == []
    response = client.post("/api/financials/shares/check", json={"symbol": "600519.SH", "year": 2024, "quarter": 4})
    assert response.status_code == 200
    assert calls == [("query_profit_data", "sh.600519", 2024, 4)]
    assert response.json()["status"] == expected
    assert versions.load_versions(tmp_path, "shares").equals(original)
    check = versions.load_versions(tmp_path / "reference_checks", "shares").row(0, named=True)
    assert check["status"] == expected
    assert check["total_shares"] == check["float_shares"] == 1256197800
    assert check["akshare_float_shares"] == (None if expected == "missing" else row["float_shares"])
    assert check["announce_date"] == date(2025, 4, 3)


def test_share_check_api_unknown_unavailable_and_invalid(tmp_path, monkeypatch):
    from app.api import financials

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    app = FastAPI()
    app.include_router(financials.router)
    app.state.repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    client = TestClient(app)
    url = "/api/financials/shares/check"
    params = {"symbol": "600519.SH", "year": 2024, "quarter": 4}
    monkeypatch.setattr(custom, "get_provider", lambda name: Provider())
    monkeypatch.setattr(reference, "query", lambda *a, **kw: [])
    assert client.post(url, json=params).json()["status"] == "missing"
    assert client.post(url, json={**params, "quarter": 5}).status_code == 422
    assert client.post(url, json={**params, "symbol": "000001.SH"}).status_code == 422

    def unavailable(name):
        raise ValueError("missing plugin")

    monkeypatch.setattr(custom, "get_provider", unavailable)
    assert client.post(url, json=params).status_code == 503
    assert not (tmp_path / "financials").exists()


def test_verification_does_not_inherit_previous_fields(tmp_path):
    for status, count in [("matched", 200), ("missing", None)]:
        item = pl.DataFrame([{"symbol": "600519.SH", "period_end": date(2024, 12, 31),
                              "status": status, "akshare_float_shares": count}])
        versions.publish_versions(tmp_path, "shares", "baostock", item, whole_rows=True)
    latest = pl.read_parquet(tmp_path / "financials/shares/part.parquet")
    assert latest["status"].item() == "missing"
    assert latest["akshare_float_shares"].item() is None


@pytest.mark.parametrize(("reason", "listed", "expected"), [
    ("定期报告", "125619.78", "matched"),
    ("定期报告", "125619.77", "conflict"),
    ("解除限售", "125619.78", "incomparable"),
    ("定期报告", "125619.76", "incomparable"),
])
def test_share_scope_from_provider_through_publisher(tmp_path, monkeypatch, reason, listed, expected):
    from app.plugins.akshare import provider as ak
    from app.plugins.akshare.financials import normalize
    from app.services.share_checks import check_quarter_shares

    mixed = listed == "125619.76"
    row = normalize("shares", "600519.SH", {
        "变动日期": "2024-12-31", "公告日期": "2025-04-03", "总股本": "125619.78",
        "人民币普通股": listed, "已流通股份": "125619.78" if mixed else listed,
        "变动原因": reason, "变动原因编码": "015019" if reason == "定期报告" else "",
    })
    monkeypatch.setattr(ak, "run_isolated", lambda *a, **kw: [row])
    frame = ak.Provider().get_financials("shares", ["600519.SH"], latest_only=False)
    versions.publish_versions(tmp_path, "shares", "akshare", frame)
    if reason == "定期报告":
        # A later, non-filing announcement on the same effective date must not
        # hide the periodic filing when selecting comparable evidence.
        changed = frame.with_columns(disclosure_type=pl.lit("capital_change"),
                                     announce_date=pl.lit(date(2025, 4, 6)))
        versions.publish_versions(tmp_path, "shares", "akshare", changed)
    monkeypatch.setattr(custom, "get_provider", lambda name: Provider())
    monkeypatch.setattr(reference, "query", lambda *a, **kw: [SHARES])
    assert check_quarter_shares(tmp_path, "600519.SH", 2024, 4)["status"] == expected


def test_calendar_range_reads_one_request_and_requires_complete_coverage(monkeypatch):
    calls = []
    start, end = date(2026, 9, 24), date(2026, 9, 25)
    rows = [
        {"calendar_date": start.isoformat(), "is_trading_day": "1"},
        {"calendar_date": end.isoformat(), "is_trading_day": "0"},
    ]

    def query(method, **kwargs):
        calls.append(method)
        assert kwargs["start_date"] == start.isoformat() and kwargs["end_date"] == end.isoformat()
        return rows

    monkeypatch.setattr(reference, "query", query)
    assert Provider().trading_days(start, end) == {start}
    assert calls == ["query_trade_dates"]
    rows.pop()
    assert Provider().trading_days(start, end) is None
