# 行情数据架构与存储调研资料

首轮整理：2026-11-29；补齐核查：2026-11-30。当前源码基线：`4ad94c756d8b3b16c89dd9ea92bb059bb39dcabd`，首轮为 `be14337e`。已核对两版本间本文资料引用的源码变化，并重跑存储样例验证。

这份调研记录早于内置行情源迁移，勾选项和模块路径均按原版本保留。当前实现请查阅[行情架构](../../architecture/market-data-architecture.md)、[九项路由](../../operations/gxquotes-routing.md)及[验证记录](../../validation/gxquotes-provider.md)。

## 分层阅读目录

建议按“架构 → 存储 → 缓存 → 接入 → 验收”的顺序阅读。在网站的「行情接入」下展开「历史调研（迁移前）」。

### 架构与链路

- [项目架构与字段血缘](architecture.md)：模块目录、生命周期、能力路由和关联关系。
- 处理链路
    - [实时行情与指标](../../architecture/market-data-realtime-flow.md)
    - [日线与分钟 K 线](../../architecture/market-data-kline-flow.md)
    - [关联与聚合分析](../../architecture/market-data-analysis-flow.md)
    - [API 与前端消费](runtime-flows.md)：配对记录、REST／SSE 和 Query 缓存。

### 存储与数据结构

- 工作台存储
    - [物理存储与字段字典](storage.md)：分区、字段、写入与去重规则。
    - [DuckDB 视图结构](views.md)：基础／统一／动态视图、SQL 和刷新边界。
- 独立研究引擎
    - [SQLite 元数据索引](research-index.md)：7 张业务表、约束、索引和事务。
    - [原生 Schema、版本与快照](research-contracts.md)：9 类记录和转换边界。

### 缓存与一致性

- [缓存、版本与发布恢复](cache-consistency.md)：缓存键、TTL、容量、并发复用、版本传播及故障矩阵。

### GXQuotes 接入

- [Provider 与字段转换契约](provider-contracts.md)：接口差异、单位、配对样例和失败语义。
- [接口与改造总览](../../development/gxquotes/README.md)：接口清单、实现状态与逐能力文档。
- [接入实施计划](../../design/gxquotes-integration-plan.md)：能力探测、插件实现与分阶段验收。

### 图集、样例与验收

- [Archify 详细流程图](diagrams/README.md)：交互 HTML、SVG 和可编辑 JSON。
- [合成样例与复现](examples.md)：输入输出、Schema、查询结果与脚本。
- [验收与运行观测](validation.md)：测试、排障入口和生产验收缺口。

供 agent 直接读取：[运行样例、API 清单与原生 Schema JSON](examples/runtime-inspection.json)、[样例与 Schema JSON](examples/storage-inspection.json)、[完整基础/统一视图 SQL](storage/views.sql)、[研究索引 DDL](storage/research-index.sql)。

原有概述见[行情数据架构与 gxquotes 接入](../../architecture/market-data-architecture.md)；任务范围见[总清单](../market-data-research-checklist.md)。原概述基线为 ef5d6382，本轮以此页版本为准，不把旧版验证结果自动算作本版验证。

## 本轮遗漏核对与补齐结果

| 易遗漏内容 | 本轮补齐 |
| --- | --- |
| 只列股票日线，漏 ETF、指数、因子、维表 | 三类资产和各自文件/视图已列出 |
| 漏财务、depth5 和扩展旁路 | 21 基础视图全部纳入，另说明动态 ext_* |
| 把声明字段当成物理表字段 | 分开列 Provider 声明、规范化输出、实际文件、读取 Schema 和视图输出 |
| 把全部 enriched 指标当作落盘列 | 列出 15 个候选存储列；解释历史样例实际 14 列及运行时指标 |
| 漏 Hive 目录生成列 | 验证分钟/depth5/时序扩展视图附加 date |
| 忽略统一视图的字段裁剪 | 说明 quote_ts、date、股本等列的保留或丢弃 |
| 把 source 当成实际供应商 | 明确统一视图固定 tickflow，无法用于 gxquotes 来源审计 |
| 把“重建全部视图”当作 21 张全部覆盖 | 列出实际 13 张子集、独立刷新入口和财务仅日志行为 |
| 把逻辑唯一键当成强制约束 | 逐路径记录去重；验证首次日线分区可保留重复行 |
| 把 snapshot 扩展表当成无条件全量覆盖 | 记录实际 merge 与保留未触及键的行为 |
| 只画关系，不给字段和样例 | 提供字段字典、SQL、27 个视图 DESCRIBE、配对输入输出 |
| 将 SQLite 与 DuckDB 当成同一存储 | 独立索引另页列出，实际初始化核实 DDL 与 PRAGMA |

## 清单完成状态

- [x] 01 [系统总体架构](architecture.md)
- [x] 02 [能力与接口契约](provider-contracts.md)
- [x] 03 [实时行情处理链路](runtime-flows.md)
- [x] 04 [历史日线与分钟处理链路](runtime-flows.md)
- [x] 05 [物理存储布局](storage.md)
- [x] 06 [数据集结构与字段字典](storage.md)
- [x] 07 [DuckDB 视图与查询契约](views.md)
- [x] 08 [关联关系与字段血缘](architecture.md)
- [x] 09 [gxquotes 字段转换契约（方案）](provider-contracts.md)
- [x] 10 [gxquotes 接入与运行机制（方案）](provider-contracts.md)
- [x] 11 [多层缓存对象、键与容量](cache-consistency.md)
- [x] 12 [版本传播与缓存失效](cache-consistency.md)
- [x] 13 [并发控制与请求复用](cache-consistency.md)
- [x] 14 [发布一致性与故障恢复](cache-consistency.md)
- [x] 15 [API 与前端数据消费](runtime-flows.md)
- [x] 16 [独立研究存储与版本快照](research-contracts.md)
- [x] 17 [转换验收、测试与运行观测](validation.md)

以下事项未作为“已接入／已上线”勾选：

- [ ] gxquotes 真实网关的权限、字段、时间、分页与全市场完整性验收。
- [x] 插件代码与逐能力接入已实现；安装、真实网关验收和生产切换仍需按[接入计划](../../design/gxquotes-integration-plan.md)执行。
- [ ] 目标规模性能、生产部署拓扑、动态财务／扩展 Schema 和前后端业务联调。

## 已执行验证

- 重新执行 `inspect_storage.py --write`：21 个基础＋4 个统一＋2 个动态视图、物理 Schema、SQL、SQLite DDL、复权和合并边界通过。
- `inspect_runtime.py --write`：454 个静态 API 路由、9 类原生 Schema、缓存／范围版本、API 投影和研究快照样例通过。
- 当前源码定向测试：存储 44 项、缓存与实时 67 项、原生快照 23 项，共 **134 passed**；存在已知 Polars 警告。
- 3 张 Archify 图均通过结构、提交源码引用、交付和真实 Chrome 浏览器检查，导出 SVG 并检查截图。
- 资料链接、源码行号、围栏、JSON、Python 语法和空白检查通过；详情见[验收页](validation.md)。Ruff 不可用，未运行。

复现脚本只使用临时目录与合成／公开测试夹具；没有访问生产行情、请求网关或切换数据源。运行性能与真实源端到端验收仍待执行。

## 证据标注

正文源码引用为“源码已确认”；JSON 与脚本断言为“合成样本已验证”；推荐接入方向为“接入建议”；未取得的 gxquotes 网关响应或生产数据内容为“待核实”。动态表没有固定通用 Schema 本身就是现状，不应补造 DDL 来隐藏这个边界。
