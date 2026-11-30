# GXQuotes 五档盘口处置

QUANT-141；2026-11-30；交给 Review 和 QUANT-124。
结论：GXQuotes 五档暂不可用。
所有五档业务入口禁止请求旧源；不宣称真实行情接入。

## 输入与证据

- 代码基准：`2b1dfeedb56499ac1bf483f0802085df210ca8a1`。
- 能力清单：`ee8d02ce03e2e3779f36a6ff5abd2344a19d72b1` 的 `docs/gxquotes-capability-matrix.md`，第 2、3、4.3、9 节。
- 方案：`2b9be6adb4c70c75667d8064c9d60033c9109e3e` 的 `docs/gxquotes-integration-research.md`，第 6.1 节；QUANT-119 用户已确认薄分支。
- GXQuotes 文档基准：`2bbda33a940d6a53a1a5a0ece12191add03a4541`。
  上游清单引用项目 `docs/API/中焯官方文档/行情3.0股票属性ID_v1.229.md`。
- 本轮依据上游清单判断缺口，未另调网关，未用 gxquotes 技能替代项目文档。

| 核对项 | 上游证据及局限 | 本次处置 |
| --- | --- | --- |
| 五档价格 | `10000/24 Gear10`，单股盘后前五档非零；后五档为零 | 不声明十档或全市场五档能力 |
| 数量 | GXQuotes 为股；TSP 盘口为手；235 股应为 2.35 手 | 不新增未验证转换器；测试保证既有小数手数不取整 |
| 时间戳 | 快照时间字段有冲突；服务器时间不能替代行情时间 | 不将查询时间包装为 GXQuotes 行情时间 |
| 停牌 | 无停牌样本证据 | 不将零量判为停牌或真封板 |
| 市场覆盖 | 仅单证券盘后样本；盘中、北交所等未验 | 五档维持不可用，不纳入上线范围 |

## 实现与兼容

五档矩阵固定 effective=gxquotes、usable=false、候选为空。
保留原偏好作配置记录，不写运行配置。
即使旧偏好为 TickFlow/Fuyao，或插件自行声明 depth5，也无法解锁。
服务直接取数同样返回空结果，禁止绕过门控。
其他数据集仍由各自任务处理。

手动修正、启用监控、轮询间隔和定版时间接口统一返回 HTTP 503。
错误说明 GXQuotes 五档尚未核验；关闭监控仍可执行。
看板、连板梯队、配置卡和封单提示统一显示不可用。
缺能力时内存、历史文件、就绪状态和数据年龄均不作为可用盘口展示。
保留历史文件，不迁移、不删除。

合成夹具解除能力门控后，验证底层缓存行为：
- 无涨跌停目标属于成功空快照，不再遮蔽历史。
- enriched 为空属于输入尚未就绪，不标记行情源故障。
- 有目标但源返回空或异常，标记不可用；有效返回可恢复。
- 委托量保存为 Float64，2.35 手和 0.25 手重启后不截断。
- 旧 Int64 文件仍可读取。文件路径、字段名、原子写机制不变。

未新增 GXQuotes 适配器、依赖、数据库表或轮询器。
本次属于核心服务修复；外部插件无法修复宿主缓存与门控。

## 审核、修复与复测

首次交付：76d473b0。
首次审核评论：01a2209e-4fe2-7955-b2fe-30e38bad8277。
结论未通过：空名单误判故障、Int64 截断手数。
另需统一设置接口门控、提示和审核记录。
后续验收明确禁止显式旧源调用。

冲突修复：097b06a4，合入 main@732f85d2。
采用 QUANT-145 的 _configured_provider，保留显式配置。
该轮 86 项后端、9 项前端通过，但未修审核问题。

本轮合入 main@62ed118a，无文本冲突。
先补回归测试：7 项失败、11 项通过。
失败覆盖空名单、小数落盘和五种路由绕过。
修复后扩展输入为空、设置写入前阻断、关闭监控及旧文件兼容。
相关后端共 94 项通过。
旧源批量路由测试改为禁止请求断言；通用字段映射测试保留。
本轮开发自测通过，独立复审仍待 Review；不代写审核通过。

## 验证命令

在仓库根目录执行：

```bash
uv run --frozen --project backend pytest \
  backend/tests/test_gxquotes_depth5.py \
  backend/tests/test_custom_depth_provider.py \
  backend/tests/test_depth_continuous_trading.py \
  backend/tests/test_capability_matrix.py \
  backend/tests/test_capability_augment.py \
  backend/tests/test_limit_ladder_names.py \
  backend/tests/test_limit_ladder_ext_timeseries.py \
  backend/tests/test_provider_routing_no_fallback.py -q
# 94 passed
pnpm --dir frontend install --frozen-lockfile
pnpm --dir frontend exec vitest run src/components/data/DepthConfigCard.test.tsx src/pages/settings/DataSources.routing.test.tsx
pnpm --dir frontend build
git diff --check
```

前端 3 项测试通过；TypeScript 与 Vite 构建通过。
保留现有 React act、Browserslist 陈旧及大分块提示。
差异空白检查通过。
新增及改动测试、depth_service.py、capabilities.py 的 Ruff 通过。
settings.py 仍有四项原有告警，未改无关代码。
测试使用合成夹具，不证明真实网关覆盖。

## 未验证与回滚

真实网关、盘中更新、停牌、多市场、浏览器截图与窄屏人工操作未验证。
五档维持不可用，等待独立审核；未合并 PR、未部署。
后续启用需补足上述行情证据及适配验证。
回滚可还原代码，无历史文件迁移。
旧代码会恢复旧源调用和缓存风险，不能视作 GXQuotes 上线许可。

## 2026-11-30 二次复审修复

Review 在评论 `01a22932-6106-70f7-9015-553a22ad7eb6` 确认首次必改已闭环，
但指出冷升级契约测试失败及落盘异常误标源故障，结论仍为未通过。
此前交付仅报告局部测试，未披露后端 CI 失败，证据不完整。
旧头 `d4a7b14e` 的后端 CI 确认为失败：
https://github.com/seuzxh/tick-stock-panel/actions/runs/46276600542/job/141389135365
审核报告区分了本 PR 引入的冷升级失败与 main 既有两项时窗失败。

本轮修复：
- 冷升级测试明确五档唯一例外；其余六类仍覆盖安装、升级、回滚和失败升级。
  自装源的 depth5 不再可路由，这是本项目仅用 GXQuotes 的预期行为。
- 仅取数阶段的异常标记行情源故障，落盘异常继续抛出，但不遮蔽有效内存。
  在取数阶段验证返回记录类型，保留错误返回的失败与恢复语义。
- 试拉接口对 depth5 返回 503，不解析、不创建或调用旧源。
  ladder 规则创建统一使用五档门控，TickFlow 套餐不能放行。
- 两个涨跌停标志列均缺失时返回输入未就绪；清除重复不可用文案。

开发阶段先复现三项失败，再补充规则门控测试。
第三轮独立复审确认：四项新增回归在旧头均失败，在新头均通过。
相关测试命令：

```bash
uv run --frozen --project backend pytest backend/tests/test_gxquotes_depth5.py backend/tests/test_external_source_routing.py -q
uv run --frozen --project backend pytest backend/tests -q
```

缓存兼容边界补充：Float64 与历史 Int64 仅验证了服务按单文件读取。
Review 的混存探针发现：DuckDB 通配视图的部分谓词可能误筛；
Polars 目录通配读取可能发生 SchemaError。
当前五档禁用，业务不会写入新数据；本轮不迁移或改写历史文件。
未来启用前，必须统一目录读取类型或另行授权迁移，并交 QUANT-148 评估。
这不属于已通过的目录级兼容保证。

本轮未修改前端，沿用上一头前端构建证据；真实行情仍未验证。
独立复审待 Review，开发自测不替代验收结论。

专项结果：五档与冷升级 29 项通过；监控规则及能力矩阵等关联 45 项通过。
45 项的复现命令：

```bash
uv run --frozen --project backend pytest \
  backend/tests/test_monitor_etf.py \
  backend/tests/test_monitor_group_scope.py \
  backend/tests/test_capability_matrix.py \
  backend/tests/test_depth_continuous_trading.py -q
```
新增测试和五档服务 Ruff 通过，差异检查通过。
settings.py 保留 4 项、monitor_rules.py 保留 8 项基准告警，无新增告警。

全量结果（Python 3.13，本地）：5279 passed、7 failed、10 skipped、1 xfailed，1173.47 秒。
此全量进程收集了当时的测试；随后补充的规则门控测试已纳入最终 29 项专项复测。
未宣称全量通过。失败项及对照如下：

| 失败项 | 当前分支四文件复测 | main@62ed118a 同环境复测 |
| --- | --- | --- |
| test_ext_pull_time_window 两项 | 均失败 | 均失败 |
| test_task_registry::test_orphan_running_pruned_on_read | 失败 | 失败 |
| test_pipeline_status::test_jobs_snapshot_is_bounded_sorted_and_clearable | 通过 | 失败 |
| test_upgrade_guard::test_live_backup_follows_reverts | 失败 | 失败 |
| test_upgrade_guard::test_failed_snapshot_keeps_previous_files_and_state[hash] | 通过 | 通过 |
| test_upgrade_guard::test_failed_upgrade_state_commit_preserves_previous_archive | 通过 | 通过 |

四文件对照复测：当前分支 42 passed / 4 failed；合并基线 41 passed / 5 failed。
两项 upgrade_guard 全量失败未在局部复测重现，原因未确定。
这些失败涉及的实现和测试相对合并基线均无改动，不能把偶发通过当成已修复。
本 PR 引入的冷升级回归已修复；上述范围外问题仍待独立处理。
未扩大范围修复、创建任务或改写历史缓存。

## 2026-11-30 第三轮复审结论与 CI 补录

Review 在评论 `01a22bf6-9b25-7c6a-b8c1-fe4d6f3a6f89` 给出结论：通过。
审核对象为 `ffc690f5a9b2753bb182fba711085a5547b79508`。
上一轮通过条件全部满足，无必改功能问题。
本节取代前文“独立复审待 Review”的当时状态。

独立复审报告：`quant-141-rereview-report-r3.md`，见上述评论附件。
报告记录专项 29 项、关联超集 552 项、前端 999 项及构建通过。
四项新增回归在旧头失败、新头通过；冷升级重复检查三次通过。
这些为 Review 独立验证结果，本轮未重复运行功能测试。

开发方本轮核对上述提交的 GitHub Actions：
[后端 CI 日志](https://github.com/seuzxh/tick-stock-panel/actions/runs/46347426783/job/141612920663)。
结果为 **2 failed, 5279 passed, 16 skipped, 1 xfailed**。
仅失败：
- `test_ext_pull_time_window.py::test_default_landing_date_is_the_beijing_date`
- `test_ext_pull_time_window.py::test_an_explicit_target_date_still_wins`

两项均为 main 既有失败；冷升级回归已消除。
其余七项检查通过，包括前端、四种独立引擎环境、Windows 锁恢复与 DCO。
开发机另五项失败在此 CI 及 Review 机器上均未复现，原因仍未确定。
不得将技术复审通过写成后端全量 CI 通过。
本轮仅修改文档；以上 CI 结果绑定已审核代码提交，不冒充后续文档提交的检查结果。

按复审要求更新文首日期，补全 45 项命令，并澄清四项回归的独立验证。
本次不改功能、不迁移历史文件、不合并或部署。
负责人仍需决定是否接受五档缓存 Float64 类型变更。
技术复审通过不代替该决定；混存目录风险继续适用。
是否另建单处理基线失败及本地偶发失败，也留给负责人决定。
