# GXQuotes 实施与验证记录

日期：2026-11-30。目标宿主 TSP 0.4.1，源码基线 `4ad94c75`，实现分支 `feat/gxquotes-provider`。GXQuotes 协议参考 `b3a6a896`；本轮使用 [quotes-agent](https://github.com/seuzxh/tztapi-agent) 的官方文档和验证规范（安装基线 `84896946`）。网关由用户授权提供，地址不进入代码、文档和 ZIP。

## 交付范围

已实现 [外部插件源码及安装说明](../examples/gxquotes-data-source/README.md)：`daily`、`minute`、`realtime`、`full_minute`。插件仅负责取数、限流、规范化，沿用 TSP 的服务、缓存和落盘；未安装到生产环境、未改变生产路由。

本轮属于 L2 外部数据源扩展，未修改宿主核心代码。提交基线是 `docs/market-data-architecture@4ad94c75`。收尾时核对远端 `main@62ed118a` 已有独立的 `gxquotes_minute` 插件（环境变量 `GXQUOTES_BASE_URL`）；本包名为 `gxquotes`，使用 `KLINE_API_BASE_URL`，不会替换该包或自动切换能力路由。两者的配置名与验证记录不能互换，本轮结果也不等于已在最新 main 或其发行包完成兼容验收。

| 组件 | 行为 |
| --- | --- |
| client | HTTP 连接复用、进程内共享请求启动间隔 0.1 秒、超时及有界重试、线程范围内抑制 HTTP 库的敏感请求日志 |
| normalize | 显式交易所、原价、元/手/比例转换、北京墙钟时间；拒绝畸形列与非有限数值 |
| universe | 10006 按代码顺序分页，核验总数/重复/排序，按北京时间每天原子刷新 |
| provider | 有界日线/分钟迭代，完整快照及指数/ETF 补拉，批量分钟修复/最新更新 |
| build/probe | ZIP 文件白名单打包；只读、小样本或显式全市场探测，输出脱敏 JSON |

## 请求与字段依据

官方文件随 quotes-agent 安装，以下为文档名称与章节，避免把 SDK 习惯参数当作协议。

| 请求/字段 | 文档出处 | 当前实现与证据 |
| --- | --- | --- |
| 10000 固定代码列表 | `通用业务接口文档_v197.txt`「基础数据接口（多股票）」及「参数格式说明」 | 【实测确认】`codes=code|market,...`、`routemarkets`、`count`、`props`、`outtype=1`，每批 100 只可用 |
| 10006 证券枚举 | 同文档「市场个股排行」；属性表 §2 的 0 `StockCode` | 【实测确认】`markettype=JHSASH`、`routemarkets=0,1,103`、`sort=0,direction=0`，得到 5,581 个唯一代码；本轮证券数量，不是常量 |
| 10002 日/分钟 | 同文档「K线接口」及 locator/count 说明 | 【实测确认】日线日期范围、分钟 locator、`cqtype=0`；显式请求原价 |
| 501 批量分钟 | 属性表 §2 的 `Min1KLine`；10000 的 `[propID].count` 与通用 `cqtype` | 【实测确认】10000 `props=...|501`、`501.count=-3` 和 `-300` 的响应形式；修复轮完整性需结合各标的状态 |
| 价格/金额/量/百分比 | `行情3.0股票属性ID_v1.229.md` §1.2、§2 | 【文档确认】原始价格÷1e6、金额÷1e4、量为股、百分比÷1e5得小数；TSP 进一步将股÷100转手 |
| 595 / 27 时间 | 同属性表 §2：`HQDateTime` / `TimeStamp` | 【实测确认】该网关午休时 595 保持 11:29:59，27 接近服务器当前时间；采用 595，不把 27 当行情更新证明 |
| 30 / 33 / 34 | 同属性表 §2：`NowTrdPhase` / `Instrument` / `SuspFlag` | 【实测确认】3 只停牌股开高低/量额为 -999999，交易阶段为 4，停牌标志为 2/3；映射为空，保留证券身份 |
| 1500 上市日期 | 同属性表 §2：`ListDate`，字符串 | 【文档确认】用于已确认上市边界；【实测确认】本轮 600519 返回空字符串，不能视作通用可用的股票上市日来源 |
| 其他分钟频率 | 同属性表 §2：502/565/566/567 | 【实测确认】600519 当日 5/15/30 分钟为 48/16/8 根；【文档存疑】60 分钟大窗口返回旧日期，详见下文，未通过验收 |

## 实测记录

本轮 GET 只读请求使用授权网关，无交易操作。早期 10000 两股/五资产样本确认股票、指数、ETF、北证编码；后续全市场测试显式限制为 100 只一批。

【实测确认】原价/后复权 A/B：10000 与 10002 对 600519 同一根分钟 K，`cqtype=0` 原始 `ClosePrice=1464570000`；`cqtype=2` 为 `8965169000`，两种 Action 一致。这里只证明该组合的复权参数有效，不代表复权因子能力已接入。

【实测确认】分钟历史样本：600519，2026-11-20 09:31 至 2026-11-30 11:30，共 1,560 行；固定五标的当日修复请求曾返回 600 行，均为当前日，股票/指数/ETF/北证均有返回。

【实测确认】2026-11-30 收盘后，600519 的 5/15/30 分钟当日分别返回 48/16/8 根，首根为 09:35/09:45/10:00，末根均为 15:00，无重复时间。

【文档存疑】同股 60 分钟 `Action=10002,klinetype=567,cqtype=0`，仅改变 count 的对照中，`567.count=-1500` 返回 408 根、时间范围 2025-05-19 10:30 至 2025-10-16 14:44；`-3` 返回 2026-11-30 11:30/14:00/15:00。官方 v197 参数说明定义负 count 为向前取数，实际大窗口未覆盖最近数据。原因未确定；不得推断其他网关也有此问题。60 分钟当前未通过验收，日期裁剪为空不能作为当日无行情的证明；宿主 1 分钟归档不走此频率。

| 午休单轮观测 | 初版 | 优化批量解析后 |
| --- | ---: | ---: |
| 证券枚举 | 5,581 只 / 6.869 秒 | 5,581 只 / 6.700 秒 |
| 全市场快照 | 5,581 行 / 7.158 秒 | 5,581 行 / 6.686 秒 |
| 最新 3 根分钟 | 16,734 行 / 22.153 秒 | 16,734 行 / 9.389 秒 |
| 分钟覆盖证券 | 5,578，3 只停牌无当日分钟 | 5,578 |

逐证券构造 Polars 小表的开销已改为逐批构造，保持规范化与去重语义。上述为单次网络与计算耗时，不是 P95、连续交易表现，也不是页面更新周期；实际周期还包括宿主计算与调度等待。秒级配置不等于全市场 1 秒 SLA。

【实测确认】审查修复后，2026-11-30 13:06 的交易时段单轮探测：证券枚举 5,581 只 / 6.801 秒；完整快照 5,581 行 / 6.521 秒，缺失行情时间 0 行、停牌空量 3 行；最新分钟 16,734 行、5,578 只 / 10.669 秒。五标的小样本覆盖股票、指数、ETF、北证，四类能力均无报错。此结果仍不代替完整交易时段验收。

【实测确认】新建临时数据目录完成真实网关 → Provider → 宿主日线同步/分钟写入 → Parquet → DuckDB 查询验证：两只股票日线写入与查询均为 14 行；每只请求最近 300 根分钟并裁剪当日，合计 404 行。重复写入后查询仍为 404 行，无重复。日线流式写入后按宿主流程刷新视图；原价标记仅用于本次新建空库。临时目录已清理，未触及生产数据。

## 审查修复

独立审查发现并以先失败后通过的测试修复：HTTP 库泄露网关日志；无行情时间快照可能进入当日日 K；活跃证券缺当日分钟被视为成功；已确认上市边界仍被当作历史截断。另将探测脚本全部代码覆盖和逐页取消检查按影响提升为必须修复项。

- 完整快照缺少可用 595 时间时拒绝整轮，补拉失败返回 `None`。
- 批量分钟同时请求时间、量和停牌状态；活跃且已成交证券的空/旧日分钟不会静默成功。
- 上市日期有证明时调整覆盖目标；没有证明时仍报范围未覆盖，避免伪造完整历史。
- 每页之间检查宿主取消回调；CLI 分组请求全部指定样本，避免默认 ETF/北证被截断。

## 测试记录与环境边界

- 基线行情路由测试：39 项通过。
- 最终定向回归：新增适配、ZIP、HTTP 日志与探测测试 34 项，以及原有行情路由测试 39 项，合计 **73 项通过**。其中本机 HTTP 模拟网关测试需允许本机端口监听；受限沙箱内会因绑定端口被禁止而失败，获准在沙箱外运行后通过。
- 首次后端全量测试（Homebrew Python 3.13.3）：4,987 通过、19 失败、58 报错、13 跳过、1 xfailed。失败链路指向未修改的引擎运行时验证器：Homebrew 标准库的 `libpython3.13.a` 是符号链接，被拒绝为 unverifiable file。
- 在未修改原检出中运行 `test_tivelo_execution_integration.py::test_published_data_snapshot_drives_the_independent_daily_runner` 复现相同错误。改用隔离安装的 CPython 3.13.3 后，该用例通过。没有改动运行时验证逻辑绕过检查。
- 中间一次隔离 Python 复测停在约 32%，未作为通过证据。最终在独立 CPython 3.13.3 环境执行完整后端回归：**5,072 项通过、13 项跳过、1 项预期失败、537 条警告**，耗时 835.62 秒；进程退出码为 0。
- 安装 ZIP 后四类已声明能力的实际 Provider 调用、关闭连接，以及宿主外部插件冷启动/升级/回退集成测试合计 35 项通过（含上述 34 项适配测试，不重复累加）。
- 新增 Python 文件 Ruff 检查与格式检查通过；MkDocs 严格构建通过；源码 ZIP 已生成。GitHub 交付状态以本分支提交及 PR 为准；生产路由未切换。

完整回归执行 `python -m pytest -q`。在全量运行期间，仅扩充了 ZIP 安装集成测试及文档，插件实现未改变；扩充后的适配与宿主生命周期测试单独复跑 35 项通过。上述计数不能相加为不同用例总数。

安装包版本 `0.1.0`，白名单内六个源码/说明文件与已检验工作树一致。交付 ZIP 的 SHA-256：`5168a3b249112a18564d3cee1108e1a1a416b812a4705f63dcd9907d95818fcd`。重新打包因 ZIP 时间戳可能得到不同摘要，须重新核验；网关配置不包含在包中。

首次全量测试的失败项清单保留在本文末尾，以区别于本插件的定向测试结果。

## 实施决策与影响

| 决策 | 原因与限制 |
| --- | --- |
| 保留原文档工作区，在独立分支实现 | 避免覆盖原有未提交文档；后续合并需保留远端其他新增内容 |
| 先离线实现，再依据网关证据声明实时与全量分钟能力 | 完整性和容量不能只靠协议推断；实测只代表当前网关与观测时段 |
| 完整快照失败抛异常 | 宿主会对空列表执行补拉，可能把失败全轮变成部分成功；异常保留旧快照，但旧数据须按新鲜度识别 |
| 使用 595 行情时间，缺失时拒绝完整快照 | 避免将服务器时间或无时间报价写为当日日 K；缺时间证券会阻止整轮发布 |
| 确认停牌后才映射负值哨兵为空 | 防止伪造蜡烛；其他异常负值仍失败，不将未知状态一概当停牌 |
| 适配测试集中在单一文件 | 复用 HTTP 与 ZIP 夹具；规模增长后可能需要拆分 |
| 取消检查与 CLI 样本覆盖纳入必须修复 | 控制长分页的取消延迟，确保默认五标的都实际测试 |
| 旧分钟价格基准迁移交给宿主 | 插件不替用户重写历史；未迁移即混写会破坏价格口径 |
| 60 分钟保留协议映射但不列入已验收能力 | 网关大窗口存在可复现异常；该频率的空结果不能用来证明当日无行情 |

独立审查中的重要问题均有回归测试覆盖；无延后处理的轻微审查项。完整时段、发行环境和生产切换属于下方现场验收范围。

## 上线前必须完成

1. 备份历史数据，先在隔离目录安装 ZIP 和逐能力试拉。
2. 旧分钟库必须通过宿主 `POST /api/kline/minute-migrate` 完成原价基准迁移，确认 `marked=true` 后再启用分钟路由。禁止直接给旧前复权文件补 `.raw_basis`；空库也使用宿主原价初始化流程。
3. 保留且验证现有除权因子来源；插件未声明 `adj_factor`，不能用 GXQuotes 的后复权/原价累计比值直接替换单事件因子。
4. 【未验证】完整交易时段、跨日重启、网络波动、长期内存和 Docker/桌面发行包安装尚待现场验收。对生产切换、生产数据重写和公开发布均未执行。
5. 【未验证】证券池日内变化、上市日元数据不足、实际最大分钟历史深度、跨进程限流；当前行为已明确失败或注明边界，不保证无限历史或分布式额度。

## 复现命令

从仓库根目录：

```bash
backend/.venv/bin/python scripts/probe_gxquotes.py
backend/.venv/bin/python scripts/probe_gxquotes.py --full-market --output /tmp/gxquotes-report.json
python3 scripts/build_gxquotes_plugin.py --output /tmp/gxquotes-0.1.0.zip
```

`KLINE_API_BASE_URL` 必须配置在运行命令的环境；不要把地址粘进仓库文件。`--full-market` 会进行完整证券枚举和行情轮询。测试在 backend 目录执行 `python -m pytest tests/test_gxquotes_provider.py -q`。

若遇到本文所述 Homebrew 符号链接问题，可用 uv 的独立解释器复现验证环境：

```bash
uv python install 3.13.3
cd backend
UV_MANAGED_PYTHON=1 UV_PROJECT_ENVIRONMENT=.venv-managed uv sync --frozen --extra dev --python 3.13.3
.venv-managed/bin/python -m pytest -q
.venv-managed/bin/python -m pytest tests/test_gxquotes_provider.py tests/test_external_source_routing.py -q
```

测试中的本机 HTTP 服务和引擎子进程需要相应执行权限；不要通过删测试或绕过引擎完整性校验使环境报错消失。

<details>
<summary>首次 Homebrew 环境全量测试失败项（后续以隔离解释器复测）</summary>

```text
FAILED tests/backtest/test_worker_process.py::test_strategy_stream_reuses_published_daily_snapshot_after_source_updates
FAILED tests/test_engine_native_data.py::test_source_update_between_job_submission_and_spawn
FAILED tests/test_engine_repository_daily.py::test_v1_writer_to_hosted_capture_and_independent_reader
FAILED tests/test_engine_repository_daily.py::test_host_persists_decimal_source_location_and_replays_before_and_after_repair
FAILED tests/test_engine_repository_factors.py::test_repository_writers_to_research_worker_and_both_free_backtest_views
FAILED tests/test_engine_repository_factors.py::test_raw_factor_failure_reports_the_same_source_row_in_cli_and_workbench
FAILED tests/test_engine_repository_minute.py::test_v1_minute_store_to_worker_and_standalone_minute_fills[False]
FAILED tests/test_engine_repository_minute.py::test_v1_minute_store_to_worker_and_standalone_minute_fills[True]
FAILED tests/test_engine_routed_daily.py::test_different_daily_and_factor_sources_reach_both_free_views_through_workers[tickflow]
FAILED tests/test_engine_routed_daily.py::test_different_daily_and_factor_sources_reach_both_free_views_through_workers[dividends]
FAILED tests/test_engine_routed_daily.py::test_different_daily_and_factor_sources_reach_both_free_views_through_workers[fuyao]
FAILED tests/test_engine_routed_daily.py::test_different_daily_and_factor_sources_reach_both_free_views_through_workers[tdxquant]
FAILED tests/test_engine_routed_daily.py::test_capture_through_api_spawn_and_export[desk]
FAILED tests/test_engine_routed_daily.py::test_capture_through_api_spawn_and_export[tickflow]
FAILED tests/test_engine_routed_daily.py::test_capture_through_api_spawn_and_export[fuyao]
FAILED tests/test_engine_routed_daily.py::test_capture_through_api_spawn_and_export[tdxquant]
FAILED tests/test_engine_routed_daily.py::test_new_observation_needed_only_for_unsealed_live_sync
FAILED tests/test_engine_routed_daily.py::test_retry_after_publication_failure_reuses_sealed_facts
FAILED tests/test_tivelo_execution_integration.py::test_published_data_snapshot_drives_the_independent_daily_runner
ERROR tests/test_engine_extension_fields.py::test_tsp_ranking_capture_changes_real_fill_only_after_publication[python]
ERROR tests/test_engine_extension_fields.py::test_tsp_ranking_capture_changes_real_fill_only_after_publication[controlled]
ERROR tests/test_engine_jobs.py::test_real_spawn_dag_records_reports_and_reuses_after_restart
ERROR tests/test_engine_jobs.py::test_failed_node_blocks_dependents_and_retry_reuses_verified_parent
ERROR tests/test_engine_jobs.py::test_recovery_checks_live_lock_and_fences_delayed_dispatch
ERROR tests/test_engine_jobs.py::test_recovery_keeps_a_committed_result_after_lost_worker_ack
ERROR tests/test_engine_jobs.py::test_cancel_before_execution_and_after_final_commit_have_distinct_outcomes
ERROR tests/test_engine_jobs.py::test_missing_facts_fail_without_reusing_old_output
ERROR tests/test_engine_jobs.py::test_final_commit_is_recovered_when_state_write_did_not_happen
ERROR tests/test_engine_jobs.py::test_preview_catalog_and_checked_submission
ERROR tests/test_engine_jobs.py::test_save_price_variant_retains_input_and_runs_checked_new_basis
ERROR tests/test_engine_jobs.py::test_changed_valid_run_metadata_rejects_the_checked_plan
ERROR tests/test_engine_jobs.py::test_preview_budget_change_requires_another_check
ERROR tests/test_engine_jobs.py::test_catalog_is_bounded_and_rejects_symlinks_and_broken_metadata
ERROR tests/test_engine_jobs.py::test_api_schema_submission_reports_errors_and_missing_service
ERROR tests/test_engine_jobs.py::test_effective_memory_policy_is_frozen_on_submission
ERROR tests/test_engine_jobs.py::test_real_spawn_rss_rejection_stops_process_and_preserves_failure
ERROR tests/test_engine_jobs.py::test_real_spawn_timeout_stops_noncooperative_strategy
ERROR tests/test_engine_jobs.py::test_cancel_running_process_stops_before_report_and_releases_capacity
ERROR tests/test_engine_jobs.py::test_cancel_between_parent_check_and_dispatch_remains_cancelled
ERROR tests/test_engine_jobs.py::test_scheduler_shutdown_keeps_owner_until_active_work_exits
ERROR tests/test_engine_jobs.py::test_data_preparation_runs_full_chain_and_captures_definition
ERROR tests/test_engine_jobs.py::test_portable_market_events_are_published_by_the_research_worker[order_book_observation]
ERROR tests/test_engine_jobs.py::test_portable_market_events_are_published_by_the_research_worker[trade_print]
ERROR tests/test_engine_jobs.py::test_preparation_opens_only_after_admission_and_closes_each_source_once[False]
ERROR tests/test_engine_jobs.py::test_preparation_opens_only_after_admission_and_closes_each_source_once[True]
ERROR tests/test_engine_jobs.py::test_preparation_retry_keeps_published_sources_and_rejects_changed_input
ERROR tests/test_engine_jobs.py::test_empty_source_without_explicit_event_coverage_blocks_backtest
ERROR tests/test_engine_jobs.py::test_published_dataset_survives_lost_ack_and_snapshot_pin_is_released
ERROR tests/test_engine_jobs.py::test_cancel_during_workbench_snapshot_export_releases_reference
ERROR tests/test_engine_jobs.py::test_workbench_and_cli_share_witnessed_continuous_run
ERROR tests/test_engine_publication_schedules.py::test_api_admits_each_version_once_across_restart_and_runs_exact_snapshot
ERROR tests/test_engine_publication_schedules.py::test_failed_admission_retries_original_receipt_and_mixed_graph_preserves_dependencies
ERROR tests/test_engine_publication_schedules.py::test_stream_replacement_is_local_to_the_subscription
ERROR tests/test_engine_publication_schedules.py::test_validate_subscription_graph_pins_and_historical_basis
ERROR tests/test_engine_publication_schedules.py::test_concurrent_claims_and_equal_timestamps_do_not_merge_publications
ERROR tests/test_engine_publication_schedules.py::test_different_fact_type_and_altered_event_never_admit_a_task
ERROR tests/test_engine_schedules.py::test_paused_creation_idempotence_and_immutable_definition
ERROR tests/test_engine_schedules.py::test_missed_slots_rollback_overlap_and_restart_keep_one_job
ERROR tests/test_engine_schedules.py::test_prepared_dispatch_survives_pause_restart_and_input_change
ERROR tests/test_engine_schedules.py::test_submitted_job_is_reconciled_without_reopening_changed_inputs
ERROR tests/test_engine_schedules.py::test_invalid_input_pauses_only_its_schedule_without_old_snapshot_fallback
ERROR tests/test_engine_schedules.py::test_end_boundary_and_bounded_lists - t...
ERROR tests/test_engine_schedules.py::test_unknown_schedule_schema_disables_only_schedules
ERROR tests/test_engine_schedules.py::test_schedule_api_and_paused_creation
ERROR tests/test_engine_schedules.py::test_background_trigger_runs_while_worker_is_busy_and_shutdown_holds_owner
ERROR tests/test_engine_schedules.py::test_unprepared_request_key_collision_is_not_adopted
ERROR tests/test_engine_schedules.py::test_queue_admission_failure_retains_locked_plan_and_pauses
ERROR tests/test_engine_schedules.py::test_pending_outbox_and_reference_paths_are_preserved
ERROR tests/test_engine_schedules.py::test_schedule_count_and_enabled_capacity_are_bounded
ERROR tests/test_engine_schedules.py::test_committed_job_wins_admission_acknowledgement_failure
ERROR tests/test_engine_schedules.py::test_shutdown_during_trigger_preserves_owner_and_prepared_dispatch
ERROR tests/test_engine_trading_schedules.py::test_market_holiday_catchup_restart_and_original_report
ERROR tests/test_engine_trading_schedules.py::test_trading_schedules_pin_venue_and_resolve_the_open_in_local_time
ERROR tests/test_engine_trading_schedules.py::test_concurrent_market_claims_and_lost_receipt_are_idempotent
ERROR tests/test_engine_trading_schedules.py::test_interval_compatibility_and_damaged_calendar_are_isolated
ERROR tests/test_engine_trading_schedules.py::test_market_day_drives_daily_capture_workers_from_separate_partitions
ERROR tests/test_engine_trading_schedules.py::test_market_capture_rejects_unbound_dates_and_unrelated_templates
```

</details>
