# 旧同花顺概念入口禁用修复

任务：QUANT-152。验证日：2026-11-30。

## 结论与版本

旧预设 `ext_gn_ths` 永久禁用。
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
现在仅检查稳定预设 ID，保留函数签名。
无需增加配置、依赖或新的扩展机制。

这是 L3 核心修复，仅改宿主共用判据。
外部后端扩展包继续沿用原注册与采集契约。
调用方无需调整，错误语义如下：

| 入口 | 既有调用点 | 禁用结果 |
| --- | --- | --- |
| 快照及维度成员读取 | `api/ext_data.py:_read_ext_dataframe` | HTTP 409，明确提示停用 |
| 总览成分读取 | `services/market_overview_builder.py:_read_ext_rows` | 空列表 |
| 板块监控成分读取 | `services/sector_monitor.py:_read_ext_dataframe` | 空数据帧 |
| 手动及调度拉取 | `services/ext_pull.py:fetch_and_ingest` | ValueError，明确提示停用 |

路径均相对 `backend/app/`。
拦截发生在旧 Parquet 和总览行缓存读取之前。
不增加缓存，不改变写入、失效或通知流程。
即使旧预设重新启用，拉取仍被拒绝。
自定义 URL 若复用了 `ext_gn_ths`，同样被禁用。
其他配置 ID 沿用原契约。

## 已验证

在 backend 目录执行，使用锁定的既有依赖。
没有修改依赖声明或锁文件。

1. 原测试：`uv run --frozen --extra dev pytest tests/test_gxquotes_concept.py -q`
   输出 `18 passed in 2.10s`。
2. 先增加回归测试，暂不修改业务代码。
   同命令输出 `9 failed, 23 passed in 1.83s`。
   配置删除和从未创建时，四入口各失败一次。
   新进程读取禁用规则再失败一次。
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
独立 Review Agent 结论待补，本文不是复审通过记录。
复审应核查整张任务、完整差异与上述历史失败。
通过前不得视为 QUANT-124 已验收输入。

上游合并时须保留该稳定禁用规则及四个调用点。
回退本补丁会重新暴露旧源，因此不建议单独回退。
若必须回退，应先停止相关服务并另行确认方案。
