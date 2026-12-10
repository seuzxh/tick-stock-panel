# GXQuotes Interface Documentation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在 `docs/development/gxquotes/` 建立按实际接入能力拆分、可由 GitHub Pages 浏览的 GXQuotes 请求与响应解析文档，并完成合并、推送和独立 PR Review。

**Architecture:** 文档以 TSP Provider 能力为主索引，每项能力独立说明底层 TZT Action、参数、最小响应、归一化和失败语义；共用的官方协议只引用不复制。现有计划与验证报告迁入同一目录，所有仓库链接同步更新。

**Tech Stack:** Markdown、MkDocs Material、Mermaid、TZT 行情 3.0 官方文档、GXQuotes Provider v1。

**Spec:** `docs/design/superpowers/specs/2026-12-01-gxquotes-interface-docs-design.md`

## Global Constraints

- 所有参数、属性 ID、市场和单位必须能追溯到 quotes-agent 内置官方文档。
- 真实网关行为仅沿用 2026-11-30/12-01 已记录的只读验证，不发起新的生产写入或全市场探测。
- 请求和响应示例必须脱敏，不记录 `KLINE_API_BASE_URL`、完整原始响应或运行数据。
- 板块目录、成分和反向关系必须标为可选 Provider 方法，不能描述为宿主已自动调度或发布。
- 合并目标为 `docs/market-data-architecture`；推送后启动独立 PR Review 智能体。

## Review Focus

- 同一个 Action 10000 的快照、批量分钟、五档和板块关系必须各自给出独立参数与响应结构，不能互相套用。
- 协议原始单位与 TSP 标准单位必须逐字段区分，避免价格、金额、股/手和百分比重复缩放。
- 60 分钟 `count=-1500` 的网关差异必须保留【文档存疑】，不能写成官方协议上限变化。
- 证券目录必须说明 `asset_type` 隔离和六位代码约束；板块 market 44 不能伪装成交易所证券。
- 迁移后仓库内不能留下指向旧 `gxquotes-integration-plan.md` 或 `gxquotes-validation.md` 的链接。

---

### Task 1: 建立目录与迁移现有资料

**Files:**
- Create: `docs/development/gxquotes/README.md`
- Move: `docs/gxquotes-integration-plan.md` → `docs/design/gxquotes-integration-plan.md`
- Move: `docs/gxquotes-validation.md` → `docs/validation/gxquotes-provider.md`
- Modify: `docs/README.md`
- Modify: `examples/gxquotes-data-source/README.md`
- Modify: repository Markdown files returned by `rg "gxquotes-(integration-plan|validation)"`

**Interfaces:**
- Consumes: existing GXQuotes plan, validation evidence, plugin README and Pages configuration.
- Produces: stable `docs/development/gxquotes/` navigation and canonical links consumed by all later tasks.

- [ ] Create `docs/development/gxquotes/README.md` with capability matrix, evidence labels, architecture flow and links to every planned interface file.
- [ ] Move the two existing GXQuotes documents and update their relative links to repository documents and plugin README.
- [ ] Run `rg -n "gxquotes-(integration-plan|validation)" . --glob '*.md'` and update every old path; expected result: no stale repository links except explanatory migration text if any.
- [ ] Run `uvx --from mkdocs-material==9.7.0 mkdocs build --clean --strict`; expected: exit 0.
- [ ] Commit with DCO: `docs(gxquotes): organize integration documentation`.

### Task 2: 证券目录与 K 线接口文档

**Files:**
- Create: `docs/development/gxquotes/instruments.md`
- Create: `docs/development/gxquotes/daily-kline.md`
- Create: `docs/development/gxquotes/minute-kline.md`
- Reference: `examples/gxquotes-data-source/universe.py`
- Reference: `examples/gxquotes-data-source/provider.py`

**Interfaces:**
- Consumes: Action 10006 `JHSASH/HSEFUND/JHSIND` and Action 10002 properties 500/501/502/565/566/567.
- Produces: request/response/normalization contracts for `get_instruments`, `get_daily`/`iter_daily`, and `get_minute`/`iter_minute`.

- [ ] Document Action 10006 parameters, stable paging, response arrays, `asset_type` validation, index filtering and the three live catalog observations in `instruments.md`.
- [ ] Document Action 10002 day-K request windows, `cqtype=0`, `DayKLine` response fields, unit conversion and date clipping in `daily-kline.md`.
- [ ] Document all five minute frequencies, locator paging, `count=-1000`, coverage/fail-closed rules and the 60-minute discrepancy in `minute-kline.md`.
- [ ] For each file, verify all Action/props/market claims against official documents and mark evidence as 【文档确认】/【实测确认】/【文档存疑】.
- [ ] From the repository root, run `git grep -n -E 'KLINE_API_BASE_URL[[:space:]]*=[[:space:]]*https?://' -- .`; when the private `KLINE_API_BASE_URL` is present in the environment, also scan the entire repository and generated site with an exact fixed-string match. Expected: no output.
- [ ] Commit with DCO: `docs(gxquotes): document catalogs and kline interfaces`.

### Task 3: 实时、批量分钟、盘口和成交明细文档

**Files:**
- Create: `docs/development/gxquotes/realtime-snapshot.md`
- Create: `docs/development/gxquotes/full-minute.md`
- Create: `docs/development/gxquotes/depth5.md`
- Create: `docs/development/gxquotes/trade-detail.md`
- Reference: `examples/gxquotes-data-source/provider.py`
- Reference: `examples/gxquotes-data-source/normalize.py`

**Interfaces:**
- Consumes: Action 10000 scalar properties, 501 `Min1KLine`, 24 `Gear10`, 595 `HQDateTime`; Action 10003 property 504 `DetailsOp`.
- Produces: contracts for `get_realtime`, `get_intraday_batch`/`get_intraday_latest`, `get_depth5`, and `get_trade_details`.

- [ ] Document fixed-code batching, required quote-time property, cumulative volume and fail-closed complete snapshot behavior in `realtime-snapshot.md`.
- [ ] Document Action 10000 property 501 batch shape, current-day validation, active/stopped security handling and archive boundary in `full-minute.md`.
- [ ] Document Gear10 nested structure, first-five-level extraction, price and share-to-lot conversion in `depth5.md`.
- [ ] Document Action 10003 request, `DetailsOp` fields, L1 aggregation semantics, current-day boundary and raw `Sign` handling in `trade-detail.md`.
- [ ] Run MkDocs strict build and inspect every response example for valid JSON/YAML fencing; expected: exit 0 and no warnings.
- [ ] Commit with DCO: `docs(gxquotes): document realtime and intraday interfaces`.

### Task 4: 板块接口文档

**Files:**
- Create: `docs/development/gxquotes/board-catalog.md`
- Create: `docs/development/gxquotes/board-members.md`
- Create: `docs/development/gxquotes/stock-board-relations.md`
- Reference: `examples/gxquotes-data-source/boards.py`

**Interfaces:**
- Consumes: Action 10007 market 44/subtype 0–3/property 906, Action 10005 block parameters, Action 10000 properties 900/901/923.
- Produces: contracts for `get_board_catalog`, `get_board_members`, and `get_stock_boards` as optional Provider methods.

- [ ] Document the four board categories, provider-scoped board identity, leader structure and percent conversion in `board-catalog.md`.
- [ ] Document `block.type=1`, `block.include=0`, stable paging, empty full snapshots and atomic replacement requirement in `board-members.md`.
- [ ] Document all three relationship properties and their required `.props=0|1|2`, catalog cross-check and deduplication in `stock-board-relations.md`.
- [ ] Explicitly state in all three files that no generic host capability, scheduler or publisher invokes these methods automatically.
- [ ] Commit with DCO: `docs(gxquotes): document board interfaces`.

### Task 5: 文档验收、合并、推送与 PR Review

**Files:**
- Modify: `docs/development/gxquotes/README.md`
- Modify: `docs/validation/gxquotes-provider.md`
- Verify: all Markdown and Git history produced by Tasks 1–4.

**Interfaces:**
- Consumes: the complete interface documentation set and green feature branch.
- Produces: a merged and pushed `docs/market-data-architecture` branch plus independent review findings.

- [ ] Verify all planned files exist and every navigation link resolves with `uvx --from mkdocs-material==9.7.0 mkdocs build --clean --strict`.
- [ ] Run `git diff --check`, sensitive-value search, stale-link search and `git status --short`; expected: clean committed feature branch.
- [ ] Start a fresh PR Review subagent against the feature-branch diff; fix all Critical/Important findings and rerun documentation verification.
- [ ] In the owning `docs/market-data-architecture` worktree, merge `feat/gxquotes-provider` without discarding existing changes and rerun MkDocs strict build.
- [ ] Push `docs/market-data-architecture` to `fork`; expected: remote update succeeds without force push.
- [ ] Start the requested final PR Review intelligent agent on the pushed merge result and report its findings and branch commit.
