# 分钟 K 接口

TSP 的 `minute` 能力通过 Provider `get_minute` / `iter_minute` 调用 TZT Action 10002。1、5、15、30、60 分钟共用一套解析与向前分页逻辑。

## 证据与出处

- 【文档确认】Action 10002、`[klinetype].locator`、`[klinetype].count` 和 `cqtype` 来自《通用业务接口文档_v197》“K线接口（单股票）——10002”与“参数格式说明”。
- 【文档确认】分钟属性映射来自《行情3.0股票属性ID_v1.229》第 2 章。
- 【文档确认】记录类单次最多 1,500 条；负 `count` 表示从 locator 向前取。
- 【实测确认】2026-11-30 已验证 1/5/15/30 分钟；2026-12-01 已验证 60 分钟的分段异常和 `-1000 + locator` 兼容方案。
- 【离线验证】`backend/tests/test_gxquotes_provider.py` 覆盖五种频率、locator 前进、范围覆盖、页边界去重和异常 OHLC 拒绝。

## 频率映射

| Provider `freq` | `klinetype` / 属性 ID | 响应键 | 当日 A 股理论根数 |
| --- | ---: | --- | ---: |
| `1m` | 501 | `Min1KLine` | 240 |
| `5m` | 502 | `Min5KLine` | 48 |
| `15m` | 565 | `Min15KLine` | 16 |
| `30m` | 566 | `Min30KLine` | 8 |
| `60m` | 567 | `Min60KLine` | 4 |

理论根数用于完整交易日检查，不代表停牌、未成交或仍在形成中的交易日必须返回这些数量。

## 首屏请求

以 60 分钟为例：

```http
GET {KLINE_API_BASE_URL}/reqxml?Action=10002&code=600519&market=1&klinetype=567&cqtype=0&props=0|1|2|3|4|191|190|519|1500&567.count=-1000&outtype=1&rights=0
```

所有分钟周期都固定以 `-1000` 请求最新首屏。1000 是当前插件的兼容页长，不是官方最大记录数；官方记录上限仍是 1500。

## 带 locator 的响应与下一页

```json
{
  "StockCode": ["600519"],
  "MarketSN": [1],
  "Min60KLine": [[
    {
      "Time": 20261130150000,
      "OpenPrice": 1460000000,
      "HighPrice": 1472000000,
      "LowPrice": 1458000000,
      "ClosePrice": 1465500000,
      "PeriodVolume": 4479557,
      "PeriodTurnover": 655120000000
    }
  ]],
  "567.locator": [["<opaque-start-locator>", "<opaque-end-locator>"]]
}
```

下一页只透传服务端给出的起始 locator：

```http
GET {KLINE_API_BASE_URL}/reqxml?Action=10002&code=600519&market=1&klinetype=567&cqtype=0&props=0|1|2|3|4|191|190|519|1500&567.count=-1000&567.locator=<opaque-start-locator>&outtype=1&rights=0
```

后续页保留首屏的 `props`、`rights=0` 及其余请求参数，只追加服务端返回的 locator。locator 是不透明令牌，调用方不能自行计算、解码或跨证券复用；HTTP 客户端负责 URL 编码。

## 分页流程

```mermaid
flowchart TD
    A["请求最新 1000 根"] --> B["校验证券身份与 K 线结构"]
    B --> C["按请求时间范围裁剪并输出"]
    C --> D{"最早时间已覆盖目标？"}
    D -->|是| E["完成"]
    D -->|否| F["读取并记录起始 locator"]
    F --> G{"locator 重复或时间未向前？"}
    G -->|是| H["整轮失败"]
    G -->|否| I["请求更早一页"]
    I --> B
```

页边界可能重复一根，Provider 按 `(symbol, datetime)` 去重。后续页只保留严格早于上一页最早时间的记录。

## 字段解析

分钟 K 与[日 K](daily-kline.md#字段映射)使用相同 OHLCV/金额换算，区别是 `Time` 保留为北京时间 naive `datetime`：

```json
{
  "symbol": "600519.SH",
  "datetime": "2026-11-30T15:00:00",
  "open": 1460.0,
  "high": 1472.0,
  "low": 1458.0,
  "close": 1465.5,
  "volume": 44795.57,
  "amount": 65512000.0
}
```

## 覆盖与失败语义

显式传入起止时间时，成功必须证明覆盖目标起点。以下情况明确失败：

- 首屏数据完全早于请求区间；
- 页间最早时间没有向前推进；
- locator 缺失、结构错误、为空或重复；
- 256 页后仍未覆盖目标；
- 没有有效上市日期证据时，返回历史在请求起点之后停止；
- 响应证券身份、K 线字段或单位值异常。

若属性 1500 `ListDate` 返回有效 `YYYYMMDD`，覆盖目标可调整至该证券上市后的第一根周期；【实测确认】600519 样本曾返回空字符串，因此不能假定所有证券都有上市日期。

## 60 分钟网关差异

【文档存疑】官方允许 K 线记录请求最大 1,500 条，但当前网关对 600519 的 60 分钟属性 567 出现分段行为：

- `567.count=-1092` 返回包含最新数据的 1,092 根；
- 从 `-1093` 起只返回跨段溢出的旧数据；
- `-1500` 只得到 408 根旧数据，不能证明“最近 1,500 根”为空；
- `-1000` 首屏保持在最新段，透传 locator 可继续取得更早数据。

【实测确认】2026-12-01 采用 `-1000 + locator` 得到 1,848 根不重复 60 分钟数据，覆盖 2025-01-02 10:30 至 2026-11-30 15:00。1,092 是该证券、该网关、该时点的观测值，不是协议常量。

## 存储边界

Provider 输出原价分钟帧，宿主负责按资产类型和交易日写 Parquet、维护 `.raw_basis` 价格基准标记并刷新 DuckDB 视图。启用旧分钟库前必须先完成宿主原价迁移，不能直接把原始价写入已有前复权分区。
