# Provider 契约与 gxquotes 转换交接

核查日期：2026-11-30；TSP 源码 `4ad94c756d8b3b16c89dd9ea92bb059bb39dcabd`。本页覆盖清单 02、09、10。供应商侧证据继承现有 [GXQuotes 接入计划](../../design/gxquotes-integration-plan.md) 所固定的 GXQuotes `b3a6a896`，其 SDK 源码结论不等于目标网关实测。后续实现状态和接口级验证证据以 [GXQuotes 改造与接入文档](../../development/gxquotes/README.md) 为准。

## 能力声明与实际调用

完整参数（含默认值、回调、返回注解、源码行号）见 [runtime-inspection.json](examples/runtime-inspection.json) 的 `inventory.provider_methods`。该清单由 AST 提取，不启动服务。协议和具体实现存在差异，适配必须以调用点为准。

| 能力 | 接口／实际返回 | 空结果和失败 | 关键边界 |
| --- | --- | --- | --- |
| instruments | `get_instruments(asset_type)`；Polars 表 | 无数据可空；不可将网络失败变成空维表 | 不同源可能没有实现该方法；维表并非所有自定义源的必选能力 |
| daily | `get_daily(symbols,start_time,end_time,asset_type)`；可选 `iter_daily` | 合法空表；流中失败应抛错，完整收集后才发布 | OHLC 原价；日线规范化、复权由下游执行 |
| adj_factor | `get_adj_factors(...)` → 表 | 缺能力明确报不可用；不得制造因子 1 伪装已覆盖 | `trade_date/ex_factor` 为事件乘数，不能直接写累计复权因子 |
| minute | `get_minute(...,freq,on_chunk_done)`；可选 `iter_minute` | 可返回空批；请求失败 `ProviderRequestError`；取消回调异常透传 | 回调 `(cur,total)`；分钟时间为北京时间 naive |
| realtime | Protocol 注解是 DataFrame；GenericHTTP 实际 `get_realtime() -> list[dict]` | 空列表不发布新行情；部分列表不是成功的全市场快照 | 按码补拉、指数补拉为可选接口；不可机械照抄 Protocol |
| depth5 | `get_depth_batch(symbols) -> dict[str,dict]` | 空映射与请求失败分开 | 买卖价元、盘口量手；不由快照成交量推导 |
| financial | 具体实现 `get_financials(table,symbols,latest_only=True)` → 表 | 空报告与失败分开 | 动态字段；公告日和报告期不可混用 |

`full_minute` 是数据集路由上的独立能力，不能因具备 `minute` 就自动声明。现有 GenericHTTP 的日线／因子批处理有捕获单批异常继续返回的行为；这不是推荐给新适配器的完整性保证。应在适配器中明确失败并由调用方执行对应恢复策略。

证据：[Protocol](../../../packages/tivelo-data/src/tivelo_data/legacy/base.py#L19)、[GenericHTTP 实现](../../../backend/app/data_providers/custom/provider.py)、[能力路由](../../../backend/app/data_providers/registry.py)、[分钟流契约](../../../backend/app/data_providers/minute_stream.py)。工作台 `app.data_providers.base` 是兼容导入，真实契约在 `tivelo_data.legacy`。

## gxquotes 字段映射与配对样例

以下是**SDK 已解码数据 → TSP 的接入建议**，不是已经实现的插件输出。不要把原始 TZT 整数再次当成 SDK 浮点值缩放。原始属性号、网关请求和 SDK 单位依据见接入计划的固定版本源码链接；在线行为待验收。

| SDK 字段／示例 | Provider 输出／表达式 | 存储、视图与 API | 缺失／异常 |
| --- | --- | --- | --- |
| `symbol=sh600000` | `symbol=600000.SH`；显式市场映射 | 同名逻辑关联键 | 未知市场拒绝；`000001` 不足以区分股票与指数 |
| `price=5.5` | `last_price=5.5` 元 | 实时 `_build_daily` → `close`；enriched 用复权口径 | 非正价格不构造有效蜡烛 |
| `open=5,high=5.6,low=4.9` | 同名、元 | 原始 daily 保留原价 | 先过滤停牌，再按现有规则填 OHLC；不能一律补零 |
| `previous_close=5` | `prev_close=5` 元 | quote_extra → 当日计算 | 不拿不同口径的参考价替换 |
| `change=0.5` | `change_amount=0.5` 元 | quote_extra；非 daily 存储列 | 缺省与有效 0 不等价 |
| `change_pct=10`（百分数） | `/100 → 0.1` | 股票 enriched/API 保持小数语义；显示乘 100 | 不按数值大小猜单位 |
| `turnover_rate=2`（百分数） | `/100 → 0.02` | `_build_quote_extra *100 → 2`；enriched 为百分数 | 整列 null 会被移除，允许下游计算回退 |
| `volume=20000` 股 | `/100 → 200` 手 | 工作台 daily/minute 的量 | 研究引擎另有 `quantity_unit`，不能沿用隐式手单位 |
| `amount=110000` 元 | 不变 | daily/minute `amount` | 保留 null，0 表示实际零 |
| 日 K 日期 | 解析为 `Date` | `date` 分区；统一视图 `date` | 区间裁剪、去重；不能默认 SDK 后复权价格 |
| 分钟日期＋时间 | 北京时间 naive datetime | `datetime`，Hive 增加 `date` | 明确源时区后转；覆盖午休和跨日测试 |
| 行情时间 | 仅已核实源时间转换为毫秒 `timestamp` | `quote_ts`；新鲜度与 final 门控 | 没有源时间不得用采集时间冒充；属性 27/595 需网关确认 |
| 累计因子／后复权价格 | 首版不映射到 `ex_factor` | 保留现有已验证因子源 | 首版不声明 `adj_factor` |

同一合成记录在现有链路的真实转换结果见 [存储样例](examples/storage-inspection.json)；缓存和 API 投影见 [运行链路](runtime-flows.md)。映射样例不证明 GXQuotes 返回了这些值。股票、ETF、指数需明确证券池及资产维表，不能用代码前缀替代分类。

## 运行设计交接

外部 Python ZIP v1 插件的目录和完整阶段任务见[接入计划第 4、5 节](../../design/gxquotes-integration-plan.md)。当前仓库已提供 `plugin.yaml / provider.py / client.py / normalize.py / universe.py / README.md` 示例实现与构建脚本；安装、真实网关验收和生产切换仍需单独执行。Manifest 的 `name`、`entry`、`plugin_api_version`、`requires`、`config.datasets` 必须按[现有插件契约](../../development/plugin-development.md)验收，网关地址只放后端部署配置。

日线明确 `adjust=none`（底层 `cqtype=0`）；按日期窗口有界分页。分钟 SDK 按 locator 向历史翻页，适配器负责范围裁剪、重复 locator 检测、历史深度和取消。实时采用固定证券池逐批请求，整轮完整性检查后一次返回；中途失败保留上一份可读快照并暴露失败，不用排行分页充当完整全市场快照。当前已知传输是 HTTP `/reqxml`，不设计并不存在的 WebSocket 订阅。

并发请求共用限频预算；初始化／availability 只检查本地条件，试拉通过有界预览执行。停止时关闭连接；断线重试有界，重新获取完整证券池快照；换源期间检查 source stamp，旧请求不得写进新源状态。接入前后核对 `daily` 与因子价格口径；切回旧源并不会撤销已写入的行情文件。

最低验收输入：正常、合法空、null、有效零、字段缺失、分页中断、重复页、乱序、除权日、跨日旧快照、股票／指数同代码、缺少能力、换源时在途请求。每个场景应断言数据值和发布结果，不能只看 HTTP 200。真实网关权限、全市场完整性和刷新容量仍列在总清单的外部验收区。
