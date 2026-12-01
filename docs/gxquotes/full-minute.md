# 批量分钟接口

TSP 的 `full_minute` 能力通过 Provider `get_intraday_batch` 和 `get_intraday_latest` 调用 TZT Action 10000，在一个批量请求中读取属性 501 `Min1KLine`。它用于取得当日分钟帧或最近窗口，与[单证券历史分钟接口](minute-kline.md)的职责不同。

## 证据与出处

- 【文档确认】Action 10000 的多证券请求格式来自《通用业务接口文档_v197》“基础数据接口（多股票）——10000”。
- 【文档确认】属性 501 为 `Min1KLine`，来自《行情3.0股票属性ID_v1.229》第 2 章。
- 【文档确认】`[propID].count` 可控制记录属性数量，记录类请求单次最多 1,500 条。
- 【实测确认】2026-11-30/12-01 已验证多证券当日 1 分钟 K 与项目解析。
- 【离线验证】`backend/tests/test_gxquotes_provider.py` 覆盖批量形状、当日过滤、活跃证券缺失失败以及停牌/无成交空列表。

## 请求格式

```http
GET {KLINE_API_BASE_URL}/reqxml?Action=10000&codes=600519|1,000001|0&routemarkets=0,1&count=2&props=0|1|2|12|30|34|595|501&cqtype=0&501.count=-300&outtype=1
```

| 参数 | 值或规则 | 说明 |
| --- | --- | --- |
| `codes` | `代码|市场`，逗号分隔 | 每批最多 100 只 |
| `count` | 本批证券数 | 不是每只证券的 K 线条数 |
| `props` | `0|1|2|12|30|34|595|501` | 身份、交易状态、时间和 1 分钟 K |
| `cqtype` | `0` | 原价，不复权 |
| `501.count` | `-N` | 每只证券取最近 N 根，`N` 为 1–1,500 |

`get_intraday_latest(symbols=None,count=3)` 未指定证券时使用完整股票目录；指定证券时只取该集合。`get_intraday_batch` 是同一底层批量方法，默认 `count=300`。因此“全市场”是 Provider 枚举目录后分批实现的，不是网关隐式返回所有证券。

## 响应示例

```json
{
  "StockCode": ["600519", "000001"],
  "MarketSN": [1, 0],
  "Volume": [4479557, 9234100],
  "NowTrdPhase": [20, 20],
  "SuspFlag": [1, 1],
  "HQDateTime": [20261130145650, 20261130145651],
  "Min1KLine": [
    [{
      "Time": 20261130145600,
      "OpenPrice": 1465000000,
      "HighPrice": 1466000000,
      "LowPrice": 1464500000,
      "ClosePrice": 1465500000,
      "PeriodVolume": 10000,
      "PeriodTurnover": 146550000000
    }],
    [{
      "Time": 20261130145600,
      "OpenPrice": 11200000,
      "HighPrice": 11230000,
      "LowPrice": 11190000,
      "ClosePrice": 11220000,
      "PeriodVolume": 50000,
      "PeriodTurnover": 560500000
    }]
  ]
}
```

`Min1KLine` 外层与证券数组同序，内层才是该证券的多根 K 线。Provider 只保留北京时间“今天”的记录，避免上一交易日最后几根混入当日分钟帧。

## 字段映射

| TZT 字段 | TSP 字段 | 换算 |
| --- | --- | --- |
| `Time` | `datetime` | 按北京时间解释，保留无时区墙上时间 |
| `OpenPrice/HighPrice/LowPrice/ClosePrice` | `open/high/low/close` | ÷ 1e6，元 |
| `PeriodVolume` | `volume` | ÷ 100，手 |
| `PeriodTurnover` | `amount` | ÷ 1e4，元；缺失时为空 |

输出按 `symbol,datetime` 去重并升序排列：

```json
{
  "symbol": "600519.SH",
  "datetime": "2026-11-30T14:56:00",
  "open": 1465.0,
  "high": 1466.0,
  "low": 1464.5,
  "close": 1465.5,
  "volume": 100.0,
  "amount": 14655000.0
}
```

## 与历史分钟 K 的区别

| 场景 | 入口 | 请求形态 | 用途 |
| --- | --- | --- | --- |
| 当日全市场分钟刷新 | `get_intraday_latest` | Action 10000，多证券批量 | 生成/修复当日分钟帧 |
| 指定证券当日窗口 | `get_intraday_batch` | Action 10000，多证券批量 | 小范围补拉和能力测试 |
| 跨日历史区间 | `get_minute` / `iter_minute` | Action 10002，逐证券游标分页 | 写入历史 Parquet 与查询 |

## 校验与失败语义

- 请求 `count` 必须为 1–1,500；
- 返回证券集合必须与请求完全一致，`Min1KLine` 外层长度必须与证券数一致；
- 只接受结构完整、单位可换算、价格和量非负的 K 线；
- 活跃证券缺少今日分钟数据时整批失败；
- 停牌、行情时间仍在历史日期、或明确无成交的证券允许当日列表为空；
- 空列表不会伪造 0 价 K 线，也不会把昨日 K 线标成今日数据。
