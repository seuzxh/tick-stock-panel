# 旧同花顺概念入口停用修复

任务：QUANT-152。验证日：2026-11-30。

## 结论与版本

旧预设 `ext_gn_ths` 的拉取与快照读取已停用。
时序变体仍有三处旧数据直读，详见第三轮复审。
删除 GXQuotes 配置不再恢复旧入口。
旧文件保留，不迁移数据库。

开发基线与 QUANT-151 报告一致：
`62ed118aeaed207ebb0069010072cf9886c1ac49`。
检出时 HEAD 与 origin/main 均为此提交。
两者针对修复文件无差异。
方案依据为 QUANT-119：
`2b9be6adb4c70c75667d8064c9d60033c9109e3e:docs/gxquotes-integration-research.md`。

## 根因与改动

`is_retired_concept` 原先检查 GXQuotes 配置是否存在。
配置删除后，四个既有调用方均不再拦截旧预设。
现在仅检查稳定预设 ID，保留原参数调用方式。
第二轮允许直接传入配置 ID，以覆盖配置缺失路径。
无需增加配置、依赖或新的扩展机制。

这是 L3 核心修复，仅改宿主共用判据。
外部后端扩展包继续沿用原注册与采集契约。
调用方无需调整，错误语义如下：

| 入口 | 既有调用点 | 停用结果 |
| --- | --- | --- |
| 快照及维度成员读取 | `api/ext_data.py:_read_ext_dataframe` | HTTP 409，明确提示停用 |
| 总览成分读取 | `services/market_overview_builder.py:_read_ext_rows` | 空列表 |
| 板块监控成分读取 | `services/sector_monitor.py:_read_ext_dataframe` | 空数据帧 |
| 手动及调度拉取 | `services/ext_pull.py:fetch_and_ingest` | ValueError，明确提示停用 |

路径均相对 `backend/app/`。
拦截发生在旧 Parquet 和总览行缓存读取之前。
不增加缓存，不改变写入、失效或通知流程。
即使旧预设重新启用，拉取仍被拒绝。
自定义 URL 若复用了 `ext_gn_ths`，同样被停用。
其他配置 ID 沿用原契约。

## 已验证

在 backend 目录执行，使用锁定的既有依赖。
没有修改依赖声明或锁文件。

1. 原测试：`uv run --frozen --extra dev pytest tests/test_gxquotes_concept.py -q`
   输出 `18 passed in 2.10s`。
2. 先增加回归测试，暂不修改业务代码。
   同命令输出 `9 failed, 23 passed in 1.83s`。
   配置删除和从未创建时，四入口各失败一次。
   新进程读取停用规则再失败一次。
   拉取测试以测试替身拦截旧源请求。
3. 修复后的最终概念测试：同命令。
   输出 `32 passed in 1.86s`。
   覆盖配置存在、删除、从未创建和新进程重启。
   使用有效旧 Parquet，并断言文件字节保留。
   GXQuotes 与自定义概念快照仍正常读取。
   既有扩展安装、重启及采集测试也通过。
4. 扩大关联测试：
   `uv run --frozen --extra dev pytest tests/test_gxquotes_concept.py tests/test_ext_data*.py tests/test_ext_pull*.py tests/test_sector_monitor.py -q`
   输出 `2 failed, 154 passed in 4.48s`。
   两项失败均位于 `test_ext_pull_time_window.py`。
   此处“基线”仅指开发起点，不代表历史行为正确。
   独立复审定位为 QUANT-123 的 `f18e8575` 引入。
   第二轮已修正夹具，详见下文。
   夹具传入无 `id` 的 `object()`，触发 AttributeError。
   将业务文件临时恢复为基线后单独重跑该文件，
   输出 `2 failed, 3 passed in 0.38s`，错误一致。
   恢复修复文件后继续验证，未修改范围外夹具。
5. 静态检查：
   `uv run --frozen --extra dev ruff check app/services/ext_data.py tests/test_gxquotes_concept.py --output-format concise`
   完整检查未通过：13 项业务文件历史告警，2 项测试历史导入告警。
   对基线和当前内容按告警编码、消息、数量比较，新增为 0。
   两文件 `ast.parse` 与 `git diff --check` 通过。

## 未验证与交接

未部署，未做浏览器联调或真实网关请求。
新进程测试验证持久化配置重载，不等同完整生产服务重启。
全链路验证仍由 QUANT-124 承担。
第一轮独立复审未通过。
第二轮对 `e6372cf5` 复审通过。
第三轮对 `4d59ed25` 复审通过，详见下文。
复审应核查整张任务与完整差异。
原时间夹具失败已在第二轮修正。
通过前不得视为 QUANT-124 已验收输入。

上游合并时须保留该稳定停用规则及四个调用点。
回退本补丁会重新暴露旧源，因此不建议单独回退。
若必须回退，应先停止相关服务并另行确认方案。


## 第二轮补修与验证（2026-11-30）

第一轮复审对象为 `b78a1f3d`。
Review@Mac Studio 于 2026-11-30 给出“未通过”。
证据为任务附件 `quant-152-review-round1.md`。
复审确认原判据正确，但发现两条 P1 绕过路径。
不能将本轮补修写成第一轮已通过。

| 复审项 | 本轮处理 | 验证 |
| --- | --- | --- |
| P1-1 测试拉取请求旧源 | `api/ext_data.py:test_pull` 请求前返回 409 | 三种 GXQuotes 配置状态，经 HTTP 测试客户端验证，无请求 |
| P1-2 扩展因子读取旧概念 | `factors/ext_factors.py` 配置枚举、注入配置及帧合并前过滤 | 字符串选项、数值因子、预热快照缓存、时序白名单均排除旧表 |
| 复查发现旧取值缓存及视图绕过 | `api/screener.py:_load_ext_value_maps` 在缓存和数据库读取前过滤 ID | 配置有无、缓存有无四组合覆盖；旧视图不得读取 |
| P2-1 时间夹具不满足配置契约 | 使用最小 ExtConfig 和临时目录 | 两项夹具恢复通过，时间断言保留 |
| 通用列测试复用旧预设 | 改为自定义概念表 ID | 原去重、时刻与多列接口断言保留 |

其他概念表的字符串列、数值列与字段选项均保留。
测试包括普通配置和显式注入的配置。
文件、数据库、缓存结构和写入机制未改变。
已存旧预设仍能管理，业务读取与请求均停用。

先在上一版业务代码运行新回归：
`uv run --frozen --extra dev pytest tests/test_gxquotes_concept.py -q --tb=short`
输出 `10 failed, 47 passed in 3.94s`。
随后增加取值缓存测试，修复前输出：
`3 failed, 1 passed, 57 deselected in 0.85s`。
这些失败均由测试替身或本地数据复现，无旧源联网。

最终关联验证，在 backend 目录执行：

```bash
uv run --frozen --extra dev pytest tests/test_gxquotes_concept.py tests/test_ext_data*.py tests/test_ext_pull*.py tests/test_sector_monitor.py tests/test_ext_factors.py tests/test_ext_columns.py tests/test_ext_backfill.py tests/test_ext_time_field_latest_session.py -q --tb=short
```

输出 `267 passed in 10.10s`。
新进程测试补充了测试拉取及扩展因子路径。
另跑 `uv run --frozen --extra dev pytest tests/test_ext_collector.py -q --tb=short`，
输出 `8 passed in 1.81s`，确认其他采集器预览契约。
Review 附件的复现测试另跑：12 项全部通过。
仅将其扩展源码定位改为当前仓库；断言保持原样。

静态检查覆盖本轮七个 Python 文件：
`ext_data.py` 服务、扩展数据 API、选股 API、扩展因子、概念测试、时间测试、通用列测试。
完整 Ruff 仍有 52 项历史告警。
按上一版与当前告警编码、消息及数量比较，无新增。
七文件语法检查通过；`git diff --check` 通过。

## 剩余范围与复审交接

P2-2 默认概念字段仍指向旧表，页面空标签提示未调整。
此项按独立复审要求交 QUANT-124 核对。
扩展行业 `ext_hy_ths` 不在本单范围，交 QUANT-118 决策。
未安装扩展时停用文案的页面指引，也留待全链路验证。
本轮未修改上述默认映射、行业数据或界面。

上次提交的 AI 尾注由 Multica 自动钩子加入。
本轮提交遵守禁止 AI 署名，不更改共享钩子配置。
已推送的历史提交不擅自改写。
第二轮独立复审结果见下文。
未合并、未部署，生产服务重启及浏览器联调仍未验证。


## 第二轮独立复审结论补录

2026-11-30，Review@Mac Studio 对 `e6372cf5` 给出：
“复审通过，未发现阻断问题”。
原始证据：任务附件 `quant-152-review-round2.md`。
原评论：`01a22a82-4c1b-74c1-b701-90cc96fa7128`。

复审确认两条 P1 与时间夹具均已修正。
复审者重跑关联267项、采集器8项、原复现12项，均通过。
复审者报告后端全量5227项通过。
19项失败、58项错误与基线失败测试ID一致。
上述全量结果来自独立复审，不是本轮作者复跑。

合并前文档条件是补录结论并补全入口表。
复审同时记录时序回补、视图回退等非阻断残留。
为满足旧源请求与旧缓存始终不可用，本轮继续封堵。
第二轮通过结论仅适用于 `e6372cf5`。

## 第三轮补修与完整入口清单

本轮继续复用 `is_retired_concept`，不增加依赖或存储结构。
回补在创建请求客户端及查交易日之前拒绝旧预设。
选股与自选在查询数据库视图之前按 ID 过滤。
板块轮动在读取旧快照或时序分区之前返回不可用。

| 入口 | 最终处理 | 验证依据 |
| --- | --- | --- |
| 快照、行、成员 | 共用读取函数返回 HTTP 409 | 概念回归与关联读取测试 |
| 序列接口 | 快照模式先返回 HTTP 400；时序模式不带日期返回 409；带日期仍直读 | 第三轮独立复审，带日期分支为已知限制 |
| 策略扩展时序读取 | 时序变体仍直接读取旧分区 | 第三轮函数级复现，已知限制 |
| 回测入口输入 | 时序变体仍直接读取旧分区 | 第三轮函数级复现，已知限制 |
| 总览成分、轮动成员 | 返回空列表，不读旧快照 | 原三状态回归 |
| 板块监控成员 | 返回空数据帧 | 原三状态回归 |
| 手动及调度拉取 | 共用采集入口抛出停用错误 | 服务及 HTTP 回归 |
| 测试拉取 | HTTP 409，不请求旧源 | 三状态及新进程回归 |
| 扩展因子、字符串选项、帧合并 | 过滤旧预设及注入配置 | 普通配置、注入配置、预热缓存回归 |
| 监控、告警、选股取值 | 按 ID 拦截缓存及视图读取 | 配置与缓存有无四组合回归 |
| 助手查询 | 复用读取函数，返回停用错误 | 独立复审调用链核查，非本轮端到端验证 |
| 历史回补 | 快照或时序模式均返回 HTTP 400，提示停用 | 六组合 HTTP 回归；断言无请求、无 Parquet 写入 |
| 选股与自选视图回退 | 配置缺失也不查询旧表视图 | 涨停、跌停、自选三个 HTTP 回归 |
| 板块轮动资金流 | 按 ID 返回 None，不读取旧文件 | 测试替身确认零次文件读取 |

回补残留的原触发条件：旧预设改为时序模式，并配置日期参数。
这条路径原先不经过正式采集入口，现已直接设防。
视图残留原先需手动删除配置文件且保留已注册视图。
现按 ID 拦截，不再依赖配置是否存在。

修复前，回补与视图回归输出9项失败。
轮动文件读取回归另输出1项失败。
所有复现使用本地数据或测试替身，未请求旧源。
修复后第一组相关验证126项通过。
最终扩大验证在 backend 目录执行：

```bash
uv run --frozen --extra dev pytest tests/test_gxquotes_concept.py tests/test_ext_data*.py tests/test_ext_pull*.py tests/test_sector_monitor.py tests/test_ext_factors.py tests/test_ext_columns.py tests/test_ext_backfill.py tests/test_ext_time_field_latest_session.py tests/test_ext_collector.py tests/test_sector_rotation*.py tests/test_watchlist*.py -q --tb=short
```

输出 `408 passed, 32 warnings in 14.57s`。
32项警告来自既有自选服务的 `datetime.utcnow()` 弃用提示。

本轮六个 Python 文件语法检查通过。
Ruff 对比上一版：7、5、27、10、2、0项告警。
各文件数量、编码及消息均一致，无新增告警。
`git diff --check` 通过。

## 第三轮独立复审结论补录

2026-11-30，Review@Mac Studio 给出复审通过。
结论仅对应 `4d59ed2556994f12bf4f784ac9305fac25e0192f`。
原评论：`01a22bfa-3fc8-7e48-be4d-4baaf44ed133`。
证据：任务附件 `quant-152-review-round3.md`。
复审报告已发布，随后运行因额度耗尽而失败。
运行失败不撤销已经发布的报告。
本次仅补录报告并更正入口清单，未修改业务代码。

复审者重跑关联408项通过，32条既有警告。
全量5237项通过，19项失败、58项错误。
77个失败项与基线一致。
这些数字来自独立复审，本次未重复运行测试。

复审将以下三处定为非阻断，本次记录为已知限制：
- `api/ext_data.py:ext_series`：时序模式且带日期时直读。
- `strategy/market_data.py:get_ext_timeseries`：时序表直读。
- `backtest/entry_inputs.py:EntryInputData.table`：回测输入直读。

路径均相对 `backend/app/`。
触发需将旧预设改为时序模式，并保留或导入分区数据。
当前拉取、测试拉取和历史回补均不能填充这些分区。
但旧分区仍可能被上述入口读取，不能声称所有旧缓存均不可用。
复审通过不等同该限制已消除，验收时须明确此边界。
未合并、未部署；终止本次额度失败的自动重试链。

旧表在字段发现及助手表列表中的展示仍留待 QUANT-124。
默认概念映射、行业入口、生产部署与浏览器验证边界不变。
