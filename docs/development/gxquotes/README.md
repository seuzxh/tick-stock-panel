# GXQuotes 改造与接入文档

本目录集中记录 GXQuotes 接入 Tick Stock Panel 的协议依据、请求格式、响应解析、数据口径、失败语义和验证结果。阅读某项能力时，优先进入对应接口文档；需要了解整体决策和现场证据时，再查阅[接入计划](../../design/gxquotes-integration-plan.md)与[验证报告](../../validation/gxquotes-provider.md)。

每个接口页都按“官方依据 → 请求格式 → 响应示例 → TSP 标准输出 → 校验与失败语义”组织。示例中的网关地址统一使用环境变量占位符，数字样本只用于说明结构和单位，不代表实时行情或长期固定数量。

工作台已内置 GXQuotes。新库的七项行情能力使用该插件，财务使用 AKShare，复权因子使用 BaoStock。先按[使用说明](../../operations/gxquotes-usage-and-layout.md)配置网关或升级，再核对[九项能力和扩展接口](../market-data-interface-catalog.md)。旧源接口与能力的处理结果见[迁移日志](../../research/gxquotes/source-migration-log.md)。

## 能力导航

换源时可先[按基本面、低频、分钟、盘中 L1、Level-2、指数等分类查找接口](../market-data-interface-catalog.md#market-data-groups)。历史财务、股本及资讯另见 [AKShare 与 BaoStock 免费接口实测](../market-data-interface-catalog.md#free-sources)。

| TSP 能力或扩展方法 | TZT Action / 属性 | 文档 | 当前状态 |
| --- | --- | --- | --- |
| 股票、ETF、普通指数目录 | 10006 | [证券目录](instruments.md) | 已接入标准 `instruments` 能力 |
| 日 K | 10002 / 500 | [日 K 接口](daily-kline.md) | 已接入，原价 |
| 1/5/15/30/60 分钟 K | 10002 / 501、502、565–567 | [分钟 K 接口](minute-kline.md) | 已接入，原价 |
| 完整实时快照与按需补拉 | 10000 / 标量属性 | [实时快照](realtime-snapshot.md) | 已接入标准 `realtime` 能力 |
| 全市场当日分钟与最新窗口 | 10000 / 501 | [批量分钟](full-minute.md) | 已接入标准 `full_minute` 能力 |
| 五档盘口 | 10000 / 24 | [五档盘口](depth5.md) | 已接入标准 `depth5` 能力 |
| 当日 L1 聚合成交明细 | 10003 / 504 | [成交明细](trade-detail.md) | 已接入标准 `trade_detail` 能力 |
| 行业、概念、地域、风格目录 | 10007 / 906 | [板块目录](board-catalog.md) | 可选 Provider 方法 |
| 板块成分 | 10005 | [板块成分](board-members.md) | 可选 Provider 方法 |
| 个股所属板块 | 10000 / 900、901、923 | [个股板块关系](stock-board-relations.md) | 可选 Provider 方法 |

> 板块相关的三个方法仍为可选能力。指数展示按需调用所选实时源的[风格目录](board-catalog.md)，其他分类、成分和个股板块关系仍需业务方显式接入。安装插件不会自动生成扩展表。

标准能力是否真正由 GXQuotes 提供，最终取决于部署时的能力路由；“已接入”表示插件已经实现并通过本项目验证，不等于已经切换生产环境。

## 证据标签

| 标签 | 含义 |
| --- | --- |
| 【文档确认】 | TZT 行情 3.0 官方文档明确记载，本轮不一定真实请求 |
| 【实测确认】 | 已通过授权网关执行只读请求，日期和样本范围见各项验证记录 |
| 【文档存疑】 | 官方允许的请求在当前网关出现不同表现，文档与实测证据并列保留 |
| 【未验证】 | 尚未取得足以声明能力的官方或在线证据 |

单元测试和 mock 测试只证明项目解析及失败行为，不会标成【实测确认】。实测数量是当次网关快照，不应写成长期常量。

## 数据链路

```mermaid
flowchart LR
    UI["页面 / REST / SSE"]
    TSP["TSP 能力路由与同步服务"]
    P["GXQuotes Provider"]
    GW["TZT 行情 3.0 HTTP 网关"]
    HOT["Polars 实时帧与内存缓存"]
    PQ[("Parquet 历史分区")]
    DB["DuckDB 视图"]

    GW -->|"GET /reqxml"| P
    P --> TSP
    TSP --> HOT
    TSP --> PQ
    PQ --> DB
    HOT --> UI
    DB --> UI
```

Provider 负责供应商请求、分页、单位换算和响应校验；宿主负责能力路由、实时缓存、历史落盘和查询视图。插件不会创建第二套 DuckDB，也不会自行改写核心行情目录。

## 通用请求约定

所有已接入接口都使用只读 GET：

```text
GET {KLINE_API_BASE_URL}/reqxml?Action=<功能号>&outtype=1&...
```

`KLINE_API_BASE_URL` 只存在于运行环境，不进入仓库、ZIP、日志或示例。请求限制、重试和错误分类由插件客户端统一处理；业务错误不会通过切换到其他行情源静默掩盖。

## 相关资料

- [接入计划](../../design/gxquotes-integration-plan.md)
- [实施与验证报告](../../validation/gxquotes-provider.md)
- [旧源接口与能力迁移日志](../../research/gxquotes/source-migration-log.md)
- [迁移前逐项核对与只读样本（2026-12-06）](../../research/gxquotes/pre-migration-audit-2026-12-06.md)
- [行情架构与缓存设计](../../architecture/market-data-architecture.md)
- [Provider 开发契约](../plugin-development.md)
- [内置实现](../../../backend/app/plugins/gxquotes/provider.py) · [旧宿主 ZIP](../../../examples/gxquotes-data-source/README.md)
- [文档整理设计](../../design/superpowers/specs/2026-12-01-gxquotes-interface-docs-design.md)
