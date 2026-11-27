# TSP 工作台接入中焯行情：技术方案

状态：待评审（仅方案，未接通生产网关）

参考基线：[`seuzxh/tick-stock-panel` `main` @ `2b1dfee`](https://github.com/seuzxh/tick-stock-panel/commit/2b1dfeedb56499ac1bf483f0802085df210ca8a1)，`VERSION` 为 `v0.4.3`。该版本的 Provider 契约、标的维表与 K 线规范化源码，与原项目 `v0.4.3` 标签下的对应文件一致。实际上线前仍须核对部署版本及中焯授权网关。

## 1. 目标与范围

复用 TSP 的界面、行情能力路由、策略、监控和回测。数据接入按 GXQuotes 仓库的中焯正式协议实现独立 Python Provider，不依赖 GXQuotes Skill 或其运行时。覆盖沪深北 A 股标的、日 K、个股分时/分钟 K、概念目录与成分、概念指数行情；核心指数作为看板必要依赖，独立测试。首版不承诺金融数据、ETF 全量、五档、逐笔或未经验证的全市场实时分钟吞吐。**是否落库、何时落库、保留范围都跟随 TSP 当前能力和设置，不另建分钟库、不改变默认开关。**

## 2. 架构与交付形式

```text
中焯授权行情网关
  → 原生 client：认证、连接池、统一限频、重试与响应校验
  → TSP GX Provider：标的/日K/复权/快照/分钟K
  → TSP 原生能力路由、同步、QuoteService
  → TSP 现有 Parquet / DuckDB、图表、监控与回测

同一 client → 概念扩展：目录、成分、指数行情 → TSP 概念页
```

推荐先验证目标版本是否支持安装 Python Provider ZIP 和概念扩展 ZIP。可以保留 TSP 页面样式，在现有导航内挂载独立命名空间的概念页；如果必须原地替换现有概念路由，或要修正插件无法关闭的隐式跨源回退，再做薄分支。HTTP + YAML 可用于验证字段，但不作为正式路径：缺少该项目需要的 Python 增量/流式能力和标的维表入口。初期沿用单容器与现有数据卷，无新增外部数据库；不同线程共享供应商限频，不通过多进程规避限流。

建议实现模块：`client.py`（传输和错误）、`schemas.py`（字段映射）、`provider.py`（TSP 契约）、`concepts.py`（题材扩展）、`plugin.yaml`（能力声明）；测试使用假客户端及去敏样例，部署测试另走已授权环境。

## 3. 接口与数据口径

| 需求 | 中焯入口 | TSP 落点及约束 |
| --- | --- | --- |
| 沪深北标的维表 | 参考 `10006` 市场分页、`10000` 补属性；先验证可稳定枚举的标的来源 | `get_instruments`；按市场分别核查数量、代码、上市状态，固定排序或对账修复分页缺项；不把涨跌幅排行榜直接当名册 |
| 原始日 K及核心指数 | `10002`，`klinetype=500`，按标的及日期/游标 | `get_daily / iter_daily`；优先复用 TSP 存储与增量同步，盘后回补与盘中请求共享总配额 |
| 复权 | 从中焯除权数据或经验证的原始价/复权价序列推导 | 对接 `adj_factor` 前验证工作台事件因子的方向、归一化和除权日；不能直接把 GXQuotes 的累计比例写成 TSP 的单事件因子。未验证时仅明确提供原价，不静默切源 |
| 全 A 快照与指数快照 | `10000` 多标的固定篮子；指数单独对账 | `get_realtime`、`get_realtime_indices`，支持详情/自选补取时才实现相应入口。完整市场快照能力经真实授权实测后声明；记录实际覆盖与采集时间，不用陈旧快照冒充实时 |
| 分钟 K | `10002`，`klinetype=501`，单标的、按游标取数 | `get_minute / iter_minute` 返回真实 1m OHLCV；现有详情路径优先复用该接口，不改分钟策略输入 |
| 中焯分时线和集合竞价 | `10001`，盘中和集合竞价分段 | 如需原生均价、竞价或板块分时走扩展；TSP 默认个股分时可继续使用分钟 K，不能把分时采样点转成真实 OHLC |
| 概念板块 | `10007{subtype=1}` 目录/指数快照；`10005` 成分；`10002/10001` 指数 K/分时 | 扩展路由与原 UI 复用；剔除板块自身行，按实际成分数推进再去重；指数行情和按成分计算的宽度/领先股明确区分 |

接口适配注意事项：

- 统一标识为 `代码.市场`，以明确资产类型和市场解决 `000001` 等歧义；中焯市场序号和市场类型字段不是同一套值。板块指数用稳定供应商 ID，不伪装成个股。
- 逐端点校验成交量单位（TSP 对应行情/K 线契约用手时才从股转换）、金额元、百分比小数制、原始/复权价格。官方属性表和 GXQuotes 的板块涨幅实测换算有口径差异，实测双样本加基准核对后确定，不套用一个全局除数。
- 分钟 OHLC 时间输出为北京时间墙钟，快照保留原始行情时间和采集时刻；确定分钟标记是起点或终点后统一对齐。未结束分钟不作为已完成输入；盘前、午休、停牌、无成交、授权失败和超时不能合成一类空数据。
- 现有标准 K 线分区保持原样。若做概念历史研究，使用扩展域记录成分版本与首次可用时间，不用今日成分重算历史；没有资料的历史日期明确缺失。盘后补齐不冒充盘中已知。凭据留在服务端；代码与测试不纳入真实 Key、行情原始载荷或未授权数据。

## 4. 字段转换契约（按 TSP v0.4.3 源码和 GXQuotes 实现核对）

这里的转换写在 Provider 边界，前端、策略和已有 Parquet 不负责猜字段或换单位。TSP 的标准字段和下方样例已核对；中焯当前账号的实时原始回包、资产覆盖、限频及边界时间仍需在部署环境验收。

| 数据 | TSP 接收形式 | GX 转换及检查 |
| --- | --- | --- |
| 标的维表 | list[dict]：`symbol, name, code, exchange, region, type, ext`；`ext` 读取 `listing_date, total_shares, float_shares, tick_size, limit_up, limit_down` | 使用显式 `market=0/1/103` 映射 `.SZ/.SH/.BJ`，代码始终保留前导零。若网关没确认上市日、股本或当日涨跌停价，置空并标记支持范围；按实际资产类型归档，不单用数字代码猜 |
| 日 K | Polars：`symbol:String, date:Date, open/high/low/close/volume/amount`；OHLC、金额用 Float64，成交量按手 | `DayKLine[0]`：`Time`（14 位日期时间）提取日期；`OpenPrice/HighPrice/LowPrice/ClosePrice ÷ 1,000,000`；`PeriodTurnover ÷ 10,000` 得元；`PeriodVolume` 确认为股后 ÷100 得手。仅原始价，校验已授权网关 `cqtype` 行为 |
| 分钟 K | 同 OHLCV/金额结构，日期列换成 `datetime:Datetime("us")`，北京时间无时区 | `Min1KLine[0]` 同日 K 转换，保留时分秒；样本对齐首根、午休、收盘和竞价，确认分钟戳的起止含义再输出；金额缺失为 null，不编造均价。按 `symbol + datetime` 去重，未闭合分钟不作信号输入 |
| 实时快照 | list[dict]：`symbol,last_price,prev_close,open,high,low,volume`；另有 `amount,change_pct,change_amount,timestamp` 等 | 候选字段 `QuoteLast(10), PreClose(4), Open(5), High(6), Low(7), Volume(12), Turnover(13), PxChg(510)`。价格 ÷1e6、成交额 ÷1e4、确认是股后 ÷100；比例小数制，`timestamp` 为 Unix 毫秒，来源不明不填虚假行情时间。按行或列式取回样本后验证证券键和对齐，缺项不得挪用后一个标的的数据 |
| 除权 | `symbol:String, trade_date:Date, ex_factor:Float64`；可补 `dividend, bonus, allot, allot_price, prev_close` | TSP 的 `ex_factor` 是除权日单事件因子，参考实现为除权前最后有效收盘价 ÷ 除权参考价；不能透传 GX 的累计 `hfq_close/raw_close`。若从累计比值推导，必须用前后交易日比值并通过现金分红、送转、配股三类回归，不合格不声明该能力 |
| 分时与竞价 | 不进入 TSP 标准 1m OHLCV 表 | `TrendOp` 的 `Time, LastPrice, AvgPrice, Volume, Turnover` 显式映射；`CallTrend` 的 `RefPrice, MatchedVol, NonMatchedVolBuy/Sell` 单独展示；真 K 线只由 `10002/501` 提供 |
| 概念 | 建议扩展模型：`concept_id, name, vendor_market`；成分 `concept_id, symbol, effective_date, observed_at`；指数行情另表或扩展查询 | `10007/10005` 同时保留归属市场和证券代码；过滤 `market=44` 的板块自身行。指数价格按点处理、成分仍遵守对应证券单位。目标版有 `ExtCollector` 时可复用 `ext_data` / PullScheduler 历史归档；外部 ZIP 是否开放此钩子待目标版验证 |

转换边界另行约定：

- **涨跌幅及昨收基准**：优先从已核实的同一口径涨跌额与基准价算小数，不把“3.3%”写成 `3.3`。用普通日和除权日对比 `PreClose` 与 `QuotePreClose(11)`，确定 TSP `prev_close` 用哪个；原始两值分别保留于测试证据。GXQuotes 既有概念映射示例 `PxChgPct=3297 → 3.297% → 0.03297`，不可无条件复用到 `10000` 或换手率/振幅；官方属性表、网关及 GX 映射存在须实测的比例差异。
- **成交量精度**：TSP 内置通达信适配对股转手采用 `floor(shares/100)`；正式 Provider 对零股成交、指数的不同回包口径与目标版消费者实测后决定是否复用取整，不能全资产盲除。抽样用 `amount / (volume_in_hands × 100)` 核查是否接近成交均价，考虑取整误差；GX 若出现除权数据量被调整的问题，以原始行情或确证的成交量验证，不默认复用 Qlib 出口修复。
- **空值和时间**：必填键坏了明确报错或标记缺行，可选字段缺失用 null。停牌、合法空集合、授权失败和截断分页分别处理。例：北京时间 `2026-11-27 09:31:00` 在 1m 表中保留墙钟；若为真实快照同一时刻，则输出 `1795743060000`，不能把抓取时间写成行情事件时间。
- **最小验收样例（合成，不是实际行情）**：原价 `10,250,000 → 10.25 元`、成交量 `12,300 股 → 123 手`、成交额 `1,260,750,000 → 126,075 元`；加测 `000001.SZ` 与 `000001.SH` 并存、午休无伪造 K 线、除权事件因子、整批缺一只、跨页重复、自身板块行和 null 成交额。开发后检查从设置页试拉到详情图、原生同步、复权和分钟回放的完整链路，不只测试转换函数。

核对依据：[TSP Provider 契约 v0.4.3](https://github.com/shy3130/tick-stock-panel/blob/v0.4.3/docs/plugin-development.md) · [TSP 维表落点](https://github.com/shy3130/tick-stock-panel/blob/v0.4.3/backend/app/services/instrument_sync.py#L25-L48) · [日 K 与因子规范化](https://github.com/shy3130/tick-stock-panel/blob/v0.4.3/backend/app/services/kline_sync.py) · [现有成交量适配](https://github.com/shy3130/tick-stock-panel/blob/v0.4.3/backend/app/plugins/tdxquant/provider.py) · [现有除权因子实现](https://github.com/shy3130/tick-stock-panel/blob/v0.4.3/backend/app/plugins/fuyao/provider.py#L815-L844) · [中焯 K/分时解析](https://github.com/seuzxh/GXQuotes/blob/master/tzt_api/_base.py) · [中焯快照属性表](https://github.com/seuzxh/GXQuotes/blob/master/tzt_api/quote_fields.py)

## 5. 与 TSP 现有落库方案对齐

1. **日 K**：使用现有日 K 同步和存储。仅接管所声明的行情来源，不更改原生调度及路径。
2. **按需分钟**：详情走现有读本地/请求单股的路径；单股实时取数函数本身不写盘。盘中监控按当前能力走订阅池或读取已启用的本地全量分钟，不因打开详情而开启全市场采集。
3. **盘后、手动历史分钟**：仍由 TSP 原有开关、同步范围和回补任务决定，沿用 `data/kline_minute/` 日期分区、原价基准和复权投影；流式同步支持取消和缺口续补。
4. **盘中全量分钟**：仍是 TSP 独立 `full_minute` 能力，由宿主控制开关、修复轮和增量轮。存在授权批量/推送入口且通过吞吐验收后，再声明该能力；`get_intraday_batch` 服务缺口修复，`get_intraday_latest` 服务增量。只有逐股接口就不将重复补拉包装为全市场实时增量；若允许仅修复轮，须在界面注明能力边界，并按 TSP 原有最低 60 秒调度下限与实测吞吐运行。6 秒是宿主配置默认间隔，不代表上游能在 6 秒完成。

规模推算：5,500 只 × 240 根约 132 万行/日。在 GXQuotes 默认 0.1 秒请求间隔的假设下，单标的接口扫描 5,500 次仅发起就约 9 分钟，未计网络和重试。该数不是供应商配额，说明全 A 实时快照与真正的全 A 分钟 K 要分别压测。未经授权确认不得提高频率。

## 6. 开发顺序与验收

| 阶段 | 交付与验收 |
| --- | --- |
| P0：协议与能力验证 | 在目标仓库锁定版本；授权环境抽样沪深北个股、核心指数、停牌和除权样本、概念跨页；确认授权、可留存范围、分页边界、复权规则和时间单位。记录批量上限、覆盖、p50/p95、限频和恢复；不开全量压力测试直到获得允许的配额 |
| P1：数据源与原界面 | 标的搜索、日 K、自选与个股分时走 GX；历史分钟同步和单股按需与原行为一致；跑过真实入口，不仅测适配器。覆盖异常单位、分页重复/空页、同代码不同市场、即时失败及数据过期 |
| P2：概念 | 概念列表、指数图和成分查得通；分页排除板块自身行且总数可对账；概念页样式和交互沿用 TSP。成分版次、覆盖率和行情所属时间可核验 |
| P3：全市场快照与原生全量分钟（按能力验收） | 快照验收沪深北实际覆盖与新鲜度；仅在具备足够吞吐和授权时接通 TSP 原有全量分钟模式。按冻结的预期活跃标的集合核对每个已完成分钟的实际覆盖、延迟、缺口及状态；测试一个锚点最新但部分标的缺失的情况，不能用分区最大时间或请求数冒充全市场覆盖 |

跨源回退是验收重点：**仅清除 `TICKFLOW_API_KEY` 不足以验证中焯独立运行**，TSP 可走免费客户端，维表失败也有回退路径。用干净数据目录，加出口限制或断言任何 TickFlow 调用即失败；分别覆盖正常 GX 响应、缺资产能力、异常响应和服务重启。股票、核心指数、概念、行情和回测从真实入口跑通；未纳入的数据集显示未配置或不可用。已有 TickFlow 历史数据不要无标签地并入新源，切换前备份数据目录，回滚保留原配置、策略、自选和数据。

## 7. 参考资料

- [TSP 架构](https://github.com/intfoo/tickflow-stock-panel#-架构) · [数据源契约](https://github.com/intfoo/tickflow-stock-panel/blob/main/docs/plugin-development.md) · [全量分钟设置](https://github.com/intfoo/tickflow-stock-panel/blob/main/docs/configuration.md#全量分钟-full_minute)
- [分钟单股及同步源码](https://github.com/intfoo/tickflow-stock-panel/blob/main/backend/app/services/kline_sync.py) · [分钟刷新源码](https://github.com/intfoo/tickflow-stock-panel/blob/main/backend/app/services/minute_refresh.py) · [TickFlow 客户端](https://github.com/intfoo/tickflow-stock-panel/blob/main/backend/app/tickflow/client.py) · [标的维表同步](https://github.com/intfoo/tickflow-stock-panel/blob/main/backend/app/services/instrument_sync.py)
- [Provider ZIP](https://github.com/intfoo/tickflow-stock-panel/blob/main/docs/external-data-source-packages.md) · [页面及后端扩展 ZIP](https://github.com/intfoo/tickflow-stock-panel/blob/main/docs/extension-packages.md)
- [中焯协议与字段表索引](https://github.com/seuzxh/GXQuotes/blob/master/docs/API/中焯官方文档/README.md) · [GXQuotes 已验证接口和口径](https://github.com/seuzxh/GXQuotes/blob/master/docs/API/接口功能清单.md)
