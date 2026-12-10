# 行情数据架构与 gxquotes 接入

本文说明行情从供应商进入工作台，再到持久化、指标计算、缓存和页面刷新的完整链路。

工作台默认由 GXQuotes、AKShare 和 BaoStock 分工供数。接口级现状见[行情接口清单](../development/market-data-interface-catalog.md)，部署及故障处理见[路由指南](../operations/gxquotes-routing.md)。文中的默认间隔不代表生产环境承诺。

后续结构核查已按 `be14337e` 补充到[行情数据调研资料](../research/market-data-research/README.md)，包含物理字段字典、完整 DuckDB 视图 SQL、实际合成 Schema、SQLite 索引和可复现数据样例。两份资料的基线不同，请按对应版本使用。

工作台以 Parquet 保存行情，通过 DuckDB 内存视图查询，用 Polars 缓存高频读取结果。实时更新通过 SSE 通知与 REST 读取交付到前端。切换价格因子来源时先按原始日线重建历史指标。

## 阅读导航

- [整体架构](#整体架构)
- [能力路由与 Provider 契约](#能力路由与-provider-契约)
- [实时日线和分钟链路](#实时日线和分钟链路)
- [数据库与文件设计](#数据库与文件设计)
- [缓存分层与容量](#缓存分层与容量)
- [版本发布与失效](#版本发布与失效)
- [前端刷新与数据新鲜度](#前端刷新与数据新鲜度)
- [gxquotes 接入建议](#gxquotes-接入建议)
- [源码与验证入口](#源码与验证入口)

## 整体架构

```mermaid
flowchart TB
    Vendor["GXQuotes / AKShare / BaoStock / 自定义源"]
    Provider["Provider：代码、字段、单位、时间归一"]
    Routing["能力路由：按数据集独立选源"]
    Quote["QuoteService：实时快照与按码补拉"]
    Sync["历史同步 / 分钟刷新 / 按需补齐"]
    Raw[("Parquet：原始日线、分钟、因子、维表")]
    Compute["Polars：复权与指标计算"]
    Enriched[("Parquet：enriched 分区")]
    Repo["KlineRepository：热缓存 / 范围读取"]
    Duck["DuckDB 内存视图：查询 Parquet"]
    Consumer["筛选 / 监控 / 回测 / 分析"]
    API["FastAPI REST"]
    SSE["SSE：更新通知"]
    UI["TanStack Query → 页面与图表"]
    Vendor --> Provider --> Routing
    Routing --> Quote
    Routing --> Sync
    Quote --> Raw
    Sync --> Raw
    Raw --> Compute --> Enriched
    Compute --> Repo
    Enriched --> Repo
    Raw --> Duck
    Enriched --> Duck
    Repo --> Consumer
    Repo --> API
    Duck --> API
    Consumer --> API
    Quote -.-> SSE
    SSE -.-> UI
    API --> UI
```

图中是主要职责与依赖关系，不表示每次请求都会经过所有节点。列表和监控优先复用内存快照；历史区间按需扫描 Parquet；SQL 查询使用 DuckDB 视图。页面和通用 API 不应直接请求供应商。

工作台现有存储与独立 Tivelo Data 研究引擎是两个需要区分的入口。后者具有版本化数据集、快照和 SQLite 元数据索引，不能把它的存储契约直接套用到工作台行情目录。

## 能力路由与 Provider 契约

能力由 [capabilities.py](../../backend/app/data_providers/capabilities.py) 集中定义，设置页通过 `/api/settings/capability-matrix` 获取可用性。路由以数据集为单位，不是“每种资产一个默认源”。选择一个只支持股票快照的实时源，并不意味着 ETF 会自动使用另一家实时源。

| 能力 | 用途 | 主要 Provider 方法 |
| --- | --- | --- |
| `daily` | 原始历史日线 | `get_daily`，可选 `iter_daily` |
| `adj_factor` | 除权事件及复权输入 | `get_adj_factors` |
| `realtime` | 全市场实时快照 | `get_realtime`；可选 `get_realtime_symbols`、`get_realtime_indices` |
| `minute` | 标的分钟历史、分时与监控输入 | `get_minute`，可选 `iter_minute` |
| `full_minute` | 盘中全市场分钟落盘 | `get_intraday_batch`；可选 `get_intraday_latest` |
| `depth5` | 五档盘口旁路 | `get_depth_batch` |
| `trade_detail` | 单标的当日 L1 聚合成交明细 | `get_trade_details` |
| `financial` | 财务及历史股本 | `get_financials` |

Provider 通过注册表加载，以 `config.datasets` 声明能力。适配器只声明真实可用的数据集；上层依赖标准数据，不依赖供应商响应。各能力的缺失或失败处理并不完全相同，必须查看对应服务；特别是显式选择的实时源不可用时，不应假定系统会自动切到其他源。

当前 Python 插件实际调用契约中，`get_realtime()` 返回 `list[dict]`，日线、分钟、因子通常返回 Polars DataFrame。不要仅凭通用接口的类型注解编写插件；以 [插件开发契约](../development/plugin-development.md)、现有适配器和调用方为准。

### 数据边界

| 数据 | 工作台入口口径 | gxquotes 适配注意事项 |
| --- | --- | --- |
| 标的 | 带交易所后缀，例如 `600519.SH` | 明确交易所和资产类型，不能只按数字代码猜测 |
| 日线 OHLC | 不复权原始价 | 不要把前复权价作为原价写入 |
| `volume` | 日线、实时及现有分钟契约使用手 | 供应商若给股，显式除以 100；盘口量同样检查 |
| `amount` | 元 | 万元、千元等在边界转换 |
| `change_pct` | 实时入口为小数比值 | `0.0366` 表示 3.66% |
| 五档数量 | 手，允许小数 | 2551 股应为 25.51 手，不能按整数截断 |
| 聚合成交量 | 股 | `trade_detail` 保留股单位；不能与 K 线/盘口的手混用 |
| `turnover_rate` | 实时入口为小数比值；enriched 为百分数值 | `0.05` 在入口表示 5%，不能重复换算 |
| 实时 `timestamp` | Unix 毫秒 | 尽量保留供应商行情时间，避免用本地接收时间掩盖陈旧数据 |
| 分钟 `datetime` | 北京墙钟时间，naive datetime | 显式完成时区转换，不能把 UTC 数字直接去掉时区 |
| `ex_factor` | 单次除权事件比值 | 不能直接填累计前复权系数 |
| 缺失值 | 按字段契约保留空值 | 不以零填充未知价格，不根据数值大小猜测单位 |

enriched 的 OHLC 为前复权价格，`raw_close/raw_high/raw_low` 保留原价。涨跌停判定与成交模拟需要原价及对应交易日规则，不能混用指标价格。财务公告日期、报表期与历史股本可用日期也需要分别处理。

## 实时日线和分钟链路

### 实时快照

```mermaid
sequenceDiagram
    participant P as Provider
    participant Q as QuoteService
    participant D as Parquet 与指标管道
    participant C as Repository 热缓存
    participant F as 前端
    Q->>P: 获取全市场快照，合并按码和指数需求
    P-->>Q: 标准化快照与真实行情时间
    Q->>D: 更新当日原始日线与 enriched
    D-->>Q: 发布结果
    Q->>C: 更新最新日快照及相关运行时状态
    Q-->>F: SSE quotes_updated：时间、数量、修订信息
    F->>C: 经 REST 读取受影响的数据
    C-->>F: 新结果及新鲜度信息
```

`QuoteService` 默认间隔 6 秒；自定义源通用下限 1 秒、上限 60 秒。轮次执行本身也耗时，不能把设置值理解为严格的端到端刷新周期。

**全市场返回值必须是快照，而不是只包含最近变化标的的增量。** 股票和 ETF 常规实时路径会更新当日分区；代码仅在明确的 `partial_assets` 补拉路径采用合并语义。若把 WebSocket 增量直接交给 `get_realtime()`，可能使当日数据集不完整。

实时服务会合并自选、可见详情和其他需求，并对重叠标的去重。`get_realtime_symbols` 可以补充全市场快照未覆盖的股票或 ETF。指数使用独立补充方法：核心四只之外还可能包含基准、监控和详情需求。`get_realtime_indices` 返回 `None` 表示失败并保留上一份有效指数缓存，`[]` 表示成功但无数据，二者不能混用。

当前快照处理服务于最新价格和当日日线，不是逐笔 tick 的完整归档系统。行情历史审计或逐笔回放需要另行确定采集与保存范围。

### 历史日线

日线与因子独立选源，原始日线先归一并落盘，随后通过指标管道生成 enriched。历史修订、因子变化和仅追加新日期的影响范围不同；应走现有同步与发布入口，不能直接覆盖文件后绕过缓存更新。

个股详情或自选缺数据时，`daily_bootstrap.ensure_history` 复用本地结果及共享补齐任务。它会扩大请求窗口以预热指标；当前实现见到非空本地结果可直接复用，因此不能把这个入口理解为任意历史区间的完整性校验器。

### 分钟数据

`minute` 负责按需历史读取和缺口补拉；`full_minute` 负责盘中全市场分钟持久化。股票与 ETF 使用不同目录，指数有独立查询处理。历史同步可用迭代接口分块返回，避免一次物化全市场多年数据。

`get_intraday_batch` 用于修复当日窗口；可选 `get_intraday_latest` 用于稳态小窗口增量。没有后者时，全量分钟服务退化为修复轮，节奏下限为 60 秒。仅实现每只股票的历史查询，并不等于获得低延迟的全市场分钟能力。

## 数据库与文件设计

### 工作台存储

`DataStore` 在进程内打开 `duckdb.connect(database=":memory:")`，通过 `read_parquet(..., union_by_name=true)` 注册视图。重启后重建连接和视图，行情本体仍在 Parquet 文件中。这里不存在一套以 SQL 主键和行级事务管理全部行情的持久数据库。

```mermaid
flowchart LR
    Daily[("原始日线：股票 / ETF / 指数")]
    Factor[("除权事件：股票 / ETF")]
    Inst[("标的维表与财务")]
    Enriched[("enriched：原价、复权价、指标")]
    Minute[("分钟：股票 / ETF 独立分区")]
    Depth[("depth5 旁路")]
    Duck["DuckDB：内存视图"]
    Hot["Polars：热缓存与范围扫描"]
    Daily --> Enriched
    Factor --> Enriched
    Inst --> Enriched
    Daily --> Duck
    Enriched --> Duck
    Minute --> Duck
    Depth --> Duck
    Enriched --> Hot
    Inst --> Hot
    Minute --> Hot
```

| 数据 | 典型相对路径 | 逻辑标识与内容 |
| --- | --- | --- |
| 股票原始日线 | `data/kline_daily/date=YYYY-MM-DD/part.parquet` | `symbol + date`，原始 OHLC、量额 |
| 股票 enriched | `data/kline_daily_enriched/date=YYYY-MM-DD/part.parquet` | `symbol + date`，复权价格、原价和指标 |
| ETF 日线 | `data/kline_etf_daily/`、`data/kline_etf_enriched/` | 独立于股票，按日期分区 |
| 指数日线 | `data/kline_index_daily/`、`data/kline_index_enriched/` | 独立于股票和 ETF |
| 股票、ETF 分钟 | `data/kline_minute/`、`data/kline_etf_minute/` | 日期分区；逻辑标识为 `symbol + datetime` |
| 除权因子 | `data/adj_factor/all.parquet`、`data/adj_factor_etf/all.parquet` | `symbol + trade_date`，事件比值及可选明细 |
| 标的维表 | `data/instruments/`、`data/instruments_etf/`、`data/instruments_index/` | 标的、名称、分类、股本等 |
| 财务 | `data/financials/` 下各表 | 指标、三表、历史股本等各自契约 |
| 五档 | `data/depth5/` | 独立旁路，不直接并入 enriched |
| 发布版本 | `data/.matrix_generation_stock.json` 等 | 资产范围版本与发布状态 |

上述逻辑标识不是 DuckDB 强制主键；去重、合并、文件替换和一致性由写入代码负责。日期分区适合市场横截面计算，标的历史查询依赖范围过滤与列裁剪。冷数据没有统一的“TTL 到期自动删除”策略；磁盘文件和内存缓存的生命周期必须分开理解。

价格分区可包含不同来源的历史记录。统一视图读取原始行的 `source`，旧数据缺少标记时使用 `unknown`。切换因子来源会隔离旧文件，不能将新旧累计因子拼接。

### 独立 Tivelo Data 的数据库边界

独立研究引擎使用不可变 Parquet 数据版本，加 `index.sqlite3` 管理元数据。SQLite 中的主要关系为：

```mermaid
erDiagram
    VERSIONS ||--o{ SNAPSHOT_VERSIONS : includes_version
    SNAPSHOTS ||--o{ SNAPSHOT_VERSIONS : includes_snapshot
    SNAPSHOTS ||--o{ REFS : retained_by
    VERSIONS {
        string version_id PK
        string dataset_id
        string manifest
    }
    SNAPSHOTS {
        string snapshot_id PK
        string manifest
    }
    SNAPSHOT_VERSIONS {
        string snapshot_id PK,FK
        string version_id PK,FK
    }
    REFS {
        string owner PK
        string snapshot_id PK,FK
    }
```

另有 `metadata`、`reader_refs` 和发布事件表。写入通过 `BEGIN IMMEDIATE`、`synchronous=FULL` 等机制管理索引事务，可见性以索引提交为边界。它的标准数据契约涉及 UTC 微秒时间、decimal 精度、股单位及 `available_at` 等可用时间语义，不能直接照搬工作台的手单位和北京 naive 时间。接入工作台 v1 Provider 不会自动完成研究引擎的数据集适配。

详见 [数据与市场契约](../development/engine-platform/data-and-market-contracts.md) 和 [Tivelo Data](../../packages/tivelo-data/README.md)。

## 缓存分层与容量

缓存不是单个全局字典，也没有统一 TTL。应分别判断：结果是否仍有效、行情时间是否新鲜、是否正在计算，以及对象是否需要从容量预算中淘汰。

| 层级 | 缓存或复用对象 | 有效性与容量 |
| --- | --- | --- |
| Repository 热路径 | 最新日 enriched、维表、资产映射 | 主要由刷新和快照替换控制，不依赖统一 TTL |
| Repository 历史 | enriched 历史和盘中递推基础 | 使用版本检查、刷新与预热；盘中基础尽量复用昨日历史 |
| 单标的展示补充 | `_prepared_daily` | 最多 1024 项；按资产和标的组织，校验范围版本；不等于完整历史缓存 |
| ETF 实时计算 | 历史输入帧 | 根据日期和文件指纹复用；超过 64 MiB 不缓存该帧 |
| `daily.prepare` | 相同日线补齐工作 | TTL 30 秒；128 项；32 MiB；最多 32 个 pending 单元 |
| `minute.pull` | 重叠标的的分钟补拉 | TTL 2 秒；8192 项；32 MiB；最多 8192 个 pending 单元 |
| `minute.sync` | 单标的历史分钟同步 | TTL 30 秒；128 项；最多 32 个 pending 单元 |
| 指数分钟 | 查询返回结果 | TTL 10 秒；按标的、日期和选源复用 |
| 筛选历史兜底 | 历史计算帧 | TTL 120 秒；最多 10 项 |
| 回测 `PanelCache` | 同一输入面板 | TTL 180 秒；LRU 最多 2 项；相同构建工作共享 |
| 回测磁盘矩阵 | 已物化矩阵 | 默认磁盘预算 512 MiB；按输入版本复用，可用只读 mmap 加载 |
| 策略结果 | JSON 及内存反序列化结果 | 文件路径、`mtime_ns`、大小指纹；实时结果由相应监控链路更新 |
| 浏览器内存 | TanStack Query | 默认 `staleTime=5s`；各查询可覆盖，SSE 主动失效 |
| 浏览器持久化 | 慢变查询白名单 | localStorage，最大恢复年龄 24 小时；不保存实时价格与分钟行情 |

数值限制属于各缓存自己的预算。`SharedWork` 的字节统计依赖调用方的 `size_of`，默认计数不能理解为精确对象内存；列表中各上限也不能相加后当作进程 RSS 上限。

### 相同请求如何合并

```mermaid
flowchart TB
    Request["请求：构造完整缓存键"] --> Cache{"TTL 内有结果？"}
    Cache -->|是| Hit["返回并更新 LRU"]
    Cache -->|否| Pending{"同键正在执行？"}
    Pending -->|是| Wait["等待已有 Future"]
    Pending -->|否| Limit{"pending 容量允许？"}
    Limit -->|否| Busy["返回繁忙，不无限排队"]
    Limit -->|是| Run["锁外执行网络或计算"]
    Run -->|成功| Save["检查 epoch 与容量，再缓存结果"]
    Run -->|失败| Fail["通知等待者；短时失败退避"]
    Save --> Done["完成 Future，共享结果"]
    Wait --> Done
```

`SharedWork` 同时提供任务合并、TTL、LRU、容量限制和失败退避。失败只短暂记录时间戳，默认退避 1 秒，避免保存异常堆栈引用大对象。`clear()` 增加 epoch，使清理前发出的旧任务不能在完成后重新填回缓存；这不等于取消已经运行的任务。

关键缓存键示例：

- `daily.prepare`：数据根目录、能力集合、资产、标的、实际补齐起止日期、日线源、因子源、源配置版本、`through(end)`。
- `minute.pull`：数据根目录、选源版本、资产、原价基准、起止时间、本地分区文件指纹、标的。
- 回测面板：标的集、时间窗口、所需列、资产类型及数据 generation。

网络和重计算在锁外完成，写入前再次检查选源或价格基准，避免换源期间把旧请求结果写入新上下文。内存缓存、共享工作和 SSE 订阅主要属于单进程；增加 Web worker 数量不会自动获得跨进程行情去重和缓存一致性。

## 版本发布与失效

主股票和 ETF enriched 写入路径通过发布标记协调文件和读取端：先声明 `publishing`，写入并替换分区，再提交 `ready` 及新 generation。文件内容未改变时，可跳过无意义的版本递增。

```mermaid
stateDiagram-v2
    [*] --> Ready
    Ready --> Publishing: 认领发布，记录原版本
    Publishing --> Ready: 分区发布完成，提交新版本
    Publishing --> Ready: 未落盘即失败，释放认领
    Publishing --> Incomplete: 已部分落盘后失败
    Incomplete --> Publishing: 后续符合条件的修复发布
    Incomplete --> Ready: 孤儿发布按恢复逻辑处理
    note right of Incomplete
        不是跨文件事务回滚
        恢复可读不证明内容已完整修复
    end note
```

发布心跳默认 30 秒，失效认领阈值 600 秒。部分写入失败时，同进程不会简单把标记改回 `ready` 放行半更新状态；启动及孤儿恢复有单独逻辑。这是发布保护机制，不是所有 Parquet 文件组成的 ACID 事务，也不保证中断后自动补齐所有数据。

范围版本通过 `through(end)` 表达查询截止日期之前的数据是否变化。例如只更新今天时，截止昨天的研究面板可以继续复用；若修订进入该面板的历史区间，则相关缓存键应变化。只有接入范围版本的缓存具有这种精细失效能力，不能推断所有缓存都自动遵循它。

| 事件 | 磁盘与版本 | 内存与页面 |
| --- | --- | --- |
| 盘中仅更新今天 | 更新当日分区及相关版本 | 更新最新快照；历史截止昨天的范围缓存可复用；SSE 通知页面 |
| 历史价格或因子修订 | 重算受影响日期，发布范围变化 | 相关历史、指标与回测缓存需重新校验或构建 |
| 切到 gxquotes | 改变后续路由；旧文件仍存在 | 含源版本的请求缓存重新取数；不能据此认定全历史已换源 |
| 后端重启 | Parquet 与持久版本保留 | DuckDB 视图重建；进程缓存、去重与订阅恢复或重建 |
| 发布中断 | 可能留下部分已更新文件 | 受保护读取按发布状态处理；需要检查日志与修复结果 |

## 前端刷新与数据新鲜度

`quotes_updated` 是通知事件，携带时间、数量和修订信息，而不是全市场行情载荷。前端通过集中 query key 让受影响查询失效，然后请求 REST 获取数据。隐藏窗口通常仅标记 stale，不立即重拉；可见页面按配置刷新活跃查询。

自选 enriched 和策略等查询各有节流；详情可以只获取最新日行并合并已有历史，避免每个实时周期重传整段 K 线。日线和分钟还有修订检查链路。默认 `staleTime=5s` 表示结果在多久内被视为新鲜，不表示每 5 秒自动轮询，也不是缓存对象的回收期限。

localStorage 仅持久化成功的慢变查询，例如设置、能力矩阵、自选清单和策略清单。查询键首段精确匹配，因此 `watchlist` 不会连带保存 `watchlist-enriched` 实时报价。实际价格、分钟行情、市场概览等快变数据不进入该持久化白名单。

缓存命中不能证明报价实时。`quote_freshness` 根据标的日期、时间戳和交易时段表达 `live`、`delayed`、`stale`、`historical`、`unknown`、`missing`、`paused`、`disabled` 等状态。保留上一份有效结果时也应保留它的真实时间，不能用新的请求时间伪造新鲜度。

## gxquotes 接入建议

[内置 GXQuotes](../development/gxquotes/README.md) 使用 HTTP 拉取，提供证券目录、日 K、分钟 K、固定证券列表批量快照、全市场最新分钟、Gear10 前五档和 Action 10003 当日 L1 聚合成交明细。五档与聚合明细走独立能力路由，后者通过 REST 按需查询，不写入 K 线 Parquet，也不进入实时快照 Polars 表。完整交易时段性能仍待验收。[实施与验证记录](../validation/gxquotes-provider.md)列出数据口径、停牌处理、延迟与未通过验收的能力。以下表格保留通用选型参考。

### 入口选择

| 后续行情源的接口类型 | 建议入口 | 必须确认的边界 |
| --- | --- | --- |
| 结构稳定的 HTTP 拉取 | 先评估声明式 HTTP 数据源 | 鉴权、分页、批量请求、字段映射能否由现有配置表达 |
| Python SDK 或复杂鉴权 | Python Provider 插件 | SDK 线程安全、资源关闭、批次和限速、失败语义 |
| WebSocket 增量推送 | Provider 内聚合最新状态，再发布完整快照 | 初始全量、断线补齐、乱序、去重、跨日清理和数据新鲜度 |
| 仅有单标的历史查询 | 先提供 `daily` 或 `minute` | 不承诺全市场实时或分钟吞吐 |

如果后续来源使用推送，可在适配器内维护按标的组织的最新状态，让 `get_realtime()` 返回一致的完整快照。不要在行情回调中进行全历史指标重算，也不要给每个页面建立独立供应商连接。此方案尚未实现，具体队列、快照边界及重连策略需结合提供方协议决定。

### 建议实施顺序

1. 明确股票、ETF、指数覆盖范围及所需能力，收集少量脱敏样例，完成字段与单位映射表。
2. 从原始日线和实时快照开始接入，只声明已完成能力；若因子继续使用其他源，核对除权事件和原价的一致性。
3. 根据产品需求补充指数、自选和可见详情按码查询；验证空结果与失败不混淆。
4. 验证单标的分钟，再扩展到 `full_minute` 的修复与增量接口，测量全市场轮次耗时和供应商调用数。
5. 确定切源日期及历史处理范围。需要重拉时沿用同步、enriched 发布和缓存更新链路，不直接覆盖目录。
6. 验证盘中、午休、跨日、断线、历史修订及重启，确认页面新鲜度与实际数据时间一致。

### 性能与验收

优先复用批量请求和流式历史返回；把不变的历史输入留在缓存中，只计算必要的当日增量。高频推送不应直接决定落盘频率，应区分供应商接收频率、服务发布频率和页面刷新频率。

使用 `GET /api/data/workload` 观察 `executed`、`cache_hit`、`shared`、`failed`、`rejected` 及缓存 entries、bytes、pending。还应记录实际源调用次数、完整轮次耗时、行情年龄、内存和磁盘增长；不能只用 HTTP 响应时间评价接入效率。

验收至少覆盖：完整快照与部分补拉、股票与 ETF 隔离、指数失败保留、价格和量额转换、分钟时区、因子修订、盘口档位与零碎手数、聚合明细身份与日期、同键并发去重、换源途中请求、发布中断以及多窗口刷新。`trade_detail` 是按需读取的 L1 聚合记录；Level-2 逐笔归档和多副本集中行情服务不属于现有插件自动提供的能力，需要单独评估。

## 源码与验证入口

| 主题 | 主要源码或契约 |
| --- | --- |
| Provider 与路由 | [能力注册表](../../backend/app/data_providers/capabilities.py)、[注册入口](../../backend/app/data_providers/registry.py)、[插件契约](../development/plugin-development.md)、[插件模板](../../examples/data-source-plugin/README.md) |
| 实时与需求合并 | [quote_service.py](../../backend/app/services/quote_service.py)、[quote_demand.py](../../backend/app/services/quote_demand.py)、[quote_freshness.py](../../backend/app/services/quote_freshness.py) |
| 存储与热缓存 | [repository.py](../../backend/app/market_repository.py) 中的 `DataStore`、`KlineRepository` |
| 日线与分钟 | [kline_sync.py](../../backend/app/services/kline_sync.py)、[daily_bootstrap.py](../../backend/app/services/daily_bootstrap.py)、[minute_refresh.py](../../backend/app/services/minute_refresh.py)、[minute_shared_pull.py](../../backend/app/services/minute_shared_pull.py) |
| 指标与发布 | [指标 pipeline](../../backend/app/indicators/pipeline.py)、[enriched_generation.py](../../backend/app/enriched_generation.py) |
| 共享工作与观测 | [shared_work.py](../../backend/app/services/shared_work.py)、[workload.py](../../backend/app/services/workload.py) |
| 筛选与回测 | [screener.py](../../backend/app/services/screener.py)、[strategy_cache.py](../../backend/app/services/strategy_cache.py)、[回测 engine](../../backend/app/backtest/engine.py)、[matrix.py](../../backend/app/backtest/matrix.py) |
| 前端缓存与通知 | [main.tsx](../../frontend/src/main.tsx)、[queryKeys.ts](../../frontend/src/lib/queryKeys.ts)、[queryPersist.ts](../../frontend/src/lib/queryPersist.ts)、[useQuoteStream.ts](../../frontend/src/lib/useQuoteStream.ts) |
| 独立研究引擎 | [storage.py](../../packages/tivelo-data/src/tivelo_data/storage.py)、[publications.py](../../packages/tivelo-data/src/tivelo_data/publications.py)、[数据契约](../development/engine-platform/data-and-market-contracts.md) |

以下命令验证工作台缓存。实际市场覆盖需按[交易日复验清单](../operations/gxquotes-trading-day.md)核对。

```bash
cd backend
uv run pytest -q \
  tests/test_shared_work.py \
  tests/test_enriched_generation.py \
  tests/test_get_daily_cache_reuse.py \
  tests/test_minute_partition_merge.py \
  tests/test_strategy_cache_memory.py \
  tests/test_quote_etf_history_cache.py
```

Provider 适配测试还可参考 [指数补充](../../backend/tests/test_custom_provider_indices.py)、[五档契约](../../backend/tests/test_custom_depth_provider.py)、[日线路由](../../backend/tests/test_kline_daily_provider_route.py) 和 [分钟时区](../../backend/tests/test_kline_sync_timezone.py)。后续修改以 [贡献指南](../../CONTRIBUTING.md) 和 [二次开发指南](../development/secondary-development.md) 为准。
