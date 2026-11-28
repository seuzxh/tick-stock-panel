# GXQuotes 单股分钟 K 接入与验证

任务：QUANT-122。日期：2026-11-28。
状态：实现待审核，未部署。

## 范围与确认

用户确认评论：`01a220bb-7ac3-7d93-bb4e-7e76bc61b3ee`。
确认先交付单股分钟 K，暂缓个股和指数快照。
原任务的快照验收项本轮不宣称完成。
QUANT-137 仍负责时间解释和新鲜度要求。
全市场分钟归 QUANT-140，路由治理归 QUANT-145。

本轮采用既有外部插件扩展方式，属于 L2 接入。
只增加 `gxquotes_minute`，避免覆盖其他能力包。
不改数据库结构、路由默认值或生产配置。
未新增依赖，测试环境按既有锁文件安装开发依赖。

## 固定依据

| 对象 | 固定版本与路径 |
| --- | --- |
| TSP | `2b1dfeedb56499ac1bf483f0802085df210ca8a1` |
| GXQuotes | `2bbda33a940d6a53a1a5a0ece12191add03a4541` |
| 方案 | `2b9be6adb4c70c75667d8064c9d60033c9109e3e:docs/gxquotes-integration-research.md` |
| 能力清单 | `ee8d02ce03e2e3779f36a6ff5abd2344a19d72b1:docs/gxquotes-capability-matrix.md` |
| 协议实现依据 | GXQuotes `tzt_api/_base.py`、`tzt_api/_transport.py` |
| 正式项目文档 | GXQuotes `docs/API/接口功能清单.md`、`docs/API/中焯官方文档/通用业务接口文档_v197.txt` |

实现位于 `examples/gxquotes-minute/`。
测试位于 `backend/tests/test_gxquotes_minute.py`。
沿用 `plugin_api_version: 1` 与 Provider 分钟接口。
采用宿主已有 HTTP 库，避免新增 SDK 依赖。
字段验证不沿用原客户端的缺字段补零行为。

## 请求与字段映射

请求 `GET /reqxml`，`Action=10002`、`klinetype=501`。
使用 `cqtype=0` 明确取原价。
沪市场为 `1`，深市场为 `0`，代码保留前导零。
`501.count=-1500`，通过 `501.locator` 向前翻页。
只接收 `ErrorNo=0` 和单证券 `Min1KLine` 列表。

| 原始字段 | TSP 字段 | 转换 |
| --- | --- | --- |
| 请求证券键 | `symbol` | 保留市场后缀 |
| `Time` | `datetime` | 14 位北京墙钟，无时区 |
| `OpenPrice/HighPrice/LowPrice/ClosePrice` | `open/high/low/close` | 除以 1,000,000 |
| `PeriodVolume` | `volume` | 股除以 100，保留零股小数 |
| `PeriodTurnover` | `amount` | 除以 10,000，缺失保留空值 |

仅支持沪深股票键及一分钟周期。
其他资产和周期明确报错。
这是本轮核验范围约束，不代表网关不支持。
快照与全市场分钟不声明，卡片描述注明暂不可用。

## 时间、覆盖与新鲜度

带时区窗口先转北京时间，无时区窗口按北京墙钟解释。
分钟结束时刻限于 09:31—11:30、13:01—15:00。
午夜起始窗口按当日首根 09:31 判断分页覆盖。
请求结束时间不超过当前已结束分钟。
未来分钟被过滤，旧日记录不改写成今日。
不合成午休、停牌或缺失分钟。

最多请求 20 页，每页最多 1500 条。
按时间去重并升序输出；重复时间数据冲突时报错。
缺少游标、重复游标、空后页或达到上限均明确失败。
首个响应为空时返回标准空帧，不据此推断停市。
不保证供应方返回的窗口内没有缺行。
停牌、权限不足和合法空数据仍需网关证据区分。

未实测历史深度，因此不填写 `minute_history_days`。
宿主可能显示较长历史选项，无法覆盖时明确失败。
不宣称固定盘中时延，也不以请求时间替代行情时间。
允许延迟判据与真实盘中样本仍待后续核验。

## 异常、同步与缓存

每请求超时 10 秒，不自动重试。
同一加载模块用锁保证请求间隔至少 0.1 秒。
此值来自客户端约束，不代表账号配额。
限频、超时和业务错误抛出 `ProviderRequestError`。
异常不包含网关地址或原始响应。
插件直接请求 GXQuotes，不调用 TickFlow、Fuyao 等旧源。
插件不持有行情缓存。
全局路由锁定和旧源禁用由 QUANT-145 等任务负责。
安装本包不自动迁移其他行情入口。

`iter_minute` 逐证券交付标准帧。
每页前调用进度回调，取消异常原样传播。
单股分页完成前不交付该股部分结果。
此前已成功证券由宿主保留。
重新同步沿用 Parquet 合并与查询视图刷新。
测试确认失败后恢复及重复同步不增加重复行。
`get_minute` 保留旧调用契约，汇总迭代结果。

插件沿用宿主加载、能力注册与实例释放机制。
未配置地址时，卡片显示不可用原因。
真实 `sync_minute_batch` 入口测试验证错误上报。
测试把 TickFlow 客户端替换为立即失败的断言。
故障及恢复过程均未触发该断言。

既有数据未迁移或清理，切源前须隔离旧源数据。
临时目录测试不证明生产存量没有混源。

## 复现与检查状态

在 `backend/` 执行：

```sh
uv run --frozen --extra dev pytest tests/test_gxquotes_minute.py tests/test_minute_provider_stream.py tests/test_minute_source_guard.py tests/test_minute_timezone_contract.py -q
uv run --frozen --extra dev ruff check tests/test_gxquotes_minute.py ../examples/gxquotes-minute/provider.py
```

仓库根目录执行 `git diff --check`。
最终执行输出见附件 `quant-122-validation.txt`。

已验证：新增测试先因缺少实现失败。
边界补测复现了午夜窗口和空后页问题，随后修复。
新增 33 项测试通过，涵盖字段、时间、分页、空数据、
缺数、限频、超时、恢复、取消、加载及持久化。
全部测试使用构造数据，无真实网关请求。
含相关分钟回归共 73 项通过，静态检查通过。
自查另补深证指数误传股票入口的回归测试。
复现并收紧代码校验后，指数在请求前被拒绝。

未验证：真实网关、盘中时延、部署及进程重启。
未改前端，未运行前端构建。
作者已自查，独立审核待 Review 执行。

## 交付、兼容与回滚

交付插件 ZIP、源码补丁、本文和验证日志。
用户已授权提交、推送和创建 PR。
授权评论：`01a220df-a8b2-7c24-b1ef-e3b4ded1d5c8`。
实际提交与 PR 链接以本任务最终评论为准。
提交前已重放到 `main@ba53d5b6`。
除上述 73 项外，新增执行旧源路由回归：
`tests/test_provider_routing_no_fallback.py`。
合计 98 项通过，Ruff 与差异检查通过。
补丁基于上述固定版本，不含依赖锁变更。
调用方继续使用既有分钟接口。
升级宿主后需复测插件加载和同步入口。

安装与配置步骤见插件 README，部署仍须单独授权。
回滚前先暂停同步，再明确选择下一来源。
不依赖卸载后的默认来源作为自动回退。
存量数据须按来源识别，清理另行授权。
快照恢复开发前仍须解决 QUANT-137。
