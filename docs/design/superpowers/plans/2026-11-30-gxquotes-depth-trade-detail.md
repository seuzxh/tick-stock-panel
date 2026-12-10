# GXQuotes Depth5 and Trade Detail Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Route GXQuotes Gear10 through TSP `depth5` and expose Action 10003 as a standard, explicitly L1-aggregated `trade_detail` capability.

**Architecture:** Normalize vendor responses inside the GXQuotes Provider, extend the external Python Provider capability contract for `trade_detail`, and expose a thin intraday API through a provider-neutral service. Reuse the existing depth service unchanged except for preserving fractional-lot volume during persistence.

**Tech Stack:** Python 3.13, FastAPI, Polars, httpx, pytest, TypeScript, React, Vitest

**Spec:** `docs/design/superpowers/specs/2026-11-30-gxquotes-depth-trade-detail-design.md`

## Global Constraints

- `trade_detail` means Level-1 aggregated details and must never be labeled or published as Level-2 `trade_print`.
- Prices are yuan; depth volumes are hands; trade-detail volumes are shares; timestamps are Unix milliseconds derived from Beijing exchange dates/times.
- No gateway address, credential, absolute data path, or complete raw response may enter tracked files or reports.
- All provider failures fail closed without silently switching sources.
- Production behavior is implemented only after a test fails for the missing behavior.

## Review Focus

- A Gear10 response with fewer than five levels must fail instead of returning a partial book; Task 1 tests it.
- Fractional lots such as 2551 shares must remain 25.51 hands through depth persistence; Task 2 tests it.
- Action 10003 identity/date/list mismatches must fail rather than return rows under the wrong symbol or day; Task 3 tests them.
- `count` outside 1–1500 must be rejected before a network request; Task 3 tests it.
- Selecting an absent/unusable `trade_detail` source must return an explicit unavailable response and never fall back; Task 5 tests it.

---

### Task 1: GXQuotes Depth5 Provider

**Files:**
- Modify: `backend/tests/test_gxquotes_provider.py`
- Modify: `examples/gxquotes-data-source/normalize.py`
- Modify: `examples/gxquotes-data-source/provider.py`
- Modify: `examples/gxquotes-data-source/plugin.yaml`

**Interfaces:**
- Consumes: Action 10000 `Gear10`, `HQDateTime`, and identity arrays.
- Produces: `Provider.get_depth_batch(symbols: list[str]) -> dict[str, dict]` in the existing TSP depth5 shape.

- [ ] Add failing tests for request props, first-five order, price/volume conversion, exchange timestamp, response-set mismatch, and fewer-than-five levels.
- [ ] Run the focused tests and verify they fail because `get_depth_batch`/normalization is absent.
- [ ] Implement Gear10 normalization and `get_depth_batch`; add `depth5` to provider and manifest declarations.
- [ ] Run the focused tests and the existing GXQuotes provider suite.

### Task 2: Fractional-Lot Depth Persistence

**Files:**
- Modify: `backend/tests/test_depth_service.py`
- Modify: `backend/app/services/depth_service.py`
- Modify: `docs/development/plugin-development.md`

**Interfaces:**
- Consumes: standard depth volumes in hands, including fractional values.
- Produces: Float64 persisted `ask1_vol`/`bid1_vol` without changing sealed logic.

- [ ] Add a failing persistence test using `25.51` hands and verify the saved value is exact.
- [ ] Run the test and verify the current Int64 schema fails or truncates.
- [ ] Change only persisted volume schema/documentation to Float64 and keep old integer inputs compatible.
- [ ] Run depth service and custom depth contract tests.

### Task 3: GXQuotes L1 Aggregated Trade Details

**Files:**
- Modify: `backend/tests/test_gxquotes_provider.py`
- Modify: `examples/gxquotes-data-source/normalize.py`
- Modify: `examples/gxquotes-data-source/provider.py`
- Modify: `examples/gxquotes-data-source/plugin.yaml`

**Interfaces:**
- Consumes: Action 10003 property 504 `DetailsOp` plus identity, `MarketDate`, and `HQDateTime`.
- Produces: `Provider.get_trade_details(symbol: str, count: int = 100) -> list[dict]` with the spec's eight fields.

- [ ] Add failing tests for exact request parameters, units, sequence/timestamp, count bounds, malformed identity/date/list/numeric data, and raw `sign` preservation.
- [ ] Run focused tests and verify they fail because the method/normalizer is absent.
- [ ] Implement the bounded request and strict normalizer without inventing side labels or historical coverage.
- [ ] Extend `test_dataset` previews and run the full GXQuotes provider tests.

### Task 4: Standard Trade-Detail Capability and Routing

**Files:**
- Modify: `backend/app/data_providers/custom/packages.py`
- Modify: `backend/app/data_providers/capabilities.py`
- Modify: `backend/app/services/preferences.py`
- Modify: `backend/app/api/settings.py`
- Modify: `backend/tests/test_capability_matrix.py`
- Modify: `backend/tests/test_source_package_*.py` or the closest package contract test
- Modify: `frontend/src/lib/api.ts`
- Modify: `frontend/src/lib/provider-routing.ts`
- Modify: `frontend/src/lib/provider-routing.test.ts`
- Modify: `frontend/src/pages/settings/DataSources.tsx`

**Interfaces:**
- Consumes: an external Python Provider declaring `trade_detail` and implementing `get_trade_details`.
- Produces: `trade_detail_data_provider` preference and a capability-matrix row where TickFlow is unsupported.

- [ ] Add failing backend tests for manifest acceptance, required method, matrix candidates, and preference routing.
- [ ] Add failing frontend tests proving one-click routing covers `trade_detail_data_provider`.
- [ ] Implement the registry, package contract, settings getter/model/response, and frontend types/default/labels.
- [ ] Run backend capability/package tests and frontend provider-routing tests.

### Task 5: Provider-Neutral Trade-Detail Service and REST API

**Files:**
- Create: `backend/app/services/trade_detail_service.py`
- Modify: `backend/app/api/intraday.py`
- Create: `backend/tests/test_trade_detail_service.py`
- Modify: `frontend/src/lib/api.ts`

**Interfaces:**
- Consumes: selected `trade_detail_data_provider` and `get_trade_details(symbol, count)`.
- Produces: `GET /api/intraday/trade-details` returning `{provider, kind, symbol, count, rows}`.

- [ ] Add failing service tests for selected-provider success, unavailable route, malformed provider output, and no fallback.
- [ ] Add failing API tests for count bounds and normalized response.
- [ ] Implement the resolver/service and thin FastAPI route; add a typed frontend client method.
- [ ] Run the service/API tests and related intraday tests.

### Task 6: Operational Checker and Documentation

**Files:**
- Modify: `scripts/check_market_data.py`
- Modify: `backend/tests/test_check_market_data.py`
- Modify: `examples/gxquotes-data-source/README.md`
- Modify: `docs/validation/gxquotes-provider.md`
- Modify: `docs/development/plugin-development.md`
- Modify: `docs/architecture/market-data-architecture.md`

**Interfaces:**
- Consumes: capability matrix plus the new runtime API.
- Produces: documented capability table split into available, integrated-but-limited, and pending/unsupported capabilities.

- [ ] Add failing checker tests for `depth5`/`trade_detail` route expectations and a bounded trade-detail API sample.
- [ ] Update the checker and run its 0/1/2 exit-code tests.
- [ ] Document GXQuotes supported capabilities, exact L1 limitation, current-day-only behavior, and pending capabilities without overstating validation.
- [ ] Record the 2026-11-30 minimal live evidence and the historical-date limitation without storing the address/raw payload.

### Task 7: Verification, Skill Evidence, and Commit

**Files:**
- Modify only if new reusable evidence exists: the local quotes-agent `references/known-good.md` ledger

**Interfaces:**
- Consumes: all completed tasks.
- Produces: verified working tree and one scoped Git commit; quotes-agent evolution remains a separate local commit if required by the skill.

- [ ] Run the minimal live Gear10 and Action 10003 probes with request spacing at least 0.1 seconds; redact addresses and raw payloads from saved output.
- [ ] Run GXQuotes, depth, capability, package, API, checker, and frontend routing tests.
- [ ] Run Ruff and frontend formatting/type checks for changed files, then `git diff --check`.
- [ ] Run the full backend suite; report the known Homebrew runtime-integrity failures separately if they reproduce.
- [ ] Self-review the complete diff for unit/date/identity/error semantics and secrets.
- [ ] Update quotes-agent known-good evidence only for newly confirmed reusable protocol facts, commit that skill repository separately as `evolve: ...`, and do not push.
- [ ] Commit the project changes with a scoped feature message; do not push unless separately requested.
