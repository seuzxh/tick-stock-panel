# 交易日历与盘中状态

交易日判定与实时行情分开配置。周末直接判定休市，工作日仅查询已选日历。首次使用时，已配置且可用的 Fuyao 日历继续保留，其他工作台默认使用 BaoStock。显式关闭后不自动选用其他来源。

| 结果 | 含义 | 处理方式 |
| --- | --- | --- |
| `True` | 已确认交易日 | 缓存 1 小时，同时检查交易时段 |
| `False` | 已确认休市 | 工作日休市结论缓存 30 分钟，跳过盘中取数 |
| `None` | 缺日历、请求失败或覆盖日期不足 | 缓存 5 分钟，保留时段和行情时间校验 |

日期使用北京时间。缓存同时按来源和日期区分。`cached_verdict` 只读缓存，并发探测共享一次请求。请求期间切换日历时，过期结果不再发布。

GXQuotes 指数日线用于查行情，不能单凭某个指数当天没有数据判定休市。若交易日没有更新，请在设置中核对日历来源、网关授权、行情时间和实时开关，再检查目标证券是否停牌。

实现见[交易日判定](../backend/app/services/trading_day.py)和[BaoStock 参考数据](../backend/app/plugins/baostock/reference.py)。核验可运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_trading_day.py tests/test_baostock_reference.py -q`。
