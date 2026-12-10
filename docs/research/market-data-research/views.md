# DuckDB 视图目录、输出结构与生命周期

基线：`be14337e`；合成验证环境：DuckDB 1.5.3、Polars 1.44.1。视图没有持久化数据副本，不建立行情 SQL 主键或索引；重启后从 Parquet 重建。

## 1. 视图总数与完整 SQL

`DataStore._register_views` 尝试注册 **21 个基础视图**，随后按目录是否有文件注册最多 **4 个统一视图**。扩展 API 另行创建任意数量的 `ext_<id>` 视图。因此“视图共 13 张”只对应 `rebuild_views` 当前覆盖的子集，不是启动时的完整目录。

- [完整基础与统一视图 SQL](storage/views.sql)：从当前源码注册函数捕获，统一视图展开为三个资产均存在的情形；`<DATA_DIR>` 是待替换路径，不是可直接执行的真实路径。
- [各视图实际 DESCRIBE 和前三行结果](examples/storage-inspection.json)：`views` 节，基于合成文件；输出行以该视图 `columns` 顺序解释。
- [可复现检查脚本](validation/inspect_storage.py)：不启动后台服务、不请求行情供应商，仅在临时目录生成 Parquet。

来源：[基础视图注册](../../../backend/app/tickflow/repository.py#L194)、[统一视图注册](../../../backend/app/tickflow/repository.py#L256)、[动态扩展注册](../../../backend/app/api/ext_data.py#L1719)。

## 2. 21 个基础视图逐项映射

每个基础视图的 SQL 模式均为：

```sql
CREATE OR REPLACE VIEW <view_name> AS
SELECT * FROM read_parquet('<DATA_DIR>/<pattern>', union_by_name=true);
```

下面的 Schema 分组对应[存储字段字典](storage.md)。`SELECT *` 意味着实际列由文件决定，并非用这些分组强制裁剪。

| 视图名 | DATA_DIR 下文件模式 | 输出结构／用途 |
| --- | --- | --- |
| kline_daily | `kline_daily/**/*.parquet` | 股票原始日线；8 列核心，可能含 quote_ts |
| kline_enriched | `kline_daily_enriched/**/*.parquet` | 股票精简 enriched；候选 15 列 |
| kline_index_daily | `kline_index_daily/**/*.parquet` | 指数原始日线 |
| kline_index_enriched | `kline_index_enriched/**/*.parquet` | 指数 enriched；实际列由计算输入决定 |
| kline_etf_daily | `kline_etf_daily/**/*.parquet` | ETF 原始日线 |
| kline_etf_enriched | `kline_etf_enriched/**/*.parquet` | ETF enriched |
| kline_etf_minute | `kline_etf_minute/**/*.parquet` | ETF 分钟 8 列，样例视图另含 Hive date |
| kline_minute | `kline_minute/**/*.parquet` | 股票分钟 8 列，样例视图另含 Hive date |
| adj_factor | `adj_factor/**/*.parquet` | 股票事件因子 3 核心列及 5 明细列 |
| adj_factor_etf | `adj_factor_etf/**/*.parquet` | ETF 事件因子 |
| instruments | `instruments/**/*.parquet` | 股票维表，样例 13 列 |
| instruments_index | `instruments_index/**/*.parquet` | 指数维表，标准生成路径 4 列 |
| instruments_etf | `instruments_etf/**/*.parquet` | ETF 维表，标准生成路径 4 列 |
| instruments_ext | `instruments_ext/**/*.parquet` | 旧扩展快照兼容，动态 Schema |
| kline_ext | `kline_ext/**/*.parquet` | 旧扩展时序兼容，动态 Schema |
| financials_metrics | `financials/metrics/*.parquet` | 指标历史，动态财务字段 |
| financials_income | `financials/income/*.parquet` | 利润表历史，动态财务字段 |
| financials_balance_sheet | `financials/balance_sheet/*.parquet` | 资产负债历史，动态财务字段 |
| financials_cash_flow | `financials/cash_flow/*.parquet` | 现金流历史，动态财务字段 |
| financials_shares | `financials/shares/*.parquet` | 历史股本及日期信息 |
| depth5 | `depth5/**/*.parquet` | 7 列封单结果，样例视图另含 Hive date |

财务模式只匹配一层 `*.parquet`，其余使用递归 `**/*.parquet`。不要在被匹配目录放备份 Parquet，否则也可能被查询读取；当前临时文件以 `.tmp` 结尾不匹配。

## 3. 四个统一视图

```mermaid
flowchart LR
    S[kline_daily] --> D[kline_daily_all]
    I[kline_index_daily] --> D
    E[kline_etf_daily] --> D
    SE[kline_enriched] --> AE[kline_enriched_all]
    IE[kline_index_enriched] --> AE
    EE[kline_etf_enriched] --> AE
    SM[kline_minute] --> AM[kline_minute_all]
    EM[kline_etf_minute] --> AM
    SI[instruments] --> AI[instruments_all]
    II[instruments_index] --> AI
    EI[instruments_etf] --> AI
```

| 统一视图 | 精确投影／合并规则 | 重要丢弃或附加字段 |
| --- | --- | --- |
| kline_daily_all | 各日线分支固定取 symbol,date,open,high,low,close,volume,amount，再按列名 UNION ALL | 增加 asset_type/source；丢弃 quote_ts 和其他多余列 |
| kline_enriched_all | 各 enriched 分支 `SELECT *` 再增加标签，UNION ALL BY NAME | 不保证所有资产原文件列相同；缺列补 null；不计算运行时指标 |
| kline_minute_all | 股票/ETF 固定取 symbol,datetime,open,high,low,close,volume,amount 再合并 | 增加标签；丢弃 Hive date；不包含指数分钟分支 |
| instruments_all | 固定 symbol,name,code,exchange 再增加标签 | 股票保留 exchange，指数/ETF 使用 NULL；丢弃股本等其他维表列 |

固定标签：`asset_type` 为 stock/index/etf；**所有分支 `source` 均硬编码为字符串 `tickflow`**，不读取真实供应商。gxquotes 接入后不能依赖此列判断历史来源。

指数维表分支额外过滤 `WHERE coalesce(asset_type, 'index') != 'etf'`，用于排除旧目录中的 ETF 记录。这里仍需要实际存在 asset_type 列；coalesce 不能弥补列本身缺失。

统一视图仅检查目录里是否有 Parquet 再添加分支；若对应基础视图注册失败、关键列缺失或类型不兼容，整个统一视图创建也可能失败并被捕获。没有分支时跳过创建，不生成空表占位。

`UNION ALL BY NAME` 不提供去重、排序、主键、复权、单位归一或来源隔离。统一跨资产逻辑键应包含 asset_type；历史视图定义本身没有 JOIN，维表与因子的关联主要发生在 Polars 计算或具体查询中。

## 4. 动态 ext_<id> 视图

新扩展配置目录包含 config.json，且根 part.parquet 或 timeseries 目录存在时，扩展 API 按 mode 注册：

```sql
-- snapshot 模式；<id> 由扩展配置决定
CREATE OR REPLACE VIEW ext_<id> AS
SELECT * FROM read_parquet('<DATA_DIR>/ext_data/<id>/*.parquet', union_by_name=true);

-- timeseries 模式
CREATE OR REPLACE VIEW ext_<id> AS
SELECT * FROM read_parquet('<DATA_DIR>/ext_data/<id>/timeseries/**/*.parquet', union_by_name=true);
```

`<id>` 为模板占位，不是字面 SQL 标识符。字段随用户配置和文件变化；时序视图可能从 Hive 目录带入 date。没有固定通用的证券键：市场级表可能无 symbol。

该入口还重试两个旧扩展视图，并清理 repo 内存缓存。它直接执行根数据库连接，不经过 `KlineRepository.refresh_view` 的 DDL 锁；执行失败会被捕获。动态视图不能算进 DataStore 固定 21 个注册列表。

## 5. 类型、空值和兼容语义

| 情形 | 实际行为／已验证结论 |
| --- | --- |
| 首次启动空目录 | 基础视图创建失败被捕获，启动继续；合成空库 SHOW TABLES 为 0 |
| 旧分区缺少新列 | DuckDB `union_by_name=true` 按列名合并，已有分区该列为 null；已验证 quote_ts |
| 全部文件都缺少某列 | 视图不会凭空按 Polars 读取 Schema 创建该列 |
| Hive `date=...` 目录 | 本版本默认自动识别；分钟和 depth5 文件没有 date，但 DESCRIBE 有 DATE |
| 类型不一致 | 按 DuckDB 的类型合并/转换规则处理，也可能失败；不是自动完成业务单位转换 |
| 新增列导致输出结构变化 | 需要重新绑定视图 Schema；基础视图与依赖它的 SELECT * 统一视图都应检查 |
| 排序 | 视图没有 ORDER BY；文件排序不构成查询返回顺序契约 |
| 重复键 | 视图不去重；是否重复取决于写入路径和已有文件 |
| NULL 约束 | DESCRIBE 样例列为 nullable；不是 SQL NOT NULL 表 |

日线/enriched 的 Polars 读取另有 `missing_columns=insert`、`extra_columns=ignore` 和显式 Schema，这套行为不能直接等同于 DuckDB 的 `SELECT *`。

## 6. 刷新入口与可见性

| 入口 | 覆盖范围 | 触发／限制 |
| --- | --- | --- |
| DataStore._register_views | 21 基础 + 最多 4 统一 | 首次访问内存数据库；失败只记录 debug |
| KlineRepository.refresh_view | 指定的一个基础视图 | 独立 cursor + DDL 锁，失败返回 False，不自动清缓存或刷新统一视图 |
| KlineRepository.rebuild_views | 13 个核心基础 + 最多 4 统一 | 不包含财务 5 张、旧扩展 2 张、depth5 和动态 ext_* |
| refresh_index_views | 指数/ETF 日线、enriched、维表 6 张 + 统一 | 不刷新分钟等其他基础视图 |
| ext_data._refresh_views | 旧扩展 2 张 + 动态 ext_* | 根连接 DDL；清 repo 缓存 |
| financial_sync._refresh_financials_views | 实际没有执行 DDL | 当前函数只检查文件并写日志，名称和注释不能当作刷新已完成的证据 |

证据：[refresh_view](../../../backend/app/tickflow/repository.py#L455)、[refresh_index_views / rebuild_views](../../../backend/app/tickflow/repository.py#L2647)、[财务仅日志](../../../backend/app/services/financial_sync.py#L281)。

合成实验结果：同 Schema 的已有文件内容替换后，原视图查询可见新值；新增同 Schema 日期分区后，DuckDB 1.5.3 的 glob 查询在重建前已可见新分区（行数从 2 到 3）。因此不能笼统说“新增文件必须重建才能查询”。但首次空目录缺视图、字段结构变化、统一视图加入新资产分支仍需注册／刷新。

已存在视图向空路径刷新失败后，旧定义仍留在 catalog，不等于成功删除视图；旧文件被清掉时，残留定义并不保证查询成功。目录损坏、权限错误或绑定失败也可能被注册异常捕获，不能只凭“进程启动成功”判断数据可查。

## 7. 查询样例与消费方

以下用于合成样例数据，生产查询仍需根据资产和字段存在性选择正确视图。

```sql
-- 显式排序；使用原始日线，不是前复权价格。
SELECT symbol, date, close, volume
FROM kline_daily
WHERE symbol = '600000.SH' AND date BETWEEN DATE '2026-11-26' AND DATE '2026-11-27'
ORDER BY date;
-- close: 10.0, 5.5；volume: 100.0, 200.0

SELECT symbol, date, close, raw_close, turnover_rate
FROM kline_enriched
WHERE symbol = '600000.SH'
ORDER BY date;
-- close: 5.0, 5.5；raw_close: 10.0, 5.5；turnover_rate: 1.0, 2.0

SELECT asset_type, count(*) AS rows
FROM kline_daily_all GROUP BY asset_type ORDER BY asset_type;
-- etf / index / stock 各 2 行；这是合成 fixture，不是市场证券数量。

SELECT symbol, datetime, date, amount FROM kline_minute ORDER BY symbol, datetime;
-- datetime=2026-11-27 09:30:00，date=2026-11-27，amount=NULL。

-- 唯一性检查：视图自身没有强制唯一键。
SELECT symbol, date, count(*) AS n
FROM kline_daily GROUP BY symbol, date HAVING count(*) > 1;
```

Repository 的 `execute_one/execute_all` 为 SQL 调用入口；日期覆盖、数据状态等查询使用基础视图。热路径也会直接使用 Polars scan/cache，财务 API 走 `get_financial_df`。统一视图在源码中被描述为新 API/功能的便利读模型，本次检索未发现业务模块直接使用其名称查询，不能将它们画成所有现有页面的必经路径。

证据：[SQL 包装](../../../backend/app/tickflow/repository.py#L433)、[日期状态查询](../../../backend/app/tickflow/repository.py#L2204)、[财务 API](../../../backend/app/api/financials.py#L79)、[扩展字段消费者](../../../backend/app/api/watchlist.py#L514)。
