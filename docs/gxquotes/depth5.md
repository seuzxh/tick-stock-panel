# 五档盘口接口

TSP 的 `depth5` 能力通过 Provider `get_depth_batch` 调用 TZT Action 10000，读取属性 24 `Gear10`，再只保留前五档，形成统一五档盘口。

## 证据与出处

- 【文档确认】Action 10000 多证券格式来自《通用业务接口文档_v197》。
- 【文档确认】属性 24 名称为 `Gear10`，类型为 10 档数组，来自《行情3.0股票属性ID_v1.229》第 2 章。
- 【实测确认】2026-11-30 已验证五档价格、量和交易所时间的解析。
- 【离线验证】`backend/tests/test_gxquotes_provider.py` 覆盖十档取前五档、非整数手、证券集合、档位长度和时间校验。

## 请求格式

```http
GET {KLINE_API_BASE_URL}/reqxml?Action=10000&codes=600519|1,000001|0&routemarkets=0,1&count=2&props=0|1|2|24|595&outtype=1
```

请求按最多 100 只分批。属性 24 虽返回十档，宿主当前标准能力只消费买一至买五、卖一至卖五。

## 响应示例

```json
{
  "StockCode": ["600519"],
  "MarketSN": [1],
  "HQDateTime": [20261130145650],
  "Gear10": [[
    {"BuyPrice": 1465500000, "BuyVolume": 2551, "SellPrice": 1465810000, "SellVolume": 100},
    {"BuyPrice": 1465490000, "BuyVolume": 200, "SellPrice": 1465820000, "SellVolume": 200},
    {"BuyPrice": 1465480000, "BuyVolume": 300, "SellPrice": 1465830000, "SellVolume": 300},
    {"BuyPrice": 1465470000, "BuyVolume": 400, "SellPrice": 1465840000, "SellVolume": 400},
    {"BuyPrice": 1465460000, "BuyVolume": 500, "SellPrice": 1465850000, "SellVolume": 500}
  ]]
}
```

## 标准输出与单位

```json
{
  "600519.SH": {
    "bid_prices": [1465.5, 1465.49, 1465.48, 1465.47, 1465.46],
    "bid_volumes": [25.51, 2.0, 3.0, 4.0, 5.0],
    "ask_prices": [1465.81, 1465.82, 1465.83, 1465.84, 1465.85],
    "ask_volumes": [1.0, 2.0, 3.0, 4.0, 5.0],
    "timestamp": 1796021810000
  }
}
```

`get_depth_batch` 以标准证券代码为外层键，盘口对象本身不重复携带 `symbol`。

- `BuyPrice` / `SellPrice` ÷ 1e6，得到元；
- `BuyVolume` / `SellVolume` ÷ 100，得到手；
- `HQDateTime` 按北京时间解释并转 Unix 毫秒。

## 校验与失败语义

- 响应证券集合必须与请求完全一致；
- `Gear10` 外层必须与证券同序，每只证券至少包含五档；
- 每档必须是对象，买卖价格和数量必须为有限非负数；
- `HQDateTime` 缺失或格式无效时失败；
- 任一证券盘口畸形会使本次批量请求失败，不发布部分盘口。

这里的 `Gear10` 是 L1 档位快照，不等同于逐笔委托或 Level-2 十档流。当前实现也不保存历史盘口序列。
