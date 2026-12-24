# 行情接口清单与新行情源接入对照

评估新行情源时，先[按业务查接口](#market-data-groups)，再按第 2、3 节核对方法和字段。需要补齐 GXQuotes 的历史财务、股本或资讯时，可直接查看[免费开源来源的实测结果](#free-sources)。

> 工作台默认由 GXQuotes 提供七项行情能力，AKShare 提供财务五表，BaoStock 提供沪深 A 股复权因子。源码安装需启用 `open-data`。旧库按[升级指南](../operations/gxquotes-usage-and-layout.md)确认路由，原有第三方配置保留。

初次清单基于 `36817b5` 的代码和仓库文档。2026-12-06 按开发版更新分类，并补充基本面与免费开源来源的只读样本。其他行情实测范围见 [GXQuotes 验证记录](../validation/gxquotes-provider.md)。

## 1. 接入范围与分类

<a id="market-data-groups"></a>

### 1.1 按业务查接口

先按用途找数据，再看粒度和刷新方式。例如，市盈率和季报都属于基本面，市盈率随价格变化，季报按披露更新。普通指数和 ETF 属于不同资产，复用已有行情接口。下表的频率是采集建议，实际延迟、权限和容量需单独验收。

| 分类 | 数据与工作台入口 | GXQuotes 接口或缺口 | 建议更新 | 项目接入状态 |
| --- | --- | --- | --- | --- |
| 基础资料 | M01 `instruments`，代码、名称、市场、资产类型 | [10006 证券目录](gxquotes/instruments.md) | 每日及上市、退市变更时 | 已接入，上市日需补源 |
| 基本面 | 最新股本、财务摘要 | `10000` 标量属性，见 §1.2 | 披露或股本变动后核对 | 样本有值，插件尚未映射 |
| 基本面 | 市值、PE、PB、股息率 | `10000` 估值属性，见 §1.2 | 盘中按需或收盘留存 | 样本有值，插件尚未映射 |
| 基本面 | M09 `financial`，历史指标、三大报表、历史股本 | 缺完整报告期、公告日和股本变动历史 | 公告后增量，定期核对更正 | 已由 AKShare 接入，见[免费补源核对](#free-sources) |
| 低频行情 | M02 `daily`，原始日 K | [10002](gxquotes/daily-kline.md)，`klinetype=500`、`cqtype=0` | 收盘后同步 | 已接入 |
| 低频行情 | M03 `adj_factor`，单次除权事件 | 尚未验证独立事件序列，K 线复权选项无法直接代替 | 除权日更新，定期回补 | 已由 BaoStock 接入沪深 A 股 |
| 低频行情 | X04 交易日历 | 可选择 BaoStock 或 iFinD | 按年度预取，休市调整时更新 | 独立入口，见 §5 |
| 分钟行情 | M05 `minute`，历史 1/5/15/30/60 分钟 K | [10002](gxquotes/minute-kline.md)，`klinetype` 依次为 501、502、565、566、567 | 按需回补、盘后校验 | 已接入 |
| 分钟行情 | M06 `full_minute`，当日全市场 1 分钟 K | [10000，属性 501](gxquotes/full-minute.md)，最新窗口与断档修复 | 每分钟增量，定期修复 | 已接入，自动刷新面向股票 |
| 高频行情（L1） | M04 `realtime`，全市场快照与按码补拉 | [10000 标量属性](gxquotes/realtime-snapshot.md)，595 为行情时间 | 盘中轮询，按需补拉 | 已接入 |
| 高频行情（L1） | M07 `depth5`，买卖五档价量 | [10000，属性 24](gxquotes/depth5.md)，`Gear10` 只取前五档 | 盘中按标的刷新 | 已接入 |
| 高频行情（L1） | M08 `trade_detail`，当日聚合成交明细 | [10003](gxquotes/trade-detail.md)，`detailtypes=504` | 盘中按需取最近 N 条 | 已接入，单次 1–1,500 条 |
| Level-2（LV2） | 深度盘口、委托队列、逐笔委托和成交 | 独立 Action 见 §1.3 | 按档位或逐事件，需核验序号和补漏 | 无通用路由，未接入 |
| 指数与 ETF | 普通指数目录、日 K、指数快照补拉 | `10006`（JHSIND）、`10002`、`10000`，快照用 `get_realtime_indices` | 目录和日线低频，快照盘中按需 | 复用 M01、M02、M04 |
| 指数与 ETF | ETF 目录、日 K、按码快照 | `10006`（HSEFUND）、`10002`、`10000`，快照用 `get_realtime_symbols` | 同上，按 ETF 身份独立存储 | 复用 M01、M02、M04 |
| 指数与 ETF | 普通指数成分、权重、调样历史 | 需另验指数编制方口径，板块成员无法替代 | 按生效日期留存版本 | 部分指数可查成分，权重及完整调样历史未核验 |
| 板块与专题 | X01–X03 板块目录、成分、个股归属 | [10007 / 906](gxquotes/board-catalog.md)、[10005](gxquotes/board-members.md)、[10000 / 900、901、923](gxquotes/stock-board-relations.md) | 每日或变更时全量核对 | 已有可选方法，未自动发布 |
| 板块与专题 | X05–X06 龙虎榜、竞价基准、资金流、排行 | 复盘服务和扩展表分开核验，见 §5 | 按竞价时段、收盘或专题要求 | 龙虎榜已接入 AKShare；竞价基准仍不可用 |
| 公告与资讯 | 公司公告、个股新闻、市场快讯、研报索引 | 见[免费补源核对](#free-sources) | 公告按披露时间增量，快讯滚动采集，研报每日 | 由可选扩展采集器保存来源、时间和链接 |

M01–M09 是 [工作台注册表](../../backend/app/data_providers/capabilities.py) 中的 **9 个通用能力**，X01–X06 是 §5 的扩展需求。按资产或用途重复列出的入口只计一次。独立研究引擎另按 §6 验收版本、可知时间和覆盖范围。

### 1.2 基本面具体能取到哪些字段

【实测确认】2026-12-06 通过授权网关只读查询贵州茅台、平安银行、宁德时代和中国平安。使用 `Action=10000`、`codes=600519|1,000001|0,300750|0,601318|1`、`routemarkets=0,1`、`count=4`、`outtype=1`，分批在 `props` 中指定下表属性。行情时间落在 2026-12-04，财报所属期仍需单独确认。

| 基本面分组 | GXQuotes 属性 ID 与含义 | 原始值处理 | 可用范围 |
| --- | --- | --- | --- |
| 股本 | 1001 总股本、1040 流通股 | 股，直读 | 当前股本快照 |
| 市值 | 550 总市值、552 流通市值 | ÷ 10⁴ 得元 | 四个样本与最新价乘对应股本一致 |
| 估值 | 548 滚动市盈率、553 市净率、554 动态市盈率、555 静态市盈率 | ÷ 10³ 得倍数 | 各口径分列 |
| 分红回报 | 556 股息率、1086 滚动股息率 | ÷ 10⁵ 得小数 | 这两个字段只表达比率 |
| 资产负债 | 1010 总资产、1011 流动资产、1012 固定资产、1015 流动负债、1016 长期负债、1019 股东权益 | ÷ 10⁴ 得元 | 金融企业部分字段为零，需核对适用性 |
| 盈利 | 1020 主营业务收入、1030 净利润、1037 ROE | 金额 ÷ 10⁴ 得元，ROE ÷ 10⁵ 得小数 | 避免将主营业务收入映射为营业总收入，归母净利润需另取 |
| 每股指标 | 1033 每股收益、1082 每股现金流量 | ÷ 10⁶ 得元 | 最新值 |
| 每股指标 | 1098 每股净资产、1100 上年度每股收益、1101 近四季度每股基本盈利 | 浮点元，直读 | 保留各自统计期 |

**尚不能用于历史财务同步。** 四个样本的 `1000 FinanceDate` 均为 1，`1039 QYReport` 为 9，无法还原完整报告期与公告日。`1500 ListDate` 为空，1023 营业利润、1041 近四季度经营现金流、1042 近四季度净资产均为零，1043 上年营业收入均为 `-999999`。这些结果标为待核验，不能据此填入真实零值或历史数据。

【文档确认】字段与缩放依据 TZT《行情3.0股票属性ID_v1.229.md》§1.2、§2，请求规则见《通用业务接口文档_v197.txt》参数格式说明及 10000 章节。[内置插件的快照请求](../../backend/app/plugins/gxquotes/provider.py)尚未选择上述财务和估值属性。[财务同步](../../backend/app/services/financial_sync.py)还要求按报告期处理五张子表。

### 1.3 Level-2 单独验收

【文档确认】TZT《行情3.0接口总览_v207.txt》§8「超级Level2接口」列出以下功能号。【未验证】本轮没有核验这些接口的网关权限、请求参数、字段结构、回补能力或吞吐量。当前插件均未接入。

| 层次 | Action 与官方功能 | 换源时单独核对 |
| --- | --- | --- |
| 深度盘口 | `10080` 千档档位、`10081` 委托队列 | 可见档数、队列范围、快照时间和数量单位 |
| 逐笔事件 | `10082` 逐笔委托、`10083` 逐笔明细 | 事件类型、撤单表示、成交与委托关联、序号及断线补漏 |
| 统计与专题 | `10084` 分价统计、`10085` 分量统计、`10086` 拖拉机单、`10087` 超级 LV2 通用 | 统计窗口、算法口径及权限 |

即使 `Gear10` 返回十档数组，项目也只发布五档。`DetailsOp` 一条记录可聚合多笔成交。不能据此判定已获得逐笔委托、逐笔成交或排队明细。

<a id="free-sources"></a>

### 1.4 免费开源补源核对

**AKShare 提供财务五表和资讯，BaoStock 提供交易日历、成分股、沪深股票除权事件与季度股本核对。** 2026-12-06 在隔离环境使用 [AKShare 1.20.74](https://github.com/akfamily/akshare) 和 [BaoStock 0.9.4](https://pypi.org/project/baostock/) 做只读抽样。下列请求均未提供个人密钥、购买套餐或消耗付费积分。AKShare 直接调用，BaoStock 使用默认匿名 `login()`，结束时 `logout()`。两者均已注册为工作台插件。

#### 基本面与基础资料

| 要补的信息 | 实测接口与参数示例 | 样本结果与接入条件 |
| --- | --- | --- |
| 上市日期、公司简介、主营业务 | AKShare `stock_profile_cninfo("600519")`，BaoStock `query_stock_basic("sh.600519")` | 两个来源的上市日均为 2001-08-27。公司资料取巨潮，上市日写入目录前校验证券身份 |
| 主营构成 | AKShare `stock_zygc_em("SZ000001")` | 返回报告日期、分类、主营收入及占比等，另核对披露时间 |
| M09 · `metrics` | AKShare `stock_financial_analysis_indicator_em("600519.SH", indicator="按报告期")` | 104 行，含 `REPORT_DATE`、`NOTICE_DATE`、`UPDATE_DATE`。分别保留报告期、公告日和更新日 |
| M09 · `income` | AKShare `stock_financial_report_sina("sh600519", indicator="利润表")` | 104 行，含营业收入、营业利润、归母净利润。平安银行的归母净利润列名不同，按报表类型映射 |
| M09 · `balance_sheet` | 同一接口，`indicator="资产负债表"` | 104 行，银行与非金融企业的资产分类不同，按行业检查缺列 |
| M09 · `cash_flow` | 同一接口，`indicator="现金流量表"` | 100 行，含经营活动产生的现金流量净额。各表按报告期关联，不能按行号拼接 |
| M09 · `shares` | AKShare `stock_share_change_cninfo("600519", "20230101", "20251231")` | 8 行，含变动日期、公告日期、总股本和已流通股份。变动日与公告日分存，核验流通 A 股范围 |
| 股本交叉核对 | AKShare `stock_zh_a_gbjg_em("600519.SH")` | 16 行，含变更日期与已上市流通 A 股，缺独立公告日 |
| 季度指标与股本交叉核对 | BaoStock `query_profit_data("sh.600519", 2024, 4)`、`query_balance_data`、`query_cash_flow_data` | 可取 `statDate`、`pubDate` 和季度指标。盈利接口还返回总股本与流通股本，后两项接口以比率为主，无法提供完整三表 |

**日期和单位核对。** 贵州茅台三张报表最新样本均为 2026-09-30，公告日为 2026-10-31。平安银行同一报告期公告日为 2026-10-24。两只股票的 2024 年报股本交叉核对如下，巨潮原值乘 10,000 后与 BaoStock 的股数相符。此换算仅限这项接口的样本，不能套用到全部 AKShare 接口。

| 标的 | 变动日 / 报告期 | 两源公告日 | 巨潮总股本 / 已流通股份（原值） | BaoStock 总股本 / 流通股本（股） |
| --- | --- | --- | --- | --- |
| 贵州茅台 | 2024-12-31 | 2025-04-03 | 125619.78 / 125619.78 | 1,256,197,800 / 1,256,197,800 |
| 平安银行 | 2024-12-31 | 2025-03-15 | 1940591.8198 / 1940557.1850 | 19,405,918,198 / 19,405,571,850 |

[AKShare 财务与主营文档](https://akshare.akfamily.xyz/data/stock/stock_finance.html)列出了三表、股本和公告查询参数。[BaoStock 季频盈利文档](https://baostock.com/mainContent?file=seasonProfit.md)说明同一报告期只保留最新披露口径。

**历史回测需核验披露版本。** 以[贵州茅台 2025 年三季报](https://static.cninfo.com.cn/finalpage/2025-10-30/1224764517.PDF)为例，巨潮公告和东方财富指标的 `NOTICE_DATE` 均为 2025-10-30。新浪利润表和现金流量表的同一报告期却返回「公告日期」2026-10-31，与东方财富的 `UPDATE_DATE` 相同。保留原公告、报告期、版本更新时间和首次采集时间。无法还原当时版本时，只用于最新展示，禁止把后续修订值回填到首次公告日。

滚动四季度营业收入、经营现金流可按「本期累计值 + 上年全年值 − 上年同期累计值」计算。本次样本中，2026 年三季报、2025 年年报和 2025 年三季报均有对应字段。计算前逐期核对口径及可知时间，缺失或尚未披露时保留空值。

#### 公告、新闻与研报

| 用途 | AKShare 实测接口 | 当次返回 | 接入边界 |
| --- | --- | --- | --- |
| 法定公告 | `stock_zh_a_disclosure_report_cninfo(symbol="600519", start_date="20250401", end_date="20250430")` | 30 条，含公告标题、时间与原文链接 | 公告列表可按日期回补。样本时间为零点时只按日期使用，不推断盘中已知 |
| 个股新闻 | `stock_news_em("600519")` | 10 条，含标题、内容字段、发布时间、来源和链接 | 近期关键词搜索，需核对标的关联并去重，不能保证全历史或全文 |
| 市场快讯 | `stock_news_global_cls(symbol="全部")`、`stock_news_global_em()` | 财联社 20 条、东方财富 200 条 | 近期滚动窗口。财联社返回日期和时间，东方财富另含链接，均需自行留存增量 |
| 券商研报 | `stock_research_report_em("600519")` | 783 条索引，含报告名称、机构、评级、日期和 PDF 链接 | 仅核验索引，未核验 PDF 下载、全文或转载权限 |

公告以披露平台为准，新闻和研报分开存储。可先按来源、原文链接和发布时间去重，缺链接时用标题与时间辅助识别，再关联证券。资讯使用独立扩展表，避免混入 `financial`。接口范围见 [AKShare 研报、预测与资讯文档](https://akshare.akfamily.xyz/data/stock/stock_research.html)。

BaoStock 的 `adj_factor` 适用于沪深 A 股。匿名只读查询 `query_adjust_factor`，按证券和北京时间 `dividOperateDate` 升序，将本次 `backAdjustFactor` 除以上一次有效累计值形成单次 `ex_factor`，按闭区间输出。首条单位值用于建立基线。成功但无事件与请求失败分别返回有类型的空表和明确异常。未覆盖北交所、ETF 和指数，股票与 ETF 因子分开存储，切源后原有因子保留隔离。600519.SH、000001.SZ 在 2024–2025 年共 8 次事件，以前一交易日原收盘除以单次比值，对照原价日线当日前收，未舍入最大误差约 0.000185 元，按分四舍五入后全部一致。复验命令为 `RUN_BAOSTOCK_LIVE=1 uv run --directory backend --extra dev --extra open-data pytest tests/test_baostock_live.py -q`。

价格复权比值不能推算模拟盘股数。该来源不自动登记送股、配股或现金红利。首次切换因子源时，先从原价重建股票和 ETF 历史，再按本地日线起点补回已覆盖的除权事件。

巨潮股本交叉核对按同一证券和季度选择最新已知定期报告（变动原因编码 `015019`）。总股本及披露日期可分别比较。仅在已流通总数与流通 A 股范围一致时比较流通股数，口径不明时标记不可比，比较结果独立保存。

公告与资讯通过内置扩展采集器 `market_news.events` 写入 `announcements`、`stock_news`、`market_briefs`、`research_reports` 四张默认关闭的时序表。个股表通过 `collector_params.symbols` 指定带市场后缀的证券，市场快讯使用市场范围。巨潮公告可按自然日回补，零点公告仅有日期精度。其他接口只留存当前可见索引。按北京时间发布日期分区，用来源和规范化链接去重，缺链接时改用来源、标题和时间。同一事件保留首次观察时间。

**使用限制。** [AKShare 项目声明](https://github.com/akfamily/akshare#声明)将数据用途限定为学术研究。代码的开源许可与上游数据使用权分开核对。商业部署、全文存储或对外分发前需确认相应授权。样本只能证明当次可读取，尚未验证全市场覆盖、限流、长期稳定性和历史更正版本。

### 1.5 接入位置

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
| 全市场快照 | get_realtime() → list[dict] | 每条记录包含证券代码、价格、成交量和行情时间，禁止覆盖未返回的标的 |
| 按码快照补拉 | `get_realtime_symbols(symbols, *, asset_type="stock")` → `list[dict] \| None` | 可选；供自选和详情中全市场快照未覆盖的股票/ETF |
| 风格板块快照 | `get_board_catalog("style")` → 完整列表 | 工作台内部 `GET /api/intraday/style-indices` 按需读取当前实时源。GXQuotes 使用 `10007`、市场 44、`subtype=3`，仅展示当前快照 |
| 指数快照补拉 | `get_realtime_indices(symbols)` → `list[dict] \| None` | 可选；复用 `realtime` 来源，不是第十项独立路由；按调用方传入列表拉取，不写死四只指数 |
| 当日分钟修复 | `get_intraday_batch(symbols, count=300, asset_type="stock")` → Polars 表 | 当前服务兼容回退到同源 `get_minute` 的当日窗口；新源优先实现批量接口 |
| 当日分钟增量 | `get_intraday_latest(symbols=None, count=3)` → Polars 表 | 可选；未实现时服务采用仅修复轮并提高间隔下限，不能承诺相同刷新能力 |
| 五档 | `get_depth_batch(symbols)` → `dict[symbol, dict]` | 每个标的四个长度为 5 的价量数组及时间戳 |
| 聚合明细 | `get_trade_details(symbol, count=100)` → `list[dict]` | 当前契约 `count` 限定 1–1500；没有通用历史日期参数 |
| 财务 | `get_financials(table, symbols, latest_only=...)` → Polars 表 | 调用方显式传 `latest_only`；不同实现的默认值不能作为通用保证 |

实现依据：[插件契约](plugin-development.md#provider-接口契约)、[旧 Protocol](../../packages/tivelo-data/src/tivelo_data/legacy/base.py)、[GXQuotes Provider](../../backend/app/plugins/gxquotes/provider.py)、[行情服务](../../backend/app/services/quote_service.py)、[分钟刷新](../../backend/app/services/minute_refresh.py)。`app.data_providers.base` 是兼容导入；旧 `ProviderCapabilities` 没有列全当前 9 项能力，能力范围仍以注册表和插件声明为准。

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

财务子表单独验收：`metrics` 是指标，`income` 是利润表，`balance_sheet` 是资产负债表，`cash_flow` 是现金流量表，`shares` 是历史股本。不要将最新流通股本直接当作所有历史日期的股本。依据：[财务同步](../../backend/app/services/financial_sync.py)、[股本计算](../../backend/app/share_capital.py)、[schema 列表](../../backend/app/data_providers/schemas.py)。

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

实时 `prev_close` 与日线补充列 `pre_close` 名称不同，应按各接口映射。完整纪律见 [贡献指南 §3](../../CONTRIBUTING.md#3-data-contracts-that-must-not-be-mixed)。

## 4. 现有来源覆盖对照

“已声明”表示仓库中的实现或清单提供了入口，**不表示当前账号有权限、全资产覆盖或已在部署中启用**。“未声明”只描述本项目适配器，不评价供应商所有产品能力。

| 能力 | 公开数据插件 | iFinD 内置插件 | TdxQuant 插件 | GXQuotes 内置插件 |
| --- | --- | --- | --- | --- |
| `instruments` | 未声明 | 未声明 | 未声明 | 已声明，股票/ETF/普通指数 |
| `daily` | 未声明 | 未声明 | 已声明 | 已声明，原价 |
| `adj_factor` | BaoStock，沪深 A 股 | 已声明，af2 相邻比值推导 | 已声明，除权事件推导 | 未声明 |
| `realtime` | 未声明 | 已声明，L1 快照及指数补拉（无五档） | 已声明，含按码与指数补拉 | 已声明，含按码与指数补拉 |
| `minute` | 未声明 | 未声明 | 已声明 | 已声明，1/5/15/30/60 分钟 |
| `full_minute` | 未声明 | 未声明 | 已声明 | 已声明 |
| `depth5` | 未声明 | 未声明 | 已声明 | 已声明 |
| `trade_detail` | 未声明 | 未声明 | 未声明 | 已声明，当日 L1 聚合明细 |
| `financial` | AKShare，五表 | 已声明，三表与指标；`shares` 返回空 | 未声明 | 未声明 |

证据见[能力矩阵](../../backend/app/data_providers/capabilities.py)、[AKShare](../../backend/app/plugins/akshare/plugin.yaml)、[BaoStock](../../backend/app/plugins/baostock/plugin.yaml)、[iFinD](../../backend/app/plugins/ifind/plugin.yaml)、[TdxQuant](../../backend/app/plugins/tdxquant/plugin.yaml) 和 [GXQuotes](../../backend/app/plugins/gxquotes/plugin.yaml) 的插件清单。

### 4.1 已有上游接口到项目能力的映射

以下是当前代码使用的调用入口，方便复用适配经验；不是供应商完整 API 目录，也不保证未来版本不变。

| 来源 | 上游入口 | 对应需求 |
| --- | --- | --- |
| AKShare | 巨潮股本与公司资料、新浪三大报表、东方财富指标 | 具体方法与日期语义见 §1.4 |
| BaoStock | query_adjust_factor、query_trade_dates、query_profit_data | 沪深股票除权事件、交易日历、季度股本核对 |
| iFinD | `real_time_quotation` (THS_RQ) | 股票/ETF/指数实时快照（L1，不含五档）；涨跌幅与换手率为百分数值，适配层 ÷100 |
| iFinD | `date_sequence` (ths_af2_stock)、`basic_data_service` 三表与指标 | 复权因子（相邻比值）、财务三表与指标、交易日历 |
| TdxQuant | Client 的 `stock_universe/snapshot_batch/his_dats/divid_factors` | 内部证券池、快照/盘口、日线/分钟、除权事件；这是封装方法名，不是 HTTP URL |
| GXQuotes | `Action=10006` | 证券目录 |
| GXQuotes | `Action=10002`，日线属性 500，分钟 501/502/565–567 | 日线和历史分钟，显式请求原价 |
| GXQuotes | `Action=10000`，标量属性 / 501 / 24 | 快照 / 批量当日分钟 / 五档 |
| GXQuotes | `Action=10003`，属性 504 | 当日 L1 聚合成交明细 |
| GXQuotes | `10007/906`、`10005`、`10000/900/901/923` | 板块目录、成分、个股所属板块；均为可选方法 |

来源：[iFinD Client](../../backend/app/plugins/ifind/client.py)、[TdxQuant Client](../../backend/app/plugins/tdxquant/client.py)、[GXQuotes 接口导航](gxquotes/README.md)。GXQuotes 协议映射为【文档确认】，依据仓库各接口页所引 TZT《行情3.0接口总览 v207》《通用业务接口文档 v197》对应 Action 章节及《股票属性 ID v1.229》第 2 章。各接口实测范围以第 1 节及对应验证记录为准。原始协议值与 SDK 已解码值应分别转换，避免重复缩放。

## 5. 通用路由之外的项目需求

只核对 9 项能力不足以完成项目换源，以下入口需单独评估。

| ID | 数据需求 | 当前实现与输出 | 接入边界 |
| --- | --- | --- | --- |
| X01 | 板块目录 | `BoardStore`（`data/board_store/`）：iFinD 官方节点（`081001109008` 概念、`081001109001*` L1/L2/L3 行业）与 GXQuotes `subtype=0/1`（扁平行业/概念） | 不同供应商分类体系不保证等价，按 `provider` 物理隔离 |
| X02 | 板块成分 | `ifind_board_collector`（`THS_BD`）与 `gxquotes_board_adapter`（`10005`）通过 `publish_provider_snapshot` 整批原子发布 | 带目录数与覆盖率回归门禁；历史回补禁用 `data_pool(001042_XXXXXX, hist_date)` |
| X03 | 个股所属板块 | `BoardStore.get_stock_boards` / `GET /api/boards/{provider}/stocks/{symbol}` 零正则反向索引 | 保留来源、类别和 `board_id`（`provider:category:raw_code`）；同名禁止自动合并 |
| X04 | 交易日历 | BaoStock/iFinD `trading_days(start, end)` 与 `trading_day_on(day)`，`trading_day` 专用服务消费 | 未纳入通用矩阵；覆盖范围外返回未知，不能从“无 K 线”推断休市 |
| X05 | 龙虎榜、集合竞价基准 | AKShare 日榜专题；旧竞价基准仍关闭 | 总榜、机构榜、营业部榜已接通；独立于通用行情路由 |
| X06 | 资金流、排行等其他扩展表 | 通用扩展数据配置与拉取机制可承接 | 按具体导入配置确认字段和来源；不是已注册的统一行情能力，也不能据此声称已接入全部专题数据 |

板块现状：已全面迁移至三表规范化存储 [board_store.py](../../backend/app/services/board_store.py)（`data/board_store/`），由 [ifind_board_collector.py](../../backend/app/services/ifind_board_collector.py) 与 [gxquotes_board_adapter.py](../../backend/app/services/gxquotes_board_adapter.py) 写入，经 `/api/boards/*` 对外查询；原出厂预设 `ext_presets.py`（`ext_gn_ths` / `ext_hy_ths`）与 `ifind.boards` 采集器已于 `555d11fd` 彻底退场删除，完整架构与规范见 [多源板块-股票统一存储](../architecture/multi-source-board-store.md)。

GXQuotes 板块身份使用 `gxquotes:<category>:<code>` 和原生市场信息，不能伪装为 `.SH/.SZ` 普通证券。后续接入其他源时，先约定身份映射与快照发布，再接入页面和策略。详细字段见 [板块目录](gxquotes/board-catalog.md)、[成分](gxquotes/board-members.md)、[反向关系](gxquotes/stock-board-relations.md)。

日历现状：工作台 [trading_day.py](../../backend/app/services/trading_day.py) 在工作日仅消费已配置的 BaoStock（默认）或 iFinD 日历，周末直接判休市；GXQuotes 指数日线只提供行情日期线索。独立研究调度另使用日历预设，两者不能混称同一个 Provider 接口。

复盘现状：`dragon_tiger.py` 已通过 AKShare 三接口恢复总榜、机构榜和营业部榜，使用按来源隔离的原子日缓存及有真实日期的回退；旧缓存不读取。`auction_benchmark.py` 仍返回 `source_unavailable`，不恢复退役来源。切换 `realtime` 不改变这两个专题。完整状态、缺失值、缓存与验收证据见[龙虎榜与竞价专题状态](../validation/gxquotes-market-recap.md)。

### 龙虎榜与竞价专题补源核对（2026-12-07）

**龙虎榜。**【文档确认】[AKShare 龙虎榜接口文档](https://akshare.akfamily.xyz/data/stock/stock_flow.html)提供 `stock_lhb_detail_em(start_date, end_date)`，字段含代码、上榜日、买卖额、净买额及上榜原因；`stock_lhb_jgmmtj_em(start_date, end_date)` 提供买卖机构数、机构买卖总额及净额；`stock_lhb_stock_detail_em(symbol, date, flag)` 提供个股买卖席位明细。三者的数据源均为东方财富公开页面。【实测确认】2026-12-07 在项目 Python 环境调用 AKShare 1.20.74：查询 2026-12-04 的总榜返回 87 行、76 个证券代码，机构统计返回 50 行、46 个证券代码，两表关键代码、名称、买卖和净额字段均无空值。查询 000066 的上榜日期确认含 2026-12-04，再分别查询买入、卖出席位，各返回 5 行，字段包括席位名称、买卖额、净额和上榜类型。该样本只能证明上述接口与日期可用，不代表长期稳定或所有日期覆盖。项目现有[三榜契约](../../frontend/src/lib/api.ts)中的 `all` 与 `org` 可由这些字段映射；`hot_money` 的游资名称、席位归属和席位对应股票净额**没有直接等价字段**，需另建有来源的席位映射并按个股席位明细聚合，不能把普通营业部直接命名为游资。本次总榜同股同日重复代码 11 行，机构榜重复 4 行；当前实现保留每个日期、股票及上榜原因的行，分别给出行数和去重证券数，不叠加各原因资金。2026-12-07 北京时间约 11:55 查询当日总榜和机构榜，两函数均因上游结果为空抛出 `TypeError`；当前 SDK 无法可靠区分这一 `TypeError` 与其他失败；接入层不宣称当日无数据，统一提示未取得完整榜单并按已知交易日或成功缓存回退。AKShare 本身无需积分；上游访问稳定性和数据使用权限仍需按部署用途核对。

**竞价原始数据。**【文档确认】官方《行情3.0接口总览_v207》「分时接口」和《通用业务接口文档_v197》「分时接口（单股票）/参数格式说明」定义 `Action=10001`、`trendtypes=46`（集合竞价分时）、`code`、`market`、`date`、`daycount`；《行情3.0股票属性ID_v1.229》§2 定义属性 46 `CallTrend`、4 `PreClose`、18 `RefPrice`、579 `CallInfo`、788 `CallTurnoverRa`、789 `CallTurnover`，§1.2 定义价格÷10⁶、金额÷10⁴、百分比÷10⁵为小数。单次分时记录上限 1500 条。`Action=10000` 可按股票批量请求当前的 4/18/788/789；历史竞价仍需按证券和日期核验。

【实测确认，仅限本次授权网关与样本】`10001?code=600519&market=1&trendtypes=46&date=20261204&daycount=1&outtype=1` 返回 2026-12-04 的 201 个 09:15:00–09:25:00 记录，字段为 `Time/RefPrice/MatchedVol/NonMatchedVolBuy/NonMatchedVolSell`；`daycount=0` 即使传同一 `date` 也返回 2026-12-07 当日数据。2026-12-01、12-03 历史日期可取，11-20、11-27 和 08-03 返回空，说明本次网关不能按当前样本假设覆盖 60 个交易日，具体留存边界未确定。12-04 最后一条竞价参考价与同源原价日 K 开盘价，600519 分别为 1489.98 / 1489.88 元，000066 分别为 13.20 / 13.19 元；两只样本均不能直接把 09:25 `RefPrice` 当作最终开盘价。12-07 两只股票的 10000 当前快照可返回 4/18/788/789，但 `CallInfo` 均为空；其中 600519 的当前 `RefPrice` 与 `Open` 也不相等，不能盘中补抓来冒充 09:25 竞价快照。

**替换边界。** GXQuotes 原始竞价数据可用于项目规则的竞价扫描，须在竞价时段保存带采集时间的全市场样本、校验标的覆盖与迟到数据。筛选价格已确定为 09:25 `CallTrend` 末笔 `RefPrice`，以其相对昨收的涨幅筛选；最终开盘价仅作对照，不要求与参考价相等。存储字段 `open_gap_pct` 沿用现有契约，其含义为 09:25 参考价涨幅。`MatchedVol` 的实时映射和单位仍须单独现场验收。原“盘前风向标”是扶摇提供的同花顺**筛选名单**，包含概念标签及每日约 5–6 只入选结果；GXQuotes 协议没有给出该名单或筛选规则，因此不能仅凭 `CallTrend` 宣称等价恢复。新项目规则的收益不能沿用旧名单的回测结论；`day0_oc/day0_pct/d1_pct` 可以由已有日 K 计算。

| 现有功能 | 本次验证后的替换结论 |
| --- | --- |
| 龙虎榜总榜、机构榜 | AKShare 函数已实测可取关键数据；可以作为替换数据源，但需保留上榜原因、处理同股多行与市场代码映射，宿主服务现已接线，按本地目录唯一匹配；不确定市场的行跳过并报告 |
| 龙虎榜第三页 | 现为营业部榜，使用 `stock_lhb_hyyyb_em` 正式名称和日汇总；237 行 / 234 个代码，保留重复代码各行。不填充 `hot_money`，不虚构逐股净额 |
| GXQuotes 竞价原始序列 | 2026-12-07 今日回查 56 批取得 5,582 只股票的 09:25 竞价数组，相对本地目录覆盖约 97.21%；09:25 现场快照语义和历史留存深度仍待验证，不能直接启用采集器 |
| 原同花顺风向标名单 | GXQuotes 未提供筛选结果和规则，不能等价替换；需要另定选股规则并重新回测，历史样本不足时不能沿用旧 60 日绩效文案 |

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

[工作台研究任务](../operations/gxquotes-engine-daily.md)可以显式选择 GXQuotes 原价日线和 BaoStock 除权因子。已有研究入口包括原始日线、分钟、除权因子、盘口观察与扩展值。只有来源具备历史发布/修订证据时，才声明历史版本能力；旧库或最新接口的重新采集不自动构成严格历史时点数据。因子还需明确单事件或累计表示、定义和基准日。

依据：[独立 Provider](../../packages/tivelo-data/src/tivelo_data/providers.py)、[Tivelo Data 使用说明](../../packages/tivelo-data/README.md)、[双端发行示例](../../examples/dual-host-data-source/README.md)、[数据与市场接入](engine-platform/data-and-market-contracts.md)。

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

日线与分钟的发布差异见 [K 线同步](../../backend/app/services/kline_sync.py) 和 [分钟流适配](../../backend/app/data_providers/minute_stream.py)。新适配器应明确自身失败语义，不照搬已有实现中“捕获单批失败后继续”的行为作为完整性保证。

## 8. 新行情源对接填写表

每家来源复制以下表格填写。所有“待核验”必须有对应的代码、官方说明或实测记录；凭据只放运行配置，文档保留脱敏结果。

| 项目 | 待填写内容 |
| --- | --- |
| 来源身份 | 名称、Provider ID、SDK/API 版本、目标 TSP 版本 |
| 接入形式 | 工作台 HTTP YAML / Python ZIP / 独立研究 Provider / 双端 |
| 能力范围 | M01–M09 中本次接管项，X01–X06 是否需要额外接线 |
| 业务分类 | 按 §1.1 逐项填写用途、数据粒度、建议刷新频率、L1/LV2 权限和历史回补方式 |
| 成本与使用范围 | 注册、密钥、积分、购买、调用额度、商用及再分发限制分别确认 |
| 资产范围 | 沪/深/北股票、ETF、普通指数、板块分别覆盖哪些；退市/停牌是否可查 |
| 请求映射 | 每项能力对应的 URL/SDK 方法、参数、鉴权方式、响应路径 |
| 字段映射 | 上游字段→标准字段→类型→单位转换→空值规则→证据 |
| 历史覆盖 | 起止日期、频率、是否包含停牌日、历史修订、日期端点是否包含 |
| 复权/因子 | 原始价参数、事件/累计口径、锚点、与所选日线源的配对样本 |
| 批量容量 | 每页标的数、记录上限、分页方式、并发、限流、超时与重试 |
| 快照质量 | 请求标的数/返回数、缺标的、行情时间分布、整轮耗时、失败发布规则 |
| 财务/关系数据 | 子表与报告期覆盖、首次公告日与修订日、板块分类体系、全量替换与历史可知性 |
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
- [ ] 财务逐表核对报告期、原始披露日和版本更新时间。选取有后续修订的报告，验证历史查询不会提前读到更正值。
- [ ] 股本逐项核对股与万股、流通范围、变动日与公告日。板块成分验证新增、删除、空板与部分拉取失败。
- [ ] 资讯分别验证来源、时间精度、滚动窗口、去重和原文链接。确认内容的存储、展示和分发权限。
- [ ] 取消、重载、换源时在途请求和资源释放正确，原来源仍可恢复路由。
- [ ] 记录只读实测范围与未覆盖项；代码测试通过不等同于线上权限、容量或延迟已达标。

可复用测试入口包括 [GXQuotes 标准能力](../../backend/tests/test_gxquotes_provider.py)、[全量分钟](../../backend/tests/test_gxquotes_full_minute.py)、[板块](../../backend/tests/test_gxquotes_concept.py)、[实时报价补拉](../../backend/tests/test_quote_demand.py)和[新鲜度](../../backend/tests/test_quote_freshness.py)。第 1 节的只读抽样未覆盖全量行情联调。

## 9. 维护方式

新增通用能力时，同步核对注册表、偏好路由、方法、消费方、字段契约和能力矩阵测试，并更新本清单。仅增加供应商私有方法时，先放入“通用路由之外”，写清是否已有宿主消费和发布流程。

维护覆盖矩阵时以当前源码和清单为依据，在线可用性另记验证日期与部署条件。不要用历史实测数量、默认参数、旧设计文档或供应商宣传替代本版本的实际接入范围。


### 竞价扫描完整性链路（2026-12-07）

新增 `GET /api/market-recap/auction-scan`，页面与 AI 共用同一只读服务，只认
`ext_auction_scan` 同日 GXQuotes、`auction-925-v1`、5%/10 倍规则与 SHA-256
匹配的完成标记。缺省取最新成功日期；指定日期无分区时不回退。
`success/empty/not_collected/source_unavailable` 区分命中、完整零命中、指定日未采集和无可用来源。
旧 `/auction-benchmark` 仍返回不可用，页面不请求它，也不继承其历史收益结论。

**生产门槛未通过。** 当前 GXQuotes 尚未实现已验收 `get_auction_snapshots`，行情门面明确拒绝，避免将普通
`open/last_price/volume` 冒充竞价字段；采集器默认关闭。已实现离线完整性、成功标记、
页面和指定日 AI 链路，不等同于完成现场验证。交易日 `[09:25,09:30)` 必须以本地目录
为分母取得总体及每板块 ≥95% 覆盖、零失败批次、全部有效行窗口内时间戳及完整前五日量基准。
见 [验收步骤](../validation/gxquotes-auction-scan-acceptance.md) 与
[实施及兼容边界](../validation/gxquotes-market-recap.md#竞价扫描接线与上线门槛)。
