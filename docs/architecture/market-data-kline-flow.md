# 日线与分钟 K 线处理流程

本文说明历史同步、页面读取、实时尾部合并和分钟缺口补拉如何协作。当前数据源分工见[行情接口清单](../development/market-data-interface-catalog.md)。总览见 [行情架构](market-data-architecture.md)，相邻流程见 [实时指标](market-data-realtime-flow.md) 和 [关联分析](market-data-analysis-flow.md)。

## 1. 三种不同的工作

| 工作 | 标的与时间范围 | 是否访问供应商 |
| --- | --- | --- |
| 初始化与历史修复 | 标的池或指定标的，指定历史区间 | 是，按批次或迭代接口获取 |
| 页面读取 | 标的、资产、日期与所需字段 | 先读取本地；符合补齐条件时才访问 |
| 盘中更新 | 当前快照中的标的，今天 | 行情服务取数，页面复用结果 |

日线不是每 6 秒拉取一次全市场所有历史。首次日线管道默认约一年；已有数据时从最新日期或需要修复的较早日期开始；显式修正可指定范围和标的。盘中快照只更新今天尚未定版的蜡烛。

## 2. 日线读取决策

```mermaid
flowchart TD
    Req["日 K 请求：标的与日期"] --> Asset["解析资产类型，读取基础信息"]
    Asset --> Repo["get_daily_asset"]
    Repo --> Read["复用适用缓存，或 Polars 范围扫描与计算"]
    Read --> Empty{"结果是否为空？"}
    Empty -->|否| Tail["结束日期覆盖今天时，尝试合并实时蜡烛"]
    Empty -->|是| Boot["daily_bootstrap.ensure_history"]
    Boot --> Local["再次检查本地与共享任务"]
    Local --> Pull["需要时拉原始日线及因子"]
    Pull --> Publish["校验、计算、写盘、更新版本和视图"]
    Publish --> Tail
    Tail --> Response["附加新鲜度及扩展信息，返回页面"]
```

当前 `get_daily` API 先调用 `repo.get_daily_asset`，只有结果为空时进入按需补齐。`ensure_history` 同样可直接复用非空本地结果。因此“返回非空”不等于“请求区间无任何缺日”，严格覆盖检查要使用相应完整性流程。

Repository 读取也不是一条固定的三级回退链。例如股票 `get_daily` 在只请求磁盘已有列时，可以直接扫描并裁剪列，跳过完整指标计算；需要完整指标时复用适用历史结果或扩大预热窗口计算，再裁剪到响应区间。不同资产读取分支不能假定完全一致。

## 3. 日线补齐与缓存

`daily.prepare` 对相同补齐工作使用 SharedWork：TTL 30 秒、最多 128 项和 32 MiB、最多 32 个 pending 单元。缓存键包含根目录、能力集合、资产、标的、实际起止日期、日线源、因子源、源配置版本和 `through(end)`。

补齐窗口至少扩展到距截止日期约一年，以支持指标预热。网络返回后还会再次检查本地和选源版本，避免重复写入或把旧源结果写到新上下文。原始数据通过校验后计算 enriched，再沿 Repository 发布路径写入。

`_prepared_daily` 仅保留标的最新展示行，最多 1024 项，不是一份完整历史库。历史范围缓存使用版本检查；只更新今天时，截止昨天的范围可能继续复用，历史修订进入窗口则不能继续使用旧结果。

## 4. 分钟读取与补拉

```mermaid
flowchart LR
    Req["分钟请求"] --> Local["按资产、日期读取本地 Parquet"]
    Local --> Gap["按该 API 的规则识别缺口"]
    Gap --> Shared["共享补拉或历史同步任务"]
    Shared --> Provider["minute Provider"]
    Provider --> Normalize["时间与价格基准归一"]
    Normalize --> Merge["按标的和分钟合并分区"]
    Merge --> Result["读取或组合结果，返回页面"]
    Local --> Result
```

分钟入口包含单标的、批量、日期范围和主动同步等路径，具体取数条件以 API 为准，不是每次读文件都自动访问供应商。`minute.pull` 对重叠标的复用短时结果，TTL 2 秒、8192 项和 32 MiB；`minute.sync` 对单标的历史同步复用 30 秒，最多 128 项、32 个 pending 单元。

补拉键包含资产、选源、原价基准、时间区间、本地分区指纹及标的。写入前检查源或基准是否改变；部分路径在落盘失败时可降级返回有效实时行并记录警告，所以“接口有数据”不证明文件已更新。

`full_minute` 是另一条后台全市场落盘链路：修复轮使用 `get_intraday_batch`，稳态可用 `get_intraday_latest` 获取少量最新分钟。没有增量方法时退化为修复轮，节奏下限 60 秒。

## 5. 文件与数据语义

| 内容 | 典型目录 | 逻辑记录标识 |
| --- | --- | --- |
| 股票日线 | `data/kline_daily/date=YYYY-MM-DD/part.parquet` | `symbol + date` |
| 股票 enriched | `data/kline_daily_enriched/date=YYYY-MM-DD/part.parquet` | `symbol + date` |
| ETF 日线 | `kline_etf_daily`、`kline_etf_enriched` | `symbol + date` |
| 指数日线 | `kline_index_daily`、`kline_index_enriched` | `symbol + date` |
| 股票、ETF 分钟 | `kline_minute`、`kline_etf_minute` 下日期分区 | `symbol + datetime` |

逻辑键由应用合并和去重，不是文件格式提供的主键约束。实时全量覆盖、定向补齐和历史修复不能混用写入语义。

原始日线 OHLC 不复权，enriched OHLC 为前复权；涨跌停和成交口径需要原价。分钟时间采用北京 naive 墙钟时间，供应商 UTC 必须先转换。旧分钟文件还涉及价格基准标记与兼容处理，不能仅凭目录名称假定全部是原价。

## 6. 前端与失败处理

页面初次取得区间结果后，可通过 SSE 触发最新日行读取并合并尾部；历史修订需要重新校验范围，不能只修改最后一根。资产、标的和日期进入查询上下文，切换时不能复用另一上下文结果。

日线按需补齐繁忙可返回 503 并带重试提示，供应商获取失败可返回 502，成功无数据则返回空行集及新鲜度信息。发布中断可能触发读取保护；不能把任意异常都转换成“无数据”。

## 7. gxquotes 验收与源码

按顺序验证原始日线、因子、单标的分钟、全市场分钟；重点核对原价、量额单位、时区、重复分钟、历史修订、成功空结果和失败。完整性验收应明确预期交易日及停牌语义，不能简单把自然日缺失都视为错误。

- [K 线 API](../../backend/app/api/kline.py)：`get_daily`、`get_daily_latest`、分钟及批量入口。
- [Repository](../../backend/app/market_repository.py)：`get_daily`、`get_daily_asset`、分钟读取及列裁剪。
- [日线管道](../../backend/app/jobs/daily_pipeline.py)、[按需补齐](../../backend/app/services/daily_bootstrap.py)。
- [分钟共享补拉](../../backend/app/services/minute_shared_pull.py)、[同步与分区合并](../../backend/app/services/kline_sync.py)。
- 相关测试：[日线缓存复用](../../backend/tests/test_get_daily_cache_reuse.py)、[分钟分区合并](../../backend/tests/test_minute_partition_merge.py)、[分钟时区](../../backend/tests/test_kline_sync_timezone.py)。
