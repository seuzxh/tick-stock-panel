# 板块目录接口

Provider 扩展方法 `get_board_catalog(category)` 通过 TZT Action 10007 获取市场 44 的四类板块指数目录。该方法为可选能力。指数展示通过 `GET /api/intraday/style-indices` 按需调用当前实时源的 `get_board_catalog("style")`，不跨源补拉。

这是工作台内部接口，未加入 Tier A 开放清单，外部 Token 访问返回 403。前台有风格展示或管理需求时，每 15 秒刷新共享查询。普通行情的 `quotes_updated` 事件不触发风格目录重拉。后端按来源缓存完整快照 5 秒。

响应包含 `rows`、`status` 和 `message`。`change_pct` 是小数比例，`0.0123` 表示 `1.23%`。`ok` 表示读取成功，`unsupported` 表示来源不支持，`error` 表示读取失败且无可用快照，`stale` 表示读取失败并返回同源旧快照。空值不能当作零涨跌幅。

## 证据与出处

- 【文档确认】Action 10007 请求格式来自《通用业务接口文档_v197》“板块指数排行接口（多股票）——10007”。
- 【文档确认】`subtype=0/1/2/3` 分别代表行业、概念、地域、风格板块，来自同文档“参数格式说明”。
- 【文档确认】属性 906 为 `CoLeadStock` 领涨股，属性 514 为 `PxChgPct` 涨跌幅，来自《行情3.0股票属性ID_v1.229》第 2 章。
- 【实测确认】2026-12-01 当次网关得到行业 86、概念 429、地域 31、风格 67 项，四类都能解析领涨股。这些是现场快照，不是协议常量。
- 【实测确认】2026-12-22 复核 `subtype=0..7`：`0..4` 之间代码 100% 互斥（零重合）；`subtype=4` 返回 2 项新三板分层（`996001 基础层`、`996002 创新层`）；`subtype=5..7` 返回 `ErrorNo=-2300`。代码前缀 `993*`/`994*` 同时跨 `concept`（`subtype=1`）和 `style`（`subtype=3`），严禁按代码前缀猜分类。双源对照见[多源板块-股票统一存储](../../architecture/multi-source-board-store.md)。
- 【离线验证】`backend/tests/test_gxquotes_provider.py` 覆盖四类 subtype、market 44 身份、领涨股、分页总数变化和类别隔离。

## 分类和身份

| `category` | `subtype` | 含义 | 标准身份示例 |
| --- | --- | --- | --- |
| `industry` | `0` | 行业板块 | `gxquotes:industry:991002` |
| `concept` | `1` | 概念板块 | `gxquotes:concept:993583` |
| `region` | `2` | 地域板块 | `gxquotes:region:992014` |
| `style` | `3` | 风格板块 | `gxquotes:style:<code>` |

板块指数使用供应商市场 44，但不能把 `991002|44` 冒充上证指数、沪深 300 等普通指数。`board_id` 带 `gxquotes` 和分类命名空间，避免不同供应商或不同分类代码碰撞。

## 请求格式

```http
GET {KLINE_API_BASE_URL}/reqxml?Action=10007&market=44&subtype=0&routemarkets=44&props=0|1|2|514|906&906.props=0|1|2&sort=0&direction=0&start=0&count=100&outtype=1
```

| 参数 | 值或规则 | 说明 |
| --- | --- | --- |
| `market` / `routemarkets` | `44` | 板块指数供应商市场 |
| `subtype` | `0`–`3` | 对应四类板块 |
| `props` | `0|1|2|514|906` | 身份、涨跌幅、领涨股 |
| `906.props` | `0|1|2` | 领涨股关联对象必须返回代码、市场和名称 |
| `sort` / `direction` | `0` / `0` | 按代码稳定升序分页 |
| `start` / `count` | 从 0 开始 / 每页最多 100 | 直到累计行数等于 `max` |

## 响应与解析示例

```json
{
  "max": "1",
  "start": "0",
  "StockCode": ["991002"],
  "MarketSN": [44],
  "StockName": ["工程咨询服务"],
  "PxChgPct": [3196],
  "CoLeadStock": [{
    "StockCode": ["600667"],
    "MarketSN": [1],
    "StockName": ["太极实业"]
  }]
}
```

标准输出：

```json
{
  "board_id": "gxquotes:industry:991002",
  "provider": "gxquotes",
  "category": "industry",
  "code": "991002",
  "market": 44,
  "name": "工程咨询服务",
  "change_pct": 0.03196,
  "leader_symbol": "600667.SH",
  "leader_name": "太极实业"
}
```

`PxChgPct` ÷ 100,000 后保存为小数比例，因此 `0.03196` 表示 3.196%。领涨股为空对象或空列表时两个 `leader_*` 字段为空；非空时必须恰好包含一只身份完整的证券。

## 完整性与失败语义

- `max` 必须在 1–20,000，后续页不得变化，返回 `start` 必须等于请求起点；
- 每页所有列长度必须等于预期页长；
- 板块代码必须为六位数字、市场必须为 44、名称不能为空；
- 最终行数必须等于 `max`，`board_id` 必须唯一，代码必须保持升序；
- 任一页异常使整次目录失败，不能用已取得的前几页发布“完整目录”。

目录按完整快照替换。风格展示不自动为其他板块分类创建表或调度任务。
