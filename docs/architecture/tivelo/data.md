# Data：版本化数据引擎

`tivelo-data` 将来源明确的行情等事实变成可固定、可追溯的数据版本，并通过快照读器提供查询。它依赖 Contracts、PyArrow、DuckDB 和 Polars，核心数据引擎可在没有 TSP 页面及回测实现的环境中使用。

源码目录：`packages/tivelo-data/src/tivelo_data/`。库入口：`DataEngine`；命令行入口：`tivelo-data`。

## 主要组成

| 模块 | 用途 |
| --- | --- |
| [engine.py](../../../packages/tivelo-data/src/tivelo_data/engine.py) | `DataEngine`，串联计划、同步、校验、发布、快照与读器 |
| [providers.py](../../../packages/tivelo-data/src/tivelo_data/providers.py) | Provider、来源解析器、分页结果与同步上下文 |
| [storage.py](../../../packages/tivelo-data/src/tivelo_data/storage.py) | 候选数据、不可变事实文件和 SQLite 事务索引 |
| [reader.py](../../../packages/tivelo-data/src/tivelo_data/reader.py) | 按固定快照查询、选择历史修订、返回列式批次 |
| [publications.py](../../../packages/tivelo-data/src/tivelo_data/publications.py) | 首次发布记录及增量消费游标 |
| [repository_daily.py](../../../packages/tivelo-data/src/tivelo_data/repository_daily.py)、[repository_minute.py](../../../packages/tivelo-data/src/tivelo_data/repository_minute.py) | 从 TSP 旧仓库导入日线、分钟数据 |
| [export.py](../../../packages/tivelo-data/src/tivelo_data/export.py)、[jsonl.py](../../../packages/tivelo-data/src/tivelo_data/jsonl.py)、[cli.py](../../../packages/tivelo-data/src/tivelo_data/cli.py) | 便携快照、JSONL 输入和命令行 |
| `adapters/`、`legacy/`、供应商模块 | 显式格式转换、工作台旧接口共享实现及具体数据源接入 |

## 同步、发布和查询的区别

| 阶段 | 作用 | 此时能否被已发布快照读取 |
| --- | --- | --- |
| `plan_sync` | 检查来源能力并形成计划 | 否，不创建数据目录 |
| `sync` | 有界分页采集，保存本次候选 | 否 |
| `validate` | 检查事实、格式、覆盖与摘要 | 否 |
| `publish` | 保存不可变版本并提交索引事务 | 版本已发布，仍需被快照引用 |
| `create_snapshot` | 固定一组版本引用 | 是 |
| `open_reader` | 打开指定快照并持有读器引用 | 按快照范围读取 |

复制完一个 Parquet 文件不等于发布成功。SQLite 事务提交才是发布可见性的边界；候选校验失败或提交中断不能把半成品暴露为正常快照。

## 数据保存在哪里

独立调用时由 `DataEngine(root, ...)` 或 CLI 的 `--root` 指定目录。主要布局如下：

```text
引擎数据根目录/
├── index.sqlite3
├── staging/<operation>/
├── datasets/<摘要前两位>/<摘要>.parquet
└── dataset_versions/<version_id>/manifest.json
```

Parquet 保存事实；SQLite 保存版本、快照、引用和发布索引；DuckDB 用于查询和数据处理，不是另行部署的数据库服务。TSP 研究任务当前将这个根目录设为 `<DATA_DIR>/research/engine/data/`，详见[宿主准备入口](../../../backend/app/services/engine_jobs/preparation.py)。

## 与旧仓库相接时要保持的边界

- TSP v1 分钟时间是北京时间 naive datetime，公共事实使用 UTC；转换发生在显式适配器中。
- enriched 前复权 OHLC 不能改一个标签就当成原价；缺少原价字段应明确失败。
- 只有当前分区的数据不能凭空恢复历史修订，必须如实声明 `knowledge_basis`。
- `source_response` 覆盖表示完整接收了本次响应，不证明每个交易时段都齐全。
- 工作台实时缓存、API、SSE 和界面刷新仍由 TSP 管理，不是发布研究快照自动完成的动作。

入门代码、CLI、分页和恢复约定见 [Data README](../../../packages/tivelo-data/README.md)。继续阅读：[源码与兼容层](../code-guide/tivelo-data.md) · [SQLite 索引](../../research/market-data-research/research-index.md) · [原生结构与快照](../../research/market-data-research/research-contracts.md)。
