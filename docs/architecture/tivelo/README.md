# Tivelo 引擎

Tivelo 是 Tick Stock Panel（TSP）使用的一组独立 Python 组件，负责数据契约、版本化数据、市场规则、回测计算和扩展安装。它有自己的源码目录和发行包；TSP 在这些能力之上提供页面、API、任务调度及用户配置。

本专题先解释各组件做什么，再说明它们如何协作、如何装进 EXE，以及数据保存在哪里。内容按当前文档分支源码核对，组件 API 仍处于 alpha 阶段；已发布安装包应以对应版本的构建记录和随包组合为准。

## 五个组件分别做什么

| 组件 | 主要用途 | 典型输入 → 输出 | 详细说明 |
| --- | --- | --- | --- |
| `tivelo-contracts` | 统一数据、规则、执行和归档的接口与字段含义 | 原始对象或 JSON → 校验后的契约模型 | [公共契约](contracts.md) |
| `tivelo-data` | 采集、校验和发布不可变数据版本，按快照查询 | 数据源与同步请求 → 数据版本、快照、读器 | [数据引擎](data.md) |
| `tivelo-market-cn` | 提供显式配置的中国股票市场规则和日历 | 历史证券信息、规则、日历与费用政策 → 市场适配器 | [中国市场规则](market-cn.md) |
| `tivelo-backtest` | 执行回测、账户模拟、参数研究和结果归档 | 快照、策略、规则、参数 → 成交、账本、指标和报告 | [回测引擎](backtest.md) |
| `tivelo-extensions` | 校验、保存、启用及回退引擎扩展 | 扩展发行包、信任配置、必要的本机授权 → 可用的扩展版本 | [扩展管理](extensions.md) |

例如，运行一次独立研究时，Data 固定输入数据，Market CN 提供适用规则，Backtest 执行并保存结果；组件之间传递的对象遵守 Contracts，需要额外能力时由 Extensions 管理扩展。

## 独立目录在哪里

```text
packages/
├── tivelo-contracts/
├── tivelo-data/
├── tivelo-market-cn/
├── tivelo-backtest/
└── tivelo-extensions/
```

每个包都有自己的 `pyproject.toml`、`README.md`、`src/` 和 `tests/`。发行包名使用连字符，例如 `tivelo-data`；Python 导入名使用下划线，例如 `tivelo_data`。独立打包不代表需要部署五台服务器：组件通常作为库装在同一个 Python 环境中。

源码入口：[Contracts](../../../packages/tivelo-contracts/README.md) · [Data](../../../packages/tivelo-data/README.md) · [Market CN](../../../packages/tivelo-market-cn/README.md) · [Backtest](../../../packages/tivelo-backtest/README.md) · [Extensions](../../../packages/tivelo-extensions/README.md)。各包的许可与来源说明也在对应目录中。

## 按问题阅读

| 想了解的问题 | 阅读入口 |
| --- | --- |
| 五个包如何依赖，哪些事情仍由 TSP 做？ | [组件关系与执行链路](architecture.md) |
| 行情如何成为可重复读取的研究输入？ | [数据引擎](data.md) |
| 交易规则、成交模拟和策略生成有什么区别？ | [市场规则](market-cn.md) · [回测引擎](backtest.md) |
| 安装 ZIP 后为何还要验证并启用？ | [扩展管理](extensions.md) |
| EXE 是否使用 Docker？DuckDB 和缓存装在哪里？ | [打包、部署与存储](deployment.md) |
| 已经要写 API 或 CLI 调用代码？ | 各组件页末尾的源码和接口说明 |

## 与已有文档的分工

本专题负责组件用途和架构导读。[工作台引擎研究任务](../../development/engine-platform/workbench-research-jobs.md)介绍实际操作；[数据与市场契约](../../development/engine-platform/data-and-market-contracts.md)说明工作台接入；[Tivelo Data 源码导读](../code-guide/tivelo-data.md)继续展开兼容层和数据调用链。详细字段、命令参数与支持范围以各包 README 和实际代码为准。
