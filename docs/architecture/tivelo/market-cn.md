# Market CN：中国股票市场规则

`tivelo-market-cn` 把中国股票市场所需的日历、历史交易条款、数量、价格和费用配置提供给执行引擎。它回答“这笔订单在这组明确规则下如何检查”，行情采集和策略选股由其他组件完成。

源码目录：`packages/tivelo-market-cn/src/tivelo_market_cn/`。Python 导入名：`tivelo_market_cn`；命令行入口：`tivelo-market-cn`。

## 主要组成

| 模块 | 用途 |
| --- | --- |
| [calendar.py](../../../packages/tivelo-market-cn/src/tivelo_market_cn/calendar.py)、[presets.py](../../../packages/tivelo-market-cn/src/tivelo_market_cn/presets.py) | 显式交易日历、版本化预设与日期范围编译 |
| [classification.py](../../../packages/tivelo-market-cn/src/tivelo_market_cn/classification.py) | 证券场所、板块、风险状态和上市阶段分类 |
| [rules.py](../../../packages/tivelo-market-cn/src/tivelo_market_cn/rules.py) | `CNTradingRules`：历史条款选择、可卖时间、数量、价格与费用计算 |
| [quantity_presets.py](../../../packages/tivelo-market-cn/src/tivelo_market_cn/quantity_presets.py) | 版本化申报数量及零股政策 |
| [price_presets.py](../../../packages/tivelo-market-cn/src/tivelo_market_cn/price_presets.py) | 按历史分类编译价格限制条款 |
| [fee_presets.py](../../../packages/tivelo-market-cn/src/tivelo_market_cn/fee_presets.py) | 费用来源与显式账户计费政策的编译 |
| [order_prices.py](../../../packages/tivelo-market-cn/src/tivelo_market_cn/order_prices.py) | 连续竞价限价申报所需的盘口基准及校验 |
| [adapter.py](../../../packages/tivelo-market-cn/src/tivelo_market_cn/adapter.py)、[profile_presets.py](../../../packages/tivelo-market-cn/src/tivelo_market_cn/profile_presets.py) | 保存市场配置、生成适配器请求并提供已安装工厂入口 |
| `legacy/` | 工作台兼容计算使用的旧规则辅助接口 |

## 输入和输出

输入包括历史证券规格、其生效及可知时间、明确的日历版本、规则配置、必要的原价参考和费用政策。输出是公共市场/执行协议下的规则对象及校验结果。

Backtest 通过 `tivelo.market_rules.v1` entry-point 组加载配置指定的市场适配器；本包提供 `tivelo.market.cn.cash-equity`。工厂 `adapter.create_rules` 从归档配置创建规则，不在运行中猜测缺失的券商佣金或交易日历。

## 为什么规则与回测分开

| 问题 | 主要负责组件 |
| --- | --- |
| 某日价格、成交量与证券状态来自哪里？ | Data 与数据源 |
| 该证券在当时适用什么交易约束？ | Market CN |
| 策略何时发出买卖信号？ | 策略定义及 Backtest 的策略执行 |
| 订单如何影响现金、持仓、成交和账本？ | Backtest，调用市场规则 |

分开后，同一份行情和策略可以绑定一份确定的市场配置，运行锁能够记录这次研究实际使用的规则。

## 当前支持范围如何判断

包中存在规则执行机制和有版本的预设，但不能据此推断所有市场、历史年份和账户类型均已覆盖。日历、证券历史、价格规则、费用、账户准入分别有适用范围；具体能力以选定配置和回测模式的准入检查为准。

证券分类不能仅按股票代码或当前名称推断历史状态；日历也不能用“周一到周五”替代。规则或证据缺失时应明确失败。这里说明软件组件职责，具体规则内容及来源见 [Market CN README](../../../packages/tivelo-market-cn/README.md) 和随包预设。

继续阅读：[工作台数据与市场契约](../../development/engine-platform/data-and-market-contracts.md) · [回测引擎](backtest.md)。
