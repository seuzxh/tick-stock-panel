# GXQuotes Index OHLC Sync Fix Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Continue index and ETF synchronization when GXQuotes returns an index daily bar whose open or close falls outside its reported high-low range, without writing fabricated prices.

**Architecture:** Keep the shared bar parser strict by default. The GXQuotes index daily path alone rejects and logs individual envelope violations while preserving valid records. The daily pipeline reports index and ETF failures separately, allowing the ETF stage to run after an index failure.

**Tech Stack:** Python, Polars, pytest.

**Spec:** [GXQuotes daily K-line contract](../../../development/gxquotes/daily-kline.md) and the verified 2026-12-10 gateway example (`000013.SH`, 2025-12-11: O/H/L/C 302.45/302.45/302.44/302.43).

## Global Constraints

- Never alter vendor OHLC values or write invalid bars.
- Keep stock, ETF, minute, and strict research ingestion validation unchanged.
- Include symbol, date, and source OHLC values in diagnostics without exposing gateway credentials.
- Preserve previously stored data when an invalid observation is rejected.

## Review Focus

- A valid index bar after an invalid one still reaches the caller.
- Invalid stock and ETF bars still fail.
- Other malformed index records still fail rather than being silently skipped.
- Index failure does not prevent ETF synchronization.
- Progress and outcome distinguish index, ETF, and partial index data.

---

### Task 1: Isolate invalid index daily observations

**Files:** `backend/app/plugins/gxquotes/normalize.py`, `backend/app/plugins/gxquotes/provider.py`, `backend/tests/test_gxquotes_provider.py`, `docs/development/gxquotes/daily-kline.md`.

- [x] Add failing tests for index-only rejection with diagnostic logging and continued valid records, plus strict stock/ETF behavior.
- [x] Run the focused tests and confirm the expected failure.
- [x] Add an index-only envelope rejection callback to the parser and Provider; report each rejected observation with its code, date, and values.
- [x] Run the focused tests until green and update the daily K documentation.

### Task 2: Separate index and ETF stage errors

**Files:** `backend/app/jobs/daily_pipeline.py`, `backend/tests/test_daily_pipeline_index_etf.py`.

- [x] Add a failing pipeline regression where index sync raises and ETF sync is invoked.
- [x] Run the test and confirm the expected failure.
- [x] Catch and report index and ETF stage errors separately.
- [x] Run the new regression and nearby pipeline tests until green.

### Task 3: Verify and publish

- [x] Run targeted backend tests, Ruff on changed Python files, and `git diff --check`. The two targeted groups passed 126 and 50 tests; Ruff has no new findings compared with HEAD in the three files that already had findings.
- [x] Review the diff and commit the isolated worktree changes.
