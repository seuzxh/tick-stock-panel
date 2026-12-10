# 独立研究引擎 SQLite 索引结构补充

此页补齐“关联数据库表结构”的边界：`SnapshotStore` 的 SQLite 索引与工作台 DuckDB 内存视图是两套存储。本文覆盖索引表、约束与发布关系，不代表原生研究数据全部 Arrow Schema 和 Provider 接入流程已整理完成。

基线 `be14337e`；源码：[SnapshotStore](../../../packages/tivelo-data/src/tivelo_data/storage.py#L76)、[发布日志初始化](../../../packages/tivelo-data/src/tivelo_data/publications.py#L47)。

## 1. 文件与目录

```text
<RESEARCH_ROOT>/
├── index.sqlite3
├── staging/<operation>/candidate.json
├── staging/<operation>/final-00000.parquet
├── dataset_versions/<version_id>/manifest.json
├── snapshots/<snapshot_id>/manifest.json
└── <artifact.path>                  # 相对路径，由版本 manifest 描述
```

暂存、版本、快照目录在对应操作时创建，空库不一定已有全部目录。不能将工作台 `kline_daily/date=...` 直接视为已登记的研究版本：数据文件之外还需要 manifest、摘要和索引发布。

## 2. 七张业务表

类型均为 SQLite 声明类型；完整 DDL、唯一约束和触发器见 [research-index.sql](storage/research-index.sql)。`PRAGMA table_info` 和外键结果见[样例 JSON 的 research_index](examples/storage-inspection.json)。

| 表 | 字段 | 主键／约束／职责 |
| --- | --- | --- |
| metadata | key TEXT，value TEXT NOT NULL | key 主键；存储格式、writer 和 publication_stream 身份 |
| versions | version_id TEXT，dataset_id TEXT NOT NULL，manifest TEXT NOT NULL | version_id 主键；已发布数据集版本，manifest 为序列化内容 |
| snapshots | snapshot_id TEXT，manifest TEXT NOT NULL | snapshot_id 主键；固定版本组合的快照 |
| snapshot_versions | snapshot_id TEXT NOT NULL，version_id TEXT NOT NULL | 联合主键；分别外键到 snapshots / versions，多对多映射 |
| refs | owner TEXT NOT NULL，snapshot_id TEXT NOT NULL | 联合主键；snapshot_id 外键，记录快照持有者 |
| reader_refs | owner TEXT NOT NULL，snapshot_id TEXT NOT NULL | 主键顺序为 snapshot_id,owner；复合外键 owner,snapshot_id → refs，删除级联 |
| publication_events | sequence INTEGER，event_id TEXT NOT NULL，dataset_id TEXT NOT NULL，version_id TEXT NOT NULL，recorded_at TEXT NOT NULL | sequence 自增主键；event_id 和 version_id 各唯一；version_id 外键到 versions |

SQLite 另外自动创建 `sqlite_sequence` 来管理自增计数；它不是应用自定义业务表。不要把 SQLite 的 TEXT PRIMARY KEY 自动等价成显式 NOT NULL：这里提供实际 DDL 和 PRAGMA 输出，由调用层契约补充 ID 校验。

## 3. 关联、索引与触发器

```mermaid
erDiagram
    versions ||--o{ snapshot_versions : version_id
    snapshots ||--o{ snapshot_versions : snapshot_id
    snapshots ||--o{ refs : snapshot_id
    refs ||--o| reader_refs : owner_snapshot_id
    versions ||--o| publication_events : version_id
```

- 显式索引 `publication_dataset(dataset_id, sequence)` 用于按数据集增量读取发布事件。
- `record_dataset_publication` 在 versions 插入后自动生成发布事件；事件 ID 是 32 位十六进制，recorded_at 为 UTC 文本。
- UNIQUE 和 PRIMARY KEY 还会产生 SQLite 内部索引；不应另造相同约束的索引名称。
- 数据文件安装与索引提交不是同一物理写入，但只有已提交的索引记录才使 manifest 成为可见版本。文件安装后、索引提交前崩溃可能留下孤儿文件，不能描述为已发布的部分版本。

源码：[文件发布与索引](../../../packages/tivelo-data/src/tivelo_data/storage.py#L253)、[快照保存](../../../packages/tivelo-data/src/tivelo_data/storage.py#L341)、[发布触发器](../../../packages/tivelo-data/src/tivelo_data/publications.py#L60)。

## 4. 连接与事务

连接启用 `PRAGMA foreign_keys=ON`、`PRAGMA synchronous=FULL`；事务使用 `BEGIN IMMEDIATE`，成功 commit，异常 rollback。合成初始化已核实这两个 PRAGMA，以及所有表、外键、显式索引和触发器的存在。

来源：[connection / transaction](../../../packages/tivelo-data/src/tivelo_data/storage.py#L153)。这套保障不能套用到工作台普通 Parquet 文件或 DuckDB 内存视图。

## 5. 实际空库参考数据与查询

合成初始化得到的 metadata：

```json
{
  "format": "tivelo-data-store-v1",
  "writer": "0.1.0a1",
  "publication_stream": "<generated 32-hex stream identity>"
}
```

publication_stream 每个新库生成不同值，此处替换成占位符。其余业务表在未实际发布前为空；不伪造可被读取器验证通过的版本 manifest。

```sql
SELECT name, sql FROM sqlite_master WHERE type IN ('table', 'index', 'trigger');
PRAGMA table_info(versions);
PRAGMA foreign_key_list(snapshot_versions);

SELECT sv.snapshot_id, v.dataset_id, v.version_id
FROM snapshot_versions AS sv
JOIN versions AS v ON v.version_id = sv.version_id
ORDER BY sv.snapshot_id, v.dataset_id;

SELECT sequence, dataset_id, version_id, recorded_at
FROM publication_events WHERE sequence > ? ORDER BY sequence LIMIT ?;
```

原生数据的字段、精度、可用时间和 profile 校验，以及已发布版本/快照的完整样例仍属于清单 16 的后续部分；本次没有把这些未经验证的内容当作既有工作台转换规则。
