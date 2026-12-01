# 成交明细接口

TSP 的 `trade_detail` 能力通过 Provider `get_trade_details(symbol,count)` 调用 TZT Action 10003，读取属性 504 `DetailsOp`。该数据是当日 L1 聚合成交明细，不是 Level-2 逐笔成交。

## 证据与出处

- 【文档确认】Action 10003 的 `code`、`market`、`detailtypes`、`[detailtypes].count` 来自《通用业务接口文档_v197》“成交明细接口（单股票）——10003”。
- 【文档确认】属性 504 名称为 `DetailsOp`、含义为盘中明细；属性 25 为市场日期，属性 595 为当前行情时间，来自《行情3.0股票属性ID_v1.229》第 2 章。
- 【文档确认】记录类请求单次最多 1,500 条。
- 【实测确认】2026-11-30 已验证当日成交明细、索引起点和字段换算。
- 【离线验证】`backend/tests/test_gxquotes_provider.py` 覆盖请求上限、标准字段、过期场次、周末场次、身份和畸形记录拒绝。

## 请求格式

```http
GET {KLINE_API_BASE_URL}/reqxml?Action=10003&code=600519&market=1&detailtypes=504&504.count=-100&props=0|1|2|25|595&outtype=1
```

| 参数 | 值或规则 | 说明 |
| --- | --- | --- |
| `code` / `market` | 单只证券 | 该接口不是批量接口 |
| `detailtypes` | `504` | 当日盘中明细 `DetailsOp` |
| `504.count` | `-N` | 最近 N 条，`N` 为 1–1,500 |
| `props` | `0|1|2|25|595` | 身份、市场日期与行情时间 |

## 响应示例

```json
{
  "StockCode": ["600519"],
  "MarketSN": [1],
  "StockName": ["贵州茅台"],
  "MarketDate": [20261130],
  "HQDateTime": [20261130153059],
  "504.index_start": "4395",
  "504.maxcount": "4400",
  "DetailsOp": [[
    {
      "TimeH": 14,
      "TimeM": 56,
      "TimeS": 50,
      "Price": 1465010000,
      "Volume": 700,
      "Sign": 2,
      "TotalVolume": 4479557,
      "NumTrades": 7
    }
  ]]
}
```

`DetailsOp` 外层对应这一个证券，内层才是明细记录。`504.index_start` 与记录在列表中的偏移相加，形成稳定的 `sequence`。

## 标准输出与单位

```json
{
  "symbol": "600519.SH",
  "sequence": 4395,
  "timestamp": 1796021810000,
  "price": 1465.01,
  "volume_shares": 700,
  "cumulative_volume_shares": 4479557,
  "trade_count": 7,
  "sign": 2
}
```

| TZT 字段 | TSP 字段 | 处理 |
| --- | --- | --- |
| `MarketDate` + `TimeH/M/S` | `timestamp` | 组合为北京时间后转 Unix 毫秒 |
| `Price` | `price` | ÷ 1e6，元 |
| `Volume` | `volume_shares` | 保留原始股数，不转为手 |
| `TotalVolume` | `cumulative_volume_shares` | 保留原始累计股数 |
| `NumTrades` | `trade_count` | 该聚合记录包含的成交笔数 |
| `Sign` | `sign` | 保留供应商整数枚举，不自行猜测买卖方向 |

成交量在这里保留“股”，有意不同于快照和 K 线标准输出中的“手”。调用方不能混用单位。

## 校验与失败语义

- `count` 必须为整数 1–1,500，布尔值也不接受；
- 响应证券必须与请求完全一致；
- `MarketDate` 必须与 `HQDateTime` 的日期一致，并匹配 Provider 预期的当前交易所场次；工作日拒绝旧日或未来场次，周末只接受上一个周五；
- `DetailsOp` 必须为单证券的二维列表；合法空列表返回空结果；
- `504.index_start` 必须是非负整数；
- 时间分量必须构成合法时刻，价格必须大于 0，量与成交笔数不得为负；
- 畸形响应整次失败，不返回部分明细。

官方属性 506 才是 `L2Details`。当前 Provider 未请求该属性，因此不能把本能力描述为逐笔成交，也不能据此还原委托队列。
