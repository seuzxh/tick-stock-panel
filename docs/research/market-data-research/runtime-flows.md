# 行情运行链路、API 与前端配对资料

核查：2026-11-30，`4ad94c75`；覆盖清单 03、04、15。总架构和字段血缘见 [architecture.md](architecture.md)，图示见 [Archify 图集](diagrams/README.md)。

## 实时轮询与可见性

[QuoteService](../../../backend/app/services/quote_service.py#L757) 根据开关、交易阶段、暂停和能力选择轮询；实际 interval 经过源能力／套餐下限与 60 秒上限约束，不能把配置值当吞吐承诺。取数后区分股票、ETF、指数，空记录不发布；`_build_daily` 将 last_price 映射为 close，timestamp 映射为 quote_ts，按北京时间当日过滤已带时间戳的旧快照，过滤停牌，再修正可用 OHLC。

普通全量股票／ETF 路径写当日分区；明确 `partial_assets` 的路径 merge，指数按码补拉走 merge。插件只返回部分证券却宣称全量会造成截断风险。`final_boundary_ms` 存在且快照最大时间未达到边界时跳过日线和 enriched 写入及监控，广播展示通知等待重试。这个检查取的是本批最大时间，不是逐证券全量新鲜度证明。

有效批次写 raw，构建 quote_extra，使用历史递推状态计算当日 enriched，发布文件并更新缓存，发送 `quotes_updated`；监控在取数锁外使用本轮输入执行。raw 写盘异常可被记录后继续，不保证 SSE 与所有磁盘层原子成功。详细源码：[处理批次](../../../backend/app/services/quote_service.py#L1063)、[原始和额外字段](../../../backend/app/services/quote_service.py#L1216)、[增量计算](../../../backend/app/indicators/pipeline.py#L2035)。

## 同一合成记录的配对

样例 `600000.SH / 2026-11-27 / 09:30 北京时间`，完整值见 [runtime-inspection.json](examples/runtime-inspection.json) 的 `realtime_projection`，历史复权计算输入输出见 [storage-inspection.json](examples/storage-inspection.json)。

| 阶段 | 核心字段 | 证据 |
| --- | --- | --- |
| 标准 Provider 输入 | last_price=5.5，prev_close=5，volume=200手，amount=110000元，timestamp=1795743000000 | 合成记录，非 gxquotes 网关采样 |
| raw 行 | date=2026-11-27，close=5.5，quote_ts=1795743000000 | 实际 `_build_daily` 输出；原始分区／视图见存储 JSON |
| enriched 存储 | close=5.5，raw_close=5.5，turnover_rate=2 | 实际历史 pipeline 的同日输出；短历史无稳定长周期指标 |
| 内存夹具 | 上述 enriched 行＋quote_ts＋change_pct=0.1 | 明确拼成 API 投影夹具，未执行整条后台轮询线程 |
| REST 输出 | symbol、asset_type、row、source=live、quote_freshness.state=live | 实际 `_latest_live_candle` 和 `get_daily_latest` 函数；固定时钟与内存依赖，不是 HTTP 联调 |
| 图表消费 | 同日期替换最后一行，保留历史；较新日期追加，较旧日期忽略 | [mergeLatestKlineRow](../../../frontend/src/lib/kline.ts#L40) 源码；浏览器联调仍待做 |

`quote_freshness` 区分 live、historical、unknown、stale、delayed、paused、disabled、missing；命中缓存并不说明实时。无 quote_ts 的有效当天价格可展示，但新鲜度为 unknown，不能用请求抵达时间替代。源码：[QuoteFreshness](../../../backend/app/services/quote_freshness.py#L12)。

## 日线、分钟补齐与盘后任务

```mermaid
flowchart TD
    Request[请求标的与区间] --> Identity[读取源版本与价格口径]
    Identity --> Shared[SharedWork 合并相同工作]
    Shared --> Local{本地已有可用数据?}
    Local -->|日线非空即复用| Return[裁剪并返回]
    Local -->|需取源| Provider[按能力选择 Provider]
    Provider --> Daily[日线完整收集并校验]
    Provider --> Minute[分钟逐批规范化与合并]
    Daily --> SourceCheck{源版本仍一致?}
    Minute --> SourceCheck
    SourceCheck -->|否| Reject[拒绝旧源结果]
    SourceCheck -->|是| Persist[通过现有仓库写入]
    Persist --> Notice[更新版本并通知消费方]
    Notice --> Return
    Minute -->|中途失败| Partial[保留已落盘有效批次并暴露失败]
    Partial --> Notice
```

图将日线与分钟的公共步骤并列，详细原子性不同：日线冷启动先完整收集，分钟历史允许前批先落盘；日线“非空即复用”不能当作全区间覆盖证明。minute.pull 写盘失败还可仅返回临时有效帧，需通过日志区分。

| 路径 | 请求／区间示例 | 写入与失败边界 |
| --- | --- | --- |
| 单标的日线 prepare | end=2026-11-27；实际 fetch_start=min(requested_start,end−365自然日)，为实现的预取窗口 | `_ensure` 本地有非空数据就可返回，不能据此断言整个区间无缺口；缺口审计由完整性路径负责 |
| 冷日线历史 | Provider iter_daily → 完整收集 → 标准化 → 复查本地 → 因子／维表 → enriched | 返回前检查 source stamp；缺因子不能假造成功；网络失败不能变为合法空数据 |
| 单标的分钟历史 | days、symbol、asset、当天和 source stamp 参与键 | force_full_days；逐批可落盘，后半批失败保留前批；finally 仍通知 minute，让页面看到已有有效数据 |
| 分钟缺口 pull | start/end、symbols；同一分钟复拉可修订未收盘 K | 按 symbol/datetime 合并；写锁内检查源与 raw basis；落盘失败允许返回有效临时结果，不能声称已持久化 |
| 盘后管道 | 默认北京时间 15:35，偏好控制时间；交易日／运行锁门控 | 日 K、增量因子、enriched、视图刷新及后续任务；故障和状态由任务路径记录，不是一个跨文件事务 |

源码：[daily_bootstrap](../../../backend/app/services/daily_bootstrap.py)、[分钟共享拉取](../../../backend/app/services/minute_shared_pull.py#L18)、[同步实现](../../../backend/app/services/kline_sync.py)、[盘后管道](../../../backend/app/jobs/daily_pipeline.py#L1329)、[时间偏好](../../../backend/app/services/preferences.py#L658)。365 自然日是当前预取实现，不等同于 365 交易日覆盖。复权和同一分钟合并前后样例见[examples.md](examples.md)。

## REST、SSE 与 Query key

完整静态路由表位于 JSON 的 `inventory.routes`：每项包含 method、path、handler、参数默认值、源码和行号。共 454 个后端路由装饰器，包含其他业务；它是源码清单，不是认证后实测 OpenAPI，也不覆盖动态挂载的外部扩展路由。

| 消费场景 | 请求 | Query key／消费 |
| --- | --- | --- |
| 个股历史 | `GET /api/kline/daily?symbol=600000.SH&start_date=2026-11-26&end_date=2026-11-27` | QK.kline(symbol,start,end,extColumns)；实际可选参数以路由表为准 |
| 只更新今日 | `GET /api/kline/daily/latest?symbol=600000.SH` | QK.klineLatest；读内存不主动补历史 |
| 批量自选 | `/api/kline/daily-batch`、`/api/kline/minute-batch` | `['kline-batch',days]`、`['minute-batch']`；标的变化由批量 hook 增量管理 |
| 分钟详情 | `/api/kline/minute`、`/api/kline/minute-range` | QK.klineMinute／range；按日期和标的区分 |
| 行情状态／指数 | `/api/intraday/status`、`/api/intraday/indices` | QK.quoteStatus／indexQuotes |
| 数据版本 | `GET /api/intraday/data-versions` | `['data-versions']`；返回 `{"versions":{"daily":"demo:1","minute":"demo:2"}}` 示意 |
| 工作负载 | `GET /api/data/workload` | groups＋resources；监控共享、失败和拒绝，不是 K 线业务值 |
| 项目版本 | `GET /api/data/version` | 软件版本字符串；与行情数据 generation 无关 |

SSE 示例由实际事件结构推导，demo 为示意 stream_id，未声称抓取真实流：

```text
event: quotes_updated
data: {"ts":1795743001000,"symbol_count":1,"revision":"demo:1"}

event: data_updated
data: {"versions":{"daily":"demo:1","minute":"demo:2"}}

event: daily_integrity_updated
data: {"data_changed":true}
```

`quotes_updated` 不携带整张行情表。页面收到通知后才通过 REST 重读；SSE 还包含 strategy_alert、review_progress、strategy_results_updated、depth_updated。连接建立／重连会重读快照和版本；revision 去重，隐藏页面 invalidate 但 `refetchType=none`，可见活跃查询才重拉。watchlist-enriched 5 秒节流、策略结果 6 秒节流，focus symbol 只取最新行。断线退避上限 60 秒，连续 3 次失败提示。Query 默认 staleTime=5秒不覆盖所有专属查询配置；localStorage 只保留白名单成功状态。

源码：[SSE](../../../backend/app/api/intraday.py#L151)、[前端消费](../../../frontend/src/lib/useQuoteStream.ts#L115)、[Query key](../../../frontend/src/lib/queryKeys.ts)、[数据版本](../../../frontend/src/lib/useDataVersions.ts)、[持久化](../../../frontend/src/main.tsx#L93)。
