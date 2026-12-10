# GXQuotes Sequential Integrations Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 修复 60 分钟 K 线分页，并依次接入、验证 GXQuotes 的统一标的目录、ETF、普通指数、板块目录和板块成分接口。

**Architecture:** 所有供应商参数与单位转换留在外置 provider 内；TSP 核心仅增加通用 `instruments` 能力和已有同步服务的最小路由。板块目录与成分采用 provider 可选方法及扩展数据标准行，不伪装成交易所证券代码。每个阶段先离线契约测试，再做只读在线小样本验证，完成并提交后才进入下一阶段。

**Tech Stack:** Python 3.11+、Polars、httpx、pytest、TSP custom provider、Parquet/DuckDB 既有仓库。

**Spec:** `docs/design/gxquotes-integration-plan.md`

## Global Constraints

- 保留工作区已有三份 GXQuotes 文档修改，不覆盖或回退。
- A 股时间使用北京时间 naive datetime；价格、金额、量和百分比在 provider 边界完成单位换算。
- 不提交网关地址、响应原文、凭据或运行数据。
- 每个接入独立 RED→GREEN、定向回归、只读在线验证和 DCO 提交；当前阶段失败时不进入下一阶段。
- 不自动切换生产数据源，不推送远端。

## Review Focus

- 60 分钟合法大窗口返回旧段而非最新段时必须通过 `count=-1000` + locator 获得连续覆盖，不能成功返回空结果。
- ETF、指数与股票重码时必须由 `asset_type` 区分，不能只按六位代码推断。
- 列表分页期间总数、页起点、顺序或唯一性变化必须 fail-closed。
- 板块市场 44 的代码不能伪装为 `.SH`，目录主键必须保留 provider、类别和原始代码。
- 全量板块快照更新必须替换已删除成员，不能用旧快照 union 造成幽灵成员。

---

### Task 1: 60 分钟 K 线分页修复

**Files:**
- Modify: `examples/gxquotes-data-source/provider.py`
- Modify: `backend/tests/test_gxquotes_provider.py`
- Modify: `examples/gxquotes-data-source/README.md`

**Interfaces:**
- Consumes: `Provider.iter_minute(symbols, start_time, end_time, asset_type="stock", freq="60m")`
- Produces: 所有分钟周期统一首屏 `count=-1000`，locator 连续分页并严格验证覆盖。

- [ ] 增加 60 分钟首屏 count、locator 翻页、旧段空选区和 256 页上限的失败测试，并运行确认 RED。
- [ ] 将分钟首屏 count 改为 `-1000`，补充“页数据未进入请求区间但仍未覆盖”的失败语义和显式页数上限错误。
- [ ] 运行 `backend/tests/test_gxquotes_provider.py`、Ruff 和只读在线 60m 小样本验证。
- [ ] 更新说明并以 `fix(gxquotes): repair 60-minute pagination` DCO 提交。

### Task 2: 标的目录通用能力

**Files:**
- Modify: `examples/gxquotes-data-source/plugin.yaml`
- Modify: `examples/gxquotes-data-source/provider.py`
- Modify: `examples/gxquotes-data-source/universe.py`
- Modify: `backend/app/data_providers/capabilities.py`
- Modify: `backend/app/data_providers/custom/packages.py`
- Modify: `backend/app/services/preferences.py`
- Modify: `backend/app/services/instrument_sync.py`
- Modify: `backend/app/services/index_sync.py`
- Test: `backend/tests/test_gxquotes_provider.py`
- Test: `backend/tests/test_capability_matrix.py`
- Test: `backend/tests/test_index_sync_custom_daily.py`

**Interfaces:**
- Consumes: GXQuotes Action 10006 分页结果。
- Produces: `Provider.get_instruments(asset_type: str) -> list[dict]`，支持 `stock|etf|index`，每行至少含 `symbol/name/code/exchange/asset_type`。

- [ ] 先写 provider、能力矩阵、股票同步和指数/ETF 同步失败测试并确认 RED。
- [ ] 注册独立 `instruments` 数据集与偏好路由；自定义源失败时 fail-closed，不静默改用其他源。
- [ ] 复用现有原子 Parquet 写入、历史静态字段补全与仓库视图刷新。
- [ ] 跑定向测试、Ruff 后以 `feat(data): add provider instrument catalogs` DCO 提交。

### Task 3: ETF 目录与行情接入

**Files:**
- Modify: `examples/gxquotes-data-source/universe.py`
- Modify: `examples/gxquotes-data-source/provider.py`
- Modify: `backend/tests/test_gxquotes_provider.py`
- Modify: `backend/tests/test_index_sync_custom_daily.py`
- Modify: `examples/gxquotes-data-source/README.md`

**Interfaces:**
- Consumes: Action 10006 `markettype=HSEFUND`、`routemarkets=0,1`。
- Produces: ETF 全量目录，以及现有 daily/minute/realtime 方法对 `asset_type="etf"` 的明确支持。

- [ ] 写分页完整性、ETF/股票隔离、日线/分钟/快照单位与失败测试并确认 RED。
- [ ] 实现 ETF 目录和资产类型路由，复用现有行情标准化和 ETF 存储。
- [ ] 跑离线定向回归和只读在线 ETF 样本验证。
- [ ] 更新文档并以 `feat(gxquotes): add ETF catalog integration` DCO 提交。

### Task 4: 普通指数目录与行情接入

**Files:**
- Modify: `examples/gxquotes-data-source/universe.py`
- Modify: `examples/gxquotes-data-source/provider.py`
- Modify: `backend/tests/test_gxquotes_provider.py`
- Modify: `backend/tests/test_index_sync_custom_daily.py`
- Modify: `examples/gxquotes-data-source/README.md`

**Interfaces:**
- Consumes: Action 10006 `markettype=JHSIND`、`routemarkets=0,1,103`。
- Produces: 普通指数目录；现有核心指数、监控规则和按需标的继续通过 `get_realtime_indices` 消费。

- [ ] 写目录分页、重码隔离、核心指数/北证指数样本和失败测试并确认 RED。
- [ ] 实现普通指数目录，不新增长期全市场指数分钟归档。
- [ ] 跑离线定向回归和只读在线普通指数样本验证。
- [ ] 更新文档并以 `feat(gxquotes): add index catalog integration` DCO 提交。

### Task 5: 行业、概念、地域、风格板块目录

**Files:**
- Create: `examples/gxquotes-data-source/boards.py`
- Modify: `examples/gxquotes-data-source/provider.py`
- Modify: `backend/tests/test_gxquotes_provider.py`
- Modify: `examples/gxquotes-data-source/README.md`

**Interfaces:**
- Consumes: Action 10007，market 44，subtype 0/1/2/3，属性 906 及必要关联子属性。
- Produces: `Provider.get_board_catalog(category: str) -> list[dict]`，主键为 `gxquotes:{category}:{code}`。

- [ ] 逐类别写参数、分页、唯一性、字段归一化和错误测试并确认 RED。
- [ ] 实现类别隔离的板块目录，不将 market 44 映射为交易所后缀。
- [ ] 跑离线定向回归和每类一个只读在线样本。
- [ ] 更新文档并以 `feat(gxquotes): add board catalogs` DCO 提交。

### Task 6: 板块成分与反向关联

**Files:**
- Modify: `examples/gxquotes-data-source/boards.py`
- Modify: `examples/gxquotes-data-source/provider.py`
- Modify: `backend/tests/test_gxquotes_provider.py`
- Modify: `examples/gxquotes-data-source/README.md`
- Modify: `docs/validation/gxquotes-provider.md`
- Modify: `docs/design/gxquotes-integration-plan.md`

**Interfaces:**
- Consumes: Action 10005 板块成分；Action 10000 的 900/901/923 关联属性。
- Produces: `Provider.get_board_members(category: str, code: str) -> list[dict]` 与 `Provider.get_stock_boards(symbols) -> list[dict]`。

- [ ] 写 `block.include=0`、分页、板块自身排除、900/901/923 子属性、删除成员替换语义和错误测试并确认 RED。
- [ ] 实现目录→成分和股票→板块双向校验接口；扩展快照按类别原子替换。
- [ ] 跑全部 GXQuotes、能力矩阵、同步、扩展数据测试，Ruff、文档严格构建、前端构建和只读在线交叉样本。
- [ ] 更新验证报告和安装/回滚说明，以 `feat(gxquotes): add board membership integration` DCO 提交。
