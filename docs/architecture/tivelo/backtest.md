# Backtest：回测与研究计算

`tivelo-backtest` 负责把行情输入、策略、市场规则和账户参数组合成可执行研究，并产生成交、账本、指标与归档。它可以独立运行，不要求启动 TSP Web 服务或使用 Tivelo Data 的实现。

源码目录：`packages/tivelo-backtest/src/tivelo_backtest/`。Python 导入名：`tivelo_backtest`；命令行入口：`tivelo-backtest`。

## 主要组成

| 模块 | 用途 |
| --- | --- |
| [runner.py](../../../packages/tivelo-backtest/src/tivelo_backtest/runner.py)、[cli.py](../../../packages/tivelo-backtest/src/tivelo_backtest/cli.py) | 准备、执行、检查及重放任务的统一入口 |
| [daily.py](../../../packages/tivelo-backtest/src/tivelo_backtest/daily.py) | 严格日线参考执行入口 `DailyBacktest` |
| [account.py](../../../packages/tivelo-backtest/src/tivelo_backtest/account.py) | `CashEquityAccount`，精确现金股票账户和订单状态 |
| [continuous.py](../../../packages/tivelo-backtest/src/tivelo_backtest/continuous.py)、[continuous_run.py](../../../packages/tivelo-backtest/src/tivelo_backtest/continuous_run.py) | 连续竞价相关回放与归档执行 |
| [snapshot.py](../../../packages/tivelo-backtest/src/tivelo_backtest/snapshot.py)、[price_views.py](../../../packages/tivelo-backtest/src/tivelo_backtest/price_views.py) | 便携快照读取和显式价格视图 |
| [definitions.py](../../../packages/tivelo-backtest/src/tivelo_backtest/definitions.py)、[controlled.py](../../../packages/tivelo-backtest/src/tivelo_backtest/controlled.py) | 策略定义闭包加载、受控日线公式及验证 |
| [runtime.py](../../../packages/tivelo-backtest/src/tivelo_backtest/runtime.py)、[archives.py](../../../packages/tivelo-backtest/src/tivelo_backtest/archives.py) | 运行环境锁定及输入、结果归档 |
| [studies.py](../../../packages/tivelo-backtest/src/tivelo_backtest/studies.py) | 参数研究与滚动验证编排 |
| `research/`、`legacy/` | 共享因子计算、矩阵准备及旧回测兼容实现 |
| `extension_host/` | 接入已验证的扩展能力，例如额外价格视图 |

## 普通回测与严格研究需要区分

| 路径 | 主要用途 | 输入与边界 |
| --- | --- | --- |
| `LegacySimulator`、兼容研究计算 | 复用工作台已有策略和矩阵语义 | 调用方准备旧格式表及信号；部分成交量仍使用“手” |
| 严格研究入口 | 对固定快照、历史可知性、执行与环境做显式检查 | 需要适用的事实、规则、价格视图和归档输入 |

使用同一个包名不代表两条路径具有完全相同的保证。严格模式不能把“收盘后形成的信号”默认视为已在同一收盘价成交，也不能把当前重建的数据自动当成真实历史版本。具体支持的成交时点和数据范围见包 README。

## 准备、运行与重放

典型 CLI 顺序如下。这是流程示意，需要先按接口说明准备请求、策略定义和便携快照；不是无需输入即可运行的完整示例。

```bash
tivelo-backtest request-schema
tivelo-backtest prepare --request ./request.json --definition ./strategy \
  --snapshot ./portable-snapshot --output ./run
tivelo-backtest run --run ./run --snapshot ./portable-snapshot --output ./result
tivelo-backtest inspect --archive ./result
tivelo-backtest result-replay --archive ./result \
  --snapshot ./portable-snapshot --output ./replayed
```

`prepare` 检查并归档输入，`run` 执行归档副本。修改原策略文件不会自动改掉已准备的任务。归档里的运行锁保存内容身份；要重放仍需保留相符的快照、运行环境及任务使用的扩展，不能只留下一个收益截图。

可信 Python 策略以代码方式执行，CLI 不提供安全沙箱。受控 JSON 策略有不同的验证入口，不能混称为任意 Python 的隔离执行。

## TSP 如何调用

工作台普通策略回测使用兼容接口；研究任务由 `backend/app/services/engine_jobs/` 负责准备、调度和展示结果，实际引擎执行委托给独立包。引擎计算本身不负责网页进度条、用户配置和数据源设置。

完整库示例、命令、模式与限制见 [Backtest README](../../../packages/tivelo-backtest/README.md)。工作台操作见[引擎研究任务](../../development/engine-platform/workbench-research-jobs.md)，结果验收见[回测证据](../../validation/backtest-evidence.md)。
