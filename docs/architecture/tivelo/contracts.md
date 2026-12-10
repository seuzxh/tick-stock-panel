# Contracts：公共契约

`tivelo-contracts` 定义组件之间传递的模型、协议和校验规则。它让数据源、读器、市场规则和回测实现使用相同的字段含义，不负责获取行情、运行回测或保存数据库。

源码目录：`packages/tivelo-contracts/src/tivelo_contracts/`。Python 导入名：`tivelo_contracts`。

## 主要组成

| 模块 | 用途 |
| --- | --- |
| [data.py](../../../packages/tivelo-contracts/src/tivelo_contracts/data.py)、[facts.py](../../../packages/tivelo-contracts/src/tivelo_contracts/facts.py) | 行情、证券、公司行为、数据版本、快照及物理字段定义 |
| [protocols.py](../../../packages/tivelo-contracts/src/tivelo_contracts/protocols.py) | 数据读器、市场和执行等组件接口 |
| [market.py](../../../packages/tivelo-contracts/src/tivelo_contracts/market.py) | 交易条款、价格界限、费用和历史有效性 |
| [execution.py](../../../packages/tivelo-contracts/src/tivelo_contracts/execution.py) | 回测请求、运行锁、订单、账户及结果相关模型 |
| [definitions.py](../../../packages/tivelo-contracts/src/tivelo_contracts/definitions.py)、[artifacts.py](../../../packages/tivelo-contracts/src/tivelo_contracts/artifacts.py) | 策略定义制品、文件摘要和归档清单 |
| [capabilities.py](../../../packages/tivelo-contracts/src/tivelo_contracts/capabilities.py)、[errors.py](../../../packages/tivelo-contracts/src/tivelo_contracts/errors.py) | 能力声明和公共错误类型 |
| [engine_releases.py](../../../packages/tivelo-contracts/src/tivelo_contracts/engine_releases.py)、[signatures.py](../../../packages/tivelo-contracts/src/tivelo_contracts/signatures.py) | 引擎发行描述、兼容性与签名相关契约 |
| [testing.py](../../../packages/tivelo-contracts/src/tivelo_contracts/testing.py)、[conformance.py](../../../packages/tivelo-contracts/src/tivelo_contracts/conformance.py) | 合成参考读器和协议一致性检查 |

## 为什么不能直接传工作台原表

公共契约显式区分价格基准、数量单位、发生时间、可知时间和版本。它不仅要求列名正确，还要求调用者能说明这些值代表什么。

| 内容 | 公共契约的约定 |
| --- | --- |
| 金额、价格、数量 | JSON 使用精确十进制字符串；不以浮点数代替精确数值 |
| 成交量单位 | 显式声明股、合约或其他单位，不隐含“手” |
| 比例 | 小数比例，例如 `"0.05"` 表示 5% |
| 事件与可知时间 | 带时区并归一到 UTC；交易日期仍按交易所归属 |
| 缺失与覆盖 | 空值、明确为空、不完整和错误分别表达 |
| 历史修订 | 先选 `as_of` 时已知的最新修订，再判断有效性 |
| 数据引用 | 指定版本和快照摘要，不在执行中隐式解析“最新” |

这些是 Tivelo 公共数据契约，不能据此推断 TSP v1 原表也采用相同单位和时间格式。

## 什么时候需要看这个包

实现新数据源或读器时，先核对数据模型和协议；实现新市场时，先核对市场及执行协议；排查请求校验失败时，查看 JSON Schema 和模型的跨字段限制。

[contracts-v2.schema.json](../../../packages/tivelo-contracts/schemas/contracts-v2.schema.json)列出字段、类型、枚举和必填项。Python 模型还检查时间顺序、OHLC 范围、覆盖合计和摘要等关系，仅通过 JSON Schema 不一定满足全部执行条件。

完整接口、参考读器示例及许可见 [Contracts README](../../../packages/tivelo-contracts/README.md)。
