# 旧同花顺概念入口停用修复

任务：QUANT-152。验证日：2026-11-30。

## 结论与版本

旧预设 `ext_gn_ths` 永久停用。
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
第一轮独立复审未通过，第二轮复审待完成。
本文不是复审通过记录。
复审应核查整张任务、完整差异与上述历史失败。
通过前不得视为 QUANT-124 已验收输入。

上游合并时须保留该稳定停用规则及四个调用点。
回退本补丁会重新暴露旧源，因此不建议单独回退。
若必须回退，应先停止相关服务并另行确认方案。


## 第二轮补修与验证（2026-11-30）

第一轮审核对象为 `b78a1f3d`。
Review@Mac Studio 于 2026-11-30 给出“未通过”。
证据为任务附件 `quant-152-review-round1.md`。
审核确认原判据正确，但发现两条 P1 绕过路径。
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
第二轮完整差异及本报告需独立复审。
未合并、未部署，生产服务重启及浏览器联调仍未验证。
