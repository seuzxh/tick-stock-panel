# 工作台存储目录、表结构与写入语义

基线：`be14337e`。本页描述源码读写契约；[机器可读样例](examples/storage-inspection.json) 中的 Schema 为合成数据运行结果，不是对用户生产数据目录的扫描。

## 1. 数据根目录与物理布局

`<DATA_DIR>` 来自 `settings.data_dir`，可由环境变量 `DATA_DIR` 设置。源码部署默认项目数据目录，桌面与 Docker 的默认位置由平台决定。数据根目录不可直接假设等于工作目录。证据：[目录解析](../../../backend/app/config.py#L96)、[DataStore 创建目录](../../../backend/app/tickflow/repository.py#L120)。

```text
<DATA_DIR>/
├── kline_daily/date=YYYY-MM-DD/part.parquet
├── kline_daily_enriched/date=YYYY-MM-DD/part.parquet
├── kline_index_daily/date=YYYY-MM-DD/part.parquet
├── kline_index_enriched/date=YYYY-MM-DD/part.parquet
├── kline_etf_daily/date=YYYY-MM-DD/part.parquet
├── kline_etf_enriched/date=YYYY-MM-DD/part.parquet
├── kline_minute/date=YYYY-MM-DD/part.parquet
├── kline_etf_minute/date=YYYY-MM-DD/part.parquet
├── adj_factor/all.parquet
├── adj_factor_etf/all.parquet
├── instruments/instruments.parquet
├── instruments_index/instruments_index.parquet
├── instruments_etf/instruments_etf.parquet
├── financials/{metrics,income,balance_sheet,cash_flow,shares}/part.parquet
├── depth5/date=YYYY-MM-DD/part.parquet
├── instruments_ext/**/*.parquet                 # 旧扩展路径，结构可变
├── kline_ext/**/*.parquet                       # 旧扩展路径，结构可变
├── ext_data/<id>/config.json
├── ext_data/<id>/part.parquet                   # snapshot 模式
├── ext_data/<id>/timeseries/date=YYYY-MM-DD/part.parquet
├── .matrix_generation_stock.json               # 版本/发布状态，非行情表
├── .matrix_generation_etf.json
├── .daily_sync_staging/<run>/month=YYYY-MM/part-00000000.parquet
├── .staging/enriched_rebuild/<run>/             # 重建期间的私有暂存
└── pools/、backtest_results/、screener_results/、ai_cache/、user_data/ 等
```

上图记录路径模式，不表示每个部署都有全部文件。`instruments_ext/kline_ext` 是兼容路径，不能与新 `ext_data/<id>` 混写。标准工作台没有独立的 `kline_index_minute` 存储目录和对应基础视图；指数分钟存在另外的按需服务路径，不能从股票分钟 Schema 推导出一个不存在的表。

证据：[启动目录和视图](../../../backend/app/tickflow/repository.py#L128)、[维表文件](../../../backend/app/tickflow/repository.py#L2622)、[分钟分区](../../../backend/app/services/kline_sync.py#L794)、[扩展写入](../../../backend/app/services/ext_data.py#L884)、[版本文件](../../../backend/app/enriched_generation.py)。

暂存目录不在正式视图的 glob 范围内。流式日线先写私有月度暂存，完整取数后合并正式日期分区，再清理暂存；enriched 重建也有独立暂存。证据：[日线 staging](../../../backend/app/services/kline_sync.py#L458)、[enriched staging](../../../backend/app/indicators/pipeline.py#L1389)。

## 2. 必须区分的三类 Schema

1. **规范化输出**：服务／Provider 对返回帧的裁剪和类型转换。
2. **磁盘实际 Schema**：写入帧中实际存在的字段与类型；多个写入路径并非全部强制统一类型或补齐缺列。
3. **读取契约**：`app/parquet.py` 指定 Polars 日线和 enriched 扫描 Schema；DuckDB 基础视图采用 `SELECT *` 和按列名合并，输出依赖实际文件。

因此，`schemas.py` 的声明列、Polars 扫描 Schema、Parquet 文件和 DuckDB `DESCRIBE` 不一定相同。尤其历史日线经 `_normalize_daily` 只保留 8 列；实时写入可额外有 `quote_ts`；读取兼容层可以补缺列为 null。

证据：[日线读取 Schema](../../../backend/app/parquet.py#L8)、[缺列/多列兼容](../../../backend/app/parquet.py#L40)、[历史规范化](../../../backend/app/services/kline_sync.py#L89)、[实时转换](../../../backend/app/services/quote_service.py#L1216)。

## 3. 原始日线：股票／指数／ETF

对应目录：`kline_daily`、`kline_index_daily`、`kline_etf_daily`。逻辑键为 `(symbol, date)`，资产由目录区分；不存在数据库主键约束。

| 字段 | Polars 读取类型 → DuckDB 常见类型 | 含义／单位 | 缺失与转换 |
| --- | --- | --- | --- |
| symbol | String → VARCHAR | 带市场后缀的证券代码 | 核心键；部分规范化入口可用 default_symbol 补充 |
| date | Date → DATE | 北京交易日期 | 历史日期转换；实时使用北京当日 |
| open | Float64 → DOUBLE | 原始开盘价，元 | 历史 strict=False 转换；停牌过滤依赖此列 |
| high | Float64 → DOUBLE | 原始最高价，元 | 同上 |
| low | Float64 → DOUBLE | 原始最低价，元 | 同上 |
| close | Float64 → DOUBLE | 原始收盘／最新价，元 | 实时由 last_price 映射 |
| volume | Float64 → DOUBLE | 成交量，手 | 类型转换不会自动完成股→手换算 |
| amount | Float64 → DOUBLE | 成交额，元 | 可缺；不能伪造为有效零值 |
| quote_ts | Int64 → BIGINT | 行情时间戳，Unix 毫秒 | 历史 8 列路径不保留；实时由 timestamp 转换；读取可补 null |

以上无 SQL `NOT NULL` 或默认值约束；规范化不等于对所有关键字段完成了非空校验。实际写入如输入为整型，部分实时路径可能保留整型，不能承诺每个磁盘文件必然是 DOUBLE。

样例（合成）：`600000.SH, 2026-11-26, 9.8, 10.2, 9.7, 10.0, 100.0, 100000.0`。包含源字段别名的输入及标准化输出见 [JSON 的 inputs.daily / normalized_daily](examples/storage-inspection.json)。

## 4. enriched：磁盘与内存分离

目录：`kline_daily_enriched`、`kline_index_enriched`、`kline_etf_enriched`。逻辑键仍为 `(symbol, date)`。

| 字段 | Polars 读取类型 → DuckDB 类型 | 语义 |
| --- | --- | --- |
| symbol / date | String / Date → VARCHAR / DATE | 证券与交易日 |
| open / high / low / close | Float64 → DOUBLE | 股票、ETF 可经前复权；指数无对应因子时保留价格 |
| volume / amount | Float64 → DOUBLE | 手／元；价格复权不改变这两列 |
| raw_close / raw_high / raw_low | Float64 → DOUBLE | 不复权价格，元；没有持久化 raw_open 列 |
| turnover_rate | Float64 → DOUBLE | 换手率，百分数值；2 表示 2%，缺股本可为 null |
| consecutive_limit_ups | UInt32 → UINTEGER | 连续涨停递推状态 |
| consecutive_limit_downs | UInt32 → UINTEGER | 连续跌停递推状态 |
| quote_ts | Int64 → BIGINT | 原始行情时间戳，毫秒，可缺／null |

`ENRICHED_STORAGE_COLS` 当前实际为 **15 列**；附近“14 列”注释未同步更新。写入函数只选择输入中存在的列，不统一强制补齐；所以合成历史样例实际落盘 14 列，缺 `quote_ts`，并非验证失败。

MA、EMA、MACD、RSI、信号、名称、股本和扩展计算列主要在运行时计算或关联。`kline_enriched` DuckDB 视图不会自动执行指标计算；新写入的精简分区通常没有 `ma5`。旧版文件若曾保留额外列，DuckDB 的按名合并仍可能展示它们，不能据此推导当前写入契约。

证据：[15 列列表](../../../backend/app/indicators/pipeline.py#L113)、[读取 Schema](../../../backend/app/parquet.py#L20)、[只选现有列](../../../backend/app/indicators/pipeline.py#L1093)、[实时缓存与磁盘分离](../../../backend/app/tickflow/repository.py#L2923)。

## 5. 分钟 K

目录：`kline_minute`、`kline_etf_minute`。逻辑键 `(symbol, datetime)`；目录日期从北京墙钟 datetime 提取。

| 字段 | 规范化类型 → DuckDB 类型 | 语义 |
| --- | --- | --- |
| symbol | 输入通常 String → VARCHAR | 证券代码；可由 default_symbol 补充 |
| datetime | Datetime(us, 无时区) → TIMESTAMP | 北京墙钟，例 `2026-11-27 09:30:00` |
| open/high/low/close | Float64 → DOUBLE | 原价，元 |
| volume | Float64 → DOUBLE | 手 |
| amount | Float64 → DOUBLE | 元，可 null；样例缺成交额，不补造 |

毫秒 `timestamp` 路径先按 UTC epoch 解析，再转换到 Asia/Shanghai 并去掉时区。最终保留 8 个候选列，不保留 source、asset_type、freq。datetime 和 symbol 为空的行在落盘前丢弃。旧 naive 时间还存在按时段识别 UTC 偏移的兼容逻辑；新适配应显式转换，不依赖兼容猜测。

**视图额外列**：文件本身没有 `date` 列，但 DuckDB 1.5.3 默认 Hive 分区识别使基础分钟视图增加 `date:DATE`；`kline_minute_all` 显式投影又去掉该列。见[视图结构](views.md)。

证据：[分钟规范化](../../../backend/app/data_providers/minute_normalizer.py#L104)、[写入过滤与合并](../../../backend/app/services/kline_sync.py#L794)。

## 6. 除权因子

目录：股票 `adj_factor/all.parquet`，ETF `adj_factor_etf/all.parquet`。逻辑键 `(symbol, trade_date)`。

| 字段 | 类型 | 语义／缺失处理 |
| --- | --- | --- |
| symbol | 通常 String | 证券代码，规范化后核心键不允许 null |
| trade_date | Date | 除权事件北京日期；数值输入按毫秒 epoch 转北京日期 |
| ex_factor | Float64 | 单次事件 pre/post 比值，不是累计因子；核心列不允许 null |
| dividend | Float64 | 分红明细，源缺失补 null；金额口径需核对 Provider |
| bonus | Float64 | 送转明细，源缺失补 null；比率口径需核对 Provider |
| allot | Float64 | 配股明细，源缺失补 null |
| allot_price | Float64 | 配股价格明细，源缺失补 null |
| prev_close | Float64 | 事件前收盘价明细，源缺失补 null |

规范化可只返回前三列；`_align_adj_factor_frame` 补足五个 Float64 明细列。合并按键保留后写值、按代码和日期排序。新键或 ex_factor 差异大于 `1e-9` 才计入价格相关变化；只补明细不触发该变化判定。首次新建文件没有独立 unique，调用方仍须提供无重复事件。

证据：[明细列与标准化](../../../backend/app/services/kline_sync.py#L580)、[对齐及合并](../../../backend/app/services/kline_sync.py#L635)。

## 7. 证券维表

股票文件由 `_flatten_instruments` 生成如下 12 个字段，再追加 `as_of`。除 as_of 外大多由输入推断类型，并不是一张强制类型的 SQL 表。

| 字段 | 合成样例实际类型 | 含义／处理 |
| --- | --- | --- |
| symbol/name/code/exchange | String | 标准代码、名称、裸代码、交易所 |
| region/type | String | 地区、证券类型 |
| listing_date | String（样例） | 上市日期；类型由源决定，消费方转换 |
| total_shares/float_shares | Int64（样例） | 总股本／流通股本，股；可缺／null |
| tick_size | Float64（样例） | 最小报价变动，元 |
| limit_up/limit_down | Float64（样例） | 当前涨跌停价格，元；非权威来源可置 null |
| as_of | Date | 本轮维表同步日期 |

缺失的名称、上市日期、股本、tick_size 可按 symbol 回落现有维表；涨跌停价不继承旧日值。股票维表写入未统一去重，不能标成已强制唯一。

指数和 ETF 标准生成路径输出 `symbol/name/code/asset_type`（String）；保存按 symbol 去重保留最后值、排序。保存方法不裁剪全部额外字段，因此自定义路径仍可能多列。统一 instruments 视图对指数/ETF 强制 `exchange=NULL`，不会自动从 symbol 还原交易所。

证据：[股票 flatten 和保存](../../../backend/app/services/instrument_sync.py#L26)、[历史字段补全](../../../backend/app/services/instrument_sync.py#L119)、[指数/ETF 构造](../../../backend/app/services/index_sync.py#L29)、[保存方法](../../../backend/app/tickflow/repository.py#L2622)。

## 8. 财务与历史股本

五个文件：`financials/{metrics,income,balance_sheet,cash_flow,shares}/part.parquet`。**不存在一份覆盖所有供应商数值字段的固定 DDL**：`_fetch_table` 接受源 DataFrame 或记录，最低检查非空且含 symbol，然后原样保存；类型随源输入变化。

| 字段／类别 | 当前消费契约 |
| --- | --- |
| symbol | 证券关联键 |
| period_end | 报告期末；历史合并要求存在，逻辑键的一部分 |
| announce_date | 公告日期；存在时控制同报告期逐列最新非空值的优先级 |
| 数值列 | metrics / income / balance_sheet / cash_flow 的列由源决定，不统一强制单位和类型 |
| shares.float_shares | 历史流通股本消费需要；读取时转换 Float64、过滤非正值 |

历史合并以 `(symbol, period_end)` 分组，每列独立取按公告日排序后的最后非空值。新数据缺某列时保留旧值；无公告日按输入顺序，公告日 null 排最前。最后对合并后的整文件做原子替换。首次无历史或缺少期末键时可能直接保存源帧，不能声称所有文件一定已去重。

报告期不是数据可用日期。当前股本消费在公告日期缺失时回落 period_end，这是已有兼容行为，需要在研究中单独评估；不应把这个回落包装成严格的防未来数据保证。

合成数据分别放入 `roe/revenue/total_assets/operating_cash_flow/float_shares` 以演示可变列；这些字段的样例类型和数值**不代表所有财务 Provider 的完整标准字段或统一单位**。

证据：[动态输入](../../../backend/app/services/financial_sync.py#L64)、[写入及历史合并](../../../backend/app/services/financial_sync.py#L141)、[按公告日解析股本](../../../backend/app/share_capital.py#L29)。

## 9. 五档旁路存储 depth5

这里保存封单判断结果，不是完整五档逐笔归档。每个日期一个文件，symbol 为当日逻辑键。

| 字段 | 显式 Polars 类型 → DuckDB | 含义 |
| --- | --- | --- |
| symbol | String → VARCHAR | 证券代码 |
| sealed_up/sealed_down | Boolean → BOOLEAN | 封涨停／封跌停判断，可 null |
| ask1_vol/bid1_vol | Int64 → BIGINT | 卖一／买一数量，手，可 null |
| status | String → VARCHAR | 当前生成路径为 limit_up / limit_down |
| fetched_at | Float64 → DOUBLE | fetched_ts 的持久化值，Unix 秒 |

目录提供 date；DuckDB Hive 识别使视图多出 date 列。盘后定版从字典快照构建帧，临时文件后原子替换。证据：[缓存记录](../../../backend/app/services/depth_service.py#L279)、[显式 Schema 与保存](../../../backend/app/services/depth_service.py#L368)。

## 10. 扩展数据

- 旧 `instruments_ext/kline_ext` 仅保留兼容读取，字段由实际文件决定。
- 新表使用 `ext_data/<id>/config.json` 定义 `mode/fields` 等；字段类型映射为 string→String、int→Int64、float→Float64、bool→Boolean。
- snapshot 写到根部 part.parquet；timeseries 写到日期分区；时间字段由配置决定，可选自动注入拉取时刻。
- **实际 snapshot 写入也合并已有记录**：有 symbol 时按 symbol 去重后写优先，无 symbol 时取第一列作键；配置时间列时加进键。不能只依据函数注释称它是全量替换所有标的。
- 已有和新帧按名合并；非空且非数值兼容的类型冲突会抛错，保留原文件。时序表按代码／时间排序。

证据：[配置模型](../../../backend/app/services/ext_data_schema.py#L9)、[类型映射](../../../backend/app/services/ext_data.py#L632)、[实际合并语义](../../../backend/app/services/ext_data.py#L884)。动态 Schema 样例仅用于展示，不能反推每个用户扩展表的字段。

## 11. 写入语义与去重遗漏核对

| 路径 | 写入与去重 | 影响范围 |
| --- | --- | --- |
| append 日线/enriched | 按 date 分区；已有文件时 concat、按 symbol/date keep last、排序 | 首次空文件路径仅排序，不去重；合成验证首次重复输入仍为 2 行 |
| 流式日线暂存提交 | staging 合并后先 unique，再调用 append_daily | 此调用路径补了首次去重，不能把底层 append 的限制泛化为所有同步都会产生重复 |
| 实时 flush 日线 | 排序后覆盖当日文件 | 不保证补保留未出现在快照中的证券；不主动 unique |
| 实时 merge 日线/enriched | 触及日期合并 | 用于部分标的补充；enriched 同步内存缓存 |
| 普通分钟写入 | 已有文件时只对触及标的按 symbol/datetime 去重 | 后写值覆盖旧分钟；新文件路径未统一 unique |
| missing_only 分钟 | incoming 先去重，再反连接已有键 | 保留旧分钟，只补缺失 |
| 因子 | 已有文件按 symbol/trade_date 合并去重 | 首次创建仍依赖调用方去重 |
| 股票维表 | 整文件替换并补齐静态缺字段 | 不统一去重 |
| 指数/ETF 维表 | 按 symbol keep last，整文件替换 | 可保留输入额外列 |
| 财务历史 | 按 symbol/period_end 逐列非空合并 | 不是按单行整体取最后一条 |
| 新扩展表 | 配置类型后按逻辑键合并 | snapshot 也可能保留未触及证券 |

原子文件替换不等于跨全部表的事务；股票/ETF enriched 使用额外发布状态和 generation，指数与普通原始文件不能自动视为有相同保障。文件写入、视图注册、Polars 缓存刷新也不是一个统一动作。

证据：[分区写入](../../../backend/app/tickflow/repository.py#L2711)、[发布/替换](../../../backend/app/tickflow/repository.py#L2778)、[分钟路径](../../../backend/app/services/kline_sync.py#L794)。
