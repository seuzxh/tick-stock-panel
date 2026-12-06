# 行情接口清单与新行情源接入对照

本文按项目消费的数据能力整理接口，供评估供应商、编写适配器和验收换源使用。一个供应商端点可以覆盖多项能力，一项能力也可以组合多个端点实现；对接目标是标准输出与业务语义一致。

核查日期：2026-12-06。源码基线：`36817b5a6f6b20dee84b6180a841dd6b83bec32e`。本文中的实现状态均来自该版本的代码、清单及仓库文档，**本次未请求真实行情服务**。历史实测范围见 [GXQuotes 验证记录](gxquotes/validation.md)；供应商当前权限、延迟、覆盖和限额仍需在目标部署验证。

## 1. 接入范围与分类

| 分类 | 包含数据 | 当前接入位置 | 新源接入时需要完成什么 |
| --- | --- | --- | --- |
| 基础资料 | 股票、ETF、普通指数目录 | `instruments` 独立路由 | 完整证券名册、明确资产类型和交易所 |
| 实时行情 | 全市场快照、按码补拉、指数补拉 | `realtime` 路由及其可选方法 | 全量与补拉覆盖、行情时间、量额和涨跌幅 |
| 历史行情 | 原始日 K、除权事件、历史分钟 K | `daily`、`adj_factor`、`minute` 独立路由 | 时间区间、复权基准、历史深度和分页完整性 |
| 盘中精细数据 | 全市场当日分钟、五档、L1 聚合明细 | `full_minute`、`depth5`、`trade_detail` 独立路由 | 批量容量、时间与成交量口径、权限边界 |
| 财务与股本 | 指标、三大报表、历史股本 | `financial` 独立路由 | 子表覆盖、公告日期、报告期及历史可用性 |
| 板块与市场辅助数据 | 板块目录、成分、反向归属、交易日历 | 扩展表、可选 Provider 方法、专用服务 | 明确实际调用方；不只增加能力声明 |
| 独立研究数据 | 行情、因子、盘口观察、扩展值的版本化输入 | `tivelo-data` 独立契约 | 覆盖报告、可知时间、单位和快照版本 |

前五类共 **9 个通用能力 ID**，以 [CAPABILITY_REGISTRY](../backend/app/data_providers/capabilities.py) 为准。能力按数据集选择来源，可以组合多家供应商；单个新插件无需实现全部能力。声明 `minute` 不会自动获得 `full_minute`，声明 `realtime` 也不代表支持五档。

前端 REST、SSE、Open API 和 MCP 是项目的数据消费出口。行情源适配器接入 Provider 或扩展数据入口，不需要逐个实现这些出口。路由和配置方式见 [Python 插件开发](plugin-development.md)、[HTTP YAML 数据源](custom-data-source.md)。

接入形式可先按现有能力选择：普通 HTTP 请求和字段映射优先评估 YAML；证券目录、自定义 SDK、复杂分页或专用补拉适合 Python Provider。当前 YAML 不支持 `instruments` 目录枚举，`full_minute` 仅提供修复轮语义；不能因配置中出现数据集名称就假定具备 Python 插件的全部可选方法。

## 2. 通用能力需求总表

“基础 / 场景必需 / 增强”是本清单的接入排序建议，不是运行时权限或新的能力字段。完整功能可以由现有源与新源共同提供。

| ID | 能力与需求级别 | 上游应提供的数据 | 工作台接口 | 主要用途与缺失影响 |
| --- | --- | --- | --- | --- |
| M01 | `instruments`，基础 | 按 `stock/index/etf` 获取完整代码、名称、交易所、类型 | `get_instruments(asset_type)` | 名称查询、标的池、目录同步；失败保留旧目录，但不能视为本轮同步成功 |
| M02 | `daily`，基础 | 指定标的和区间的原始日 OHLCV、成交额 | `get_daily(...)`；可选 `iter_daily(...)` | 日 K、指标、筛选、日线回测；历史缺口影响上述计算 |
| M03 | `adj_factor`，复权场景必需 | 按证券、除权日返回单次事件比率 | `get_adj_factors(...)` | 前后复权、历史价格投影；可以保留其他已验证因子源，不可凭空补 1 |
| M04 | `realtime`，盘中场景必需 | 全市场当日快照及按需标的快照 | `get_realtime()`；补拉见下文 | 自选、详情、盘中指标、监控；缺时间或标的时需明确陈旧/未知状态 |
| M05 | `minute`，分时及分钟研究必需 | 按标的、区间、频率返回历史分钟 K | `get_minute(...)`；可选 `iter_minute(...)` | 分时图、分钟监控及回测；浅历史不能冒充已覆盖长区间 |
| M06 | `full_minute`，盘中批量增强 | 指定标的池当日 1 分钟 K、最新若干根增量 | `get_intraday_batch(...)`；可选 `get_intraday_latest(...)` | 盘中分钟归档与断档修复；无增量方法时仅修复轮，成本与节奏不同 |
| M07 | `depth5`，盘口场景必需 | 一至五档买卖价格、挂单量、行情时间 | `get_depth_batch(symbols)` | 五档、封单量与封单额；不可从成交快照推导挂单 |
| M08 | `trade_detail`，成交明细增强 | 单证券当前交易日 L1 聚合成交记录 | `get_trade_details(symbol, count=100)` | 明细列表；不是 Level-2 逐笔、委托流或队列 |
| M09 | `financial`，财务/历史股本场景必需 | `metrics/income/balance_sheet/cash_flow/shares` 子表 | `get_financials(table, symbols, latest_only=...)` | 财务筛选、历史股本和换手率；每张子表分别核验，声明能力不代表全表全历史齐备 |

### 2.1 方法参数与返回形态

以下是工作台实际插件调用契约摘要。参数顺序在旧 Protocol 与具体实现间存在差异，新插件按关键字兼容 `freq`、`on_chunk_done`；不要只照抄旧 Protocol 的类型注解。

| 方法组 | 参数与返回 | 适配注意点 |
| --- | --- | --- |
| 证券目录 | `get_instruments(asset_type="stock")` → `list[dict]` 或宿主支持的 Polars 表 | 指数、ETF 完整目录需声明 `complete_instrument_types`；仅有内部股票池方法不等于已提供此能力 |
| 日线/因子 | `get_daily/get_adj_factors(symbols, start_time, end_time, asset_type="stock", on_chunk_done=None)` → Polars 表 | 可选 `iter_daily` 返回有界帧迭代器；因子没有在本清单中定义新的流式接口 |
| 历史分钟 | `get_minute/iter_minute(symbols, start_time, end_time, asset_type="stock", freq="1m", on_chunk_done=None)` → 表/帧迭代器 | 回调为 `(cur,total)`；取消异常透传；支持频率和最早覆盖日期由来源明确声明 |
| 全市场快照 | `get_realtime()` → `list[dict]` | 自定义源实际走列表契约；TickFlow 包装类和旧 Protocol 的 DataFrame 返回注解不能直接套用 |
| 按码快照补拉 | `get_realtime_symbols(symbols, *, asset_type="stock")` → `list[dict] \| None` | 可选；供自选和详情中全市场快照未覆盖的股票/ETF |
| 指数快照补拉 | `get_realtime_indices(symbols)` → `list[dict] \| None` | 可选；复用 `realtime` 来源，不是第十项独立路由；按调用方传入列表拉取，不写死四只指数 |
| 当日分钟修复 | `get_intraday_batch(symbols, count=300, asset_type="stock")` → Polars 表 | 当前服务兼容回退到同源 `get_minute` 的当日窗口；新源优先实现批量接口 |
| 当日分钟增量 | `get_intraday_latest(symbols=None, count=3)` → Polars 表 | 可选；未实现时服务采用仅修复轮并提高间隔下限，不能承诺相同刷新能力 |
| 五档 | `get_depth_batch(symbols)` → `dict[symbol, dict]` | 每个标的四个长度为 5 的价量数组及时间戳 |
| 聚合明细 | `get_trade_details(symbol, count=100)` → `list[dict]` | 当前契约 `count` 限定 1–1500；没有通用历史日期参数 |
| 财务 | `get_financials(table, symbols, latest_only=...)` → Polars 表 | 调用方显式传 `latest_only`；不同实现的默认值不能作为通用保证 |

实现依据：[插件契约](plugin-development.md#provider-接口契约)、[旧 Protocol](../packages/tivelo-data/src/tivelo_data/legacy/base.py)、[GXQuotes Provider](../examples/gxquotes-data-source/provider.py)、[行情服务](../backend/app/services/quote_service.py)、[分钟刷新](../backend/app/services/minute_refresh.py)。`app.data_providers.base` 是兼容导入；旧 `ProviderCapabilities` 没有列全当前 9 项能力，能力范围仍以注册表和插件声明为准。

## 3. 标准字段与口径

### 3.1 各数据集输出

下表列出接入时必须逐项核对的业务字段。公共 schema 中还可含 `asset_type/source/freq` 等元数据；某个存储视图有 `source` 列不代表已经可靠记录每条数据的真实来源。

| 数据集 | 核心字段 | 时间、数量和补充字段 |
| --- | --- | --- |
| 目录 | `symbol,name,code,exchange,asset_type` | 名称非空、代码唯一；`listing_date/status` 等按实际支持提供；资产类型不能仅由代码猜测 |
| 日线 | `symbol,date,open,high,low,close,volume,amount` | `date` 为交易日期；`pre_close/change_pct` 为可提供的补充字段；OHLC 为原价 |
| 除权事件 | `symbol,trade_date,ex_factor` | `ex_factor` 为单次除权前价/除权后价；可选 `dividend,bonus,allot,allot_price,prev_close` 用于重建和核对 |
| 分钟与全量分钟 | `symbol,datetime,open,high,low,close,volume` | `amount` 可空；北京时间 naive；OHLC 原价；标的、时间和频率组合应唯一 |
| 实时快照 | `symbol,last_price,prev_close,open,high,low,volume` | 建议提供 `amount,change_pct,change_amount,timestamp`；可选 `name,amplitude,turnover_rate,session` |
| 五档 | `bid_prices,bid_volumes,ask_prices,ask_volumes,timestamp` | 外层键为 `symbol`；数组从一档到五档；不能填充虚构挂单 |
| L1 聚合明细 | `symbol,sequence,timestamp,price,volume_shares,cumulative_volume_shares,trade_count,sign` | 数量字段明确为股；`sign` 保留上游整数语义，未经证明不解释为主动买卖方向 |
| 财务/股本 | `symbol` 与各子表字段 | 财务区分 `period_end`（报告期）、`announce_date`（公告日）；股本同时核对生效/公告日期，字段以实际同步与消费代码为准 |

财务子表单独验收：`metrics` 是指标，`income` 是利润表，`balance_sheet` 是资产负债表，`cash_flow` 是现金流量表，`shares` 是历史股本。不要将最新流通股本直接当作所有历史日期的股本。依据：[财务同步](../backend/app/services/financial_sync.py)、[股本计算](../backend/app/share_capital.py)、[schema 列表](../backend/app/data_providers/schemas.py)。

### 3.2 最易出错的边界

| 项目边界 | 标准口径 | 示例/要求 |
| --- | --- | --- |
| 证券身份 | 六位代码加 `.SH/.SZ/.BJ`，同时携带资产上下文 | `000001.SZ` 与 `000001.SH` 不是同一证券；普通指数和供应商板块指数不能混作同一目录 |
| 价格 | 元，日线/分钟入口为不复权价 | 不能把供应商默认前复权或后复权结果直接入库 |
| 日线/分钟/快照成交量 | 手，项目约定 1 手 = 100 股 | 上游 20,000 股 → 200 手 |
| 五档挂单量 | 手，允许小数 | 2,551 股 → 25.51 手，禁止取整 |
| 明细成交量 | `volume_shares`、`cumulative_volume_shares` 为股 | 不要复用 K 线的股→手转换 |
| 金额 | 元 | 万元/千元或协议放大值在 Provider 边界转换 |
| 实时涨跌幅/换手率 | 小数比例 | 3.66% → `0.0366`；enriched 换手率另为百分数值，指数展示缓存也有独立转换 |
| 缺失值 | `None/null`，与真实零值区分 | 无成交额不以 0 伪装；停牌与供应商负数哨兵需先识别 |
| 分钟时间 | 北京时间墙钟，不带时区 | 不可把 UTC 的 01:35 直接当 09:35；还需记录 bar 是起始时间还是结束时间 |
| 实时时间 | 真实行情归属的 Unix 毫秒时间戳 | 缺少可信源时间时保留未知；不要用采集时刻证明报价实时 |
| 除权数据 | 单次事件、累计因子、复权后价格分别表达 | 供应商累计因子不能直接写入工作台 `ex_factor` |
| 历史可知性 | 发布/公告/首次观察时间与业务日期分开 | 当前板块成分、最新财务不能直接证明历史时点已知 |

实时 `prev_close` 与日线补充列 `pre_close` 名称不同，应按各接口映射。完整纪律见 [贡献指南 §3](../CONTRIBUTING.md#3-data-contracts-that-must-not-be-mixed)。

## 4. 现有来源覆盖对照

“已声明”表示仓库中的实现或清单提供了入口，**不表示当前账号有权限、全资产覆盖或已在部署中启用**。“未声明”只描述本项目适配器，不评价供应商所有产品能力。

| 能力 | TickFlow 内置链路 | Fuyao 插件 | TdxQuant 插件 | GXQuotes 外置插件 |
| --- | --- | --- | --- | --- |
| `instruments` | 已接入 | 未声明 | 未声明 | 已声明，股票/ETF/普通指数 |
| `daily` | 已接入 | 已声明，股票日线 | 已声明 | 已声明，原价 |
| `adj_factor` | 已接入 | 已声明，除权事件推导 | 已声明，除权事件推导 | 未声明 |
| `realtime` | 已接入 | 已声明，A 股及指数补拉 | 已声明，含按码与指数补拉 | 已声明，含按码与指数补拉 |
| `minute` | 已接入 | 未声明 | 已声明 | 已声明，1/5/15/30/60 分钟 |
| `full_minute` | 已接入，专用盘中链路 | 未声明 | 已声明 | 已声明 |
| `depth5` | 已接入 | 未声明 | 已声明 | 已声明 |
| `trade_detail` | 注册表明确不支持 | 未声明 | 未声明 | 已声明，当日 L1 聚合明细 |
| `financial` | 已接入；`shares` 还需检查 SDK 方法 | 已声明；`shares` 返回空，`metrics` 仅最新一期 | 未声明 | 未声明 |

证据：[TickFlow Provider](../backend/app/data_providers/tickflow_provider.py)、[能力矩阵](../backend/app/data_providers/capabilities.py)、[Fuyao 清单](../backend/app/plugins/fuyao/plugin.yaml)及 [Provider](../backend/app/plugins/fuyao/provider.py)、[TdxQuant 清单](../backend/app/plugins/tdxquant/plugin.yaml)及 [Provider](../backend/app/plugins/tdxquant/provider.py)、[GXQuotes 清单](../examples/gxquotes-data-source/plugin.yaml)。TickFlow 的财务和全量分钟由专门服务承接，不应仅凭 Provider 类的方法列表判断支持范围。

### 4.1 已有上游接口到项目能力的映射

以下是当前代码使用的调用入口，方便复用适配经验；不是供应商完整 API 目录，也不保证未来版本不变。

| 来源 | 上游入口 | 对应需求 |
| --- | --- | --- |
| TickFlow | `exchanges.get_instruments` | 标的目录 |
| TickFlow | `klines.batch`、`klines.ex_factors` | 日线、历史分钟、除权事件 |
| TickFlow | `quotes.get_by_universes`、`quotes.get`、`depth.batch` | 全市场/按码快照、五档 |
| TickFlow | `financials.metrics/income/balance_sheet/cash_flow/shares` | 财务及股本；需按 SDK 和权限检查 |
| Fuyao | `/api/a-share/prices/snapshot`、`/api/a-share-index/prices/snapshot` | 股票快照、指数补拉 |
| Fuyao | 历史日线请求及 `/api/dump/market-dumps/{dump_kind}/download-url` | 日线全量/近端文件、除权事件文件；由适配器选择同源取数路径 |
| Fuyao | `/api/a-share/financials/{endpoint}`、`/api/a-share/financials/indicators`、估值快照 | 财务子表和部分指标补全 |
| TdxQuant | Client 的 `stock_universe/snapshot_batch/his_dats/divid_factors` | 内部证券池、快照/盘口、日线/分钟、除权事件；这是封装方法名，不是 HTTP URL |
| GXQuotes | `Action=10006` | 证券目录 |
| GXQuotes | `Action=10002`，日线属性 500，分钟 501/502/565–567 | 日线和历史分钟，显式请求原价 |
| GXQuotes | `Action=10000`，标量属性 / 501 / 24 | 快照 / 批量当日分钟 / 五档 |
| GXQuotes | `Action=10003`，属性 504 | 当日 L1 聚合成交明细 |
| GXQuotes | `10007/906`、`10005`、`10000/900/901/923` | 板块目录、成分、个股所属板块；均为可选方法 |

来源：[Fuyao Client](../backend/app/plugins/fuyao/client.py)、[TdxQuant Client](../backend/app/plugins/tdxquant/client.py)、[GXQuotes 接口导航](gxquotes/README.md)。GXQuotes 协议映射为【文档确认】，依据仓库各接口页所引 TZT《行情3.0接口总览 v207》《通用业务接口文档 v197》对应 Action 章节及《股票属性 ID v1.229》第 2 章；本次在线行为【未验证】。原始协议值与 SDK 已解码值应分别转换，不得重复缩放。

## 5. 通用路由之外的项目需求

只核对 9 项能力不足以完成项目换源，以下入口需单独评估。

| ID | 数据需求 | 当前实现与输出 | 接入边界 |
| --- | --- | --- | --- |
| X01 | 板块目录 | GXQuotes `get_board_catalog(category)`；Fuyao 扩展预设拉取概念/行业目录 | GXQuotes 类别为 `industry/concept/region/style`；不同供应商分类体系不保证等价 |
| X02 | 板块成分 | GXQuotes `get_board_members(category, code)`；Fuyao 目录→逐板块成员 fanout | 验证完整成员快照、退板/空板及页间变化；不能只追加而不移除旧成员 |
| X03 | 个股所属板块 | GXQuotes `get_stock_boards(symbols)`；Fuyao fanout 反转为股票→板块名称列表 | 保留来源、类别和代码；显示名称不能作为跨供应商唯一 ID |
| X04 | 交易日历 | Fuyao `trading_days()`，`trading_day` 专用服务消费 | 未纳入通用矩阵；覆盖范围外返回未知，不能从“无 K 线”推断休市 |
| X05 | 龙虎榜、集合竞价基准 | Fuyao Provider 保留 `dragon_tiger/short_term_benchmark` 方法 | 当前复盘服务未将它们作为可用通用来源；见下方状态说明 |
| X06 | 资金流、排行等其他扩展表 | 通用扩展数据配置与拉取机制可承接 | 按具体导入配置确认字段和来源；不是已注册的统一行情能力，也不能据此声称已接入全部专题数据 |

板块现状：Fuyao 内置概念/行业预设位于 [ext_presets.py](../backend/app/services/ext_presets.py)，使用 `/api/a-share-index/catalog/ths-index-list` 与 `/api/a-share-index/constituents/ths-stock-list`，由 [fanout](../backend/app/services/ext_fanout.py) 反转映射，再进入扩展数据流程。GXQuotes 的三个方法已经实现，但尚无通用矩阵项、自动刷新和发布任务；仅安装插件不会替换现有板块表。

GXQuotes 板块身份使用 `gxquotes:<category>:<code>` 和原生市场信息，不能伪装为 `.SH/.SZ` 普通证券。后续接入其他源时，先约定身份映射与快照发布，再接入页面和策略。详细字段见 [板块目录](gxquotes/board-catalog.md)、[成分](gxquotes/board-members.md)、[反向关系](gxquotes/stock-board-relations.md)。

日历现状：工作台 [trading_day.py](../backend/app/services/trading_day.py) 在工作日仅消费已配置的 Fuyao 日历，周末直接判休市；GXQuotes 指数日线只提供行情日期线索。独立研究调度另使用日历预设，两者不能混称同一个 Provider 接口。

复盘现状：[dragon_tiger.py](../backend/app/services/dragon_tiger.py) 与 [auction_benchmark.py](../backend/app/services/auction_benchmark.py) 当前均返回 `state="source_unavailable"`，说明 GXQuotes 对应能力未核验，并禁止读取旧源或旧缓存。保留 Fuyao Client 方法不代表宿主仍在调用，切换 `realtime` 不会恢复龙虎榜或竞价专题；恢复需要单独核验接口并接通消费链路。

## 6. 独立研究引擎的接入边界

工作台源码 ZIP 的 `plugin.yaml + get_*` 与独立 `tivelo-data` Provider 是两套现行契约。同一家供应商可以复用底层请求和凭据策略，但应分别实现适配，不把工作台的表直接当原生研究记录。

| 项目 | 工作台 Provider | 独立数据引擎 |
| --- | --- | --- |
| 入口 | 数据集对应的 `get_*` / `iter_*` | `describe/check_ready/fetch/close` |
| 请求 | 标的、时间范围、资产、频率等 | `SyncRequest`，锁定来源及配置摘要 |
| 返回 | Polars 表、列表、盘口字典 | `FetchPage(records,next_cursor,coverage)`；末页报告完整请求覆盖 |
| 数量单位 | K 线隐式手数等既有口径 | 原生记录明确数量单位；沪深旧库适配将手转为股 |
| 时间证据 | 交易日、行情时间、公告日 | 还需可知时间、采集时间、修订和历史证据等级 |
| 交付 | 同步写入工作台仓库/缓存 | 候选数据、验证、不可变快照及引用 |

已有研究入口包括原始日线、分钟、除权因子、盘口观察与扩展值。只有来源具备历史发布/修订证据时，才声明历史版本能力；旧库或最新接口的重新采集不自动构成严格历史时点数据。因子还需明确单事件或累计表示、定义和基准日。

依据：[独立 Provider](../packages/tivelo-data/src/tivelo_data/providers.py)、[Tivelo Data 使用说明](../packages/tivelo-data/README.md)、[双端发行示例](../examples/dual-host-data-source/README.md)、[数据与市场接入](engine-platform/data-and-market-contracts.md)。

## 7. 失败、完整性与运行要求

| 情况 | 当前边界/新源验收要求 |
| --- | --- |
| 未实现能力 | 不加入 `datasets`；路由不可用时明确提示，不静默切换供应商 |
| 目录失败或空目录 | 保留旧目录；不得把失败发布成清空证券池 |
| 全市场快照中途失败 | 不把部分批次当完整快照发布；当前 `get_realtime` 软失败为 `[]` 加日志，宿主保留有效旧行情 |
| 按码/指数补拉失败 | `None` 表示失败，`[]` 表示成功但无数据；保留可辨识日期和新鲜度的旧数据 |
| 日线流失败 | 正常结束才提交 staging；未捕获错误时丢弃本轮暂存，不能以漏页结果声称区间完整 |
| 分钟流失败 | 错误明确上报；已写入帧可能保留，任务仍为失败，后续补齐；不假设与日线相同的整轮原子性 |
| 全量分钟失败/空轮 | 服务按空轮处理并在连续空轮后修复；不得只凭调度成功判断当日已覆盖 |
| 财务部分覆盖 | 逐表记录可提供的字段、期数和空值原因；既有流程可记录批次失败，不能据返回非空就声明全市场完整 |
| 分页与限频 | 明确每批标的数、每页记录数、游标终止、重复页检测、重试上限及共享请求预算 |
| 历史深度不足 | 报告实际覆盖，不用最近几天结果冒充请求的多年区间；浅分钟源声明 `minute_history_days` |
| 换源/重载 | 旧请求不得写进新源状态；连接、迭代器和取消路径释放资源；切回旧源不会撤销已落盘历史 |
| 延迟评估 | 分别测上游行情时间、整轮拉取耗时、刷新间隔；页面设置 6 秒不等于全市场延迟 6 秒 |

日线与分钟的发布差异见 [K 线同步](../backend/app/services/kline_sync.py) 和 [分钟流适配](../backend/app/data_providers/minute_stream.py)。新适配器应明确自身失败语义，不照搬已有实现中“捕获单批失败后继续”的行为作为完整性保证。

## 8. 新行情源对接填写表

每家来源复制以下表格填写。所有“待核验”必须有对应的代码、官方说明或实测记录；凭据只放运行配置，文档保留脱敏结果。

| 项目 | 待填写内容 |
| --- | --- |
| 来源身份 | 名称、Provider ID、SDK/API 版本、目标 TSP 版本 |
| 接入形式 | 工作台 HTTP YAML / Python ZIP / 独立研究 Provider / 双端 |
| 能力范围 | M01–M09 中本次接管项，X01–X06 是否需要额外接线 |
| 资产范围 | 沪/深/北股票、ETF、普通指数、板块分别覆盖哪些；退市/停牌是否可查 |
| 请求映射 | 每项能力对应的 URL/SDK 方法、参数、鉴权方式、响应路径 |
| 字段映射 | 上游字段→标准字段→类型→单位转换→空值规则→证据 |
| 历史覆盖 | 起止日期、频率、是否包含停牌日、历史修订、日期端点是否包含 |
| 复权/因子 | 原始价参数、事件/累计口径、锚点、与所选日线源的配对样本 |
| 批量容量 | 每页标的数、记录上限、分页方式、并发、限流、超时与重试 |
| 快照质量 | 请求标的数/返回数、缺标的、行情时间分布、整轮耗时、失败发布规则 |
| 财务/关系数据 | 子表与报告期覆盖、公告日、板块分类体系、全量替换与历史可知性 |
| 失败与恢复 | 无数据/无权限/超时/结构变化/部分批次失败的区分与重试路径 |
| 证据与上线 | 离线用例、真实只读样本及日期、未验证项、路由切换与回退方法 |

接入建议顺序：先确定需要接管的能力；完成字段与语义映射；用离线样本证明边界；按证券与时间窗口小范围只读联调；验证批量容量；最后逐项切换路由。目录若保留原来源，新插件可以先只接 `daily` 或 `realtime`。

### 8.1 最小验收清单

- [ ] 清单与 `config.datasets` 一致，未声明能力不被调用；来源未加载/无权限时能明确展示不可用。
- [ ] 同码不同市场、股票/ETF/指数身份正确；目录分页完整，重复/冲突记录被识别。
- [ ] 固定样本断言价格、股/手、金额、百分比；覆盖 `null`、真实零、停牌与上游哨兵值。
- [ ] 日线与分钟均为原价；除权日与配对因子计算相符，不混入累计因子或已复权价格。
- [ ] 分钟时间、午休、跨日、bar 起止标记和频率正确；历史区间不足明确报告。
- [ ] 多页/重复页/漏页/中途失败都验证发布结果；合法空与请求失败区分。
- [ ] 快照主轮与自选、详情、指数补拉去重；旧时间戳不会标记为实时。
- [ ] 财务分别验证五张子表；板块成分验证新增、删除、空板与部分拉取失败。
- [ ] 取消、重载、换源时在途请求和资源释放正确，原来源仍可恢复路由。
- [ ] 记录只读实测范围与未覆盖项；代码测试通过不等同于线上权限、容量或延迟已达标。

可复用测试入口：[GXQuotes 标准能力](../backend/tests/test_gxquotes_provider.py)、[全量分钟](../backend/tests/test_gxquotes_full_minute.py)、[板块](../backend/tests/test_gxquotes_concept.py)、[实时报价补拉](../backend/tests/test_quote_demand.py)、[新鲜度](../backend/tests/test_quote_freshness.py)。这些是后续适配器的验收参考，本次文档整理不代表重新执行了行情联调。

## 9. 维护方式

新增通用能力时，同步核对注册表、偏好路由、方法、消费方、字段契约和能力矩阵测试，并更新本清单。仅增加供应商私有方法时，先放入“通用路由之外”，写清是否已有宿主消费和发布流程。

维护覆盖矩阵时以当前源码和清单为依据，在线可用性另记验证日期与部署条件。不要用历史实测数量、默认参数、旧设计文档或供应商宣传替代本版本的实际接入范围。
