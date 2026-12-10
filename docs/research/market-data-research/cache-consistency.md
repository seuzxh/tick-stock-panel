# 缓存、版本、并发与发布恢复

源码核查：2026-11-30，`4ad94c75`；覆盖清单 11–14。缓存通常是进程内对象；Parquet 是持久数据，不存在统一 TTL 自动清盘。流程图见 [Archify 图集](diagrams/README.md)。

## 缓存对象和键

| 层／对象 | 键、内容与示例 | 有效期／容量／失效 |
| --- | --- | --- |
| Repository 热缓存 | 按资产缓存最新 enriched 日期帧、instruments；`600000.SH/date/close/quote_ts` | 写入后刷新／替换；跨日处理；不是统一 TTL 字典 |
| QuoteService | 指数报价帧、ETF 历史输入、递推状态；当日股票读取 repo enriched | ETF 历史键包含日期／文件指纹；stop、set_repo 清除；行情到达替换相关快照 |
| daily.prepare | `(root,capset,asset,symbol,fetch_start,end,daily_provider,factor_provider,source_stamp,generation.through(end))` | 30s，128 entries，32MiB，32 pending；源变更后不发布旧结果 |
| minute.pull | `(root,source_stamp,asset,raw_basis,start,end,local_version,symbol)`；local_version 为起始日分区 `(name,mtime_ns,size)` 列表 | 2s，8192 entries／pending，32MiB；按标的共享重叠批次；不是多日强内容哈希 |
| minute.sync | `(root,capset,asset,symbol,days,cn_today,source_stamp,raw_basis)` | 30s，128 entries，32 pending；使用默认 size_of=1，bytes 是预算计量而非精确 RSS |
| 指数分钟 | `(symbol,day.isoformat(),selected_minute_provider)` → DataFrame | 10s、最多32项，超限按最早写入时间淘汰；进程内锁；见 [indices](../../../backend/app/api/indices.py#L23) |
| 策略 shared work | hard identity：数据根、engine/strategies 对象身份、definition revision、健康版本、定义指纹、参数 digest；再加资产／周期／日期／策略输入及 source version | single 32 项、batch 8 项；ensure 自动运行 6s；手动 ttl=0 仍共享在途、不缓存结果；custom 默认 ttl=0 |
| screener 历史兜底 | `(asset_type,target_date,lookback_days)` → 历史帧 | 120s，最多 10 项；不等同于完整版本键，依赖显式 clear 与 TTL |
| Overview | `as_of.isoformat()` 或 `latest`；flight 加 invalidate generation | 单份结果、5s；行情广播清除；过期计算不能回填新代缓存 |
| PanelCache | 标的集、start/end、columns、asset、generation → Polars 面板 | 180s、LRU 2 项；同键共享构建；失败不缓存 |
| MatrixComputeCache | 作业内 market/array lineage、operation、参数、key_parts → ndarray | 作业作用域；总 512MiB，单项 256MiB；LRU、close 释放；不是跨作业永久缓存 |
| 自定义因子列 L2 | sha256(factor_id、version、formula、行数、各依赖列内容摘要) → Series | 内存LRU 256MiB；磁盘 `cache/factor_columns/<key>.parquet` 最多1000文件；少于50000行绕过；缓存故障回退现算，见 [materialize_cache](../../../backend/app/factors/materialize_cache.py#L107) |
| 矩阵磁盘缓存 | 数据输入身份／generation 对应矩阵文件；见原概述和 matrix 源码 | 与数据版本绑定；不能仅凭文件存在宣称有效；与研究 snapshot 不同 |
| strategy_cache.json | `user_data/strategy_cache.json`；内存镜像 key=路径，指纹 `(mtime_ns,size)` | 临时文件原子替换；进程内读改写锁；读返回共享只读对象；盘后结果与实时策略内存叠加 |
| DataStatusCache | name → value/expires/version | 每组 TTL 配置；过期可先返回旧值并后台刷新；invalidate 使旧后台任务不能回填 |
| 浏览器 Query | 集中于 QK；如 `['kline',symbol,start,end,ext]`、`['minute-batch']` | 由每查询配置、通知失效与页面可见性共同决定；批量键不含 symbols，调用方增量合并 |
| 浏览器持久化 | localStorage `tf-query-cache`，buster `v1`，成功状态白名单 | 写入节流 2s，持久化 maxAge 24h；不持久化全市场实时报价、分钟帧和告警 |

源码：[SharedWork](../../../backend/app/services/shared_work.py#L18)、[日线键](../../../backend/app/services/daily_bootstrap.py)、[分钟键](../../../backend/app/services/minute_shared_pull.py)、[策略身份](../../../backend/app/services/screener_work.py#L25)、[策略调用 TTL](../../../backend/app/api/screener.py#L553)、[PanelCache](../../../backend/app/backtest/engine.py#L115)、[矩阵](../../../backend/app/backtest/matrix.py#L119)、[状态缓存](../../../backend/app/services/data_status_cache.py)、[策略磁盘缓存](../../../backend/app/services/strategy_cache.py#L71)、[浏览器持久化](../../../frontend/src/lib/queryPersist.ts)、[Query keys](../../../frontend/src/lib/queryKeys.ts)。

矩阵磁盘目录键由 loader version、parquet_root、coverage_start/end、排序字段集合、symbols、source_partitions、instrument_fingerprint、profile_generation、source_generation 的稳定 JSON 计算 blake2b 摘要；文件组合为 manifest 和 matrix.bin。复用还检查范围／字段覆盖和版本；没有 source_generation 时回退分区指纹检查，见 [matrix cache payload](../../../backend/app/backtest/matrix.py#L1490)。DataStatus 的 daily 等统计TTL=30秒、minute=120秒、storage=60秒、last_runs=无限期但事件失效，见 [配置](../../../backend/app/api/data.py#L149)。

## SharedWork 的执行顺序与边界

入锁清理过期结果／失败时间戳 → ttl>0 时检查失败退避和缓存 → 有 pending 则加入 Future → 新任务超过 max_pending 拒绝 → 锁外执行 owned 单元 → 每个键必须提供返回值（包括显式空值）→ 锁内按 epoch／容量决定缓存 → 释放 pending，通知等待者。

默认 max_pending=64、max_entries=128、max_bytes=32MiB、wait_timeout=60s。TTL>0 的失败退避 1 秒，只保存到期时间，不长期保留异常堆栈；ttl=0 绕过结果缓存和失败退避。等待者共享一个等待 deadline，超时返回 WorkBusy，不取消 owner。`clear()` 增加 epoch，清缓存和失败记录，不取消 pending；旧计算仍可返回给已等待的调用者，但不能回填清理后的缓存。函数结果超过预算时可以返回但不缓存。默认 size_of=1 的实例不提供真实内存字节统计。

`SharedWork`／Repository 写锁是进程内协调，不是分布式请求去重；多个 worker 会各自请求。重计算还经过 heavy-job limiter；慢任务不应持共享缓存锁执行网络请求。DuckDB 并发读取使用独立 cursor，DDL 注册与读取边界见[视图页](views.md)。

可执行示例：[runtime-inspection.json](examples/runtime-inspection.json) 的 `shared_work`：相同键两次读取只执行一次；clear 后再次执行；失败后立即调用触发 WorkBusy。并发、容量及 clear 在途行为另由既有测试覆盖，见[验收页](validation.md)。

## 三套版本不要混用

1. `.matrix_generation_stock.json`／ETF 等：磁盘 enriched 发布状态与范围版本，控制计算和矩阵复用。
2. QuoteService `stream_id:revision`：进程内通知序号，quote、strategy、daily、minute 分开；重启 stream_id 改变，不是数据内容哈希。
3. 原生研究 `version_id/snapshot_id`：内容指纹，引用不可变数据版本，见[研究结构](research-contracts.md)。

`EnrichedGenerationSnapshot` 保留最多 128 个范围变更点，超过后折叠 base。示例执行结果（时间字段在 JSON 中归零以保持可复现）：

| 操作 | generation／base | range_generations | through(11-26) | through(11-27) |
| --- | --- | --- | --- | --- |
| 初始 | g0／g0 | [] | g0 | g0 |
| 仅写 11-27 | g1／g0 | [[2026-11-27,g1]] | g0 | g1 |
| 修订 11-26 起 | g2／g0 | [[2026-11-26,g2]] | g2 | g2 |

所以“今天变了”不必使结束于昨天的研究全部失效。旧 marker 缺范围信息时按全局版本失效；未知或损坏结构拒绝读取，不猜测为有效。完整 payload 见 JSON 的 `generations`；源码 [repository_state](../../../packages/tivelo-data/src/tivelo_data/legacy/repository_state.py#L22)。

## 失效影响矩阵

| 触发 | 磁盘／计算层 | 服务内存与前端 |
| --- | --- | --- |
| 盘中仅今天更新 | 有变化的分区发布；范围版本从今天开始；历史截止日前版本可复用 | enriched 替换、overview 清除、quote revision；SSE 后 REST 重读／尾行合并 |
| 历史日线修订 | 从最早受影响日重建；相应 through(end) 改变 | daily 数据通知；日线前缀失效；健康状态参与策略身份 |
| 因子变化 | 可能改变更早价格，重建范围必须覆盖受影响历史；未知范围全局失效 | 不能只改 factor 文件而保留旧 enriched／矩阵 |
| 分钟补拉 | 合并键 symbol/datetime；文件指纹变化 | minute 数据通知；minute 查询前缀失效 |
| 换源 | source stamp／raw basis 进入键，落盘前再检查 | 在途旧源拒绝发布；已有文件不会自动被撤销 |
| 策略／扩展定义修改 | definition revision／指纹／参数 digest 改变 | 对应结果失效；ext 有独立前端影响前缀 |
| 跨日 | cn_today 进入日级身份；清理日作用域状态 | 昨日内存行不注入今日图表，重新取最新日 |
| 重启／SSE 重连 | 进程内缓存消失；磁盘数据、版本仍在 | stream_id 更新；onopen 重读快照和 data versions，避免漏通知 |
| 手动 refresh-cache | repo clear+refresh；overview、历史 screener clear | 不删除 Parquet，不等于清空所有缓存或回滚数据 |

## 发布状态和故障矩阵

发布入口 [EnrichedPublication](../../../backend/app/enriched_generation.py#L308)。`begin()` 认领，marker 含 `state=publishing`、`generation`、`publication_id`、`owner_pid`、`updated_at_ns` 等；30 秒续心跳，过期阈值 600 秒。每个文件写 `.<name>.<uuid>.tmp`，flush/fsync 后 replace，并同步目录；全部完成再写 `ready` 新版本。**单文件原子替换不等于多分区数据库事务。**

以下 publishing 为按源码结构填写的示意标记，pid／ID／时间均非运行记录；ready 的实际生成样例见 runtime JSON 的 generations。purpose 为可选字段。临时文件名示例为 `kline_daily_enriched/date=2026-11-27/.part.parquet.<uuid>.tmp`。

```json
{"state":"publishing","generation":"g0","publication_id":"example-publication","owner_pid":12345,"updated_at_ns":0,"purpose":"example"}
```

| 故障点 | 当前行为 | 恢复与限制 |
| --- | --- | --- |
| 临时文件写失败，未替换任何分区 | finally 清临时文件；abandon 尝试恢复 base ready | 文件内容未变；锁竞争时交给后续恢复 |
| 已替换部分分区后失败 | 保留 publishing，读端 fail-closed | 不伪造全批成功；同进程后继 writer 可接管，读侧依活跃对象／owner／心跳判定 |
| owner 退出或 claim 确认陈旧 | 锁内二次确认后换新 generation | 让旧缓存失效；不是撤销已替换文件或自动证明全量覆盖 |
| 仍有活跃发布对象的长计算 | 保持发布占用；可 heartbeat | 不单凭 elapsed>600 秒抢占当前进程活任务 |
| marker 损坏、未知状态 | generation unavailable | 检查健康状态与文件，不能手写 ready 掩盖异常 |
| commit 所有权丢失 | 抛错 | 不能提交他人发布；需重新评估数据状态 |
| 空提交／无文件变化 | abandon 或幂等返回 None | 不无故递增版本，不留永久 publishing |
| 原始日线写失败但实时链继续 | QuoteService 记录 warning，后续 enriched 路径可能继续 | SSE 到达不证明原始层成功；检查完整性状态并执行修补 |

生产排障先保存 marker／健康状态／日志摘要，再通过既有恢复入口与修补任务处理。不要删除用户数据来“清缓存”。原生研究 SQLite 的事务和不可变快照提供另一套保障，不能套用到工作台的多文件发布。
