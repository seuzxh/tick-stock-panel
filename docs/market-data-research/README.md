# 行情数据架构与存储调研资料

首轮整理：2026-11-29；补齐核查：2026-11-30。当前源码基线：`4ad94c756d8b3b16c89dd9ea92bb059bb39dcabd`，首轮为 `be14337e`。已核对两版本间本文资料引用的源码变化，并重跑存储样例验证。

17 项主体调研资料已整理；勾选只代表文档、结构和证据完成。gxquotes 接入方案已有 SDK 源码依据，插件尚未实现，真实网关和生产性能尚未验收，单独保留未勾选项。

## 阅读顺序

1. [项目架构与调用链](architecture.md)：模块目录、生命周期、能力路由、实时与历史链路、字段血缘。
2. [物理存储与字段字典](storage.md)：日线、enriched、分钟、因子、维表、财务、五档、扩展数据及去重规则。
3. [DuckDB 视图结构](views.md)：21 个基础视图、4 个统一视图、动态扩展、类型和刷新边界。
4. [合成样例与复现](examples.md)：输入输出、实际 Schema、查询结果和验证脚本。
5. [独立研究 SQLite 索引](research-index.md)：7 张业务表、外键、索引、触发器和事务范围。

6. [Provider 与 gxquotes 转换契约](provider-contracts.md)：接口差异、字段单位、映射样例、能力与错误语义、建议接入目录。
7. [实时、历史、API 与前端](runtime-flows.md)：配对记录、调度和恢复边界、SSE／REST／Query 消费。
8. [缓存、版本与发布恢复](cache-consistency.md)：缓存键／TTL／容量、并发复用、版本 payload 与故障矩阵。
9. [研究原生 Schema、版本与快照](research-contracts.md)：9 类记录、UTC／Decimal／身份转换和真实生成的 manifests。
10. [Archify 详细流程图](diagrams/README.md)：三张交互 HTML、SVG 和可编辑 JSON。
11. [验收与运行观测](validation.md)：测试、排障入口、样例边界和剩余生产验收。

供 agent 直接读取：[运行样例、API 清单与原生 Schema JSON](examples/runtime-inspection.json)、[样例与 Schema JSON](examples/storage-inspection.json)、[完整基础/统一视图 SQL](storage/views.sql)、[研究索引 DDL](storage/research-index.sql)。

原有概述见[行情数据架构与 gxquotes 接入](../market-data-architecture.md)；任务范围见[总清单](../market-data-research-checklist.md)。原概述基线为 ef5d6382，本轮以此页版本为准，不把旧版验证结果自动算作本版验证。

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
- [ ] 插件实现、安装与逐能力切换；详见[接入计划](../gxquotes-integration-plan.md) P0–P5。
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
