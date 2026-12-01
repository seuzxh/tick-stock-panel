# 实时快照接口

TSP 的 `realtime` 能力通过 Provider `get_realtime`、`get_realtime_symbols` 和 `get_realtime_indices` 调用 TZT Action 10000。GXQuotes 网关是 HTTP 拉取接口，不会主动向 TSP 推送行情；TSP 再把完成校验的新快照发布到内存缓存，并通过 SSE 通知页面。

## 证据与出处

- 【文档确认】Action 10000 的 `codes`、`routemarkets`、`props` 和 `count` 来自《通用业务接口文档_v197》“基础数据接口（多股票）——10000”。
- 【文档确认】快照属性名称和单位来自《行情3.0股票属性ID_v1.229》第 1.2 节和第 2 章。
- 【文档确认】多证券接口默认上限为 100 只；当前 Provider 也把 `batch_size` 限制为 1–100。
- 【实测确认】2026-11-30/12-01 已验证沪、深、北股票快照、交易所时间与字段换算。
- 【离线验证】`backend/tests/test_gxquotes_provider.py` 覆盖固定列表批次、缺证券、缺行情时间、停牌哨兵和补拉失败保留旧值。

## 请求格式

```http
GET {KLINE_API_BASE_URL}/reqxml?Action=10000&codes=600519|1,000001|0&routemarkets=0,1&count=2&props=0|1|2|4|5|6|7|10|12|13|30|33|34|514|551|510|595&outtype=1
```

| 参数 | 值或规则 | 说明 |
| --- | --- | --- |
| `codes` | `代码|市场`，逗号分隔 | 例如 `600519|1,000001|0` |
| `routemarkets` | 批次内市场去重、升序 | 深市 0、沪市 1、北交所 103 |
| `count` | 本批证券数 | 必须与 `codes` 数量一致 |
| `props` | `0|1|2|4|5|6|7|10|12|13|30|33|34|514|551|510|595` | 身份、行情、状态和交易所时间 |
| `outtype` | `1` | JSON 输出 |

`get_realtime()` 先从股票目录取得完整股票池，再按最多 100 只分批拉取；它不是“一次 HTTP 请求返回全市场”。`get_realtime_symbols()` 只拉调用方指定证券，用于按需补拉；普通指数由 `get_realtime_indices()` 复用同一请求和解析逻辑。

## 响应示例

```json
{
  "StockCode": ["600519"],
  "MarketSN": [1],
  "StockName": ["贵州茅台"],
  "QuoteLast": [1465500000],
  "PreClose": [1450000000],
  "Open": [1460000000],
  "High": [1472000000],
  "Low": [1458000000],
  "Volume": [4479557],
  "Turnover": [655120000000],
  "PxChgPct": [1069],
  "TurnoverRate": [3660],
  "PxChg": [15500000],
  "NowTrdPhase": [20],
  "Instrument": [1],
  "SuspFlag": [1],
  "HQDateTime": [20261130145650]
}
```

Action 10000 按列返回数组；每个数组位置共同描述同一只证券。Provider 先组合 `StockCode` 与 `MarketSN` 得到标准代码，再按同一位置读取其余字段。

## 字段映射

| TZT 字段 | 原始单位 | TSP 字段 | 换算 |
| --- | --- | --- | --- |
| `QuoteLast` | 价格 × 1,000,000 | `last_price` | ÷ 1e6，元 |
| `PreClose` | 价格 × 1,000,000 | `prev_close` | ÷ 1e6，元 |
| `Open/High/Low` | 价格 × 1,000,000 | `open/high/low` | ÷ 1e6，元 |
| `Volume` | 股 | `volume` | ÷ 100，手 |
| `Turnover` | 金额 × 10,000 | `amount` | ÷ 1e4，元 |
| `PxChg` | 价格 × 1,000,000 | `change_amount` | ÷ 1e6，元 |
| `PxChgPct` | 百分比 × 100,000 | `change_pct` | ÷ 1e5，保留小数比例；5% 为 `0.05` |
| `TurnoverRate` | 百分比 × 100,000 | `turnover_rate` | ÷ 1e5，保留小数比例 |
| `HQDateTime` | `YYYYMMDDhhmmss` | `timestamp` | 按北京时间解释后转 Unix 毫秒 |

当前 `amplitude` 和 `session` 输出为空。Provider 不使用 HTTP 到达时间替代交易所行情时间，也不使用属性 27 `TimeStamp` 作为当前实现的时间基准。

## 标准输出示例

```json
{
  "symbol": "600519.SH",
  "name": "贵州茅台",
  "last_price": 1465.5,
  "prev_close": 1450.0,
  "open": 1460.0,
  "high": 1472.0,
  "low": 1458.0,
  "volume": 44795.57,
  "amount": 65512000.0,
  "change_amount": 15.5,
  "change_pct": 0.01069,
  "turnover_rate": 0.0366,
  "timestamp": 1796021810000
}
```

## 调度与发布

默认约 6 秒一轮来自 TSP `quote_service`，不是 GXQuotes 的固定快照间隔，也不会作为请求参数发送给网关。一轮完成时间取决于证券数量、批次数、限速和重试；宿主不会并发启动重叠轮次。

```mermaid
flowchart LR
    U["股票/指数目录"] --> B["按 100 只以内分批"]
    B --> G["Action 10000 HTTP 拉取"]
    G --> V{"身份、数量、时间完整?"}
    V -->|是| M["发布内存快照"]
    M --> S["SSE 通知页面"]
    V -->|否| K["保留上一代快照"]
```

## 校验与失败语义

- 每批响应的证券集合必须与请求完全一致，缺失、多出或重复都失败；
- 所有证券必须带有效 `HQDateTime`，否则拒绝发布无时间快照；
- 价格、成交量必须是有限非负数，不能把畸形值改成 0；
- `NowTrdPhase=4`，或 `SuspFlag` 为 2、3、4、98、99 时按停牌处理；停牌证券的 `-999999` 开高低和量转为空；
- 全市场主轮失败会抛错，整轮不发布，防止宿主误把空结果当成可局部补齐；
- 指定证券补拉失败返回空信号，宿主保留此前快照，不用坏数据覆盖。
