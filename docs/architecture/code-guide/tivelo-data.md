# Tivelo Data 独立引擎与工作台兼容层

实际源码位于 `packages/tivelo-data/src/tivelo_data/`。这个包同时包含独立版本化数据引擎和部分工作台旧契约的共享实现。工作台的 `app.data_providers.base` 是兼容入口；工作台 `app.market_repository` 仍有自身仓库、缓存和业务集成，不能认为已经全部迁入独立引擎。源码基线：`c5c493c1`。

## 源码地图

| 模块 | 职责 |
| --- | --- |
| [`engine.py`](../../../packages/tivelo-data/src/tivelo_data/engine.py) | `DataEngine`：计划、同步、校验、发布、快照和读器入口 |
| [`providers.py`](../../../packages/tivelo-data/src/tivelo_data/providers.py) | 原生 Provider、SourceResolver、FetchPage、SyncContext 与来源锁定 |
| [`storage.py`](../../../packages/tivelo-data/src/tivelo_data/storage.py) | Candidate、SnapshotStore、暂存、不可变文件和 SQLite 事务索引 |
| [`reader.py`](../../../packages/tivelo-data/src/tivelo_data/reader.py) | SnapshotReader：固定快照查询、历史修订选择与列式批次 |
| `records.py`、`publications.py` | 记录处理、发布日志和消费游标 |
| `adapters/`、`legacy/` | 工作台 v1 显式适配与旧 Provider/存储辅助契约 |
| `repository_daily.py`、`repository_minute.py`、`repository_factors.py` | 从工作台仓库导入对应数据的适配 |
| `tdx_*.py`、`fuyao_*.py` | 数据源相关采集与连接实现 |
| `native_source.py`、`native_session.py`、`_source_process.py` | 原生数据源会话和进程相关机制 |
| `extension_capture.py` | 扩展表的观察与历史输入采集 |
| `export.py`、`jsonl.py`、`cli.py`、`http/` | 快照导出、JSONL、命令行与 HTTP 接口 |

## 两条链路的边界

```mermaid
flowchart TB
  P["GXQuotes TSP Provider v1"] --> S["工作台 Services"]
  S --> WR["工作台 Repository"]
  WR --> WF["可更新的行情 Parquet 分区与热缓存"]
  OLD["app.data_providers.base 等兼容入口"] --> LEG["tivelo_data.legacy 共享旧契约"]
  WF --> AD["repository_* 与 V1BarAdapter 显式转换"]
  AD --> ENG["DataEngine"]
  NEW["实现原生 Provider 的数据源"] --> RES["SourceResolver"]
  RES --> ENG
  ENG --> STORE["不可变事实文件与 SQLite 版本索引"]
  STORE --> READ["SnapshotReader 固定版本读取"]
  READ --> BT["研究任务与独立回测"]
```

工作台的实时“快照”是某轮市场状态；引擎的 snapshot 是一组已发布数据版本的固定引用。两者虽然同名，生命周期和复现保证不同。安装 TSP v1 插件不会自动让它成为实现 `describe/check_ready/fetch/close` 的原生 Provider，需要对应适配。

## 一次同步与发布

```mermaid
flowchart TD
  A["SyncRequest"] --> B["plan_sync：解析并锁定来源能力"]
  B --> C["sync：有界分页，检查取消和覆盖"]
  C --> D["staging 中的 Candidate"]
  D --> E["validate：事实、schema、摘要与覆盖校验"]
  E --> F["publish：安装不可变事实与 manifest"]
  F --> G["SQLite 事务提交版本与发布记录"]
  G --> H["create_snapshot：固定 version_ids"]
  H --> I["open_reader：持有引用并查询"]
  I --> J["关闭读器，释放临时引用"]
  C -->|失败| X["不发布本次候选"]
  E -->|失败| X
```

`plan_sync` 只检查能力，不创建数据目录；同步结果先暂存，不能直接被已发布快照查询。最终页必须交付 Coverage，有界分页与游标校验防止无限拉取。来源通过注入提供，引擎不维护另一套全局供应商优先级。每个并发同步任务应有独立 Provider 生命周期，完成或失败都要关闭。

## 存储、查询与恢复

```text
显式指定的引擎数据根目录/
├── index.sqlite3                     版本、快照、引用与发布日志
├── staging/<operation>/              本次同步候选
├── datasets/<摘要前两位>/<摘要>.parquet 不可变事实文件
└── dataset_versions/<version_id>/manifest.json
```

这是主要持久化对象示意，完整文件布局由存储实现管理；不要把它与工作台按交易日期分区的目录互换。

| SQLite 对象 | 用途 |
| --- | --- |
| `metadata` | 格式、写入器版本及发布流身份 |
| `versions` | 数据版本与 manifest |
| `snapshots`、`snapshot_versions` | 快照及其固定版本集合 |
| `refs`、`reader_refs` | 持久或读器临时引用，保护正在消费的快照 |
| `publication_events` | 首次成功发布的顺序记录，供游标消费 |

Parquet 保存事实；SQLite 管理发布可见性和引用；SnapshotReader 使用查询引擎读取快照指定的文件，不需要把全部历史预装入内存。文件已经复制不等于发布成功，SQLite 提交才是可见性边界。提交前中断可能留下未索引文件；已有快照不会因此读到半成品。发布同一版本可幂等重试。

发布日志消费顺序是“读取一页 → 完成下游处理 → 保存游标”。中断后可能重放，消费者按订阅和 event_id 去重。游标绑定数据目录身份和过滤条件，不能任意跨库复用。发布记录时间不是事实的市场发生时间。

## 旧数据如何转换

| 维度 | 工作台 v1 | 独立引擎 |
| --- | --- | --- |
| 分钟时间 | 北京时间 naive datetime | UTC 微秒精度 |
| 数值 | 常见 Float 列与既有单位 | `decimal128(38,12)` 等明确物理契约 |
| 可见版本 | 当前分区与缓存状态 | 固定版本、`available_at` 与修订语义 |
| 研究证据 | 可能只有当前重建结果 | 必须声明真实 knowledge_basis |
| 价格基准 | raw、enriched qfq 等分层 | 查询和事实显式声明 price_basis |

这些转换由适配器显式承担。不能把 enriched 前复权价重新标记为原价；不能为没有历史发布时间的数据伪造当时已知时间。`coverage_basis=source_response` 只说明完整接收该响应，不证明所有交易分钟齐全。

用于行情中台时，可让工作台负责当前态服务，再由独立引擎发布可追溯研究输入。生产消费前仍需核对源端覆盖、停牌/交易日证据和快照固定范围。具体库 API、CLI 和许可要求见 [Tivelo Data README](../../../packages/tivelo-data/README.md)，研究集成见 [工作台引擎任务](../../development/engine-platform/workbench-research-jobs.md)。
