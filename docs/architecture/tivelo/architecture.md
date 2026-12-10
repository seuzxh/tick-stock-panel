# 组件关系与执行链路

Tivelo 的边界按能力划分。Contracts 规定交换什么，Data 提供数据，Market CN 提供规则，Backtest 执行研究，Extensions 管理可选扩展。TSP 将这些组件接入用户界面和任务流程。

## 包依赖关系

下图实线箭头表示“依赖公共契约”，虚线表示按需加载或可选集成，不表示数据传输方向。

```mermaid
flowchart BT
  D["tivelo-data"] --> C["tivelo-contracts"]
  M["tivelo-market-cn"] --> C
  B["tivelo-backtest"] --> C
  E["tivelo-extensions"] --> C
  D -. "可选扩展" .-> E
  B -. "可选扩展" .-> E
  D -. "中国市场适配 extras" .-> M
  B -. "市场入口与显式配置" .-> M
```

Backtest 的基础依赖不包含 Data 或 Market CN。它可以消费实现公共协议的读器，也能读取导出的便携快照；市场规则通过已安装的 entry point 加载。Data 的基础依赖不包含 Backtest，具体中国市场数据源所需的依赖由 extras 声明。

依赖声明：[Data](../../../packages/tivelo-data/pyproject.toml) · [Backtest](../../../packages/tivelo-backtest/pyproject.toml) · [Market CN](../../../packages/tivelo-market-cn/pyproject.toml) · [Extensions](../../../packages/tivelo-extensions/pyproject.toml)。

## 一次研究如何经过这些组件

```mermaid
flowchart TD
  S["原生数据源或 TSP 仓库适配器"] --> D["Data：同步、校验、发布"]
  D --> V["不可变数据版本与固定快照"]
  V --> P["Backtest prepare：准备输入并锁定环境"]
  M["Market CN：规则、日历、费用配置"] --> P
  F["策略定义与参数"] --> P
  P --> L["RunLock 与输入归档"]
  L --> R["Backtest run：策略、账户与成交模拟"]
  R --> O["结果归档：成交、账本、指标与摘要"]
  E["Extensions：已验证并启用的扩展"] -. "任务需要时固定版本" .-> P
```

1. 数据源提供事实、来源、修订和覆盖说明。Data 校验后发布版本，快照固定要消费的版本集合。
2. 调用方准备策略定义、研究范围、市场适配器和账户参数。
3. Backtest 的 `prepare` 检查输入并生成运行锁。运行锁绑定快照、定义、包和环境，不等同于“把所有依赖都复制进结果”。
4. `run` 使用已归档输入执行；重放依赖原快照、锁定环境及必要扩展仍然可用。

源码入口：[数据引擎](../../../packages/tivelo-data/src/tivelo_data/engine.py)、[回测 runner](../../../packages/tivelo-backtest/src/tivelo_backtest/runner.py)、[市场加载器](../../../packages/tivelo-backtest/src/tivelo_backtest/market_loading.py)。

## TSP 仍负责什么

| 层次 | 主要责任 | 源码入口 |
| --- | --- | --- |
| TSP 前端与 API | 页面、请求、进度和结果展示 | `frontend/src/`、`backend/app/api/` |
| TSP 业务服务 | 数据源路由、指标流水线、监控、用户配置 | `backend/app/services/` |
| TSP 行情仓库 | 当前行情分区、DuckDB 视图和热缓存 | [repository.py](../../../backend/app/market_repository.py) |
| TSP 研究任务宿主 | 排队、准备输入、子任务和状态持久化 | [engine_jobs/storage.py](../../../backend/app/services/engine_jobs/storage.py)、[preparation.py](../../../backend/app/services/engine_jobs/preparation.py) |
| Tivelo 组件 | 通过库或 CLI 提供可独立调用的能力 | 五个 `packages/tivelo-*` 目录 |

## 两套数据路径同时存在

工作台日常行情使用可更新的 Parquet 分区及内存缓存；独立研究使用不可变事实文件、SQLite 索引和固定快照。工作台的实时“快照”表示某一轮行情状态，研究引擎的 snapshot 表示一组固定的数据版本。

Tivelo Data 包内也包含 `legacy/` 和显式适配器，供工作台共享旧接口。不能因为类从 `tivelo_data` 导入，就认为它自动具备新版历史修订或严格回测语义。旧时间、单位和复权口径必须在边界转换，不能直接把工作台数据文件换一个目录就当成新格式。

继续阅读：[Data 的转换边界](data.md) · [普通回测与严格研究](backtest.md) · [安装和数据目录](deployment.md)。
