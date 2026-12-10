# 工作台行情架构与源码入口

核查基线：`be14337ed0d231f61c070255ed4b9e290d7443a2`；日期：2026-11-29。除明确标注的建议和样例外，本页为源码确认的当前实现。

## 1. 主链路

```mermaid
flowchart TB
    Vendor[TickFlow / 插件 / HTTP 自定义源]
    Route[七类能力路由]
    Quote[QuoteService 实时快照]
    Sync[日线 / 分钟 / 指数 ETF 同步]
    Side[维表 / 财务 / 五档 / 扩展数据]
    Raw[(原始 Parquet)]
    Compute[Polars 复权与指标]
    Enriched[(enriched Parquet 存储列)]
    Memory[Repository / 服务内存快照与计算缓存]
    SQL[DuckDB 内存视图]
    Consumers[筛选 / 监控 / 回测 / 分析]
    API[FastAPI REST]
    SSE[SSE 更新通知]
    UI[React / TanStack Query / 图表]
    Vendor --> Route
    Route --> Quote
    Route --> Sync
    Route --> Side
    Quote --> Raw
    Sync --> Raw
    Side --> Raw
    Raw --> Compute --> Enriched
    Compute --> Memory
    Enriched --> Memory
    Raw --> SQL
    Enriched --> SQL
    Memory --> Consumers
    Memory --> API
    SQL --> API
    Consumers --> API
    Quote -.-> SSE
    SSE -.-> UI
    API --> UI
```

箭头表示主要依赖，不表示每个 API 都扫描数据库。很多热路径直接用 Polars 内存对象；财务 API 直接通过服务读取 Parquet；统一 DuckDB 视图是可选查询模型，并非所有上层服务的唯一入口。

证据：[生命周期组装](../../../backend/app/main.py#L119)、[DataStore 与 Repository](../../../backend/app/tickflow/repository.py#L117)、[财务读取](../../../backend/app/services/financial_sync.py#L300)、[REST 与 SSE](../../../backend/app/api/intraday.py#L200)。

## 2. 源码目录与职责

```text
backend/app/
├── main.py                       # 生命周期：创建 store/repo、启动服务及调度
├── config.py                     # 数据根目录、环境配置
├── data_providers/
│   ├── capabilities.py           # 七类能力注册与路由矩阵
│   ├── base.py                   # 转发 tivelo_data.legacy.base，非独立契约副本
│   ├── normalizer.py             # 转发 tivelo_data.legacy.normalizer
│   ├── schemas.py                # 声明性列清单，不能当作物理 Schema
│   ├── minute_normalizer.py      # 分钟字段和北京墙钟归一
│   └── custom/                   # HTTP 适配、插件注册、配置、映射
├── services/
│   ├── quote_service.py          # 快照拉取、落盘、计算和通知
│   ├── kline_sync.py             # 日线、因子、分钟规范化及写入
│   ├── index_sync.py             # 指数和 ETF 维表、历史数据
│   ├── instrument_sync.py        # 股票维表及历史字段补全
│   ├── financial_sync.py         # 财务历史合并和独立读取
│   ├── depth_service.py          # 盘口封单判断与旁路存储
│   └── ext_data.py               # 扩展数据配置与写入
├── tickflow/repository.py        # Parquet 仓库、DuckDB 视图、内存缓存
├── parquet.py                    # 日线/enriched 的读取 Schema 与旧分区兼容
├── indicators/pipeline.py        # 复权、指标、信号和存储列裁剪
├── share_capital.py              # 历史股本可用日期与换手率依赖
├── enriched_generation.py        # 发布状态、范围版本和读保护
├── jobs/daily_pipeline.py        # 盘后同步及视图刷新编排
└── api/                         # HTTP/SSE、扩展表动态视图
frontend/src/lib/
├── api.ts                       # 请求与前端类型
├── queryKeys.ts                 # 集中查询键
├── useQuoteStream.ts            # SSE 消费与查询失效
├── useSharedQueries.ts          # 页面共享查询
└── queryPersist.ts              # 浏览器持久化白名单
packages/tivelo-data/src/tivelo_data/
├── legacy/                     # 工作台兼容 Provider/normalizer 契约
└── storage.py                   # 独立版本化研究存储，非工作台 DataStore
```

目录是源码位置，不是要求新建的 gxquotes 代码目录。

## 3. 启动、线程与进程边界

1. `main.py` 创建 `DataStore(defer_database=True)` 和 `KlineRepository`，放进 `app.state`。DuckDB 首次访问 `store.db` 时初始化。
2. 仓库后台预热 enriched；`QuoteService` 绑定同一仓库，启动行情循环。日线调度、分钟服务、财务及扩展数据服务各自编排任务。
3. `DataStore` 的数据库为 `duckdb.connect(database=":memory:")`，重启后重建目录对应的视图；行情持久化由 Parquet 承担。
4. Repository 的 SQL 读使用独立 cursor，读并发默认 3、环境变量 `TICK_DUCKDB_READ_CONCURRENCY` 限制在 1–16；DDL 使用独立锁。扩展 API 还存在直接根连接执行 DDL 的旧路径，不能把锁契约推广到全部视图入口。
5. 仓库缓存、任务复用和 SSE 订阅状态属于进程内对象；这些实现不提供跨多个后端 worker 的自动共享。

证据：[启动与缓存预热](../../../backend/app/main.py#L119)、[后台服务](../../../backend/app/main.py#L237)、[延迟数据库初始化](../../../backend/app/tickflow/repository.py#L163)、[并发与游标](../../../backend/app/tickflow/repository.py#L342)、[扩展视图刷新](../../../backend/app/api/ext_data.py#L1719)。

关键配置：`DATA_DIR` 控制数据根目录；七类 provider 偏好见下表；实时默认间隔 6 秒，自定义源下限 1 秒、上限 60 秒，实际周期还包含取数和计算时间；盘后调度默认北京 15:35、维表调度默认 09:10。证据：[实时常量](../../../backend/app/services/quote_service.py#L275)、[调度偏好](../../../backend/app/services/preferences.py#L655)。这些值是实现默认值，不是延迟承诺。

## 4. 七类能力与实际调用契约

| 能力 | 配置字段 | 数据形态和主要调用方 |
| --- | --- | --- |
| daily | `daily_data_provider` | 历史 OHLCV 帧，`kline_sync`；维表通常跟随日线源 |
| adj_factor | `adj_factor_provider` | 单次除权事件，因子同步与复权计算 |
| realtime | `realtime_data_provider` | 自定义插件实际返回 `list[dict]` 快照，QuoteService 消费 |
| minute | `minute_data_provider` | 分钟帧，按需图表／回测／分钟同步 |
| full_minute | `full_minute_data_provider` | 全市场分钟批量；`get_intraday_batch`，可选增量接口 |
| depth5 | `depth5_data_provider` | 按 symbol 索引的盘口，DepthService 消费 |
| financial | `financial_data_provider` | 按财务表拉取 DataFrame，字段由源提供 |

注册表：[capabilities.py](../../../backend/app/data_providers/capabilities.py#L28)。实际 HTTP 适配：[GenericHTTPProvider](../../../backend/app/data_providers/custom/provider.py#L105)。

三个容易误读的边界：

- [legacy Protocol](../../../packages/tivelo-data/src/tivelo_data/legacy/base.py#L54) 的 `get_realtime` 注解为 DataFrame，但 [GenericHTTPProvider.get_realtime](../../../backend/app/data_providers/custom/provider.py#L259) 实际返回列表；应结合 [QuoteService 的消费路径](../../../backend/app/services/quote_service.py#L855) 实现适配。
- [schemas.py](../../../backend/app/data_providers/schemas.py#L4) 包含 `asset_type/source/freq` 等声明列，日线、分钟物理写入通常不保留这些列。以规范化函数与实际写入为准。
- `asset_type` 决定读取哪个目录，不应仅按证券代码猜资产；同一数据目录不按供应商隔离，换路由不会自动重建旧文件。

## 5. 实时与历史如何进入存储

```mermaid
sequenceDiagram
    participant P as Provider
    participant Q as QuoteService
    participant R as Repository
    participant I as Polars 计算
    participant U as 浏览器
    Q->>P: get_realtime 等快照接口
    P-->>Q: 标准化记录列表
    Q->>Q: _build_daily：last_price→close，timestamp→quote_ts
    Q->>R: 当日原始分区写入
    Q->>I: 原价 / 因子 / 历史基线 / 维表
    I-->>R: 完整内存 enriched
    R->>R: 存储列裁剪后落盘；内存保留完整计算列
    Q-->>U: quotes_updated：ts、symbol_count、revision
    U->>R: 经 REST 读取最新缓存或图表数据
```

完整快照默认覆盖当日分区；少量定向补充有 merge 路径。推送增量不能无条件当作全市场快照输入覆盖路径。`_build_daily` 以北京当前交易日期归属，并过滤时间戳落在旧日的记录；缺少时间戳时无法通过此规则判断陈旧。

历史同步经规范化、按日分区 upsert；除权事件独立保存。`compute_enriched` 先保留 `raw_close/raw_high/raw_low`，应用前复权，再计算指标。盘后任务最终刷新视图和缓存。分钟先统一北京墙钟，再按 `(symbol, datetime)` 合并。

证据：[实时记录转换](../../../backend/app/services/quote_service.py#L1216)、[覆盖与合并](../../../backend/app/tickflow/repository.py#L2804)、[历史日线同步](../../../backend/app/services/kline_sync.py#L336)、[复权计算入口](../../../backend/app/indicators/pipeline.py#L1054)、[分钟写入](../../../backend/app/services/kline_sync.py#L794)、[SSE 消费](../../../frontend/src/lib/useQuoteStream.ts#L172)。

## 6. 数据关联和字段血缘

```mermaid
flowchart LR
    D[原始日线 symbol,date] --> C[保留 raw 价格并复权]
    F[因子 symbol,trade_date,ex_factor] -->|按 symbol 分组 / 向后 asof| C
    C --> I[指标和信号]
    M[维表 symbol] -->|left join| I
    H[股本历史 symbol,period_end,announce_date] -->|按可用日期 asof| I
    I --> E[enriched 存储字段]
    I --> R[运行时指标 / 名称 / 扩展因子]
    E --> V[kline_enriched 等视图]
```

| 关联／派生 | 当前规则 | 使用时的边界 |
| --- | --- | --- |
| 日线 ↔ 维表 | symbol 左连接，期望多日线对一证券 | 股票维表写入不统一强制去重；重复 symbol 可能放大 join 行数 |
| 日线 ↔ 因子 | 每个 symbol 事件累乘；按 `date >= trade_date` 向后 asof | `qfq = raw × 当前累乘 / 最新总累乘`；事件比率不是每日累计因子 |
| 日线 ↔ 历史股本 | 按可用日期向后 asof；缺历史回落维表 | 当前实现公告日缺失时回落报告期末，不能声称所有无公告日样本都严格 point-in-time |
| 换手率 | `volume × 100 / float_shares × 100` | volume 为手、股本为股；enriched 输出百分数值 |
| 动态指标 | 从复权 OHLCV 和历史窗口运行时计算 | `ma5` 等不因存在于内存就自动存在于 DuckDB enriched 视图 |
| 多资产统一 | `UNION ALL BY NAME`，添加资产标签 | 不去重、不做复权、不转换供应商字段 |

证据：[因子算法](../../../backend/app/indicators/pipeline.py#L248)、[换手率](../../../backend/app/indicators/pipeline.py#L796)、[历史股本可用日期](../../../backend/app/share_capital.py#L29)、[统一视图](../../../backend/app/tickflow/repository.py#L256)。

合成示例：11 月 26 日原价 10 元，27 日发生比率为 2 的事件，则 26 日前复权 close 为 5，raw_close 保持 10。27 日 200 手、流通股本 1,000,000 股，对应 enriched turnover_rate 为 2，即 2%。这些数值已通过真实计算函数验证，见[样例说明](examples.md)。

## 7. 独立研究引擎边界

`tivelo_data.storage.SnapshotStore` 使用不可变数据文件及 `index.sqlite3` 管理版本、快照和引用。工作台兼容接口虽已转发到该包的 `legacy` 命名空间，但不代表工作台 Parquet 已自动迁移到 SnapshotStore。

证据：[legacy 转发](../../../backend/app/data_providers/base.py#L1)、[独立 SnapshotStore](../../../packages/tivelo-data/src/tivelo_data/storage.py#L76)。SQLite 索引 DDL 已单独补在[研究索引结构](research-index.md)；原生研究数据 Schema 和完整版本/快照样例仍属于清单 16 的后续部分。
