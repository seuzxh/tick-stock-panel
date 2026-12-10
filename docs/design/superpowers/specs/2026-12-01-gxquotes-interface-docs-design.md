# GXQuotes 接口文档整理设计

## 目标

在 `docs/development/gxquotes/` 建立 GXQuotes 改造接入工作的统一入口，并按 TSP 实际接入能力拆分接口文档。每份文档既说明 TZT 行情 3.0 请求格式，也说明本项目如何解析、归一化、校验和暴露该能力，使后续维护者无需在实现源码、官方协议和验证报告之间反复跳转。

## 范围

- 新建 `docs/development/gxquotes/README.md` 作为导航和能力状态总览。
- 将现有接入计划与验证报告迁入该目录，并修复仓库内链接。
- 按实际接入能力分别编写证券目录、日 K、分钟 K、实时快照、批量分钟、五档盘口、成交明细、板块目录、板块成分、个股板块关系文档。
- 每份接口文档包含：用途与宿主入口、证据分级、官方文档出处、请求参数、脱敏请求示例、响应结构示例、字段与单位映射、解析和失败语义、分页或缓存边界、离线与在线验证结果。
- 更新文档首页和 Pages 可发现性，运行 MkDocs 严格构建。
- 完成后合并到 `docs/market-data-architecture`，推送远端，并启动独立 PR Review 智能体检查最终合并范围。

## 不在本次范围

- 不新增或修改行情接口实现。
- 不发起新的生产写入、路由切换或全市场在线抓取。
- 不把板块扩展方法描述为宿主已经自动调度和发布的标准能力。
- 不提交网关地址、完整原始响应或运行数据。

## 方案

### 方案 A：按实际接入能力拆分（采用）

即使多个能力共享 Action 10000，也分别记录请求参数、响应字段和宿主语义。例如实时快照、批量分钟、五档盘口和个股板块关系各自成文。优点是后续修改某一能力时影响范围清晰，文档与 Provider 方法、测试和数据集一一对应；代价是会重复少量通用参数说明。

### 方案 B：按 TZT Action 拆分（未采用）

10000、10002、10003、10005、10006、10007 各一份。文件较少，但 Action 10000 会同时承载四种完全不同的数据形态，难以维护，也无法直接回答“某个 TSP 能力如何接入”。

## 目录结构

```text
docs/development/gxquotes/
├── README.md
├── integration-plan.md
├── validation.md
├── instruments.md
├── daily-kline.md
├── minute-kline.md
├── realtime-snapshot.md
├── full-minute.md
├── depth5.md
├── trade-detail.md
├── board-catalog.md
├── board-members.md
└── stock-board-relations.md
```

## 文档口径

- 官方参数和属性 ID 标为【文档确认】，并注明官方文件与章节。
- 2026-11-30/12-01 已完成的真实只读验证标为【实测确认】，只声明当时网关、证券和市场范围。
- 60 分钟合法大窗口行为与官方上限不一致，保留【文档存疑】。
- mock 或单元测试只写“离线测试通过”，不冒充真实接口验证。
- 响应示例使用最小脱敏结构，数值保持协议原始单位，并在映射表中给出项目换算。

## 验收

- 新目录下每项已接入能力均有独立文档和导航入口。
- 仓库不存在指向旧版 `docs/gxquotes-integration-plan.md`、`docs/gxquotes-validation.md` 的失效链接。
- 每份接口文档至少包含请求、响应、解析、失败语义和证据出处。
- `mkdocs build --clean --strict`、链接搜索和 `git diff --check` 通过。
- 合并后工作树干净，远端分支包含合并提交；PR Review 智能体没有未处理的 Critical/Important 发现。
