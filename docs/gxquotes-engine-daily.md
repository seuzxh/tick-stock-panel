# 研究任务采集 GXQuotes 原价日 K

## 使用方法

1. 在工作台设置中配置内置 GXQuotes 网关，也可由部署者设置 `KLINE_API_BASE_URL`。本地保存的网关优先。
2. 在「设置 → 数据源」中明确选择 GXQuotes 作为日 K 来源。工作台的默认路由无法代替这一步。
3. 在引擎研究采集任务中使用 `kind="tsp_daily"` 和 `expected_provider="gxquotes"`，指定交易日历版本、股票代码与交易所、标的映射及完整交易时段。请求使用 `cn.equity`、`equity`、`1d` 和 `raw`。
4. 预检通过后提交，采集完成后检查快照的覆盖状态和缺失日期。[引擎研究使用说明](engine-platform/workbench-research-jobs.md)

工作台在预检与执行时核对工作区、显式选择和日 K 能力。研究进程按需加载内置插件，用独立连接采集。计划锁定适配器版本、原价声明、网关配置摘要、日历、标的映射及运行依赖，网关地址和凭据留在本机。执行前后若更换来源或网关，需要重新预检。采集期间每次请求都会检查取消状态、迁移状态和配置变化。

## 快照口径与错误

- 交易日按各交易所日历分页，覆盖单位是每只股票的每个交易日。缺少部分记录为 `partial`，全部缺失为 `empty`。重复、越界、证券不匹配或价格非正均会使采集失败。
- 原价与成交额用人民币元。内置插件返回的成交量以手计，写入研究快照时每手转换为 100 股，例如 12.5 手对应 1250 股。
- 快照记录 `latest_reconstruction`，可见时间取实际采集时间。严格历史回测与尚未结束的日线会触发 `FUTURE_INFORMATION`。
- 缺少明确选择或来源不可用时返回 `SOURCE_UNAVAILABLE`，配置冲突返回 `DATA_CONFLICT`。网关 HTTP 401、403 对应 `AUTHENTICATION_FAILED`，429 对应 `RATE_LIMITED`。研究任务不会自动换源或用本地日 K 补缺。

## 早期接入记录（QUANT-146）

以下记录描述 2026-11-28 的外部 Python 数据源包及当时的验证结果。当前内置 GXQuotes 采集以本文前两节为准。

### 结论与边界

GXQuotes 外部 Python 数据源包暂不可用于独立引擎日 K。
预检和提交返回明确提示，不改用 TickFlow，也不读取本地行情缓存。
未配置或空值不再隐式选择 TickFlow。

本次属于 L3：直接修改核心源码的最小补丁。
现有扩展点不能改变引擎入口的默认来源与错误映射。
不新增适配器、依赖、数据表或配置迁移。
不部署，不扩展研究引擎架构。

### 固定输入

- 代码基准：`2b1dfeedb56499ac1bf483f0802085df210ca8a1`。
- 方案：`2b9be6adb4c70c75667d8064c9d60033c9109e3e` 的
  `docs/gxquotes-integration-research.md`，第 6.1 节第 9 项。
- 上游：QUANT-119、QUANT-120；交付使用方：QUANT-124。
- 术语沿用方案分支的 `docs/术语表.md`，本次未引入新术语。
- 以“不支持外部 Python 包”为处置依据；未声称核验 GXQuotes 实时网关。

### 根因与调用链

`POST /api/engine-jobs/preview` 和 `POST /api/engine-jobs`
均通过任务管理器冻结输入，再调用 `preparation.source_provider`。
`tsp_daily` 分支进入 `routed_daily.open_daily_source`。
执行时也通过同一来源工厂重新验证配置。

原 `configured_daily_data_provider()` 在字段缺失或空值时返回 `tickflow`。
若旧任务同时指定 `expected_provider=tickflow`，默认来源会通过校验。
外部 Python 包已有拒绝分支，但接口将其统一显示为“引擎制品校验失败”。
用户无法区分来源不可用与制品损坏。

### 实现与契约

| 输入状态 | 行为 |
| --- | --- |
| 偏好字段缺失、空值、空白或非字符串 | `SOURCE_UNAVAILABLE`，要求明确选择来源 |
| 当前来源与 `expected_provider` 不同 | `DATA_CONFLICT`，要求重新检查输入 |
| 来源缺失或日 K 能力不可用 | `SOURCE_UNAVAILABLE`，引导检查配置与能力 |
| 外部 Python 包已声明日 K | `UNSUPPORTED_CAPABILITY`，明确首版不可用 |
| 已验证的声明式 HTTP 日 K | 沿用原 `CNDailyProvider` |
| 显式选择的现有内置来源 | 沿用原适配器；不是失败时的备用来源 |

上述来源错误仍返回 HTTP 409，保留 `detail.code` 与 `detail.message`。
只有 `DailySourceError` 的固定安全文案可透传。
其他引擎异常继续隐藏内部文本，避免暴露凭据与路径。
调用方无需调整字段或状态码。

前端沿用 `JobForm` → `ErrorNotice` → `errorMessage`。
检查失败时显示来源提示，不出现提交按钮。
正常检查计划继续展示数据集及 `expected_provider`。
冻结计划保存来源声明和配置摘要，执行时检查配置变化。

### 缓存、兼容和恢复

`tsp_daily` 在创建适配器、规划采集和网络请求前执行来源检查。
拒绝路径不创建研究任务，不打开 `RepositoryDailyProvider`。
没有增加从本地日 K、enriched 或旧 TickFlow 缓存补数据的分支。

已有显式配置与原适配器保持兼容。
旧配置缺少日 K 来源时，用户需在设置页明确选择后重新检查。
不自动写回偏好，不清理或迁移用户数据。
冻结计划运行时若来源变更，会失败而非改用其他来源。
已封存数据的发布重试沿用原制品，不重新抓取行情。

显式 `tsp_repository_daily` 是独立的本地归档输入，仍按原契约工作。
它不被当作 GXQuotes 来源，也不作为 `tsp_daily` 的备用路径。
本单不证明存量归档的供应商纯度。
全项目缓存与历史来源隔离仍由 QUANT-124 验证。

### 验证记录

验证日期：2026-11-28；环境：Linux、本仓锁定依赖。
所有供应商数据均为测试夹具，未访问真实行情网关。

- 修改前原模块：43 项通过。
- 新增来源回归在修复前：9 项失败，复现默认来源及模糊提示。
- 修复后已验证：

| 目录 | 命令 | 结果 |
| --- | --- | --- |
| `backend` | `uv run --frozen --extra dev pytest tests/test_engine_routed_daily.py tests/test_engine_jobs.py tests/test_engine_schedules.py -q` | 98 项通过，408.36 秒 |
| `backend` | `uv run --frozen --extra dev ruff check app/services/engine_jobs/routed_daily.py app/api/engine_jobs.py tests/test_engine_routed_daily.py` | All checks passed |
| `frontend` | `pnpm exec vitest run src/custom/tivelo/Research.test.tsx` | 49 项通过 |
| `frontend` | `pnpm build` | 通过 |
| 仓库根目录 | `git diff --check` | 通过 |

既有提示：后端有 1 条 Polars 日期转换弃用警告。
前端构建提示部分产物大于 500 kB，未作无关拆包。

前端组件测试覆盖不可用提示与禁止提交。
后端接口测试同时覆盖预检、直接提交与未创建任务。
拒绝路径使用断言禁止 TickFlow 适配器与本地仓库被打开。
原测试继续覆盖正常来源、空数据、401、429、异常返回、配置变化、
执行进程、导出和封存制品重试。

### 限制、回滚与审核

未验证：真实 GXQuotes 包与网关、浏览器截图、部署环境。
界面证据为组件测试，不能替代实机联调。
没有支持外部 Python 包的新增能力。

回滚代码补丁即可恢复原行为，无数据迁移需要撤销。
但回滚会恢复缺省来源行为与模糊错误提示，应避免用于正式切换。
升级上游时重点复核 `open_daily_source` 与 API 错误映射。

作者自检与自动化验证已完成，交 Review 审核。
本报告不代表审核已通过；审核意见和后续修复需在此补录。
