# 关联与聚合分析处理流程

本文区分直接查询持久化行情和对完整运行时指标执行 SQL 两条路径，说明数据准备、视图、关联口径与结果缓存。当前数据源分工见[行情接口清单](../development/market-data-interface-catalog.md)。总览见 [行情架构](market-data-architecture.md)，相邻流程见 [实时指标](market-data-realtime-flow.md) 与 [K 线](market-data-kline-flow.md)。

## 1. 先按字段与需求选择路径

| 需求 | 推荐沿用的现有机制 | 原因 |
| --- | --- | --- |
| 日期范围成交额汇总、原始行情与维表关联 | DataStore 的 DuckDB 视图 | 字段在文件中，SQL 适合聚合和关联 |
| 均线等完整指标条件筛选 | Screener 准备 enriched，再注册隔离 DuckDB | 磁盘 enriched 没有全部运行时指标 |
| 当前行情监控、固定高频指标消费 | Polars 内存结果 | 已经算好，避免重复查询与计算 |
| 历史回测输入 | 回测面板及版本化准备链路 | 必须保证区间、价格基准和时点语义 |

这是按实现职责选择，不是自动查询优化器在多个引擎之间竞价。DuckDB 和 Polars 都能聚合；不要为了某个函数可用就在 API 内平行建立另一套数据逻辑。

## 2. 路径一：DuckDB 查询 Parquet 视图

```mermaid
flowchart TD
    Req["统计或关联需求"] --> Service["服务确定资产、日期、字段及过滤条件"]
    Service --> Repo["Repository 获取 cursor 并限制读取并发"]
    Repo --> View["DuckDB 基础或统一视图"]
    View --> Files[("Parquet 行情和维表")]
    Files --> SQL["过滤、JOIN、GROUP BY、排序"]
    SQL --> Result["结果映射与 API 响应"]
```

DataStore 使用内存 DuckDB 连接，视图通过 `read_parquet` 指向文件。普通视图保存查询定义，不保存查询结果，不意味着历史数据已全部加载进内存。实际读取成本取决于范围、列、文件布局和查询计划。

基础视图包括 `kline_daily`、`kline_enriched`、ETF 与指数日线、分钟、因子和标的维表。统一视图以 `UNION ALL BY NAME` 合并适用资产，并补充 `asset_type`；物理目录仍然隔离。空目录可能没有对应视图。

以下 SQL 是查询示例，不是新增接口；要求已注册 `kline_daily_all`：

```sql
SELECT date, asset_type, SUM(amount) AS total_amount_yuan
FROM kline_daily_all
WHERE date BETWEEN DATE '2026-11-02' AND DATE '2026-11-06'
GROUP BY date, asset_type
ORDER BY date, asset_type;
```

按资产分别汇总，避免把指数的统计量与成分股票成交额相加而重复计量。`amount` 单位为元；`SUM` 会忽略空值，报告覆盖不足时不能把缺失数据解释成零成交。

新文件发布、数据补齐或结构变化后，相关写入入口负责视图刷新。视图本身不会承担指标重算、业务版本校验或实时新鲜度判断。

## 3. 路径二：Polars 准备指标，DuckDB 执行条件

```mermaid
flowchart TD
    Req["Screener 条件与目标日期"] --> Guard["完整性检查"]
    Guard --> Load["准备完整 enriched：复用缓存或计算"]
    History[("必要历史、因子与维表")] --> Load
    Load --> Pool["Polars 按标的池过滤"]
    Pool --> Arrow["转换 Arrow 并注册 enriched"]
    Arrow --> DB["独立 DuckDB 内存连接，禁用外部访问"]
    DB --> Filter["执行 WHERE、排序和数量限制"]
    Filter --> Frame["转换回 Polars 并映射结果"]
    Frame --> Close["关闭临时连接"]
```

`services/screener.py` 的条件查询先调用 `_load_enriched_for_date` 获取完整指标，再通过 `con.register("enriched", df.to_arrow())` 把准备好的数据注册到独立连接。SQL 执行完调用 `.pl()` 得到 Polars 结果，连接在 finally 中关闭。

因此，“用了 DuckDB”并不总表示“读取 Parquet”：这条路径查询的是由 Polars 准备并通过 Arrow 暴露的内存数据。也不能把完整指标 SQL 直接改到持久化 `kline_enriched` 视图上，因为磁盘只保存精简列。

独立连接设置 `enable_external_access=False`，使用户条件不具备任意文件读写能力，并避免暴露共享连接里的其他业务视图。扩展时必须保持这一边界，不能为了复用连接把用户 SQL 片段直接送入共享数据库。

## 4. 关联键和时间口径

| 数据关系 | 需要确认的规则 |
| --- | --- |
| 行情关联标的维表 | 标的唯一性与资产上下文；重复维表行会放大行情行数 |
| 日线关联因子 | 按标的及生效日期计算因子链，不能把所有事件仅按 symbol 直接 JOIN |
| 行情关联财务或股本 | 依据公告可用时间，不能用报表期提前获取未来信息 |
| 不同资产 UNION | 增加资产区分；相同列名不证明业务口径完全一致 |
| 原价与复权价 | 计算目的决定价格基准，不能把两种价格混合计算收益或涨跌停 |

行情与维表的 LEFT JOIN 可以保留没有名称等资料的行情行；是否允许内连接丢弃行，应由业务明确决定。维表缺失不应通过伪造价格、股本等字段补齐。

统一视图优先保留分区实际来源，旧分区无法确认的来源标记为 `unknown`。用维表回看历史时，应核对名称、分类和股本的生效日期及可知时间。

## 5. 缓存、并发和失效

DuckDB 视图不是分析结果缓存。需要缓存聚合结果时，缓存键应覆盖资产、日期、标的池、字段、条件、价格基准和相关版本；这是扩展设计要求，不代表当前所有分析接口都共享同一个缓存实现。

现有筛选历史兜底缓存 TTL 为 120 秒，最多 10 项；策略结果还有单独的 JSON 和文件指纹缓存。实时行情通知会使相关页面查询失效，但不意味着所有历史统计结果每轮都重算。回测面板也有独立版本和容量策略。

Repository 通过独立 cursor、读取并发限制和必要的锁协调查询。网络请求与重计算不应放在全局锁内。独立 Screener 查询连接用于隔离用户 SQL，不能与 Repository 共享连接生命周期混同。

磁盘发布中断、视图缺失、未知字段、空结果和供应商无数据应分别定位。尤其要注意当前筛选 SQL 异常会记录警告并产生空 DataFrame：空结果本身不足以证明“没有股票符合条件”，排查时还要查看异常日志。

## 6. gxquotes 接入影响与验证

只要 Provider 输出满足标准，已有分析流程通常可以继续使用；必须额外核对源覆盖、单位、复权和时间语义。切换普通行情源不会自动改写历史。复权来源变更需要从原价重建历史，缺少原价时按[迁移指南](../operations/gxquotes-usage-and-layout.md)处理。

验证建议：

1. 用小型、确定的样例核对聚合量额，检查空值及停牌处理。
2. 比较关联前后行数，验证维表键唯一，防止 JOIN 放大。
3. 用相同目标日期核对 Polars 指标结果和 SQL 筛选结果。
4. 修订历史或切换资产、条件后确认旧缓存不再被误用。
5. 验证无数据、SQL 错误和外部访问被拒绝时的实际行为。

网关实测与聚合链路的验收范围见[验证记录](../validation/gxquotes-provider.md)。

## 7. 源码与测试入口

- [repository.py](../../backend/app/market_repository.py)：`DataStore._register_views`、`_register_unified_views`、cursor 与查询辅助方法。
- [screener.py](../../backend/app/services/screener.py)：完整 enriched 加载、条件查询、隔离连接与历史缓存。
- [strategy_cache.py](../../backend/app/services/strategy_cache.py)：策略结果与文件指纹缓存。
- [指标 pipeline](../../backend/app/indicators/pipeline.py)：存储列与运行时指标的边界。
- [外部访问隔离测试](../../backend/tests/test_screener_external_access.py)、[SQL 安全测试](../../backend/tests/test_ext_sql_safety.py)。
