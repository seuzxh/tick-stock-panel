# 实时行情与指标处理流程

本文说明当前工作台如何把供应商快照转换为当日日线、实时指标和页面结果。源码依据为 `ef5d6382` 的行情实现；gxquotes 接入方案尚未实现。总览见 [行情架构](./market-data-architecture.md)，其他流程见 [K 线](./market-data-kline-flow.md) 与 [关联聚合分析](./market-data-analysis-flow.md)。

## 1. 输入与职责

| 层 | 输入 | 输出与职责 |
| --- | --- | --- |
| Provider | 供应商接口响应 | 统一代码、时间、价格和量额单位的快照 |
| QuoteService | 全市场快照及按码补拉结果 | 按资产分流、处理日期、组织写入和监控 |
| Polars 指标管道 | 当日日线、历史基础、因子与维表 | 完整运行时 enriched DataFrame |
| Repository | 原始日线、加工结果 | Parquet 发布、内存对象替换、读取保护 |
| API 与前端 | 内存结果、更新事件 | REST 返回数据，SSE 通知查询失效 |

快照是“截至当前的状态”，并非轮询间隔内的逐笔记录。主要字段包括 `symbol`、`last_price`、`prev_close`、当日 `open/high/low`、累计 `volume/amount`、涨跌幅和 `timestamp`。成交量单位为手、成交额为元、时间戳为毫秒；实时入口涨跌幅和换手率采用小数比值。五档是独立能力，普通快照不保证包含盘口。

## 2. 调度与取数

当前 TickFlow 路径由后台主动调用 `quotes.get_by_universes`，按需求补充指定标的；不是供应商向浏览器推送。自定义源调用 `get_realtime()`，可选调用 `get_realtime_symbols()`、`get_realtime_indices()`。

默认等待间隔为 6 秒，一轮取数和处理结束后再等待，因此实际周期还包含执行耗时。自定义源通用下限 1 秒、上限 60 秒；TickFlow 有档位下限。服务还检查启停、交易阶段和同步暂停状态，午休及收盘边界有最终快照确认逻辑。

全市场请求范围受股票、ETF 开关和供应商覆盖控制。指数合并核心指数、基准、监控及详情需求。多窗口请求主要在单个后端进程内去重；增加进程数不会自动共享行情工作线程。

## 3. 完整处理链路

```mermaid
flowchart TD
    P["Provider 快照"] --> Q["QuoteService 合并需求并按资产分流"]
    Q --> D["构建今天的原始日线"]
    D --> R[("当日 raw Parquet")]
    D --> C["Polars 复权与指标计算"]
    H["历史基础、因子、维表缓存"] --> C
    C --> E[("enriched 精简列 Parquet")]
    C --> M["完整指标内存快照"]
    M --> Monitor["监控和告警消费"]
    M --> API["REST 读取"]
    Q -.-> SSE["SSE 更新通知"]
    SSE -.-> UI["前端 Query 失效"]
    UI --> API
```

1. 获取快照，记录本轮选源配置；如果取数期间切源，丢弃旧轮次发布。
2. 合并按码补拉结果并区分股票、ETF、指数。指数请求失败返回 `None` 时保留旧缓存；成功空结果 `[]` 是另一种语义。
3. `_build_daily` 把 `last_price` 映射到 `close`、`timestamp` 映射到 `quote_ts`，构成当日 OHLCV。已知旧交易日的快照被过滤，不能复制成今天的假 K 线。
4. 常规股票和 ETF 路径覆盖当日原始分区；明确标记 `partial_assets` 的补拉路径合并，指数按码路径也合并。不是每次重写全部历史。
5. 计算 enriched。股票盘中尽量复用昨日历史和递推基础；条件不足时仍可能走较重计算，不能将其理解为所有指标都支持常数时间更新。
6. 持久化允许的精简列，更新完整内存结果，然后通知页面和执行监控消费。该调用链不是所有文件、内存与通知组成的全局事务。

## 4. 内存结果与文件的区别

实时消费者通常调用 `get_enriched_latest()` 或按资产读取接口，直接复用已计算的 Polars DataFrame。DuckDB 不是每轮实时指标计算的必经节点。

磁盘 enriched 只保存 `ENRICHED_STORAGE_COLS` 定义的列；完整内存结果还可以包含均线、信号等运行时列。不能直接查询磁盘视图就假定获得所有指标。源码中的“14 列”旧注释不应当作固定 Schema；当前列清单还包含 `quote_ts`，以实际常量和文件 Schema 为准。

| 状态变化 | 处理含义 |
| --- | --- |
| 正常更新 | 构建新结果并替换快照，消费者复用新对象 |
| 进入新交易日 | 日相关状态和递推基础需要更新 |
| 历史或因子修订 | 相关历史基础、版本和派生结果需要重新校验 |
| 实时源失败 | 可能继续保留旧有效结果，但报价时间不能伪装成当前时间 |
| 重启 | 内存结果重新加载或构建，文件仍保留 |

缓存有效性和行情新鲜度不同：前者看日期、版本及适用范围，后者看报价时间与交易阶段。`quote_freshness` 用于表达实时、延迟、陈旧、历史、未知等状态。换读 DuckDB 不会凭空得到比供应商更新的报价。

## 5. 前端交付

`quotes_updated` 是轻量更新通知，不是整张行情表。前端接到 SSE 后让相关 Query 失效，再用 REST 取所需数据；隐藏窗口通常只标记 stale。自选 enriched 有节流，详情可以获取最新日行并合并已有 K 线，避免每轮重传历史。

例如一只股票先后返回成交量 100000 手和 102000 手，表示新增 2000 手，不是累计 202000 手。当前日 K 的 `close` 随最新价变化，盘后还需要正式日线校验。

## 6. gxquotes 接入与验收

若 gxquotes 提供完整快照，可以在 Provider 内完成映射后接入。若只推送变化标的，需要先维护完整状态，解决初始化、断线补齐、乱序和跨日清理，再提供一致快照；直接返回增量列表可能截断当日分区。

验收应覆盖：全市场和部分补拉、股票与 ETF 隔离、指数失败保留、旧时间戳、累计量额、换源途中请求、历史修订与重启。观察源调用数、轮次耗时、报价年龄及 `GET /api/data/workload`，不能仅以 HTTP 成功判断数据正确。

## 7. 源码入口

- [quote_service.py](../backend/app/services/quote_service.py)：`_poll_loop`、`_fetch_full_market_quotes`、`_process_full_market_records`、`_build_daily`。
- [repository.py](../backend/app/tickflow/repository.py)：实时分区写入、最新快照和发布保护。
- [指标 pipeline](../backend/app/indicators/pipeline.py)：计算函数与 `ENRICHED_STORAGE_COLS`。
- [useQuoteStream.ts](../frontend/src/lib/useQuoteStream.ts)：通知、查询失效与日 K 尾部合并。
- [插件契约](./plugin-development.md)、[指数测试](../backend/tests/test_custom_provider_indices.py)、[ETF 历史缓存测试](../backend/tests/test_quote_etf_history_cache.py)。
