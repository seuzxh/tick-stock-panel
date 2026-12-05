# GXQuotes 财务接口处置

任务：QUANT-142。更新：2026-11-30。
结论：财务五表证据不足，所有财务取数入口明确不可用。
仅允许 GXQuotes；TickFlow、Fuyao 和其他旧源均不调用。
旧配置保留用于展示，但不授能、不试拉、不同步。
第二轮审核未通过；本轮补正后再次送审，不预填通过。

## 输入与证据

- 初始代码基准：`2b1dfeedb56499ac1bf483f0802085df210ca8a1`。
- 本轮集成基准：主分支 `62ed118a`，合并提交 `f8603204`。
- [QUANT-119 初始方案](https://github.com/seuzxh/tick-stock-panel/blob/2b9be6adb4c70c75667d8064c9d60033c9109e3e/docs/gxquotes-integration-research.md)。
- [QUANT-120 能力清单](https://github.com/seuzxh/tick-stock-panel/blob/ee8d02ce03e2e3779f36a6ff5abd2344a19d72b1/docs/gxquotes-capability-matrix.md)：第 2、4.3、9.4 节。
- GXQuotes 固定核验版本：`2bbda33a940d6a53a1a5a0ece12191add03a4541`。
- 本任务描述修订 1 明确禁止全部旧源。
  该要求替代初版“保留已选 TickFlow”的行为。

本次未调用真实网关。
下表引用上游报告，不把候选属性视为实测报表。

| 标准表 | 上游候选属性 | 尚缺证据 |
| --- | --- | --- |
| metrics | FinanceDate、近四季度每股收益 | 指标覆盖、报告期、公告日、历史及修订口径 |
| income | 近四季度盈利标量 | 单期收入、成本、报告版本及生效时间 |
| balance_sheet | Last4QNetAsset | 资产负债明细、报告期及公告日 |
| cash_flow | Last4QOperCash | 单期经营、投资及筹资现金流与公告日 |
| shares | TotalEquity、TradableAShares | 历史股本、变动生效日及公告日 |

FinanceDate 不等于公告日。
LastNoticeDate 的文档范围不能推广至全部 A 股。
重新开放须逐表验证字段、单位、时间及修订历史。

## 当前行为与调用方契约

| 入口 | 结果 |
| --- | --- |
| 财务偏好 | 沿用共用 getter；失效值保留，不回退 |
| 能力矩阵 | 所有来源的财务候选为空，usable=false |
| 能力探测和旧缓存 | 不探测 TickFlow 财务；撤销已有 FINANCIAL，不接受插件自报 |
| `_financial_is_custom()` | 来源不可用时返回 False |
| 财务状态 API | available=false，tables={}；新增可选 reason 和 historical_turnover_reason |
| 五表查询、分析及同步 API | HTTP 503，detail 明确不可用 |
| 设置页财务试拉 | 创建 provider 前返回 503，包括临时配置 |
| 定时、直接及后台同步 | 同步前拒绝，不更新文件及成功时间 |
| 本地财务和历史股本 | 返回空表；仓库旧股本缓存不可消费 |
| 财务因子快照 | 返回 None，沿用缺数据处理，不补零 |
| 助手财务同步 | started 跟随调度器结果；拒绝原因写入 note |
| 助手只读状态 | 提示来源不可用，不引导同步旧源；隐藏旧同步时间 |

保持已有响应结构；503 沿用 HTTPException 的 detail。
助手同步仍返回 started/kind/table/detail/note。
调用方须检查 started，不得把工具调用完成当成同步启动。
财务页与数据管理页显示状态 API 的原因，隐藏无效同步入口。
设置页将财务标为“已停用”，不提示升级解锁。
个股分析、因子分析与助手不再引导同步或切换旧源。

## 架构及数据边界

属于 L3 核心最小改动。
沿用 provider、同步服务、能力矩阵和缓存机制。
共用 `app/data_providers/financial.py` 执行来源检查。
不新增依赖、数据库或数据表结构。

旧文件不删除、不迁移、不重新标注来源。
磁盘统计仍可统计原始文件，但财务卡不把旧行数展示为可用数据。
不自动重算已落盘分区。后续重算、日 K 修补及增量计算
对历史日期的换手率输出 null；当日仍使用当日流通股本。
不采用“当前股本回算历史”的新口径，不要求全量重算。
已有历史分区保留原值，新计算分区可能为空；两者不能视为覆盖完整。
依赖换手率的筛选与回测可能缺少有效样本，调用方不得把 null 当成零。
状态 API、财务页及数据管理页明确提示历史股本不可用。
这不删除旧数据，不把缺失换手率补零，不读取旧财务股本。
本地历史合并与排序算法保留，生产门控关闭。
部分算法测试使用替身隔离门控，只证明算法契约。
这些测试不证明旧源仍能在产品入口使用。

本补丁不再有线上正常财务取数路径。
“正常、空表、异常”测试验证旧 provider 均不被调用。
不以空表返回冒充成功同步，也不拿当前属性补历史报表。

## 审核与修复记录

| 日期/版本 | 结果 |
| --- | --- |
| 2026-11-28 / a0db75f1 | 初版交付，73 项测试通过 |
| 2026-11-28 / 审核报告 | 未通过：授能、辅助判定、助手误报及文档记录缺口 |
| 2026-11-28 / c78b7db5 | 解决主分支冲突，115 项测试通过；未声称审核项已解决 |
| 2026-11-29 / 29eea77d | 落实禁止全部旧源，127 项测试通过 |
| 2026-11-30 / 第二轮审核 | 未通过：8 项测试退化、历史换手率静默改口径；另有 3 项 P2 |
| 2026-11-30 / 本轮补正 | 历史换手率留空，修复算法测试隔离、探测推断、卸载检查及不可用提示；待复审 |

首轮 P1-1：本报告记录审核、修复与复测，外部复审不预填通过。
首轮 P1-2：能力增广撤销 FINANCIAL，辅助判定自身拒绝。
首轮 P1-3：助手不再把 started=false 改写为 true。
首轮 P2：同步隐藏助手旧同步时间，并提示来源不可用。
复现命令明确安装现有 dev 依赖。
额外发现：设置页试拉绕过财务 API，已一并门控。

## 第二轮问题处置

- P1-1：修复前在本机复现 8 failed、69 passed。公告日门控
  4 项和原子写 1 项仅隔离来源门控，保留原算法断言。
  增量计算 2 项及修补 1 项使用生产门控，直接计算与落盘结果一致。
- P1-2：按验收要求选择“缺失能力明确不可用”。
  不接受以当前流通股本回算历史。新增生产测试同时覆盖空历史、
  残存旧股本和当日日期，验证历史换手率为 null、当日数值不变。
- P2-1：WebSocket 推断仅依赖批量分时能力，
  不再等待已删除的财务探测；模拟探测验证不请求财务且保留推断。
  本项保持其他能力原行为，不新增旧源业务请求。
- P2-2：卸载引用检查忽略已停用财务路由。
  其他活跃能力仍阻止卸载，不清空偏好、不整体恢复 TickFlow。
- P2-3：财务页、数据页、设置页、因子分析、个股分析、
  助手统一说明不可用，不建议付费、同步或切换旧源。
  页面测试覆盖缓存仍残留旧财务能力的情况。

## 验证

首次新增的 12 项审核回归在修复前全部失败。
修复后通过，并补充缓存、探测和设置试拉测试。
测试数据目录与生产数据隔离。

在 backend 目录执行：

```bash
DATA_DIR="$PWD/../../quant142-test-review" uv run --frozen --extra dev pytest \
  tests/test_gxquotes_financial.py tests/test_financial_shares.py \
  tests/test_fundamental_factors.py tests/test_custom_financial_provider.py \
  tests/test_fuyao_financial.py tests/test_capability_matrix.py \
  tests/test_assistant_financials_order.py tests/test_assistant_actions.py \
  tests/test_external_source_routing.py tests/test_financial_review.py \
  tests/test_capability_augment.py -q --tb=short
```

2026-11-29 结果：127 passed（7.58 秒）。
覆盖旧配置、重复请求、缓存授能、助手拒绝、后台调度、
设置试拉及外部包冷启动、升级与回滚。

```bash
uv run --frozen --extra dev ruff check \
  tests/test_financial_review.py tests/test_gxquotes_financial.py \
  tests/test_financial_shares.py tests/test_assistant_financials_order.py \
  app/data_providers/financial.py app/data_providers/capabilities.py
 git diff --check
```

以上静态检查通过。
2026-11-29 修改文件完整 Ruff 检查有 34 项既有告警。
与本轮集成基准按文件、规则和消息比较，无新增告警。
未扩大范围清理既有告警。

## 第二轮验证（2026-11-30）

环境：Linux、Python 3.13.15、Polars 1.44.1；
沿用锁文件和 dev 依赖，DATA_DIR 指向仓库外独立目录。
主分支对照固定为 62ed118aeaed207ebb0069010072cf9886c1ac49。

| 检查 | 结果 |
| --- | --- |
| 第二轮原失败组，修复前 29eea77d | 8 failed、69 passed |
| 同组主分支对照，同一虚拟环境 | 77 passed（9.60 秒） |
| 财务及相关管道合并回归（下列 16 个文件） | 232 passed（14.26 秒） |
| 新增状态原因断言复测 | 22 passed（0.81 秒） |
| 前端全部测试，含新增页面测试 | 134 文件、998 passed |
| 前端 TypeScript 与生产构建 | 通过；保留已有浏览器数据与分块大小警告 |
| 本轮 Python 修改文件 Ruff | 24 项既有告警；按文件、规则、消息对照 29eea77d，新增 0 项 |
| 新增回归及股本算法测试 Ruff、git diff --check | 通过 |

后端定向命令（backend 目录）：

```bash
POLARS_MAX_THREADS=4 DATA_DIR="$PWD/../../quant142-test-review" uv run --frozen --extra dev pytest \
  tests/test_gxquotes_financial.py tests/test_financial_shares.py \
  tests/test_fundamental_factors.py tests/test_custom_financial_provider.py \
  tests/test_fuyao_financial.py tests/test_capability_matrix.py \
  tests/test_assistant_financials_order.py tests/test_assistant_actions.py \
  tests/test_external_source_routing.py tests/test_financial_review.py \
  tests/test_capability_augment.py tests/backtest/test_custom_factor_mining.py \
  tests/test_atomic_parquet_writes.py tests/test_enriched_incremental_memory.py \
  tests/test_precise_daily_repair.py tests/test_provider_routing_no_fallback.py -q
```

前端命令（frontend 目录）：

```bash
pnpm install --frozen-lockfile
pnpm exec vitest run --maxWorkers=4
pnpm build
```

完整后端测试命令（backend 目录）：

```bash
POLARS_MAX_THREADS=4 DATA_DIR="$PWD/../../quant142-test-full-limited" \
  uv run --frozen --extra dev pytest tests -q --junitxml=../../r2-full-limited.xml
```

完整运行收集 5315 项：5296 passed、8 failed、10 skipped、
1 xfailed，耗时 994.17 秒。没有人为排除测试。
此前不限线程的全量尝试在引擎用例期间中断，
该次 1672 passed 不作为完整测试证据。

8 项失败的处置：

| 失败项 | 对照与处置 |
| --- | --- |
| test_provider_routing_no_fallback.py 的财务删除/卸载 2 项 | 旧断言要求 409，与 P2-2 的清理目标冲突。改为断言 200、执行清理且偏好不变；其他能力仍断言 409。该文件全部 25 项通过，纳入最终 232 项回归。 |
| test_auth_env_bootstrap.py::test_bootstrap_recovers_compose_interpolated_password_from_raw_env | 主分支同环境复现；该文件 1 failed、1 passed。 |
| test_ext_pull_time_window.py 的默认日期、显式日期 2 项 | 主分支同环境复现；该文件 2 failed、3 passed。 |
| test_pipeline_status.py::test_jobs_snapshot_is_bounded_sorted_and_clearable | 主分支同环境复现；该文件 1 failed、8 passed。 |
| test_upgrade_guard.py::test_live_backup_follows_reverts | 主分支同环境复现；该文件 1 failed、26 passed。 |
| test_upgrade_guard.py::test_failed_snapshot_keeps_previous_files_and_state[hash] | 间歇失败。当前分支单文件复跑 27 passed；主分支针对该项复跑第 4 次再次失败，前 3 次通过。 |

主分支对照使用同一虚拟环境，并将 PYTHONPATH 指向独立的
62ed118a 工作树。6 项既有失败对应的生产文件与测试未在本 PR 修改。
本轮不扩大范围修复它们。

完整套件记录包含修正前的两项卸载旧断言。
之后只改这两项测试契约，未再改后端生产逻辑；
用包含该文件的 232 项相关套件验证最终状态。
没有把这个结果表述成“全量全部通过”，也未再次重复完整套件。

[PR #6 检查入口](https://github.com/seuzxh/tick-stock-panel/pull/6/checks)。
上一版 backend 检查失败已核实；新提交触发的持续集成结果待确认，
不能用本地结果代替远端通过结论。
本轮补正并入末次财务修复提交，PR 保持 4 个提交；
旧审核版本 29eea77d 的记录保留，最终版本以交付评论的提交号为准。

旧档位静态声明与门控后的算法代码继续保留。
静态声明不授予财务能力，不能据此恢复旧源。

## 遗留及回滚

未验证：真实网关财务五表、浏览器实机及部署环境。
未执行：部署、历史重算及数据清理。
GXQuotes 财务仍需上游补证据，本单交付明确不可用。
外部复审及 QUANT-124 全链路验证待进行。

回滚代码无需数据迁移。
旧版本会重新允许部分旧源，因此不能将代码回滚当作
满足当前“禁止全部旧源”验收的生产方案。
