# 验收、运行观测与剩余外部验证

2026-11-30，TSP `4ad94c75`；覆盖清单 17。调研文档验收与真实插件上线验收分开记录。没有启动生产同步、切换 Provider、安装 gxquotes 包或读写用户行情目录。

## 本轮已执行

| 范围 | 方法 | 结果和限制 |
| --- | --- | --- |
| 运行契约／样例 | `backend/.venv/bin/python docs/research/market-data-research/validation/inspect_runtime.py --write` | 454 个静态路由、Provider 方法签名、9 类原生 Arrow＋JSON Schema；缓存命中/clear/失败退避、范围版本和 API 投影断言通过 |
| 原生研究链 | 上述脚本内 DataEngine sync→publish→snapshot→reader | 真实临时 Parquet/SQLite、manifest 指纹回验和 as_of 读取；只导出文本 JSON |
| 缓存与实时定向测试 | 下列6个后端文件 | **67 passed**；4条既有 Polars 警告（streaming 弃用／LazyFrame schema 性能） |
| 原生快照测试 | `packages/tivelo-data/tests/test_snapshots.py` | **23 passed**；包含修订、知识时间、损坏／发布失败和读者边界 |
| 存储与视图复核 | 重跑 inspect_storage 和首轮6个存储测试文件 | **44 passed**；27个合成视图检查通过，1条已有 asof 警告；空路径刷新错误是有意验证的失败保留场景 |
| 可视化 | 3 张 Archify sequence＋SVG | 结构、源码引用、交付校验和 Chrome 浏览器检查通过；截图人工阅读检查 |
| 资料完整性 | 相对链接、源码行号、JSON、围栏、脚本语法、git diff --check | 交付前执行；结果记录于导航与图集摘要 |

后端六文件：

```text
backend/tests/test_shared_work.py
backend/tests/test_enriched_generation.py
backend/tests/test_minute_shared_pull.py
backend/tests/test_kline_daily_latest.py
backend/tests/test_quote_freshness.py
backend/tests/test_workload.py
```

本机测试使用已有后端虚拟环境及临时隔离 pytest 9.0.3，未改项目依赖。常规开发环境复现可在仓库根通过已配置的 pytest 执行上述文件。存储6个测试文件和 `inspect_storage.py` 说明见[样例页](examples.md)，本轮已在当前提交重跑；合计 **134 passed**。61 个资料引用源码路径在首轮基线到当前提交间没有变化。Ruff 当前环境不可用，未宣称通过；本轮只改文档与复现脚本，没有改前端代码或运行前端 build。

## 场景与证据定位

| 场景 | 输入／预期 | 可查证据 |
| --- | --- | --- |
| 正常日线／分钟／实时 | 日期、价格、量额可配对 | storage JSON 的 inputs、normalized_daily、realtime_daily、views；runtime JSON 的 realtime_projection |
| ETF／指数 | 独立目录、维表和视图；不可按 symbol 格式猜资产 | storage.md、views.md；原生9类 schema 不代表源端9类均支持 |
| 空／null／零 | null 保持缺失；停牌过滤先于 OHLC 填补；请求失败显式区分 | provider-contracts、runtime-flows；test_quote_freshness、既有 storage 断言 |
| 重复／乱序／分钟修订 | 应用合并键生效；首次 raw 分区可能保留重复 | storage JSON 的 checks 与 examples.md；不能套用数据库强主键 |
| 跨日／时区 | 旧 quote_ts 不复制成今日 K；北京时间 naive 与研究 UTC 分开 | inspect_storage 断言、quote freshness 测试、research-contracts |
| 单位／复权 | 股→手；Provider turnover 小数→enriched 百分数；raw 与qfq分开 | provider-contracts 映射、storage JSON 因子前后值；供应商原始值待实测 |
| 缓存命中／失效 | 重复请求少执行一次；clear 后重做；失败短退避 | runtime JSON shared_work；test_shared_work |
| 今日与历史版本 | 仅今天修改不改变 through(昨天) | runtime JSON generations；test_enriched_generation |
| 部分发布／故障恢复 | fail-closed；安全接管；不是文件回滚 | cache-consistency 故障矩阵；test_enriched_generation |
| API→前端 | 最新行只合并尾部；隐藏页不主动重拉 | 实际 API 函数夹具＋前端源码；没有声称浏览器业务联调 |
| 换源／缺能力 | source stamp 防旧请求落盘；返回 unsupported／busy／failed | daily_bootstrap、minute_shared_pull 和接入计划 P0–P5 |
| 研究版本／快照 | 不可变身份、历史修订与 as_of | runtime JSON native＋23项 snapshots 测试 |

## 工作负载和排障

`GET /api/data/workload` 返回进程内计数 `groups` 和 `resources`。groups 可能包含 http.kline、http.screener、daily.prepare、minute.pull、strategy.* 等；计数键包括 request、executed、completed、shared、cache_hit、rejected、failed，以及累计 total_ms／max_ms。没有发生的事件可缺省，不能把缺字段当错误。重启后计数重置。

`resources.heavy_jobs` 含 capacity=2、in_use、waiting 等；其余键为 strategy_queue、strategy_results、minute_results，以及可选 sse。共享缓存 info 是 `{entries,bytes,pending}`，默认 size_of=1 的实例不是实际 RSS。可执行合成计数见 runtime JSON 的 `shared_work.workload`，没有把这些计数伪装为生产压测。

| 症状 | 优先查看 | 下一步 |
| --- | --- | --- |
| 多页面导致上游调用多 | workload executed/shared/cache_hit，完整键是否一致 | 区分源、日期、symbol、asset、版本；不同 worker 的缓存不共享 |
| 请求 busy／排队 | rejected、heavy_jobs.waiting、strategy_queue | 检查并发预算与旧任务；不要盲目增加线程数 |
| 页面收到通知仍是旧价 | quote_freshness、quote_ts、SSE revision、Query 可见性 | 检查源时间、旧日过滤、实时开关和前缀节流 |
| Publishing 长期不结束 | marker 的 owner、publication_id、心跳；daily integrity | 使用既有恢复入口；先确认活跃发布，不能直接把 state 改为 ready |
| 分钟能显示却刷新后消失 | minute.pull 落盘 warning、文件与分钟版本 | 区分仅返回成功和持久化成功；检查写权限与源变更 |
| 回测重复扫盘 | PanelCache 命中和 compute 计数、范围 generation、matrix manifest | 区分字段／标的集／源版本改变与无效复用 |
| 行情文件增加／磁盘满 | data/status 存储统计、文件分区和缓存目录 | 根据保留策略清理可重建缓存；不能把 Parquet 行情当TTL缓存删掉 |

源码：[workload](../../../backend/app/services/workload.py#L14)、[工作负载 API](../../../backend/app/api/data.py#L26)、[heavy limiter](../../../backend/app/services/heavy_job_limiter.py#L56)。目标部署至少记录请求批量大小、应有／实有／缺失证券数、整轮P50/P95、行情年龄、跨批时间差、错误率、CPU/RSS、磁盘增长及并行补历史时退化。当前没有实测数值，默认 interval 和内存预算不能作为性能承诺。

## 外部验收仍待执行

- [ ] 在授权目标网关验证批量上限、业务错误、行情时间、证券池完整性、指数／ETF及分钟历史深度。
- [ ] 实现并验收 gxquotes 插件，逐字段比对真实脱敏样本；任务见接入计划 P0–P5。
- [ ] 用真实源覆盖交易时段、午休、跨日、重连与故障恢复，并完成业务页面联调。
- [ ] 按目标规模实测刷新频率、资源容量和部署进程拓扑。
- [ ] 在目标生产 DuckDB 版本和实际财务／扩展 Schema 上复核兼容。

这些是后续实现／生产验收工作，不是未补写的调研主体文档；总清单的已勾选不会将其隐去。
