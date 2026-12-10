# TickFlow 行情接口与能力迁移日志

本文记录工作台从 TickFlow 默认行情源迁出时，**实际调用过的接口、仅用于权限探测的接口、删除的专属机制，以及当前接替入口**。核对基线为旧实现 `08a6ef60^` 与当前分支 `feat/gxquotes-default@be6c66a4`（2026-12-07）。这里的“已接替”指源码已实现并接入路由；实际部署能否取数仍取决于网关、公开数据依赖、权限与所选路由，不能把离线测试当作盘中验收。

当前九项默认路由中，GXQuotes 提供目录、日 K、实时、历史分钟、全市场当日分钟、五档和 L1 聚合成交；AKShare 提供财务五表，BaoStock 提供沪深 A 股除权事件。完整字段与限制见[行情接口清单](../../development/market-data-interface-catalog.md)、[九项路由](../../operations/gxquotes-routing.md)和[验证记录](../../validation/gxquotes-provider.md)。

## 1. 已迁出的实际业务接口

| 类别 / 工作台能力 | 旧 TickFlow 调用与用途 | 当前接替入口 | 处理结果与差异 |
| --- | --- | --- | --- |
| 基础资料 · `instruments` | `tf.exchanges.get_instruments(exchange, instrument_type)`；按沪、深、北枚举标的 | GXQuotes `Action=10006` → `get_instruments(stock/etf/index)` | **替换**。三类目录分别分页、校验完整性；上市日等静态字段尚需独立补充，不能把旧库残留资料算作新源覆盖。 |
| 低频 · `daily` | `tf.klines.batch(symbols, period="1d", adjust="none", ...)`；股票、ETF、指数原价日线 | GXQuotes `Action=10002, klinetype=500, cqtype=0` → `get_daily/iter_daily` | **替换**。按证券及日期窗口分页，调用次数与旧批量接口不同；写入仍为原价，历史深度须按目标网关验收。 |
| 低频 · `adj_factor` | `tf.klines.ex_factors(symbols, ...)`；单次除权事件 | BaoStock `query_adjust_factor` → `get_adj_factors` | **改由另一来源接替**。累计后复权因子换算为单次事件比率；仅覆盖沪深 A 股，北交所、ETF 和指数没有声明为已替换。GXQuotes 的 K 线复权选项不能替代事件序列。 |
| 高频 L1 · `realtime` 全市场 | `tf.quotes.get_by_universes(...)`；股票、ETF 等标的池快照 | GXQuotes `Action=10000` → `get_realtime` | **替换股票主轮**。从股票目录分批取完整快照；ETF 和普通指数按需求走补拉，不能把主轮称为全量 ETF 快照。行情时间取上游字段。 |
| 高频 L1 · `realtime` 按码、指数 | `tf.quotes.get(symbols=...)`；自选、详情及指数补拉 | GXQuotes `Action=10000` → `get_realtime_symbols/get_realtime_indices` | **替换**。失败时返回不可用或保留上一有效缓存；明确选择的来源失效时不会静默回到旧源。 |
| 分钟 · `minute` | `tf.klines.batch(..., period="1m", adjust=...)`；历史分钟及按需补拉 | GXQuotes `Action=10002`，`klinetype=501/502/565/566/567` → `get_minute/iter_minute` | **替换**。当前写入原价；旧前复权分钟库需先迁移。分页、可回溯长度和时间边界与旧 SDK 不同。 |
| 分钟 · `full_minute` | `tf.klines.intraday_batch(...)` 修复轮；`tf.klines.intraday_universe(...)` 最新窗口 | GXQuotes `Action=10000, props=501` → `get_intraday_batch/get_intraday_latest` | **替换取数方式**。当前按最多 100 只分批；旧 universe 单请求模式已删除。非交易时段返回的上个交易日分钟不得当作今日增量。 |
| 高频 L1 · `depth5` | `tf.depth.batch(symbols)`；五档、封单计算。单只 `tf.depth.get` 仅用于旧能力探测 | GXQuotes `Action=10000, props=24` → `get_depth_batch` | **替换**。`Gear10` 只发布前五档，量由股转手；不代表已接入 Level-2 委托队列或逐笔事件。 |
| 基本面 · `financial` | `tf.financials.metrics/income/balance_sheet/cash_flow`，以及 SDK 支持时的 `shares`；五表同步 | AKShare 财务与股本接口 → `get_financials(table, symbols, latest_only=...)` | **改由另一来源接替**。按报告期、公告日和修订分别保存；GXQuotes 当前仅有部分最新标量，未映射成历史财务五表。缺日期或字段的历史记录仍须标记限制。 |
| 标的池 / 指数成分 | `tf.universes.list()` + `tf.quotes.get_by_universes(...)`；全 A、指数、沪深 300、中证 500、上证 50 等池 | `market_pools.get_pool`：全 A / 指数读已同步目录；三只指数由 BaoStock `query_hs300_stocks/query_zz500_stocks/query_sz50_stocks` 获取；自选读本地列表 | **拆分接替**。指数成分按来源日期校验并单独缓存；旧 universe 名称匹配和申万一级聚合兜底已删除。 |

旧业务调用依据：`git show 08a6ef60^:backend/app/data_providers/tickflow_provider.py`、`git show 08a6ef60^:backend/app/services/financial_sync.py`、`git show 06a06375^:backend/app/services/kline_sync.py`、`git show 06a06375^:backend/app/tickflow/pools.py`。当前实现入口：[GXQuotes Provider](../../../backend/app/plugins/gxquotes/provider.py)、[AKShare Provider](../../../backend/app/plugins/akshare/provider.py)、[BaoStock Provider](../../../backend/app/plugins/baostock/provider.py)、[标的池](../../../backend/app/services/market_pools.py)。

## 2. 已删除的旧源专属接口与能力

| 旧入口或机制 | 删除结果 | 当前对应方式 |
| --- | --- | --- |
| `tf.quotes.get_by_symbols`、`tf.depth.get` | **删除旧权限探针**。项目旧实现只在 `policy.py` 调用这两项；不能算作独立产品入口。 | 按所选 Provider 的数据集声明、可用性与试拉结果判断；不再探测旧 SDK。 |
| `tf.klines.get`、`tf.klines.intraday` | **删除旧 SDK 单证券分钟兜底和对应探针**。旧 `kline_sync.py` 也曾在批量分时取数失败时调用它们，不能仅归类为探针。 | 历史与当日分钟均经选中 Provider 的 `get_minute/get_intraday_batch`；失败不回到旧 SDK。 |
| `tf.universes.list` + `tf.quotes.get_by_universes` 的 `quote.pool` 套餐探针 | **删除旧池权限探针**。 | 标的池按目录或 BaoStock 成分接口各自验证。 |
| TickFlow WebSocket 能力位 | **删除旧档位推断**。旧 `policy.py` 根据 Expert 档其他接口推断 `WEBSOCKET`，探测期并未建立该行情连接。 | 当前实时主路径为选中 Provider 的轮询快照；没有宣称 GXQuotes 提供等价行情 WebSocket。 |
| `TickFlowProvider`、同步/异步客户端、免费/付费端点切换、`tiers.yaml`、套餐分类及定时重探 | **删除**旧 SDK、`TICKFLOW_API_KEY`/`TICKFLOW_BASE_URL` 运行凭据和档位驱动的路由与探测；旧值只供迁移识别。 | 九项能力独立选源；GXQuotes 网关使用 `KLINE_API_BASE_URL` 或设置页配置，失效状态明确显示。 |
| 旧源专属分钟批处理、universe 全量分钟突发路径与旧源池缓存 | **删除**供应商分支。 | 通用 `minute/full_minute` Provider 方法与按源隔离的缓存。 |
| 旧源作为独立研究在线输入 / CLI profile | **删除**旧输入适配及 profile。 | 研究任务显式选择可用来源；旧归档快照保留原始来源标签，可离线读取。 |

源码删除可从提交 `a27389e4`（公共存储和能力类型迁出）、`06a06375`（行情及池访问按所选源路由）、`4151a2e7`（SDK、客户端、档位探测和配置移除）复核。旧 `policy.py` 的探针清单可用 `git show 4151a2e7^:backend/app/tickflow/policy.py` 查看。

### 实施提交记录

| 日期 | 提交 | 对接口与能力的影响 |
| --- | --- | --- |
| 2026-12-07 | `08a6ef60` | 内置 GXQuotes，建立七项行情能力与新库默认路由；旧源尚未全部移除。 |
| 2026-12-07 | `a27389e4` | 把公共存储、能力类型和限频工具迁出旧源包，历史分区保留真实 `source`。 |
| 2026-12-07 | `06a06375` | 实时、历史、分钟、盘口和标的池改为按所选 Provider 取数，删除旧源业务分支。 |
| 2026-12-07 | `4151a2e7` | 删除旧 SDK 客户端、`TickFlowProvider`、档位/密钥探针、探测脚本及 `tiers.yaml`。 |
| 2026-12-07 | `be6c66a4` | 清理仍把通用能力描述为旧源套餐行为的注释和无关测试样例。 |

财务与复权由公开数据源接替的实现分别见 `cd1d7615`、`99a15e02`；这两项与 GXQuotes 七项行情能力分开验收。

## 3. 新增或专题能力，不能记为 TickFlow 等价替换

| 能力 | 当前状态 | 与旧源的关系 |
| --- | --- | --- |
| `trade_detail` | GXQuotes `Action=10003, detailtypes=504` 提供当日 **L1 聚合成交**，单次 1–1500 条。 | 旧 `TickFlowProvider` 没有此标准方法；属于新增能力，不是旧接口平移，也不是 Level-2 逐笔。 |
| 板块目录、成员、个股板块归属 | GXQuotes `Action=10007/10005/10000` 已有可选方法，尚未进入九项自动能力路由。 | 扩展能力；调用方须自行完成完整快照发布。 |
| 龙虎榜 | 现由 AKShare 专题接口提供；榜单未发布或请求失败时按真实日期回退。 | 旧专题入口走 Fuyao，并非 TickFlow SDK 能力；不能计入本表的旧源接口替换数量。 |
| 竞价扫描与盘前风向标 | GXQuotes 竞价扫描采集器已有实现；筛选价格已定为 09:25 `CallTrend` 末笔 `RefPrice` 相对昨收涨幅，最终开盘价仅作对照。价格实时可用时刻、竞价量映射及 09:25–09:30 现场验收未通过，默认关闭；`/auction-benchmark` 仍返回 `source_unavailable`。 | 旧盘前风向标也走 Fuyao 专题名单，不是 TickFlow 接口。原名单规则不能由 GXQuotes 原始行情自动推出。 |
| 公告、新闻、研报索引 | AKShare 可选扩展采集器。 | 资讯扩展；不属于九项行情路由，也不是旧 TickFlow SDK 的直接映射。 |

专题现状见[接口清单](../../development/market-data-interface-catalog.md)、[复盘专题](../../validation/gxquotes-market-recap.md)与[竞价验收](../../validation/gxquotes-auction-scan-acceptance.md)。

## 4. 保留的兼容与历史记录

以下引用**不执行旧源行情请求**，但删除会影响旧库升级、旧安装清理、安全拦截或既有外部协议：旧路由和密钥识别、旧数据目录发现、旧 SDK 安装文件清理、旧域名拒绝、旧 Hub Cookie 阻断、旧临时文件清理、Webhook 签名头及其设置页说明、桌面应用标识。旧分区中的 `source` 字段保留原始来源，不重写成 GXQuotes。迁移前调研文档仍作为历史证据保留，不能按其中的旧路径操作当前版本。

[精确例外清单与守卫](../../../scripts/check_retired_market_source.py)负责阻止新的运行时代码、构建输入或现行入口重新引入旧 SDK、端点与密钥。验证命令：

```bash
python3 scripts/check_retired_market_source.py --root .
backend/.venv/bin/pytest -q backend/tests/test_no_retired_source.py backend/tests/test_gxquotes_migration.py
```

对运行中实例还应读取 `/api/settings/capability-matrix` 的 `current/effective/usable`，核对九项实际路由。上述静态和离线检查只证明源码与迁移逻辑；盘中覆盖、吞吐及竞价语义需按对应验收记录另行确认。
