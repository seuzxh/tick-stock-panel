# Services 业务编排与行情消费

`backend/app/services/` 将“何时抓取、抓哪些标的、如何落盘、什么时候让消费者看到新数据”组织成业务流程。Provider 解决供应商适配，Repository 解决存取，Services 连接它们并管理任务、缓存发布和通知。源码基线：`c5c493c1`。

## 目录按职责阅读

本目录是平铺的业务模块集合；下表是阅读分组，不是源码中额外存在的子目录。

| 模块组 | 主要文件 | 作用 |
| --- | --- | --- |
| 实时行情 | `quote_service.py`、`quote_demand.py`、`quote_freshness.py` | 统一拉取、需求集合、新鲜度和盘中消费 |
| 日线与维度同步 | `kline_sync.py`、`instrument_sync.py`、`financial_sync.py`、`index_sync.py` | 通过能力路由同步行情和维度数据 |
| 分钟同步 | `minute_refresh.py`、`minute_shared_pull.py`、`minute_gaps.py`、`minute_adjust.py` | 修复/增量轮询、请求复用、缺口和价格基准 |
| 数据完整性 | `daily_bootstrap.py`、`daily_health.py`、`data_integrity.py`、`repair_daily.py` | 冷库补数、健康检查与修复 |
| 按需细行情 | `depth_service.py`、`trade_detail_service.py` | 五档与 L1 聚合明细，独立能力路由 |
| 分析消费 | `screener.py`、`sector_rotation.py`、`concept_rotation_analyzer.py`、`market_recap.py`、`stock_analyzer.py` | 筛选、板块、复盘、个股分析 |
| 资源与任务协调 | `shared_work.py`、`heavy_job_limiter.py`、`memory_budget.py`、`task_registry.py` | 合并重复工作、限制重任务、管理状态 |
| 研究任务 | `engine_jobs/` | 准备输入、固定快照、任务执行、归档与导出 |
| 扩展与配置 | `ext_*.py`、`preferences.py`、`import_center.py` | 扩展表、偏好、统一导入 |
| 通知与其他业务 | `events.py`、`notify_adapter.py`、`webhook_adapter.py`、`ai_*.py` 等 | 事件、通知、AI 等宿主业务 |

源码入口：[服务目录](../../../backend/app/services)、[应用生命周期](../../../backend/app/main.py)、[工作台仓库](../../../backend/app/market_repository.py)。

## 实时行情与指标

```mermaid
sequenceDiagram
  participant QS as QuoteService
  participant Gate as 偏好与能力门控
  participant P as 当前行情 Provider
  participant R as 工作台仓库与指标流水线
  participant C as 内存消费者
  participant UI as SSE 与前端
  QS->>Gate: 检查开关、时段、路由及需求
  QS->>P: get_realtime / 按需补拉
  P-->>QS: 标准记录或失败
  alt 获取成功且行情归属有效
    QS->>R: 写原价当日日线，增量计算 enriched
    R-->>QS: 持久化与可发布结果
    QS->>C: 替换实时帧，供策略和分析读取
    QS->>UI: 更新事件与告警
    UI->>QS: 后续 API 获取最新结果
  else 失败或无法确认快照
    QS->>QS: 保持有效旧状态并记录失败
  end
```

`quote_service.py` 集中管理轮询和实时 enriched，不是每个页面创建一个行情客户端。除完整市场快照外，还会按需求补充标的/指数。核心四指数的行情需求独立于浏览器的展示选择。A 股快照可能不含指数。

`style_index_service.py` 为 `GET /api/intraday/style-indices` 按需读取当前实时源。前台按来源共享查询，每 15 秒刷新。服务端按来源、实例和 `generation` 隔离快照，合并并发请求并缓存结果 5 秒。返回 `rows`、`status`、`message`。成功（`ok`）允许空列表，缺能力返回 `unsupported`。刷新失败时，有同一来源实例和代际的成功快照则标记 `stale`，否则返回 `error`。历史看板不使用风格快照。

轮询间隔是调度参数，不是端到端延迟保证。当前轮询循环完成工作后按配置等待，网络、计算、锁等待都会影响两次结果之间的时间；GXQuotes 分批快照也不是所有标的同一时刻的原子市场切片。最终收盘快照还有时间边界确认与重试窗口，盘后流水线可校正当日数据。

SSE 是服务器到浏览器的持续事件通道，REST 用于请求具体结果。行情更新通知不等于把全部历史数据通过 SSE 重传；告警等事件可以携带自身内容。慢 webhook 和系统通知使用隔离的执行器，避免阻塞行情轮询。

## 日 K 与分钟 K

```mermaid
flowchart TD
  T["API 补数 / 后台调度 / 修复任务"] --> G["能力路由和请求范围"]
  G --> D["日 K 与独立除权因子同步"]
  G --> M["分钟同步或 MinuteRefreshService"]
  M --> Q{"需要修复当日覆盖?"}
  Q -->|是| FULL["当日完整分钟批量拉取"]
  Q -->|否| INC["最新窗口增量拉取"]
  FULL --> N["时间与原价基准校验"]
  INC --> N
  D --> W["日线分区与因子落盘"]
  N --> MW["按 symbol 和 datetime 去重合并分钟分区"]
  W --> E["enriched 重建及发布"]
  E --> C["刷新缓存与 generation"]
  MW --> MC["更新分钟相关缓存与状态"]
  C --> U["通知消费者与前端"]
  MC --> U
```

- `kline_sync.py` 是抓取和规范化边界，按请求的标的、日期和资产类别工作；日线历史补齐不应理解为每轮下载全历史。
- `minute_refresh.py` 在连续竞价时段执行当日全量分钟刷新：冷启动、覆盖滞后或连续空轮触发修复，稳定后取最新窗口；仅支持修复方法的自定义源会降为修复模式并放慢节奏。
- `minute` 用于分钟历史/分时需求，`full_minute` 用于盘中批量归档，两者是独立能力。支持某一种不自动意味着支持另一种。
- 分钟旧库若使用前复权基准，启用原价源前必须走宿主迁移流程，不能直接混写。

细节与分区字典见 [日线与分钟流程](../market-data-kline-flow.md)、[存储结构](../../research/market-data-research/storage.md)。

## 查询该从哪里取

```mermaid
flowchart LR
  Need{"消费需求"} -->|盘中最新指标| Hot["QuoteService 或 Repository 的 Polars 缓存"]
  Need -->|指定证券和时间窗口| Scan["Repository 使用 Polars scan_parquet"]
  Need -->|SQL 统计或视图查询| SQL["Repository 的 DuckDB 视图"]
  Scan --> File["Parquet 持久化文件"]
  SQL --> File
  Hot --> Result["服务计算、API 返回"]
  Scan --> Result
  SQL --> Result
```

这不是“依次尝试三个数据库”。Polars 是计算与内存帧工具，Parquet 是磁盘文件，DuckDB 是 SQL 查询引擎。服务根据请求语义调用已有仓库方法；方法内部决定缓存命中、文件扫描和查询计划。不要在 API 层另写一套读取优先级。

关联聚合分析通常将最新 enriched 或限定历史窗口与行业、概念、财务、扩展表连接，再计算排名或统计。实时排行与研究历史复现需要不同输入：前者强调新鲜度，后者强调固定版本与当时可知数据。见 [关联聚合流程](../market-data-analysis-flow.md)。

## 更新一致性与排障

写入完成需要同时核对持久化、相关内存帧、generation、事件通知和前端查询失效。generation 表示数据发布代际，TTL 表示缓存有效时长，LRU 表示按最近使用情况淘汰；TTL 未过期不能证明底层文件未发生变化。

推荐排查顺序：有效路由 → 交易阶段/任务状态 → 供应商结果与覆盖 → 文件分区 → 发布代际与缓存 → SSE → 前端 query key。应保留资产类型、周期、日期、来源配置等影响结果的维度，避免错误复用结果。失败时不得用空表或零值伪装同步成功。
