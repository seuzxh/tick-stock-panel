# 行情数据架构与存储调研资料

整理日期：2026-11-29；源码基线：`be14337ed0d231f61c070255ed4b9e290d7443a2`。

本轮完成工作台现有架构、物理存储契约、DuckDB 视图结构和数据血缘，补充独立研究存储的 SQLite 索引。内容以源码和隔离合成样例为证据；gxquotes 尚无原始接口资料，未编造供应商映射或完成接入。

## 阅读顺序

1. [项目架构与调用链](architecture.md)：模块目录、生命周期、能力路由、实时与历史链路、字段血缘。
2. [物理存储与字段字典](storage.md)：日线、enriched、分钟、因子、维表、财务、五档、扩展数据及去重规则。
3. [DuckDB 视图结构](views.md)：21 个基础视图、4 个统一视图、动态扩展、类型和刷新边界。
4. [合成样例与复现](examples.md)：输入输出、实际 Schema、查询结果和验证脚本。
5. [独立研究 SQLite 索引](research-index.md)：7 张业务表、外键、索引、触发器和事务范围。

供 agent 直接读取：[样例与 Schema JSON](examples/storage-inspection.json)、[完整基础/统一视图 SQL](storage/views.sql)、[研究索引 DDL](storage/research-index.sql)。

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

状态按资料范围记录，不代表功能实现或生产验证完成。

| 编号 | 本轮状态 | 后续缺口 |
| --- | --- | --- |
| 01 架构 | 已整理 | 生产部署拓扑和容量需按环境补充 |
| 02 能力契约 | 已整理能力路由和关键接口差异 | 七类完整参数/错误样例矩阵未全部展开 |
| 03 实时链路 | 已补链路与输入到日线样例 | 完整内存/API/前端配对样例待补 |
| 04 历史/分钟 | 已补规范化、分区、合并和复权 | 调度、补齐区间与恢复全流程待专题整理 |
| 05 物理布局 | 已整理源码路径和写入位置 | 未扫描用户真实目录 |
| 06 字段结构 | 已整理固定契约、动态边界和样例类型 | 财务/用户扩展的实际生产 Schema 需现场核对 |
| 07 DuckDB 视图 | 已整理全部注册族、SQL、Schema、生命周期及样例 | 非当前 DuckDB 版本行为未验证 |
| 08 关联血缘 | 已整理核心价格/因子/维表/股本/统一视图关系 | 动态扩展因子随用户配置继续补充 |
| 09 gxquotes 转换 | 尚未开展供应商逐字段映射 | 缺 gxquotes 原始字段与样例；目标存储契约已就绪 |
| 10 gxquotes 运行机制 | 尚未实施 | 缺实际拉取/推送/订阅协议 |
| 11 多层缓存 | 复用原概述，本轮仅说明存储读写边界 | 完整缓存键与对象样例专题待补 |
| 12 失效版本 | 复用原概述 | 版本文件配对样例与完整影响矩阵待补 |
| 13 并发复用 | 已说明 SQL cursor/DDL/进程边界 | SharedWork 全部参数和失败时序待补 |
| 14 发布恢复 | 已说明原子性边界 | 发布标记样例、故障/恢复矩阵待补 |
| 15 API 前端 | 已标核心消费与 SSE 通知形态 | 完整接口清单、JSON 和 Query key 待补 |
| 16 研究引擎 | SQLite 7 张业务表、约束、索引、触发器已补 | 原生数据 Schema、完整版本/快照样例待补 |
| 17 验收观测 | 已有隔离样例脚本与结构验证 | 实际源端到端、运行监控与性能测量待补 |

## 已执行验证

- `validation/inspect_storage.py --write`：退出码 0，生成样例 JSON 与 SQL，检查 21+4+2 个视图及存储边界；初始化独立 SQLite 索引，核实外键和 FULL 同步。
- 6 个已有定向测试文件共 **44 passed**，包含 Schema 兼容、分钟合并、因子明细、维表缺字段、指数仓库与 DuckDB 并发；有 1 条已有 Polars asof sortedness 警告。
- 新增 Markdown 的相对链接、源码行号范围、代码围栏、JSON 格式与文档脚本语法均在交付前检查。
- 已检查 103 个资料内相对链接，并在独立内存 SQLite 中执行导出的 DDL；Ruff 在当前环境不可用，未运行该项静态检查。

定向测试文件：

```text
backend/tests/test_parquet_schema_compat.py
backend/tests/test_minute_partition_merge.py
backend/tests/test_adj_factor_event_columns.py
backend/tests/test_instrument_sync_share_fields.py
backend/tests/test_repository_index.py
backend/tests/test_duckdb_read_concurrency.py
```

验证使用已有后端运行环境及隔离 pytest 9.0.3 测试依赖，未修改项目依赖。没有对生产数据、全市场性能、真实 gxquotes 或完整前后端联调作成功声明。

## 证据标注

正文源码引用为“源码已确认”；JSON 与脚本断言为“合成样本已验证”；推荐接入方向为“接入建议”；未取得的 gxquotes 或生产数据内容为“待核实”。动态表没有固定通用 Schema 本身就是现状，不应补造 DDL 来隐藏这个边界。
