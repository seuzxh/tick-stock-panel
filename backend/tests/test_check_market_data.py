"""Behavioral tests for the read-only market-data checker."""

from __future__ import annotations

import importlib.util
import json
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
import polars as pl
import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check_market_data.py"


@pytest.fixture
def checker():
    spec = importlib.util.spec_from_file_location("check_market_data_test", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def api_payload(path: str) -> dict:
    if path == "/health":
        return {"status": "ok", "version": "0.4.3", "mode": "api_key"}
    if path == "/api/settings/data-sources":
        return {
            "builtin": [],
            "plugins": [
                {
                    "name": "gxquotes",
                    "datasets": [
                        "daily",
                        "minute",
                        "realtime",
                        "full_minute",
                        "depth5",
                        "trade_detail",
                    ],
                }
            ],
            "custom": [],
            "errors": [],
            "config_dir": "/must/not/appear",
        }
    if path == "/api/settings/capability-matrix":
        return {
            "capabilities": [
                {"id": name, "effective": "gxquotes", "usable": True}
                for name in ("daily", "minute", "realtime", "full_minute", "depth5", "trade_detail", "instruments")
            ]
        }
    if path == "/api/data/status":
        return {
            "daily": {"rows": 100, "latest_date": "2026-11-30"},
            "minute": {"rows": 240, "latest_date": "2026-11-30"},
            "indicators_ready": True,
            "checked_at": "2026-11-30T08:00:00Z",
        }
    if path == "/api/settings/minute-refresh/status":
        return {"available": True, "running": True, "healthy": True, "last_error": None}
    if path == "/api/kline/daily":
        return {
            "symbol": "600519.SH",
            "rows": [{"date": "2026-11-30", "close": 1465.5}],
            "quote_freshness": {"state": "live", "age_ms": 1000},
        }
    if path == "/api/kline/minute-range":
        return {
            "symbol": "600519.SH",
            "source": "local",
            "sessions": [
                {
                    "date": "2026-11-30",
                    "partial": False,
                    "rows": [{"datetime": "2026-11-30T15:00:00", "close": 1465.5}],
                }
            ],
        }
    if path == "/api/intraday/trade-details":
        return {
            "provider": "gxquotes",
            "kind": "l1_aggregated",
            "symbol": "600519.SH",
            "count": 1,
            "rows": [
                {
                    "symbol": "600519.SH",
                    "sequence": 42,
                    "timestamp": 1_796_007_600_000,
                    "price": 1_465.5,
                    "volume_shares": 100,
                    "cumulative_volume_shares": 10_000,
                    "trade_count": 1,
                    "sign": 0,
                }
            ],
        }
    raise AssertionError(f"unexpected request path: {path}")


def client_for(handler):
    return httpx.Client(
        base_url="http://service.invalid",
        transport=httpx.MockTransport(handler),
        timeout=1,
    )


@pytest.mark.parametrize(
    ("status", "strict", "exit_code"),
    [
        ("pass", False, 0),
        ("warn", False, 0),
        ("warn", True, 1),
        ("fail", False, 1),
        ("error", False, 2),
    ],
)
def test_report_exit_code_tracks_worst_result(checker, status, strict, exit_code):
    report = checker.build_report(
        [checker.CheckResult("example", status, "example message")],
        mode="api",
        strict=strict,
    )

    assert report["exit_code"] == exit_code
    assert report["summary"][status] == 1
    assert report["ok"] is (exit_code == 0)


def test_api_checks_accept_healthy_runtime_and_redact_config_path(checker):
    with client_for(
        lambda request: httpx.Response(200, json=api_payload(request.url.path))
    ) as client:
        checks = checker.run_api_checks(client, ["600519.SH"], "gxquotes")

    assert checks
    assert {row.status for row in checks} == {"pass"}
    serialized = json.dumps([row.as_dict() for row in checks], ensure_ascii=False)
    assert "service.invalid" not in serialized
    assert "/must/not/appear" not in serialized


@pytest.mark.parametrize("change", ["ok", "missing_catalog", "unexpected_factor", "wrong_default", "legacy", "no_migration"])
def test_default_profile_audit(checker, change, tmp_path, monkeypatch):
    from app.api.settings import get_capability_matrix
    from app.config import settings
    from app.data_providers import capabilities, custom
    from app.services import preferences, provider_routing

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    preferences._invalidate_cache()
    provider_routing.initialize_routes(tmp_path)
    plugins = [
        dict(name=name, datasets=[c["id"] for c in capabilities.CAPABILITY_REGISTRY if c["default"] == name],
             available=True)
        for name in ("gxquotes", "akshare", "baostock")
    ]
    monkeypatch.setattr(custom, "list_plugins", lambda: plugins)
    monkeypatch.setattr(custom, "list_sources", lambda: [])
    matrix = get_capability_matrix()
    preferences._invalidate_cache()
    assert matrix["migration"]["pending"] is False

    def handler(request):
        payload = api_payload(request.url.path)
        if request.url.path.endswith("capability-matrix"):
            payload = matrix
            rows = payload["capabilities"]
            if change == "missing_catalog":
                rows.remove(next(row for row in rows if row["id"] == "instruments"))
            if change == "wrong_default":
                rows[0]["default"] = "tickflow"
            if change == "legacy":
                payload["migration"]["pending"] = True
            if change == "no_migration":
                payload.pop("migration")
            if change == "unexpected_factor":
                next(row for row in rows if row["id"] == "adj_factor")["effective"] = "tickflow"
        return httpx.Response(200, json=payload)

    with client_for(handler) as client:
        checks = checker.run_api_checks(client, [], "gxquotes", expect_defaults=True)
    route = next(r for r in checks if r.id == "api.routes")
    assert route.status == ("pass" if change == "ok" else "fail")


def test_api_checks_fail_when_expected_provider_is_not_effective(checker):
    def handler(request):
        payload = api_payload(request.url.path)
        if request.url.path == "/api/settings/capability-matrix":
            payload["capabilities"][0]["effective"] = "tickflow"
        return httpx.Response(200, json=payload)

    with client_for(handler) as client:
        checks = checker.run_api_checks(client, ["600519.SH"], "gxquotes")

    route = next(row for row in checks if row.id == "api.routes")
    assert route.status == "fail"
    assert route.details["mismatches"] == ["daily"]


def test_api_checks_cover_depth_and_bounded_trade_detail_sample(checker):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json=api_payload(request.url.path))

    with client_for(handler) as client:
        checks = checker.run_api_checks(client, ["600519.SH"], "gxquotes")

    route = next(row for row in checks if row.id == "api.routes")
    assert route.details["effective"]["depth5"] == "gxquotes"
    assert route.details["effective"]["trade_detail"] == "gxquotes"
    detail = next(row for row in checks if row.id == "api.trade_detail.600519.SH")
    assert detail.status == "pass"
    detail_request = next(
        request for request in requests if request.url.path == "/api/intraday/trade-details"
    )
    assert detail_request.url.params["symbol"] == "600519.SH"
    assert detail_request.url.params["count"] == "20"
    daily_request = next(
        request for request in requests if request.url.path == "/api/kline/daily"
    )
    assert daily_request.url.params["allow_bootstrap"] == "false"


def test_api_checks_reject_misattributed_trade_detail_rows(checker):
    def handler(request):
        payload = api_payload(request.url.path)
        if request.url.path == "/api/intraday/trade-details":
            payload["rows"][0]["symbol"] = "000001.SZ"
        return httpx.Response(200, json=payload)

    with client_for(handler) as client:
        checks = checker.run_api_checks(client, ["600519.SH"], "gxquotes")

    detail = next(row for row in checks if row.id == "api.trade_detail.600519.SH")
    assert detail.status == "error"


def test_api_checks_reject_trade_detail_from_unexpected_provider(checker):
    def handler(request):
        payload = api_payload(request.url.path)
        if request.url.path == "/api/intraday/trade-details":
            payload["provider"] = "another-source"
        return httpx.Response(200, json=payload)

    with client_for(handler) as client:
        checks = checker.run_api_checks(client, ["600519.SH"], "gxquotes")

    detail = next(row for row in checks if row.id == "api.trade_detail.600519.SH")
    assert detail.status == "fail"


def test_api_checks_reject_malformed_success_payload(checker):
    def handler(request):
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "unexpected"})
        return httpx.Response(200, json=api_payload(request.url.path))

    with client_for(handler) as client:
        checks = checker.run_api_checks(client, ["600519.SH"], "gxquotes")

    health = next(row for row in checks if row.id == "api.health")
    assert health.status == "error"
    assert "payload" in health.message.lower()


def test_api_transport_error_does_not_leak_url(checker):
    def handler(request):
        raise httpx.ConnectError(
            "failed http://secret.example/private?token=abc",
            request=request,
        )

    with client_for(handler) as client:
        checks = checker.run_api_checks(client, ["600519.SH"], "gxquotes")

    assert checks
    assert {row.status for row in checks} == {"error"}
    serialized = json.dumps([row.as_dict() for row in checks])
    assert "secret.example" not in serialized
    assert "token" not in serialized


def test_api_mode_without_url_returns_configuration_error(checker, monkeypatch, capsys):
    monkeypatch.delenv("TSP_API_BASE_URL", raising=False)

    exit_code = checker.main(["--mode", "api"])

    report = json.loads(capsys.readouterr().out)
    assert exit_code == 2
    assert report["summary"]["error"] == 1
    assert report["checks"][0]["id"] == "config.api_base_url"


def minute_rows(day: date, count: int = 240) -> list[dict]:
    stamps = [
        datetime.combine(day, datetime.min.time()).replace(hour=9, minute=31) + timedelta(minutes=i)
        for i in range(120)
    ] + [
        datetime.combine(day, datetime.min.time()).replace(hour=13, minute=1) + timedelta(minutes=i)
        for i in range(120)
    ]
    return [
        {
            "symbol": "600519.SH",
            "datetime": stamp,
            "open": 10.0,
            "high": 10.2,
            "low": 9.9,
            "close": 10.1,
            "volume": 100.0,
            "amount": 1010.0,
        }
        for stamp in stamps[:count]
    ]


def write_partition(root: Path, folder: str, partition: date, rows: list[dict]) -> None:
    target = root / folder / f"date={partition.isoformat()}"
    target.mkdir(parents=True, exist_ok=True)
    pl.DataFrame(rows).write_parquet(target / "part.parquet")


def check_by_id(checks, check_id):
    return next(row for row in checks if row.id == check_id)


def test_storage_checks_accept_valid_daily_and_complete_historical_minutes(checker, tmp_path):
    day = date(2026, 11, 27)
    write_partition(
        tmp_path,
        "kline_daily",
        day,
        [
            {
                "symbol": "600519.SH",
                "date": day,
                "open": 10.0,
                "high": 10.2,
                "low": 9.9,
                "close": 10.1,
                "volume": 100.0,
                "amount": 1010.0,
            }
        ],
    )
    write_partition(tmp_path, "kline_minute", day, minute_rows(day))

    checks = checker.run_storage_checks(tmp_path, ["600519.SH"], date(2026, 11, 30))

    for suffix in ("coverage", "duplicates", "ohlc", "partitions"):
        assert check_by_id(checks, f"storage.daily_stock.{suffix}").status == "pass"
        assert check_by_id(checks, f"storage.minute_stock.{suffix}").status == "pass"
    complete = check_by_id(checks, "storage.minute_stock.completeness")
    assert complete.status == "pass"
    assert complete.details["checked_sessions"] == 1
    assert complete.details["incomplete_sessions"] == 0


def test_storage_checks_find_duplicate_bad_ohlc_and_partition_mismatch(checker, tmp_path):
    row_day = date(2026, 11, 27)
    partition_day = date(2026, 11, 28)
    bad = {
        "symbol": "600519.SH",
        "date": row_day,
        "open": 11.0,
        "high": 10.0,
        "low": 9.0,
        "close": 10.5,
        "volume": -1.0,
        "amount": 100.0,
    }
    write_partition(tmp_path, "kline_daily", partition_day, [bad, bad])

    checks = checker.run_storage_checks(tmp_path, ["600519.SH"], date(2026, 11, 30))

    assert check_by_id(checks, "storage.daily_stock.duplicates").status == "fail"
    assert check_by_id(checks, "storage.daily_stock.ohlc").status == "fail"
    assert check_by_id(checks, "storage.daily_stock.partitions").status == "fail"


def test_storage_checks_fail_when_daily_or_minute_business_keys_are_null(checker, tmp_path):
    day = date(2026, 11, 27)
    valid_daily = {
        "symbol": "600519.SH",
        "date": day,
        "open": 10.0,
        "high": 10.2,
        "low": 9.9,
        "close": 10.1,
        "volume": 100.0,
        "amount": 1010.0,
    }
    invalid_daily = {**valid_daily, "symbol": None, "date": None}
    write_partition(tmp_path, "kline_daily", day, [valid_daily, invalid_daily])

    valid_minute = minute_rows(day, count=1)[0]
    invalid_minute = {**valid_minute, "symbol": None, "datetime": None}
    write_partition(tmp_path, "kline_minute", day, [valid_minute, invalid_minute])

    checks = checker.run_storage_checks(tmp_path, ["600519.SH"], date(2026, 11, 30))

    daily_keys = check_by_id(checks, "storage.daily_stock.business_keys")
    minute_keys = check_by_id(checks, "storage.minute_stock.business_keys")
    assert daily_keys.status == "fail"
    assert daily_keys.details["invalid_rows"] == 1
    assert minute_keys.status == "fail"
    assert minute_keys.details["invalid_rows"] == 1


def test_storage_checks_warn_for_incomplete_past_session(checker, tmp_path):
    day = date(2026, 11, 27)
    write_partition(tmp_path, "kline_minute", day, minute_rows(day, count=239))

    checks = checker.run_storage_checks(tmp_path, ["600519.SH"], date(2026, 11, 30))

    complete = check_by_id(checks, "storage.minute_stock.completeness")
    assert complete.status == "warn"
    assert complete.details["incomplete_sessions"] == 1


def test_storage_checks_ignore_partial_current_day_for_completeness(checker, tmp_path):
    today = date(2026, 11, 30)
    write_partition(tmp_path, "kline_minute", today, minute_rows(today, count=15))

    checks = checker.run_storage_checks(tmp_path, ["600519.SH"], today)

    complete = check_by_id(checks, "storage.minute_stock.completeness")
    assert complete.status == "pass"
    assert complete.details["checked_sessions"] == 0
    assert complete.details["skipped_current_sessions"] == 1


def test_storage_checks_warn_for_missing_datasets_without_error(checker, tmp_path):
    checks = checker.run_storage_checks(tmp_path, ["600519.SH"], date(2026, 11, 30))

    assert checks
    assert {row.status for row in checks} == {"warn"}
    assert all(row.id.endswith(".present") for row in checks)


def test_storage_checks_error_for_present_dataset_with_missing_columns(checker, tmp_path):
    day = date(2026, 11, 27)
    write_partition(
        tmp_path,
        "kline_daily",
        day,
        [{"symbol": "600519.SH", "date": day, "close": 10.0}],
    )

    checks = checker.run_storage_checks(tmp_path, ["600519.SH"], date(2026, 11, 30))

    schema = check_by_id(checks, "storage.daily_stock.schema")
    assert schema.status == "error"
    assert set(schema.details["missing_columns"]) == {
        "open",
        "high",
        "low",
        "volume",
    }
