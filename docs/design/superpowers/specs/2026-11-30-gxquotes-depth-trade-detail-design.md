# GXQuotes 五档与 L1 聚合成交明细设计

日期：2026-11-30

## 目标

在 TSP 的标准数据源架构内接入 GXQuotes 的两项已验证能力：

1. 属性 24 `Gear10` 映射为标准 `depth5`，参与独立能力路由和现有五档服务。
2. Action 10003 / 属性 504 `DetailsOp` 映射为新的标准 `trade_detail` 数据集，通过只读 REST API 按单只证券查询。

`trade_detail` 明确表示 Level-1 聚合成交明细，不映射为 Tivelo `trade_print`，不宣称是 Level-2 逐笔，也不进入逐笔回测。

## 协议证据

- 【文档确认】`行情3.0股票属性ID_v1.229.md` 第 2 章：属性 24 `Gear10` 为买卖十档；属性 504 `DetailsOp` 为盘中明细。
- 【文档确认】`通用业务接口文档_v197.txt`「成交明细接口（单股票）——10003」及参数格式说明：`detailtypes` 必传，记录类 `[propID].count` 单次最多 1500。
- 【实测确认】2026-11-30，授权网关对 600519 / 上海市场：10000 的 `Gear10` 返回十档 `BuyPrice/BuyVolume/SellPrice/SellVolume`；10003 的 `detailtypes=504,504.count=-5` 返回 `DetailsOp`，含 `TimeH/TimeM/TimeS/Price/Volume/Sign/TotalVolume/NumTrades`，同时可返回 `MarketDate/HQDateTime`。地址和原始完整响应不进入仓库。
- 【实测确认】属性 504 的 `.date` 在本次网关未切换到请求的历史日期，因此首版只定义当前交易日查询，不声称历史覆盖。

## 标准契约

### depth5

Provider 方法：

```python
get_depth_batch(symbols: list[str]) -> dict[str, dict]
```

每个证券返回买卖一至五档：

- `bid_prices` / `ask_prices`：元，`Gear10` 原始价格除以 `1e6`。
- `bid_volumes` / `ask_volumes`：手，原始股数除以 `100`；保留零档和零碎股形成的小数手，不取整伪造。
- `timestamp`：属性 595 `HQDateTime` 转 Unix 毫秒；缺失或非法时整批失败，不用服务器时间替代。

响应证券集合必须与请求批次一致；`Gear10` 必须每只至少五档。只截取前五档，顺序保持买一/卖一到买五/卖五。

### trade_detail

Provider 方法：

```python
get_trade_details(symbol: str, count: int = 100) -> list[dict]
```

`count` 范围为 1–1500。输出按 `sequence` 升序：

| 字段 | 口径 |
| --- | --- |
| `symbol` | TSP 显式代码，如 `600519.SH` |
| `sequence` | `504.index_start + 行偏移`，本轮响应内稳定序号 |
| `timestamp` | `MarketDate + TimeH/TimeM/TimeS`，北京时间转 Unix 毫秒 |
| `price` | 元，原始 `Price / 1e6` |
| `volume_shares` | 本条聚合成交量，股 |
| `cumulative_volume_shares` | `TotalVolume`，股 |
| `trade_count` | `NumTrades`，该聚合记录包含的成交笔数 |
| `sign` | 供应商原始整数方向标志；官方资料未给出枚举含义，首版不猜测买卖方向 |

证券身份、市场日期、行情日期、列表结构和数值均须校验。网关错误或畸形响应不得作为空成功。

## 路由与 API

- 在外部 Python Provider 清单、能力注册表和偏好中加入 `trade_detail`。
- TickFlow 当前不提供该标准数据集，因此能力矩阵不把 TickFlow 列为候选；默认路由仍为 `tickflow`，此时能力明确显示不可用，安装并选择 GXQuotes 后可用。
- 服务层只按当前 `trade_detail_data_provider` 取数，不跨源静默回退。
- REST：`GET /api/intraday/trade-details?symbol=600519.SH&count=100`。
- 响应包含 `provider`、`kind: "l1_aggregated"`、`symbol`、`count` 和 `rows`。
- 当前不落盘、不缓存、不推 SSE；每次请求都是有界的单证券只读查询。历史归档、全市场采集和逐笔回测另立设计。

## 兼容与失败语义

- GXQuotes 插件版本升为 `0.2.0`，声明 `depth5` 与 `trade_detail`。
- 旧插件和自定义 YAML 源保持可加载；`trade_detail` 首版仅开放给实现 Python Provider 契约的插件。
- 五档失败按现有 DepthService 批次隔离；成交明细失败返回 Provider 错误，不回退其他源。
- 五档零碎股要求现有持久化封单量接受浮点“手”，旧整数文件仍可读取。
- 报告、日志和测试不得包含网关地址或完整原始响应。

## 测试与验收

- 先写失败测试，再实现 Gear10 参数、单位、五档截取、身份/时间/畸形校验。
- 先写失败测试，再实现 10003 参数、字段、单位、序号、当前交易日和边界错误。
- 覆盖插件 ZIP 安装、两项数据集声明、能力矩阵、偏好路由、服务失败闭合与 REST 参数边界。
- 真实网关仅做单只证券最小只读复验；mock 测试不冒充在线验证。
- 运行定向测试、Ruff、前端相关 Vitest、`git diff --check` 和全量后端测试；既有环境失败按名称单独报告。

## 备选方案

1. 只提供 GXQuotes 私有方法：改动最小，但无法成为行情中台的标准可路由能力。
2. 标准 `trade_detail` 数据集（采用）：可路由、可被其他 Python Provider 复用，且保持 L1 语义。
3. 映射 Tivelo `trade_print`：拒绝。L1 聚合记录不是 Level-2 逐笔，映射会污染回测事实。
