# GXQuotes 09:25 竞价扫描验收

## 当前结论（2026-12-07）

**已完成今日真实历史回查与批量覆盖验证；完整生产验收仍未通过，采集器保持默认关闭。** 本轮已使用授权环境配置成功请求网关，不再存在上一轮“无配置、未请求、沙箱阻断”的执行条件。网关、令牌和原始响应均未写入仓库；只读核验未写入生产分区、成功标记或修改配置。

**产品口径已确认：筛选价格采用交易日 09:25 的 `CallTrend` 末笔 `RefPrice`，计算 `(09:25 RefPrice − 昨收价) / 昨收价`，阈值为 5%。** 该指标在页面和 AI 摘要中称“09:25 参考价涨幅”；存储字段 `auction_price`、`open_gap_pct` 和配置键 `min_open_gap_pct` 为保持现有契约兼容而保留，其语义按本段执行。09:30 最终开盘价仅作对照，不参与筛选。竞价量比仍需单独验收 `MatchedVol` 的实时字段映射、单位和前五日基准。

- 【实测确认】今日属性 46 `CallTrend` 可通过单股 10001 和批量 10000 回查，五个板块样本均成功。全市场 56 批返回 5,582 只、1,121,982 条记录，全部最后时间为 **2026-12-07 09:25:00**，零失败批次、零重复证券、零异常数组。
- 【实测确认】相对独立本地目录，经明确退市名称剔除后的分母为 5,740；同标识有效历史记录 5,580，覆盖 **97.21%**，各板块 **95.03%–100%**。本地目录 `as_of=2026-11-30`，不是今日实时证券目录；覆盖结论限于此分母，不能据此宣称当前可交易证券已完全核清。
- 【实测确认】46 的末笔参考价与最终开盘价存在差异：全市场仅 2,322/5,582 相同，十只样本中 6 只价格不同；这是已选 09:25 参考价口径下的预期差异。十只样本中 9 只 `MatchedVol` 与 09:30 首个盘中分时点的量不同，不能用后者替代竞价量。
- 【实测确认】属性 43 `TrendOp` 的同日 **09:30 首点**也可批量回查。5,530 只正量证券，其首点价格全部等于当前快照开盘价、金额全部等于 789 `CallTurnover`。这是可继续验证的历史开盘竞价路径，不是“下午所有数据都不可用于验收”。
- 【未验证】早间 09:25–09:30 的实时返回集合、时戳、失败批次，以及 43 首点何时可取得、09:30 标签与真实竞价成交时刻的关系、盘后修订语义仍没有现场或独立协议证据；此前完整五交易日量基准和真实页面/扩展表/AI 链路也未在本轮验收。不得将首点时间改写成 09:25 来满足现有发布窗口。

## 请求、业务状态与实际结构

依据：官方《通用业务接口文档 v197》“参数格式说明”“基础数据接口（多股票）10000”“分时接口（单股票）10001”“K线接口（单股票）10002”；《行情 3.0 股票属性 ID v1.229》§1.2、§2；《市场序号列表 v1.28》。复用已推送 `fad10685` 的 Client、证券身份解析、稳定目录分页及批处理方式，每次请求开始间隔至少 0.1 秒，每批最多 100 只，无全市场逐股 N+1 请求。

| 实测阶段（北京时间） | 请求 | 业务与结构检查 |
| --- | --- | --- |
| 14:40:46–14:40:55，五板块各两只 | 10 次 10001、10 次 10002、1 次 10000 | 21 次 HTTP 200；21 次均未返回 `ErrorNo/errorno`；按日期索引、字段类型、证券身份及时间逐项验结构 |
| 14:42:03–14:43:02，全市场 46 与快照 | 56 次目录分页后，56 批 10000 | 112 次 HTTP 200；112 次无业务错误号字段；目录 `max/start`、顺序、数量、唯一性及每批证券集合、列长度均通过 |
| 14:43:49–14:43:59，全市场 43 首点 | 56 次目录分页后，56 批 10000 | 同样 112 次 HTTP 200、无业务错误号字段；全部首点日期及结构有效 |
| 14:44:47–14:44:55，43 差异分类复验 | 重新读取目录及 56 批首点 | 再次 112 次 HTTP 200、无业务错误号字段；前轮差异全部归入零量证券，见下文 |

【实测确认】这些成功响应**省略错误号字段，并非显式返回 `ErrorNo=0`**。Client 仍检查两种大小写的错误号并拒绝非零值；本轮的有效性来自实际业务结构和日期检查，而不是仅凭 HTTP 200 或错误字段缺省。原始响应只在进程内处理，未保存。

| 查询 | 已执行的关键参数 | 实际结构与时间 |
| --- | --- | --- |
| 单股竞价历史 | `Action=10001, trendtypes=46, date=20261207, daycount=1, outtype=1`，显式 `code/market` | `CallTrend[证券下标][记录]`；字段 `Time/RefPrice/MatchedVol/NonMatchedVolBuy/NonMatchedVolSell` 均为整数。10/10 样本 `marketdate=20261207`，`46.dayindex=[[[20261207,201]]]`，记录 09:15:00–09:25:00，恰好一条 09:25，无重复时间 |
| 单股原价分钟 | `Action=10002, klinetype=501, 501.count=-1000, cqtype=0, props=0\|1\|2, outtype=1` | 返回 `Min1KLine[证券下标][记录]`、`HqDate/Time/OpenPrice/HighPrice/LowPrice/ClosePrice/PeriodVolume/PeriodTurnover` 等。验证证券身份后，按实际 `Time` 裁剪今日并核对 `HqDate`；10/10 样本均得到 221 根 09:31–14:41，无 09:25 分钟条。未用只适用于日 K 的日期参数假定分钟范围 |
| 批量竞价历史及当前快照 | `Action=10000, props=0\|1\|2\|4\|5\|10\|12\|13\|18\|30\|34\|46\|579\|788\|789\|595, 46.date=20261207, 46.daycount=0`，显式 `codes/routemarkets/count/outtype=1` | 按 `StockCode/MarketSN` 对齐证券数组；10/10 抽样的整条 46 数组与单股请求一致。全市场实际记录时间均同日；不能仅相信请求参数 |
| 盘中分时首点 | 单股 `10001, trendtypes=43\|46, date=20261207, daycount=1`；批量 `10000, props=0\|1\|2\|5\|43\|789, 43.date=20261207, 43.daycount=0, 43.locator=0, 43.count=1` | `TrendOp` 字段 `Time/LastPrice/AvgPrice/Volume/Turnover`，均为整数。批量每证券恰好一条 **20261207093000**；十只首点与单股一致 |

【实测确认】市场序号 0（深主板/创业板）、1（沪主板/科创板）、103（北交所）均有有效今日数据；未将文档声明的市场支持直接当作部署能力。

## 单位与价量对照

【文档确认】价格原值除以 `10^6` 得元，量型原值为股、除以 `100` 得项目手数，金额原值除以 `10^4` 得元，788 百分比原值除以 `10^5` 得小数比例。18 `RefPrice` 定义为参考/虚拟成交价；789 `CallTurnover` 定义为取首个分时金额的竞价金额，579 `CallInfo` 定义为竞价信息数组。

【实测确认】按上述缩放，十只首分钟的“金额÷股数”均落在该分钟低高价范围；全市场 43 首点“金额−价格×股数”为 **−0.49 至 +0.50 元**，5,129 只严格相等。该差异与金额取整相容，但本轮未独立证明服务端取整算法，不增加推测性补偿。`needtitle=1` 的单股探针未返回子字段单位标题；46 子字段按协议价格/量口径对照，不以字段同名或数值相近宣称已经证明最终成交语义。

以下仅保存差值，不包含原始证券响应或价量行。S1–S10 是两只/板块的匿名样本。价格差取“09:30 首点价格−09:25 RefPrice”，与“首分钟开盘价−RefPrice”“快照 Open−RefPrice”完全相同；量差均已转为手。

| 样本 | 板块 | 开盘价格差（元） | 09:30 首点量−MatchedVol（手） | 首分钟量−MatchedVol（手） | 789 金额−RefPrice×MatchedVol（元） |
| --- | --- | ---: | ---: | ---: | ---: |
| S1 | 沪主板 | -2.00 | +3.00 | +1302.13 | +282400.00 |
| S2 | 沪主板 | -0.01 | +33.00 | +15863.00 | +21779.00 |
| S3 | 深主板 | +0.00 | +1148.00 | +25399.59 | +1394820.00 |
| S4 | 深主板 | +0.00 | +8086.00 | +84357.00 | +2288338.00 |
| S5 | 创业板 | -0.45 | +625.83 | +10059.29 | +12521641.35 |
| S6 | 创业板 | +0.02 | +1139.00 | +34689.44 | +2086509.12 |
| S7 | 科创板 | +0.00 | +86.63 | +6552.13 | +1117527.00 |
| S8 | 科创板 | +0.08 | +56.00 | +3560.45 | +195621.96 |
| S9 | 北交所 | +0.00 | +0.00 | +218.60 | +0.00 |
| S10 | 北交所 | +0.04 | +1.00 | +132.02 | +4495.68 |

【实测确认】10/10 的下午当前参考价恰与该样本的 46 末笔相等，但这只说明本次字段保留值，不能推广为 09:25 实时现场映射。同期最新价相对末笔参考价差为 −1.31 至 +9.03 元，累计量差为 +8,157.52 至 +4,470,462.78 手。首分钟量、下午累计量均不能替代竞价撮合量。

【实测确认】全市场比较：46 末笔价与快照 `Open` 相等 2,322 只，与当前 `RefPrice` 相等 5,523 只；789 金额严格等于“末笔参考价×撮合股数”694 只；当前累计量与末笔撮合量相等 **0 只**。579 `CallInfo` 在 5,582 只全部为空，不能作为本轮替代来源。

【实测确认】43 首点的 5,530 只正量证券全部满足“首点 LastPrice=快照 Open”“首点 Turnover=789 CallTurnover”。其余 52 只首点量为零：52 只 789 为负值，45 只首点价与快照开盘价不同，其中 4 只快照开盘价为负值；不能把负值填零后混作已验证成交样本。十只抽样中 9 只首点额严格等于价×量，另 1 只差 +0.20 元。

## 全市场覆盖：历史记录与下午快照分开

【实测确认】独立本地目录原有 5,895 只 A 股模式证券，`as_of=2026-11-30`；剔除名称明确含“退”的 155 只后，以 **5,740** 为保守分母。未为了提高覆盖率删除其他本地缺口。网关 `JHSASH` 的稳定代码排序分页得到 **5,582** 个唯一身份，其中 2 个不在该本地分母内、本地另有 160 个不在网关目录中，故分母交集覆盖数为 5,580；未将 5,582 直接除以本地分母来夸大覆盖。

| 板块 | 本地分母 | 网关目录/有效 09:25 数组 | 本地交集有效数 | 对本地覆盖率 | 09:25 正量数 | 09:30 首点正量数 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 沪主板 | 1789 | 1700 | 1700 | 95.03% | 1688 | 1689 |
| 深主板 | 1555 | 1494 | 1494 | 96.08% | 1488 | 1489 |
| 创业板 | 1420 | 1411 | 1411 | 99.37% | 1404 | 1405 |
| 科创板 | 619 | 619 | 618 | 99.84% | 602 | 604 |
| 北交所 | 357 | 358 | 357 | 100.00% | 341 | 343 |
| 合计 | 5740 | 5582 | 5580 | 97.21% | 5523 | 5530 |

- 【实测确认】46 回查：56 批、零失败，证券及列长度完整，零重复证券；5,582 条证券数组均为 201 条同日、递增且不重复的时间记录，末条均为 09:25，昨收价有效；其中 5,523 条末笔为正量，59 条为零量。覆盖率包含结构有效零量记录，不等于有成交证券占比。
- 【实测确认】43 首点回查及复验：各 56 批、零失败，每证券一条同日 09:30 记录；分母交集与上述覆盖率一致。其 52 只零量记录与 46 的 59 只零量记录不是可互换的终态证据。
- 【实测确认】同轮当前快照：5,582 行 `HQDateTime` 均同日，范围 **14:42:03–14:42:59**，缺时间戳 0，落在 `[09:25,09:30)` 的行 **0**。四只带停牌状态。该轮逐批取得，不能冒充同一瞬间的原子快照，更不能填入早间现场覆盖率。

## 门槛更新与剩余阻断

| 门槛 | 今日证据结论 |
| --- | --- |
| 今日竞价历史、分钟及五板块可用性 | 已实测，结构与实际日期通过 |
| 历史竞价批量取数与覆盖 | 本次 46/43 回查均完成，零失败批次；相对上述本地分母总体及各板块均 ≥95%；本地目录仍需更新并核对身份缺口 |
| 09:25 价格口径 | 已选择 46 末笔 `RefPrice` 作为参考价；与最终开盘价不相等不构成阻断，仍须现场确认该价格可在发布窗口按原始时标取得 |
| 09:25 竞价量口径 | `MatchedVol` 与 09:30 首点量有明确差异；其实时映射、股→手单位和可用时刻仍待现场验收 |
| 43 首点作为最终开盘价对照 | 已验证其正量证券与 Open/789 的内部一致性、单位和批量覆盖；不进入 09:25 筛选，仍需确认 09:30 时标、早间可用时刻与修订语义 |
| 09:25–09:30 现场实时全市场状态 | 无法由下午再拉实时快照恢复；仍未验收 |
| 前五完整交易日量基准与真实页面/表/AI 对照 | 本轮未验证，离线测试不能替代 |
| 生产发布与默认开关 | 不启用；尚无已验收适配器，原时间与完整性门槛继续生效 |

历史批量数据已证明可回查路径确实存在。43 首点仅用于最终开盘价对照；不得改写成 09:25 时间戳或用来替代已选参考价。现有采集器只允许窗口内发布，此次只读验证不改变该产品行为，也不补录成功分区。

## 本轮检查与交付

- `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest tests/test_auction_scan_extension.py tests/test_auction_scan_api.py tests/test_market_recap_prompt.py tests/test_gxquotes_provider.py tests/test_gxquotes_gateway.py -q`（backend 目录）：**162 passed**。此前受套接字权限限制的 provider 用例本轮通过。
- 本轮仅修订验收文档；`git diff --check` 通过。应用实现、生产配置及默认关闭状态不变。
- 所有在线请求只读；仓库只保留字段、单位、时间范围、差值与计数，没有网关、密钥或原始响应。

## 下一交易日只读现场验收步骤

1. 在使用目标部署已有授权配置的后端环境操作。网关及令牌只由现有环境/配置读取，不写命令记录、文档、日志、测试或提交。关闭 HTTP 调试日志，捕获异常只记录类型与失败计数，不输出异常全文或原始响应。
2. 确认北京时间交易日，09:25:00 开始、09:30:00 前结束；采用半开窗口 `[09:25,09:30)`，09:30 已进入连续竞价。读取本地 `repository.get_instruments()` A 股目录，剔除明确非正股、已退市记录，保存分母总数与沪主板/深主板/创业板/科创板/北交所分母计数。
3. 使用已配置的 `Provider.get_realtime()` 一次完整全市场轮次（复用 `_batches` 和 `_snapshots`，每批最多 100，只读 Action 10000）。在只保留内存的观察器中统计请求批数、失败批数、返回证券数、重复/缺失证券数、报价时间最小/最大值、无时间戳数、窗口外行数、每板块有效覆盖数。失败不重用前轮结果，也不向扩展表写入。
4. 在同一窗口按本地目录从五个板块各抽取至少一个有成交样本，最多十只；只对这些样本执行 Action 10001，参数 `code=<代码>, market=<明确市场序号>, trendtypes=46, date=<当日YYYYMMDD>, daycount=1, outtype=1`。请求间隔至少 0.1 秒。未支持北交所须记录其分母和缺口；不以数千次逐股请求替代批量快照。
5. 在内存检查实际 CallTrend 结构，定位当天 09:25 最后一笔；对照官方结构确认时间字段、`RefPrice` 元换算及 `MatchedVol` 股→手换算。逐样本验证归一化 `auction_price` 等于同股同日 09:25 `RefPrice`，并记录其与快照 `open` 的差值，不要求二者相等；单独验证 `auction_volume` 是否对应同一时点 `MatchedVol`。同时观察 43 首点何时出现及何时稳定，保留真实时间标签；摘要只记录板块、时间范围、数量、差值范围、是否一致和差异原因，不保存证券原始行或响应。
6. 门槛：零失败批次；所有被接受行均同日且在窗口内；相对本地目录总体及各支持板块覆盖率均 ≥95%；每个样本的 09:25 参考价、撮合量各自映射一致或有可核验解释；量基准来自目标日前完整五个有效交易日。与最终开盘价不同不判为价格映射失败。任何失败、未知单位或空板块都不得签署通过。
7. 将脱敏计数和结论填入下表。若批量快照不能证明真实竞价语义，先实现并核验独立批量竞价字段，再重复现场验收。通过后另行提交适配器 `get_auction_snapshots` 的已验证字段映射及回归测试；目前 GXQuotes 未实现此已验收能力，行情门面明确拒绝，不能通过修改配置绕过。展示范围必须与验收板块一致。
8. 验收通过后再验证完整链路：扩展表与成功标记校验值一致、新只读接口/页面/指定日 AI 摘要的日期、价格和手数一致。零命中与采集失败分开验证；尚未完成的现场部分单列待验收；今日真实历史回查证据与离线测试均不得冒充现场结果。

| 项目 | 09:25–09:30 现场结果（不含上述下午回查） |
| --- | --- |
| 现场交易日/开始结束时间 | 未执行 |
| 本地目录分母/各板块分母 | 未采样 |
| 快照数量/失败批次/重复数 | 未采样 |
| 有效总体及各板块覆盖率 | 未采样 |
| 缺时间戳/窗口外行数 | 未采样 |
| 现场 09:25 参考价与 `auction_price` 映射 | 未验证；不要求等于最终开盘价 |
| 现场 `MatchedVol` 与 `auction_volume` 映射 | 未验证；不得以 09:30 首点量代替 |
| 页面、扩展表、AI 实盘对照 | 待现场验收 |
| 生产可用 | 否，默认关闭且行情门面拒绝未验收能力 |

## 离线界面证据

以下截图使用**合成数据与隔离 API 替身**，未连接行情网关，不能代替实盘门槛。
浏览器检查覆盖桌面浅色、窄屏深色、待验收与完整零命中；窄屏标题与按钮正确换行，表格可横向滚动。

- [修改前扫描卡片](assets/gxquotes-auction-scan-before.png)
- [修改后桌面](assets/gxquotes-auction-scan-desktop.png)
- [修改后窄屏深色](assets/gxquotes-auction-scan-narrow-dark.png)
- [待现场验收](assets/gxquotes-auction-scan-unavailable.png)
- [完整零命中](assets/gxquotes-auction-scan-empty.png)

## 离线验证记录（2026-12-07）

- 后端受影响模块：`test_auction_scan_extension.py`、`test_gxquotes_*.py`、`test_auction_scan_api.py`、`test_market_recap_prompt.py`、`test_auction_benchmark.py`、`test_ext_collector.py`、`test_ext_pull_*.py`、`test_ext_data_*.py`，`uv run --extra dev pytest ... -q`：368 passed（复审修复后的最终回归）。
- 前端完整 `pnpm --dir frontend exec vitest run`：133 文件、1004 passed。窄屏样式修复后竞价组件与页面 10 项再次通过。
- `pnpm --dir frontend build`：通过，保留既有资源块体积提示。
- 新文件及新增逻辑 Ruff 无新增告警；API、ext_pull、market_recap 的既有告警逐项与基线比较，无新增，未作无关清理。
- 浏览器：5 个合成场景，无页面异常、无视口横向溢出；窄屏标题折行问题经尺寸断言复现后修复。
- `git diff --check`：通过。以上均不证明实盘字段语义或覆盖率。

## 复审修复与实施取舍

一次独立全分支复审提出的五项重要问题均已修复，先复现失败再验证通过：

- 中断发布不能丢失上一成功分区：改为先准备最多两条校验记录、再原子替换规范 Parquet；覆盖提交前后进程中断和读写交错。
- 用户配置映射不能改变已验收证券、字段类型、行数或数值；不让通用去重静默丢弃命中。
- 指定日 AI 只读当日目录并在线程执行；日期证明缓存与 128 分区行缓存分开，131 日历史不反复读取全部内容。
- 公共量基准保留 60 个交易日的调用能力，扫描仍严格要求此前完整五个交易日。
- AI 标题改为“竞价扫描”，移除旧“盘前风向标”语义。

执行取舍及影响：

1. 按用户指令使用当前 `feat/gxquotes-auction-scan`，覆盖原计划旧分支名；不涉及其他 worktree。
2. 现场缺证据时只实现显式竞价契约，GXQuotes 能力缺失由行情门面拒绝；不能猜测普通快照映射，代价是现场通过并补适配器前没有新实盘结果。
3. 窗口采用 `[09:25,09:30)`，排除连续竞价起点；09:30 报价不可发布。
4. 前五交易日由当前权威日历证明，未知日历或任一日缺量均阻断；代价是数据不齐时不提供降级名单。
5. 将原计划的“先 Parquet 后标记”改为预备双校验记录和唯一 Parquet 提交点；这样中断保留已接受结果，要求读方按当前字节选择匹配记录。
6. 移除未使用的 GXQuotes 拒绝方法，由既有行情门面检测缺失能力；保持已知插件包指纹和安全白名单不变，现场实现能力时仍须按项目流程核验插件包。

7. 全量后端受本机 Python 运行时校验阻断，记录失败并按用户要求仅提交、推送功能分支；不修改安全校验、不合并，代价是全量集成验证仍待兼容运行时复跑。

复审遗留的次要项：`Dashboard.tsx` 的 Fuyao 权限提示仍提及旧“盘前风向标/竞价异动”；该提示不参与新扫描链路，本次未扩展修改范围。

## 全量后端补充验证：未全绿

原始全量命令因环境缺少 `pandas` 在收集阶段失败；随后在临时依赖环境补充 `pandas`、`requests`，没有修改项目依赖文件。最终命令：

```bash
uv run --directory backend --extra dev --with pandas --with requests python -m pytest -q
```

结果：**5699 passed、19 failed、58 errors、31 skipped、1 xfailed**（292.80 秒）。19 个失败栈均直接包含 `RUNTIME_MISMATCH` / `Runtime contains an unverifiable file`；58 个错误发生在引擎运行时准备阶段。本机 Homebrew Python 3.13 的标准库静态库是符号链接，现有 tivelo 运行时完整性校验拒绝该文件，相关 HTTP 流程返回 409。涉及的运行时校验代码未被本分支改动，未绕过校验、修改系统 Python 或扩大信任白名单。此结果不能表述为后端全量通过，需要在兼容运行时复跑。

首次扩大验证还发现额外的 GXQuotes 插件包指纹回归：已移除不必要的 Provider 方法，由行情门面检测能力缺失；最终 GXQuotes 全模块回归通过。没有更新包指纹白名单来掩盖差异。

<details>
<summary>最终失败用例与错误模块（仅测试标识，无原始响应）</summary>

- `tests/backtest/test_worker_process.py::test_strategy_stream_reuses_published_daily_snapshot_after_source_updates`
- `tests/test_engine_native_data.py::test_source_update_between_job_submission_and_spawn`
- `tests/test_engine_repository_daily.py::test_v1_writer_to_hosted_capture_and_independent_reader`
- `tests/test_engine_repository_daily.py::test_host_persists_decimal_source_location_and_replays_before_and_after_repair`
- `tests/test_engine_repository_factors.py::test_repository_writers_to_research_worker_and_both_free_backtest_views`
- `tests/test_engine_repository_factors.py::test_raw_factor_failure_reports_the_same_source_row_in_cli_and_workbench`
- `tests/test_engine_repository_minute.py::test_v1_minute_store_to_worker_and_standalone_minute_fills[False]`
- `tests/test_engine_repository_minute.py::test_v1_minute_store_to_worker_and_standalone_minute_fills[True]`
- `tests/test_engine_routed_daily.py::test_different_daily_and_factor_sources_reach_both_free_views_through_workers[dividends]`
- `tests/test_engine_routed_daily.py::test_different_daily_and_factor_sources_reach_both_free_views_through_workers[fuyao]`
- `tests/test_engine_routed_daily.py::test_different_daily_and_factor_sources_reach_both_free_views_through_workers[tdxquant]`
- `tests/test_engine_routed_daily.py::test_gx_capture_locks_gateway_and_dependencies`
- `tests/test_engine_routed_daily.py::test_capture_through_api_spawn_and_export[desk]`
- `tests/test_engine_routed_daily.py::test_capture_through_api_spawn_and_export[fuyao]`
- `tests/test_engine_routed_daily.py::test_capture_through_api_spawn_and_export[tdxquant]`
- `tests/test_engine_routed_daily.py::test_capture_through_api_spawn_and_export[gxquotes]`
- `tests/test_engine_routed_daily.py::test_new_observation_needed_only_for_unsealed_live_sync`
- `tests/test_engine_routed_daily.py::test_retry_after_publication_failure_reuses_sealed_facts[daily]`
- `tests/test_tivelo_execution_integration.py::test_published_data_snapshot_drives_the_independent_daily_runner`

| 错误模块 | 错误数 |
| --- | --- |
| `tests/test_engine_extension_fields.py` | 2 |
| `tests/test_engine_jobs.py` | 29 |
| `tests/test_engine_publication_schedules.py` | 6 |
| `tests/test_engine_schedules.py` | 15 |
| `tests/test_engine_trading_schedules.py` | 6 |

</details>
