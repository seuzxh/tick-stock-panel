#!/usr/bin/env python3
"""Read-only runtime and Parquet checks for Tick Stock Panel market data."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

import httpx
import polars as pl

Status = Literal["pass", "warn", "fail", "error", "skip"]
ROUTED_CAPABILITIES = (
    "instruments",
    "daily",
    "minute",
    "realtime",
    "full_minute",
    "depth5",
    "trade_detail",
)
DATASETS = (
    ("daily_stock", "kline_daily", "daily"),
    ("daily_index", "kline_index_daily", "daily"),
    ("daily_etf", "kline_etf_daily", "daily"),
    ("minute_stock", "kline_minute", "minute"),
    ("minute_etf", "kline_etf_minute", "minute"),
)
REQUIRED_VALUE_COLUMNS = ("open", "high", "low", "close", "volume")


class CheckResult:
    def __init__(
        self,
        check_id: str,
        status: Status,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.id = check_id
        self.status = status
        self.message = message
        self.details = details or {}

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "id": self.id,
            "status": self.status,
            "message": self.message,
        }
        if self.details:
            result["details"] = self.details
        return result


class PayloadError(ValueError):
    pass


def build_report(
    checks: list[CheckResult],
    mode: str,
    strict: bool,
) -> dict[str, Any]:
    counts = Counter(row.status for row in checks)
    summary = {
        name: counts.get(name, 0) for name in ("pass", "warn", "fail", "error", "skip")
    }
    if summary["error"]:
        exit_code = 2
    elif summary["fail"] or (strict and summary["warn"]):
        exit_code = 1
    else:
        exit_code = 0
    return {
        "checked_at": datetime.now(UTC).isoformat(),
        "mode": mode,
        "strict": strict,
        "ok": exit_code == 0,
        "exit_code": exit_code,
        "summary": summary,
        "checks": [row.as_dict() for row in checks],
    }


def _get_object(client: httpx.Client, path: str, **params: Any) -> dict[str, Any]:
    response = client.get(path, params=params or None)
    response.raise_for_status()
    try:
        payload = response.json()
    except (json.JSONDecodeError, ValueError) as exc:
        raise PayloadError("Malformed API payload") from exc
    if not isinstance(payload, dict):
        raise PayloadError("Malformed API payload")
    return payload


def _api_check(
    check_id: str,
    client: httpx.Client,
    path: str,
    evaluate,
    **params: Any,
) -> CheckResult:
    try:
        payload = _get_object(client, path, **params)
        return evaluate(payload)
    except PayloadError:
        return CheckResult(check_id, "error", "Malformed API payload")
    except (httpx.HTTPError, OSError):
        return CheckResult(check_id, "error", "HTTP request failed")
    except (KeyError, TypeError, ValueError):
        return CheckResult(check_id, "error", "Malformed API payload")


def run_api_checks(
    client: httpx.Client,
    symbols: list[str],
    expected_provider: str | None = None,
    *,
    expect_defaults: bool = False,
) -> list[CheckResult]:
    if expect_defaults:
        expected_provider = "gxquotes"
    checks: list[CheckResult] = []

    def health(payload: dict[str, Any]) -> CheckResult:
        if payload.get("status") != "ok":
            return CheckResult("api.health", "error", "Malformed API payload")
        return CheckResult(
            "api.health",
            "pass",
            "Service health endpoint is ready",
            {"version": payload.get("version"), "mode": payload.get("mode")},
        )

    checks.append(_api_check("api.health", client, "/health", health))

    def sources(payload: dict[str, Any]) -> CheckResult:
        errors = payload.get("errors")
        plugins = payload.get("plugins")
        custom = payload.get("custom")
        if (
            not isinstance(errors, list)
            or not isinstance(plugins, list)
            or not isinstance(custom, list)
        ):
            raise PayloadError("Malformed API payload")
        names = sorted(
            str(row.get("name"))
            for row in [*plugins, *custom]
            if isinstance(row, dict) and row.get("name")
        )
        status: Status = "fail" if errors else "pass"
        message = (
            "Data-source loader reports errors"
            if errors
            else "Data sources loaded without errors"
        )
        return CheckResult(
            "api.sources",
            status,
            message,
            {"sources": names, "load_error_count": len(errors)},
        )

    checks.append(
        _api_check("api.sources", client, "/api/settings/data-sources", sources)
    )

    def routes(payload: dict[str, Any]) -> CheckResult:
        rows = payload.get("capabilities")
        if not isinstance(rows, list):
            raise PayloadError("Malformed API payload")
        by_id = {
            str(row.get("id")): row
            for row in rows
            if isinstance(row, dict) and row.get("id")
        }
        missing = [name for name in ROUTED_CAPABILITIES if name not in by_id]
        unusable = [
            name
            for name in ROUTED_CAPABILITIES
            if name in by_id and by_id[name].get("usable") is not True
        ]
        mismatches = []
        if expected_provider:
            mismatches = [
                name
                for name in ROUTED_CAPABILITIES
                if name in by_id and by_id[name].get("effective") != expected_provider
            ]
        default_errors = []
        if expect_defaults:
            migration = payload.get("migration")
            if not isinstance(migration, dict) or migration.get("pending") is not False:
                default_errors.append("migration.pending")
            for name in (*ROUTED_CAPABILITIES, "adj_factor", "financial"):
                row = by_id.get(name, {})
                expected = {"financial": "akshare", "adj_factor": "baostock"}.get(name, "gxquotes")
                if (any(row.get(k) != expected for k in ("default", "current", "effective"))
                        or row.get("usable") is not True):
                    default_errors.append(name)
        bad = missing or unusable or mismatches or default_errors
        return CheckResult(
            "api.routes",
            "fail" if bad else "pass",
            "Capability routing does not match expectations"
            if bad
            else "Capability routing is usable",
            {
                "expected_provider": expected_provider,
                "missing": missing,
                "unusable": unusable,
                "mismatches": mismatches,
                "default_errors": default_errors,
                "effective": {
                    name: by_id[name].get("effective")
                    for name in ROUTED_CAPABILITIES
                    if name in by_id
                },
            },
        )

    checks.append(
        _api_check(
            "api.routes",
            client,
            "/api/settings/capability-matrix",
            routes,
        )
    )

    def data_status(payload: dict[str, Any]) -> CheckResult:
        if "daily" not in payload or "minute" not in payload:
            raise PayloadError("Malformed API payload")
        ready = payload.get("indicators_ready") is not False
        return CheckResult(
            "api.data_status",
            "pass" if ready else "warn",
            "Data status is ready" if ready else "Indicator preparation is not ready",
            {
                "indicators_ready": payload.get("indicators_ready"),
                "daily": payload.get("daily"),
                "minute": payload.get("minute"),
                "checked_at": payload.get("checked_at"),
            },
        )

    checks.append(
        _api_check("api.data_status", client, "/api/data/status", data_status)
    )

    def refresh(payload: dict[str, Any]) -> CheckResult:
        if not isinstance(payload.get("available"), bool):
            raise PayloadError("Malformed API payload")
        available = payload["available"]
        unhealthy = payload.get("healthy") is False or bool(payload.get("last_error"))
        status: Status = "fail" if unhealthy else ("pass" if available else "warn")
        return CheckResult(
            "api.minute_refresh",
            status,
            "Minute refresh service is healthy"
            if status == "pass"
            else (
                "Minute refresh service is unavailable"
                if not available
                else "Minute refresh service is unhealthy"
            ),
            {
                "available": available,
                "running": payload.get("running"),
                "healthy": payload.get("healthy"),
                "has_last_error": bool(payload.get("last_error")),
            },
        )

    checks.append(
        _api_check(
            "api.minute_refresh",
            client,
            "/api/settings/minute-refresh/status",
            refresh,
        )
    )

    for symbol in symbols:

        def daily(payload: dict[str, Any], current: str = symbol) -> CheckResult:
            rows = payload.get("rows")
            if not isinstance(rows, list):
                raise PayloadError("Malformed API payload")
            freshness = payload.get("quote_freshness")
            status: Status = "pass" if rows else "warn"
            return CheckResult(
                f"api.daily.{current}",
                status,
                "Daily sample returned rows"
                if rows
                else "Daily sample returned no rows",
                {
                    "symbol": current,
                    "rows": len(rows),
                    "last_date": rows[-1].get("date")
                    if rows and isinstance(rows[-1], dict)
                    else None,
                    "quote_freshness": freshness
                    if isinstance(freshness, dict)
                    else None,
                },
            )

        checks.append(
            _api_check(
                f"api.daily.{symbol}",
                client,
                "/api/kline/daily",
                daily,
                symbol=symbol,
                days=30,
                allow_bootstrap=False,
            )
        )

        def minute(payload: dict[str, Any], current: str = symbol) -> CheckResult:
            sessions = payload.get("sessions")
            if not isinstance(sessions, list):
                raise PayloadError("Malformed API payload")
            partial = sum(
                1
                for row in sessions
                if isinstance(row, dict) and row.get("partial") is True
            )
            status: Status = "warn" if not sessions or partial else "pass"
            return CheckResult(
                f"api.minute.{current}",
                status,
                "Minute sample is complete"
                if status == "pass"
                else "Minute sample is empty or partial",
                {
                    "symbol": current,
                    "sessions": len(sessions),
                    "partial_sessions": partial,
                    "source": payload.get("source"),
                },
            )

        checks.append(
            _api_check(
                f"api.minute.{symbol}",
                client,
                "/api/kline/minute-range",
                minute,
                symbol=symbol,
                days=5,
            )
        )

        def trade_detail(payload: dict[str, Any], current: str = symbol) -> CheckResult:
            rows = payload.get("rows")
            if (
                payload.get("kind") != "l1_aggregated"
                or payload.get("symbol") != current
                or not isinstance(rows, list)
                or payload.get("count") != len(rows)
                or any(
                    not isinstance(row, dict) or row.get("symbol") != current
                    for row in rows
                )
            ):
                raise PayloadError("Malformed API payload")
            provider = payload.get("provider")
            if not isinstance(provider, str):
                raise PayloadError("Malformed API payload")
            provider_mismatch = bool(
                expected_provider and provider != expected_provider
            )
            status: Status = (
                "fail" if provider_mismatch else ("pass" if rows else "warn")
            )
            return CheckResult(
                f"api.trade_detail.{current}",
                status,
                "Trade-detail sample provider does not match expectation"
                if provider_mismatch
                else (
                    "Trade-detail sample returned L1 aggregated rows"
                    if rows
                    else "Trade-detail sample returned no current-session rows"
                ),
                {
                    "symbol": current,
                    "provider": provider,
                    "expected_provider": expected_provider,
                    "kind": "l1_aggregated",
                    "rows": len(rows),
                },
            )

        checks.append(
            _api_check(
                f"api.trade_detail.{symbol}",
                client,
                "/api/intraday/trade-details",
                trade_detail,
                symbol=symbol,
                count=20,
            )
        )

    return checks


def _storage_required(kind: str) -> set[str]:
    return {
        "symbol",
        "date" if kind == "daily" else "datetime",
        *REQUIRED_VALUE_COLUMNS,
    }


def _scalar(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def _expected_minute_stamps(trade_date: date) -> set[datetime]:
    morning = datetime.combine(trade_date, time(9, 31))
    afternoon = datetime.combine(trade_date, time(13, 1))
    return {
        *(morning + timedelta(minutes=offset) for offset in range(120)),
        *(afternoon + timedelta(minutes=offset) for offset in range(120)),
    }


def _minute_completeness(
    dataset_id: str,
    frame: pl.LazyFrame,
    symbols: list[str],
    today: date,
) -> CheckResult:
    selected = (
        frame.filter(pl.col("symbol").is_in(symbols))
        .select("symbol", "datetime")
        .collect()
    )
    if selected.is_empty():
        return CheckResult(
            f"storage.{dataset_id}.completeness",
            "warn",
            "No minute rows found for sample symbols",
            {
                "checked_sessions": 0,
                "incomplete_sessions": 0,
                "skipped_current_sessions": 0,
            },
        )

    groups: dict[tuple[str, date], set[datetime]] = {}
    for symbol, stamp in selected.iter_rows():
        if stamp is None:
            continue
        groups.setdefault((str(symbol), stamp.date()), set()).add(stamp)

    incomplete: list[dict[str, Any]] = []
    checked = 0
    skipped_current = 0
    for (symbol, trade_date), stamps in sorted(groups.items()):
        if trade_date >= today:
            skipped_current += 1
            continue
        checked += 1
        expected = _expected_minute_stamps(trade_date)
        missing = len(expected - stamps)
        extra = len(stamps - expected)
        if missing or extra:
            incomplete.append(
                {
                    "symbol": symbol,
                    "date": trade_date.isoformat(),
                    "bars": len(stamps),
                    "missing": missing,
                    "extra": extra,
                }
            )
    return CheckResult(
        f"storage.{dataset_id}.completeness",
        "warn" if incomplete else "pass",
        "Historical minute sessions have gaps"
        if incomplete
        else "Historical minute samples are complete",
        {
            "checked_sessions": checked,
            "incomplete_sessions": len(incomplete),
            "skipped_current_sessions": skipped_current,
            "examples": incomplete[:10],
        },
    )


def _check_storage_dataset(
    data_dir: Path,
    dataset_id: str,
    folder: str,
    kind: str,
    symbols: list[str],
    today: date,
) -> list[CheckResult]:
    files = sorted((data_dir / folder).glob("**/*.parquet"))
    prefix = f"storage.{dataset_id}"
    if not files:
        return [
            CheckResult(
                f"{prefix}.present",
                "warn",
                "Dataset has no Parquet files",
                {"dataset": folder},
            )
        ]

    try:
        frame = pl.scan_parquet(
            [str(path) for path in files],
            hive_partitioning=False,
            include_file_paths="_file",
        )
        columns = set(frame.collect_schema().names())
    except Exception:  # noqa: BLE001 - external file/parser messages may expose paths
        return [
            CheckResult(f"{prefix}.scan", "error", "Unable to read Parquet dataset")
        ]

    missing = sorted(_storage_required(kind) - columns)
    if missing:
        return [
            CheckResult(
                f"{prefix}.schema",
                "error",
                "Dataset is missing required columns",
                {"missing_columns": missing},
            )
        ]

    time_column = "date" if kind == "daily" else "datetime"
    key_columns = ["symbol", time_column]
    try:
        stats = (
            frame.select(
                pl.len().alias("rows"),
                pl.col("symbol").n_unique().alias("symbols"),
                pl.col(time_column).min().alias("first"),
                pl.col(time_column).max().alias("last"),
            )
            .collect()
            .row(0, named=True)
        )
        coverage_status: Status = "pass" if stats["rows"] else "warn"
        checks = [
            CheckResult(
                f"{prefix}.coverage",
                coverage_status,
                "Dataset coverage is available"
                if stats["rows"]
                else "Dataset is empty",
                {name: _scalar(value) for name, value in stats.items()},
            )
        ]

        invalid_business_keys = (
            frame.filter(
                pl.col("symbol").is_null()
                | (pl.col("symbol").cast(pl.String).str.strip_chars() == "")
                | pl.col(time_column).is_null()
            )
            .select(pl.len().alias("rows"))
            .collect()
            .item()
        )
        checks.append(
            CheckResult(
                f"{prefix}.business_keys",
                "fail" if invalid_business_keys else "pass",
                "Missing business keys found"
                if invalid_business_keys
                else "Business keys are present",
                {"invalid_rows": invalid_business_keys},
            )
        )

        duplicate_groups = (
            frame.group_by(key_columns)
            .len()
            .filter(pl.col("len") > 1)
            .select(pl.len().alias("groups"))
            .collect()
            .item()
        )
        checks.append(
            CheckResult(
                f"{prefix}.duplicates",
                "fail" if duplicate_groups else "pass",
                "Duplicate business keys found"
                if duplicate_groups
                else "Business keys are unique",
                {"duplicate_groups": duplicate_groups},
            )
        )

        prices = [pl.col(name) for name in ("open", "high", "low", "close")]
        invalid_terms = [
            expression.is_null() | ~expression.is_finite() | (expression <= 0)
            for expression in prices
        ]
        invalid_terms.extend(
            [
                pl.col("volume").is_null()
                | ~pl.col("volume").is_finite()
                | (pl.col("volume") < 0),
                pl.col("high") < pl.col("low"),
                pl.col("open") > pl.col("high"),
                pl.col("open") < pl.col("low"),
                pl.col("close") > pl.col("high"),
                pl.col("close") < pl.col("low"),
            ]
        )
        if "amount" in columns:
            invalid_terms.append(
                pl.col("amount").is_not_null()
                & (~pl.col("amount").is_finite() | (pl.col("amount") < 0))
            )
        invalid_rows = (
            frame.filter(pl.any_horizontal(invalid_terms))
            .select(pl.len().alias("rows"))
            .collect()
            .item()
        )
        checks.append(
            CheckResult(
                f"{prefix}.ohlc",
                "fail" if invalid_rows else "pass",
                "Invalid OHLCV rows found" if invalid_rows else "OHLCV rows are valid",
                {"invalid_rows": invalid_rows},
            )
        )

        row_date = (
            pl.col("date").cast(pl.String)
            if kind == "daily"
            else pl.col("datetime").dt.date().cast(pl.String)
        )
        partition = pl.col("_file").str.extract(r"date=(\d{4}-\d{2}-\d{2})", 1)
        mismatches = (
            frame.filter(partition.is_not_null() & (partition != row_date))
            .select(pl.len().alias("rows"))
            .collect()
            .item()
        )
        checks.append(
            CheckResult(
                f"{prefix}.partitions",
                "fail" if mismatches else "pass",
                "Partition dates do not match row dates"
                if mismatches
                else "Partition dates match row dates",
                {"mismatched_rows": mismatches},
            )
        )
        if kind == "minute":
            checks.append(_minute_completeness(dataset_id, frame, symbols, today))
        return checks
    except Exception:  # noqa: BLE001 - do not leak file paths from parser/type errors
        return [
            CheckResult(f"{prefix}.scan", "error", "Unable to validate Parquet dataset")
        ]


def run_storage_checks(
    data_dir: Path,
    symbols: list[str],
    today: date,
) -> list[CheckResult]:
    root = data_dir.expanduser()
    if not root.is_dir():
        return [
            CheckResult("storage.data_dir", "error", "Data directory is unavailable")
        ]
    checks: list[CheckResult] = []
    for dataset_id, folder, kind in DATASETS:
        checks.extend(
            _check_storage_dataset(root, dataset_id, folder, kind, symbols, today)
        )
    return checks


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("api", "storage", "all"), default="all")
    parser.add_argument("--api-base-url", default=os.environ.get("TSP_API_BASE_URL"))
    parser.add_argument("--data-dir", type=Path, default=os.environ.get("DATA_DIR"))
    parser.add_argument("--symbols", default="600519.SH,000001.SZ")
    expectation = parser.add_mutually_exclusive_group()
    expectation.add_argument("--expect-provider")
    expectation.add_argument("--expect-gxquotes-defaults", action="store_true",
                             help="Verify all nine routes, including BaoStock factors and AKShare financials")
    parser.add_argument("--timeout", type=float, default=10.0)
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--output", type=Path)
    return parser.parse_args(argv)


def _emit(report: dict[str, Any], output: Path | None) -> None:
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(payload + "\n", encoding="utf-8")
    print(payload)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    symbols = [item.strip() for item in args.symbols.split(",") if item.strip()]
    checks: list[CheckResult] = []

    if args.mode in ("api", "all"):
        if not args.api_base_url:
            checks.append(
                CheckResult(
                    "config.api_base_url",
                    "error",
                    "Configure --api-base-url or TSP_API_BASE_URL",
                )
            )
        else:
            with httpx.Client(
                base_url=str(args.api_base_url).rstrip("/"),
                timeout=args.timeout,
                headers={"Accept": "application/json"},
            ) as client:
                checks.extend(run_api_checks(client, symbols, args.expect_provider,
                                             expect_defaults=args.expect_gxquotes_defaults))

    if args.mode in ("storage", "all"):
        if not args.data_dir:
            checks.append(
                CheckResult(
                    "config.data_dir",
                    "error",
                    "Configure --data-dir or DATA_DIR",
                )
            )
        else:
            checks.extend(
                run_storage_checks(
                    args.data_dir,
                    symbols,
                    datetime.now(ZoneInfo("Asia/Shanghai")).date(),
                )
            )

    report = build_report(checks, args.mode, args.strict)
    _emit(report, args.output)
    return int(report["exit_code"])


if __name__ == "__main__":
    sys.exit(main())
