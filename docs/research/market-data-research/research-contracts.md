# 独立研究引擎：原生数据、版本与快照

2026-11-30，源码 `4ad94c75`；补齐清单 16。SQLite 的 7 张业务表、索引、触发器与查询已在 [research-index.md](research-index.md) 和 [research-index.sql](storage/research-index.sql)；本页补原生 Parquet 与 manifests。工作台 DuckDB 视图不能当成原生研究的物理 Schema。

## agent 可读取的结构定义

[runtime-inspection.json](examples/runtime-inspection.json) 的 `native.schemas` 导出 9 类记录：instrument、symbol_mapping、bar、corporate_action、adjustment_factor、opening_observation、extension_value、order_book_observation、trade_print。每类包含全部物理字段／Arrow 类型／nullable、metadata、business_key、revision_key，以及完整 Pydantic JSON Schema（含嵌套结构、枚举和验证约束的结构部分）。跨字段校验仍要运行模型验证，JSON Schema 不能表达全部 Python validator。

所有 Schema 来自 [records.arrow_schema](../../../packages/tivelo-data/src/tivelo_data/records.py#L22) 和 [facts](../../../packages/tivelo-contracts/src/tivelo_contracts/facts.py)，不手工补造字段。标量使用 string/int64/bool/decimal128(38,12)/timestamp(us,UTC)/date32；嵌套字段为 struct。metadata 固定 `tivelo.schema=2.0`、record_type、timezone=UTC、decimal 描述。

## 与工作台的转换边界

| 工作台值 | 原生研究值 | 必须做的工作 |
| --- | --- | --- |
| symbol（600000.SH） | instrument_id＋symbol_mapping | 稳定身份与交易所符号分开；映射有效期和已知时间要明确 |
| date／北京时间 naive minute | trading_date、bar_start、bar_end（UTC）、session_id | 使用市场交易时段；09:30 北京对应 01:30Z，不能直接给 naive 字符串加 Z |
| Float64 OHLC | Decimal 金额／价格 | 从可信十进制来源或明示精度转换，不把浮点二进制尾数误当源精度 |
| volume 手 | volume＋quantity_unit | 选择 share 则乘100；其他产品不能套用 A 股每手100股 |
| amount 元 | turnover＋quote_currency=CNY | 保留缺失为 null；与 volume、vwap 分开 |
| raw/enriched | price_basis=raw/qfq/hfq | 一个数据集明确口径；raw_* 不能当复权值 |
| quote_ts／文件 mtime | available_at、ingested_at、revision_id、source_id | 行情发生、可获知、入库时间不同；不能用 mtime 伪造历史可见性 |
| 应用约定去重键 | business_key＋revision_key | 保留后续修订，按 as_of 选择可见版本，不能覆盖所有旧修订 |
| 动态 ext 表 | extension_value＋scope.extension_field | 冻结字段定义、单位、证券池；不能仅把列名映射成任意 JSON |

Bar 的完整物理字段在 JSON 中逐列展开，包括价格／量额、会话／时间、可用与入库时间、来源修订和 is_final。现有工作台导入桥接的能力和降级由 [repository_daily](../../../packages/tivelo-data/src/tivelo_data/repository_daily.py)、[repository_minute](../../../packages/tivelo-data/src/tivelo_data/repository_minute.py)、[repository_factors](../../../packages/tivelo-data/src/tivelo_data/repository_factors.py)限定；不能仅凭存在 JSON Schema 就宣称数据源支持相应能力。

## 目录、版本与关系

下列为隔离合成执行实际创建目录的占位符展示；完整实际相对路径见 `native.directory`，没有提交数据库或 Parquet 二进制：

```text
<RESEARCH_ROOT>/
├── index.sqlite3
├── datasets/<hash-prefix>/<sha256>.parquet
├── dataset_versions/<version_id>/manifest.json
├── snapshots/<snapshot_id>/manifest.json
├── reader-locks/<snapshot_id>.sqlite3
└── staging/<candidate-id>/
    ├── candidate.json
    ├── chunk-00000.parquet
    └── final-00000.parquet
```

`DataEngine.plan_sync → sync → validate/publish → create_snapshot → open_reader`。sync 产生 candidate；未 publish 的 candidate 不可作为已发布版本读取。发布校验 artifact 哈希、行数与精确 Arrow Schema；SnapshotStore 协调文件与 SQLite 注册，失败/GC/读者租约边界见索引页及既有测试。staging 目录在样例中仍存在，不能把“已发布”解释成“暂存目录必被立即删除”。

`DatasetVersion.contents` 包含 schema/hash编码、dataset_id、record_type、knowledge_basis、price_basis、source_ids、artifacts、coverage、normalization_version、source_selection_digest 和 scope。scope 区间是 **[start,end)**；instrument_ids 排序去重。artifact 为 path／sha256／size_bytes／row_count。coverage 行数必须等于 artifact 行数合计；`source_response` 完整不等于已验证市场交易日无缺口。

`SnapshotManifest.contents.datasets` 是按 dataset_id 唯一排序的 `{dataset_id,version_id}` 引用；snapshot_id 和 version_id 由 contents 的 canonical fingerprint 生成，不能手写随意 ID。完整可再次 `model_validate_json` 的样例位于 `native.dataset_version` 和 `native.snapshot`。

本轮真实执行公开 conformance 合成夹具：3 条 bar 修订写入一份 artifact，生成版本和快照，再通过 reader 读取 as_of=2030 的可见记录；同一证券较晚修订显示 close=10.75，旧修订仍在版本文件中。这验证存储与知识时间筛选，**不是 GXQuotes 供给或工作台行情已接通研究引擎的端到端证明**。

源码：[DataEngine](../../../packages/tivelo-data/src/tivelo_data/engine.py#L248)、[版本和快照模型](../../../packages/tivelo-contracts/src/tivelo_contracts/data.py#L281)、[SnapshotStore](../../../packages/tivelo-data/src/tivelo_data/storage.py)、[测试夹具](../../../packages/tivelo-contracts/src/tivelo_contracts/conformance.py)。
