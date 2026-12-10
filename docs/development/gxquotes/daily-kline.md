# 日 K 接口

TSP 的 `daily` 能力通过 Provider `get_daily` / `iter_daily` 调用 TZT Action 10002，属性 500 `DayKLine`。插件只请求原始价，复权由宿主结合独立除权因子处理。

## 证据与出处

- 【文档确认】Action 10002、`klinetype`、`cqtype`、`begindate`、`enddate`、`[klinetype].count` 来自《通用业务接口文档_v197》“K线接口（单股票）——10002”与“参数格式说明”。
- 【文档确认】属性 500 名称为 `DayKLine`，来自《行情3.0股票属性ID_v1.229》第 2 章。
- 【文档确认】K 线等记录类请求单次最多 1,500 条，来自《通用业务接口文档_v197》参数格式说明 PS。
- 【实测确认】2026-11-30/12-01 已验证股票、ETF、普通指数的原价日 K 请求与项目解析。
- 【离线验证】`backend/tests/test_gxquotes_provider.py` 覆盖原价参数、日期分段、单位换算、身份核验和异常 OHLC 拒绝。

## 日期范围请求

```http
GET {KLINE_API_BASE_URL}/reqxml?Action=10002&code=600519&market=1&klinetype=500&cqtype=0&props=0|1|2|3|4|191|190|519|1500&begindate=20261127&enddate=20261130&outtype=1&rights=0
```

| 参数 | 值或规则 | 说明 |
| --- | --- | --- |
| `Action` | `10002` | 单证券 K 线接口 |
| `code` | 六位代码 | 例如 `600519` |
| `market` | `0/1/103` | 深/沪/北市场序号 |
| `klinetype` | `500` | `DayKLine` |
| `cqtype` | `0` | 不复权 |
| `begindate` | `YYYYMMDD` | 起始日期，含边界 |
| `enddate` | `YYYYMMDD` | 结束日期，含边界 |
| `props` | 身份与辅助属性 | 用于核验证券身份和可选上市日期 |
| `outtype` | `1` | JSON 输出 |

插件把显式日期范围按最多 365 个自然日分段，逐段请求并在本地再次裁剪 `[begindate,enddate]`。这是项目的有界同步策略，不是官方声称每页固定返回 365 根。

未提供起始日期时，插件使用 `500.count=-1500` 获取有界的最近历史；该模式不能证明更早历史已经覆盖。

## 响应示例

```json
{
  "StockCode": ["600519"],
  "MarketSN": [1],
  "DayKLine": [[
    {
      "Time": 20261130000000,
      "OpenPrice": 1460000000,
      "HighPrice": 1472000000,
      "LowPrice": 1458000000,
      "ClosePrice": 1465500000,
      "PeriodVolume": 4479557,
      "PeriodTurnover": 655120000000
    }
  ]]
}
```

Action 10002 是单证券接口，但列表属性仍按证券返回一层数组，因此 `DayKLine` 必须是“一个证券块，块内多根 K 线”。响应证券身份必须与请求完全一致。

## 字段映射

| TZT 字段 | 原始单位 | TSP 字段 | 换算 |
| --- | --- | --- | --- |
| `Time` | `YYYYMMDDhhmmss` | `date` | 取北京时间日期 |
| `OpenPrice` | 价格 × 1,000,000 | `open` | ÷ 1e6，元 |
| `HighPrice` | 价格 × 1,000,000 | `high` | ÷ 1e6，元 |
| `LowPrice` | 价格 × 1,000,000 | `low` | ÷ 1e6，元 |
| `ClosePrice` | 价格 × 1,000,000 | `close` | ÷ 1e6，元 |
| `PeriodVolume` | 股 | `volume` | ÷ 100，手 |
| `PeriodTurnover` | 金额 × 10,000 | `amount` | ÷ 1e4，元 |

价格、金额和量的放大倍数依据《行情3.0股票属性ID_v1.229》第 1.2 节值类型表。换算只在 Provider 边界执行一次。

## 标准输出示例

```json
{
  "symbol": "600519.SH",
  "date": "2026-11-30",
  "open": 1460.0,
  "high": 1472.0,
  "low": 1458.0,
  "close": 1465.5,
  "volume": 44795.57,
  "amount": 65512000.0
}
```

## 校验与失败语义

- 拒绝反向日期范围；
- `asset_type` 只允许 `stock/etf/index`，每个请求证券必须存在于对应 Action 10006 目录；不能把 ETF 以股票类型写入股票分区；
- 响应代码或市场与请求不一致时整页失败；
- `DayKLine` 缺失、外层证券块不是 1 个或记录不是对象时失败；
- 开高低收缺失、非有限或为负时失败，不用 0 补齐；
- 量为负、金额为负时失败；金额允许缺失并保留为空；
- 同一证券同一日期重复时保留最后一条，再按日期升序输出；
- 单个 365 日窗口意外返回超过 365 行时失败。

普通指数日 K 的个别记录可能出现开盘价或收盘价超出供应商给出的最高价—最低价范围。GXQuotes Provider 对此仅在非严格指数日 K 同步中逐条拒绝，不改写价格，也不中断其他有效指数记录。日志包含证券代码、日期和开高低收；盘后管道把跳过数量和首条标的记为指数部分失败，并继续运行 ETF 阶段。缺失的指数记录须待上游更正或通过可信来源补齐。股票、ETF、分钟 K 和严格研究采集仍直接拒绝此类异常；高低价倒置及其他字段无效也不能按该例外跳过。

宿主按 `asset_type` 分别写入股票、ETF、指数 Parquet。盘后股票池会排除已登记的 ETF 与指数，自选中的 ETF 由 ETF 阶段处理。Provider 不直接创建文件或 DuckDB 视图。

## 复权边界

【实测确认】同一根分钟 K 在 `cqtype=0` 与 `cqtype=2` 下价格不同，证明网关复权参数有效；当前插件仍固定 `cqtype=0`。GXQuotes 的累计后复权比值不能直接冒充 TSP 的单事件除权因子，因此插件不声明 `adj_factor` 能力。
