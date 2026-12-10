# Market Data Check Design

## Intent

Provide one read-only command that operators can run manually or from a release/deployment pipeline to inspect the market-data route, runtime freshness, and persisted Parquet quality. The command must produce a stable JSON report and a meaningful process exit code without exposing service URLs, gateway URLs, credentials, or absolute data paths.

## Goals

- Support `--mode api`, `--mode storage`, and `--mode all`.
- Check runtime health, provider routing, data status, minute refresh state, and representative daily/minute samples through existing REST endpoints.
- Check raw daily/minute Parquet coverage, duplicates, OHLC validity, partition/date consistency, and completed-session minute gaps.
- Write the same report to stdout and optionally to `--output`.
- Return `0` for a clean report, `1` for data-quality failures, and `2` for configuration/connectivity/execution errors.
- Keep warnings non-blocking by default; `--strict` promotes warnings to exit code `1`.

## Non-goals

- No cache refresh, repair, migration, route switching, or full-market vendor probe.
- No credentials or gateway configuration management.
- No automatic GitHub release-workflow gate when a running service or representative data directory is unavailable.
- No claim that sample-symbol checks prove full-market correctness.

## Constraints

- Read-only HTTP `GET` requests and read-only Parquet scans only.
- Use current TSP APIs and storage contracts; do not duplicate provider-specific request logic.
- API URL comes from `--api-base-url` or `TSP_API_BASE_URL`; storage root comes from `--data-dir` or `DATA_DIR`.
- Reports contain normalized check identifiers and aggregate details, never configured URLs or absolute paths.
- Current-day minute sessions are not required to contain 240 bars. Completed historical stock/ETF sessions are checked against the A-share 240-bar convention and reported as warnings because suspension and partial-provider history may be legitimate.

## Approaches

1. **One unified script (selected).** Shared result model, three modes, one report and exit-code contract. This is easiest to call from CI and by operators.
2. Two scripts, one for REST and one for Parquet. Cleaner separation but duplicates CLI/reporting behavior and makes pipeline wiring more complex.
3. Wrap `probe_gxquotes.py`. Smaller change but it tests the vendor directly and cannot prove active TSP routing, caches, or final persisted data.

## Design

`scripts/check_market_data.py` contains a small check engine:

- `CheckResult`: `id`, `status` (`pass|warn|fail|error|skip`), human-readable message, and sanitized aggregate details.
- `Report`: timestamp, selected mode, checks, summary counts, `ok`, and computed exit code.
- API checks use one injected `httpx.Client`, so tests can exercise real request construction with `MockTransport`.
- Storage checks discover known raw datasets (`kline_daily`, `kline_index_daily`, `kline_etf_daily`, `kline_minute`, `kline_etf_minute`) and scan them with Polars. Missing datasets are warnings; unreadable or malformed present datasets are errors.
- Daily and minute scans validate required keys, duplicate business keys, finite/non-negative values, and OHLC containment. Partition checks compare hive `date=YYYY-MM-DD` with row dates when a partition is present.
- Minute completeness is evaluated only for configured sample symbols and historical dates. It records actual bar counts and gaps without treating a legitimate suspension as corruption.

API checks call:

- `GET /health`
- `GET /api/settings/data-sources`
- `GET /api/settings/capability-matrix`
- `GET /api/data/status`
- `GET /api/settings/minute-refresh/status`
- `GET /api/kline/daily?symbol=...&days=30`
- `GET /api/kline/minute-range?symbol=...&days=5`

The script checks structure and freshness evidence but does not require a specific provider unless `--expect-provider` is supplied. When supplied, routed capabilities `daily`, `minute`, `realtime`, and `full_minute` must resolve to that provider and be usable.

## CLI

```text
python scripts/check_market_data.py --mode api --api-base-url URL
python scripts/check_market_data.py --mode storage --data-dir PATH
python scripts/check_market_data.py --mode all --strict --output report.json
```

Additional options: `--symbols`, `--expect-provider`, and `--timeout`.

## Verification

- CLI/configuration and exit-code tests.
- HTTP success, malformed payload, routing mismatch, and transport-failure tests using `httpx.MockTransport`.
- Temporary Parquet fixtures for valid data, duplicate rows, invalid OHLC, partition mismatch, and incomplete historical minute sessions.
- Targeted pytest, Ruff for new Python files, script `--help`, `git diff --check`, then the repository backend test suite as the final regression gate.
