# GXQuotes 09:25 竞价扫描验收

## 当前结论（2026-12-07）

**待现场验收，不能生产启用。** 本次实施开始核验时为北京时间 13:14，已过 09:25–09:30 窗口；未执行现场采样，没有本次实盘覆盖率、失败批次数或价量一致性结论。默认采集配置关闭。即使手动开启或立即执行，行情门面也因缺少已验收竞价能力而拒绝发布。历史 CallTrend、日 K 和合成测试不能解除此门槛。

## 协议与代码预检

- 【文档确认】行情 3.0《股票属性 ID v1.229》§1.2：价格原值除以 1,000,000 为元，量类型原值单位股。§2：46 `CallTrend` 为集合竞价分时数组。《通用业务接口 v197》“分时接口（单股票）10001”定义 `code/market/trendtypes/date/daycount`。
- 【代码确认】`gxquotes/normalize.py::quotes` 将快照 `Open/QuoteLast/PreClose` 转为元，`Volume` 除以 100 转为手，595 `HQDateTime` 转为北京时区 epoch 毫秒。`Provider._snapshots` 分批验证证券集合及时间戳，任一批失败整轮抛错，不返回已完成批次。它不证明快照价量与竞价终态同义。
- 【未验证】09:25 的 `open/last_price/volume` 是否对应属性 46 最后一笔 `RefPrice/MatchedVol`；是否存在盘后修订、空值或板块差异。不可把最终日 K 开盘价视为竞价价。
- 【未验证】当前部署的 CallTrend 时间字段、层级及 MatchedVol 单位需按实际网关与官方结构确认。不得猜测数组结构、字段缩放或通过价格相近推定含义。

## 下一交易日只读验收步骤

1. 在使用目标部署已有授权配置的后端环境操作。网关及令牌只由现有环境/配置读取，不写命令记录、文档、日志、测试或提交。关闭 HTTP 调试日志，捕获异常只记录类型与失败计数，不输出异常全文或原始响应。
2. 确认北京时间交易日，09:25:00 开始、09:30:00 前结束；采用半开窗口 `[09:25,09:30)`，09:30 已进入连续竞价。读取本地 `repository.get_instruments()` A 股目录，剔除明确非正股、已退市记录，保存分母总数与沪主板/深主板/创业板/科创板/北交所分母计数。
3. 使用已配置的 `Provider.get_realtime()` 一次完整全市场轮次（复用 `_batches` 和 `_snapshots`，每批最多 100，只读 Action 10000）。在只保留内存的观察器中统计请求批数、失败批数、返回证券数、重复/缺失证券数、报价时间最小/最大值、无时间戳数、窗口外行数、每板块有效覆盖数。失败不重用前轮结果，也不向扩展表写入。
4. 在同一窗口按本地目录从五个板块各抽取至少一个有成交样本，最多十只；只对这些样本执行 Action 10001，参数 `code=<代码>, market=<明确市场序号>, trendtypes=46, date=<当日YYYYMMDD>, daycount=1, outtype=1`。请求间隔至少 0.1 秒。未支持北交所须记录其分母和缺口；不以数千次逐股请求替代批量快照。
5. 在内存检查实际 CallTrend 结构，定位当天 09:25 最后一笔；对照官方结构确认时间字段、`RefPrice` 元换算及 `MatchedVol` 股→手换算。逐样本比较快照 `open`、`last_price`、`volume` 与竞价价量。摘要只记录板块、时间范围、数量、差值范围、是否一致和差异原因，不保存证券原始行或响应。
6. 门槛：零失败批次；所有被接受行均同日且在窗口内；相对本地目录总体及各支持板块覆盖率均 ≥95%；价量映射每个样本一致或有可核验解释；量基准来自目标日前完整五个有效交易日。任何失败、未知单位或空板块都不得签署通过。
7. 将脱敏计数和结论填入下表。若批量快照不能证明真实竞价语义，先实现并核验独立批量竞价字段，再重复现场验收。通过后另行提交适配器 `get_auction_snapshots` 的已验证字段映射及回归测试；目前 GXQuotes 未实现此已验收能力，行情门面明确拒绝，不能通过修改配置绕过。展示范围必须与验收板块一致。
8. 验收通过后再验证完整链路：扩展表与成功标记校验值一致、新只读接口/页面/指定日 AI 摘要的日期、价格和手数一致。零命中与采集失败分开验证；现场之前只记录离线测试结果。

| 项目 | 本次结果 |
| --- | --- |
| 现场交易日/开始结束时间 | 未执行 |
| 本地目录分母/各板块分母 | 未采样 |
| 快照数量/失败批次/重复数 | 未采样 |
| 有效总体及各板块覆盖率 | 未采样 |
| 缺时间戳/窗口外行数 | 未采样 |
| RefPrice/MatchedVol 映射一致性 | 未验证 |
| 页面、扩展表、AI 实盘对照 | 待现场验收 |
| 生产可用 | 否，默认关闭且行情门面拒绝未验收能力 |

## 离线界面证据

以下截图使用**合成数据与隔离 API 替身**，未连接行情网关，不能代替实盘门槛。
浏览器检查覆盖桌面浅色、窄屏深色、待验收与完整零命中；窄屏标题与按钮正确换行，表格可横向滚动。

- [修改前扫描卡片](assets/gxquotes-auction-scan-before.png)
- [修改后桌面](assets/gxquotes-auction-scan-desktop.png)
- [修改后窄屏深色](assets/gxquotes-auction-scan-narrow-dark.png)
- [待现场验收](assets/gxquotes-auction-scan-unavailable.png)
- [完整零命中](assets/gxquotes-auction-scan-empty.png)

## 离线验证记录（2026-12-07）

- 后端受影响模块：`test_auction_scan_extension.py`、`test_gxquotes_*.py`、`test_auction_scan_api.py`、`test_market_recap_prompt.py`、`test_auction_benchmark.py`、`test_ext_collector.py`、`test_ext_pull_*.py`、`test_ext_data_*.py`，`uv run --extra dev pytest ... -q`：368 passed（复审修复后的最终回归）。
- 前端完整 `pnpm --dir frontend exec vitest run`：133 文件、1004 passed。窄屏样式修复后竞价组件与页面 10 项再次通过。
- `pnpm --dir frontend build`：通过，保留既有资源块体积提示。
- 新文件及新增逻辑 Ruff 无新增告警；API、ext_pull、market_recap 的既有告警逐项与基线比较，无新增，未作无关清理。
- 浏览器：5 个合成场景，无页面异常、无视口横向溢出；窄屏标题折行问题经尺寸断言复现后修复。
- `git diff --check`：通过。以上均不证明实盘字段语义或覆盖率。

## 复审修复与实施取舍

一次独立全分支复审提出的五项重要问题均已修复，先复现失败再验证通过：

- 中断发布不能丢失上一成功分区：改为先准备最多两条校验记录、再原子替换规范 Parquet；覆盖提交前后进程中断和读写交错。
- 用户配置映射不能改变已验收证券、字段类型、行数或数值；不让通用去重静默丢弃命中。
- 指定日 AI 只读当日目录并在线程执行；日期证明缓存与 128 分区行缓存分开，131 日历史不反复读取全部内容。
- 公共量基准保留 60 个交易日的调用能力，扫描仍严格要求此前完整五个交易日。
- AI 标题改为“竞价扫描”，移除旧“盘前风向标”语义。

执行取舍及影响：

1. 按用户指令使用当前 `feat/gxquotes-auction-scan`，覆盖原计划旧分支名；不涉及其他 worktree。
2. 现场缺证据时只实现显式竞价契约，GXQuotes 能力缺失由行情门面拒绝；不能猜测普通快照映射，代价是现场通过并补适配器前没有新实盘结果。
3. 窗口采用 `[09:25,09:30)`，排除连续竞价起点；09:30 报价不可发布。
4. 前五交易日由当前权威日历证明，未知日历或任一日缺量均阻断；代价是数据不齐时不提供降级名单。
5. 将原计划的“先 Parquet 后标记”改为预备双校验记录和唯一 Parquet 提交点；这样中断保留已接受结果，要求读方按当前字节选择匹配记录。
6. 移除未使用的 GXQuotes 拒绝方法，由既有行情门面检测缺失能力；保持已知插件包指纹和安全白名单不变，现场实现能力时仍须按项目流程核验插件包。

7. 全量后端受本机 Python 运行时校验阻断，记录失败并按用户要求仅提交、推送功能分支；不修改安全校验、不合并，代价是全量集成验证仍待兼容运行时复跑。

复审遗留的次要项：`Dashboard.tsx` 的 Fuyao 权限提示仍提及旧“盘前风向标/竞价异动”；该提示不参与新扫描链路，本次未扩展修改范围。

## 全量后端补充验证：未全绿

原始全量命令因环境缺少 `pandas` 在收集阶段失败；随后在临时依赖环境补充 `pandas`、`requests`，没有修改项目依赖文件。最终命令：

```bash
uv run --directory backend --extra dev --with pandas --with requests python -m pytest -q
```

结果：**5699 passed、19 failed、58 errors、31 skipped、1 xfailed**（292.80 秒）。19 个失败栈均直接包含 `RUNTIME_MISMATCH` / `Runtime contains an unverifiable file`；58 个错误发生在引擎运行时准备阶段。本机 Homebrew Python 3.13 的标准库静态库是符号链接，现有 tivelo 运行时完整性校验拒绝该文件，相关 HTTP 流程返回 409。涉及的运行时校验代码未被本分支改动，未绕过校验、修改系统 Python 或扩大信任白名单。此结果不能表述为后端全量通过，需要在兼容运行时复跑。

首次扩大验证还发现额外的 GXQuotes 插件包指纹回归：已移除不必要的 Provider 方法，由行情门面检测能力缺失；最终 GXQuotes 全模块回归通过。没有更新包指纹白名单来掩盖差异。

<details>
<summary>最终失败用例与错误模块（仅测试标识，无原始响应）</summary>

- `tests/backtest/test_worker_process.py::test_strategy_stream_reuses_published_daily_snapshot_after_source_updates`
- `tests/test_engine_native_data.py::test_source_update_between_job_submission_and_spawn`
- `tests/test_engine_repository_daily.py::test_v1_writer_to_hosted_capture_and_independent_reader`
- `tests/test_engine_repository_daily.py::test_host_persists_decimal_source_location_and_replays_before_and_after_repair`
- `tests/test_engine_repository_factors.py::test_repository_writers_to_research_worker_and_both_free_backtest_views`
- `tests/test_engine_repository_factors.py::test_raw_factor_failure_reports_the_same_source_row_in_cli_and_workbench`
- `tests/test_engine_repository_minute.py::test_v1_minute_store_to_worker_and_standalone_minute_fills[False]`
- `tests/test_engine_repository_minute.py::test_v1_minute_store_to_worker_and_standalone_minute_fills[True]`
- `tests/test_engine_routed_daily.py::test_different_daily_and_factor_sources_reach_both_free_views_through_workers[dividends]`
- `tests/test_engine_routed_daily.py::test_different_daily_and_factor_sources_reach_both_free_views_through_workers[fuyao]`
- `tests/test_engine_routed_daily.py::test_different_daily_and_factor_sources_reach_both_free_views_through_workers[tdxquant]`
- `tests/test_engine_routed_daily.py::test_gx_capture_locks_gateway_and_dependencies`
- `tests/test_engine_routed_daily.py::test_capture_through_api_spawn_and_export[desk]`
- `tests/test_engine_routed_daily.py::test_capture_through_api_spawn_and_export[fuyao]`
- `tests/test_engine_routed_daily.py::test_capture_through_api_spawn_and_export[tdxquant]`
- `tests/test_engine_routed_daily.py::test_capture_through_api_spawn_and_export[gxquotes]`
- `tests/test_engine_routed_daily.py::test_new_observation_needed_only_for_unsealed_live_sync`
- `tests/test_engine_routed_daily.py::test_retry_after_publication_failure_reuses_sealed_facts[daily]`
- `tests/test_tivelo_execution_integration.py::test_published_data_snapshot_drives_the_independent_daily_runner`

| 错误模块 | 错误数 |
| --- | --- |
| `tests/test_engine_extension_fields.py` | 2 |
| `tests/test_engine_jobs.py` | 29 |
| `tests/test_engine_publication_schedules.py` | 6 |
| `tests/test_engine_schedules.py` | 15 |
| `tests/test_engine_trading_schedules.py` | 6 |

</details>
