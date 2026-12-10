# Market Data Check Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build one read-only API and Parquet market-data checker with stable JSON output and CI-safe exit codes.

**Architecture:** `scripts/check_market_data.py` owns a shared check/result model and two independent check groups. API checks consume existing REST contracts through an injected HTTP client; storage checks use Polars lazy scans over known raw datasets. The CLI selects either group or both and computes the final exit code from sanitized results.

**Tech Stack:** Python 3.11+, argparse, httpx, Polars, pytest.

**Spec:** `docs/design/superpowers/specs/2026-11-30-market-data-check-design.md`

## Global Constraints

- All checks are read-only.
- Never emit configured URLs, credentials, gateway addresses, or absolute data paths.
- Exit codes are exactly `0` clean, `1` data-quality failure/strict warning, `2` configuration/connectivity/execution error.
- Current-day minute sessions are not checked against 240 bars.
- Missing optional datasets warn; malformed datasets that exist error.

## Review Focus

- A service URL embedded in an exception must be redacted from stdout and output JSON.
- Malformed successful HTTP payloads must become `error`, not false `pass`.
- Empty/new data directories must warn without crashing; `--strict` must make them fail with exit `1`.
- Hive partition dates and row dates must be compared without depending on the host timezone.
- A current-day partial minute session must not be reported as a historical 240-bar gap.

---

### Task 1: Shared report model, CLI, and API checks

**Files:**
- Create: `scripts/check_market_data.py`
- Create: `backend/tests/test_check_market_data.py`

**Interfaces:**
- Produces: `CheckResult`, `build_report(checks, mode, strict)`, `run_api_checks(client, symbols, expected_provider)`, `parse_args(argv)`, and `main(argv)`.
- Consumes: current REST response shapes from `/health`, settings, data status, and K-line endpoints.

- [ ] **Step 1: Write failing tests** for clean/warn/fail/error exit codes, URL redaction, successful API checks, malformed payloads, routing mismatch, and transport failure.
- [ ] **Step 2: Run** `backend/.venv/bin/python -m pytest backend/tests/test_check_market_data.py -q` and verify failure because the script does not exist.
- [ ] **Step 3: Implement** the minimal report, CLI, sanitized HTTP helper, and API checks.
- [ ] **Step 4: Run** the targeted pytest command and verify all Task 1 tests pass.

### Task 2: Parquet storage checks

**Files:**
- Modify: `scripts/check_market_data.py`
- Modify: `backend/tests/test_check_market_data.py`

**Interfaces:**
- Consumes: `CheckResult` and `build_report` from Task 1.
- Produces: `run_storage_checks(data_dir, symbols, today)` for raw daily/minute datasets.

- [ ] **Step 1: Write failing tests** using temporary Parquet fixtures for valid data, duplicates, invalid OHLC, partition mismatch, missing datasets, an incomplete past minute session, and a partial current-day session.
- [ ] **Step 2: Run** targeted pytest and verify the new tests fail because storage checks are absent.
- [ ] **Step 3: Implement** dataset discovery, aggregate coverage, duplicate/OHLC/partition checks, and sample-symbol historical minute completeness.
- [ ] **Step 4: Run** targeted pytest and verify all Task 2 tests pass.

### Task 3: Operator documentation and verification

**Files:**
- Modify: `examples/gxquotes-data-source/README.md`
- Modify: `docs/validation/gxquotes-provider.md`

**Interfaces:**
- Consumes: the completed CLI and report contract.
- Produces: manual, deployment, and GitHub Actions invocation examples without embedded service addresses.

- [ ] **Step 1: Add usage documentation** for API, storage, all/strict, report artifacts, environment variables, and exit codes.
- [ ] **Step 2: Run** `backend/.venv/bin/python scripts/check_market_data.py --help` and verify all documented flags are present.
- [ ] **Step 3: Run** targeted pytest and Ruff on the new script/test.
- [ ] **Step 4: Run** `git diff --check` and the full backend pytest suite; report any pre-existing failures by name.
