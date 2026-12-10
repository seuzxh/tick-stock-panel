# 龙虎榜与竞价专题状态

2026-12-07：龙虎榜已接入 AKShare / 东方财富的总榜、机构榜和每日营业部汇总。异动页已接入项目规则的竞价扫描卡片及已验收分区只读接口；GXQuotes 竞价字段尚未完成现场验收，采集器保持默认关闭。旧竞价基准接口继续明确返回不可用，不恢复退役来源。

两个专题均从实现基线 `ba69ccc09ef428848e93c56d37908319d2423276` 的独立 worktree 开发。设计与范围见[设计说明](../design/superpowers/specs/2026-12-07-market-special-data-recovery-design.md)、[龙虎榜计划](../design/superpowers/plans/2026-12-07-akshare-dragon-tiger.md)及[竞价扫描计划](../design/superpowers/plans/2026-12-07-gxquotes-auction-scan.md)。

## 来源与契约

- 源码安装需 Python 3.11.5+ 和 `open-data` 可选依赖，使用固定 AKShare 1.20.74；插件未加载或缺少方法时显式降级。
- 专题通过已加载的 `get_provider('akshare').get_dragon_tiger_day(date)` 请求，不随九项通用行情路由切换，不声明新的 `dragon_tiger` dataset。
- SDK 三接口：`stock_lhb_detail_em`、`stock_lhb_jgmmtj_em`、`stock_lhb_hyyyb_em`。各接口的起止日期相同；复用 SDK 对全部返回页的遍历，没有逐股席位 N+1 查询。整组三榜共用一个可取消的隔离工作进程，30 秒超时；SDK 日志与异常原文不会传给 API。
- REST 入口仍是 `GET /api/market-recap/dragon-tiger?date=YYYY-MM-DD`，非法日期仍为 HTTP 400，其余业务状态为 HTTP 200。默认日期为北京时间今天。
- `all`、`org` 保留 `stock_items/count/stock_count/trade_date`，新增 `skipped_count`；`count` 为原始行数，`stock_count` 为原始代码去重数，均在市场映射过滤前计数。
- 按本地 `repo.get_instruments()` 的完整证券代码唯一匹配交易所，未知或多义代码跳过并报告数量；不按代码前缀猜市场。缓存命中也重新匹配目录。
- 同股不同原因分别保留，`listing_reason` 为原始原因；仅明确日榜或连续三个交易日时赋 `range_days=1/3`，否则为空并显示“未知”。各行资金可能重叠，不应相加解释为市场总资金流。
- 金额为元；涨跌幅、净买额占总成交比从百分数除以 100，REST 与新缓存均为小数比率。机构榜的买入、卖出和净额均指机构口径，不按股票代码和总榜做不确定的原因连接。
- `brokerages.brokerage_items` 包含营业部正式名称、代码、买入/卖出/净额和买卖股票数，按净额排序。代码不保证唯一，保留各行。某侧股票数为零时允许该侧缺失金额为 `null`，界面和 AI 显示“—”，不凭空填零。净额及非零股票数对应的金额必须有效。三榜发布与读缓存时均校验买入减卖出等于净额，容差 1 元；缺失的零股票侧仅在校验中按零参与。
- `hot_money` 仅在前端类型中保留为旧客户端可选字段；AKShare 响应不填充，不推导游资别名、关联股票或逐股净额。

## 完整性、缓存与状态

新缓存目录为 `data_dir/dragon_tiger_akshare/date=YYYY-MM-DD.json`，含 `schema_version=1/source/rate_unit/trade_date/fetched_at/all/org/brokerages`。缓存保存经过校验且已转换为小数比率的三组行，HTTP 层再组织为上述榜单对象；不是上游原始响应。临时文件与目标文件在同一目录，写完、刷新后原子替换。读取重做日期、来源、版本、数值及三榜完整性校验；坏文件不当成成功缓存。旧 `data/dragon_tiger/` 不读取、不删除、不迁移。

总榜必须非空，三榜结构完整且所有行的日期一致。机构榜或营业部榜只有在完整带日期的总榜成功时才允许结构完整的零行。总榜空、裸空 DataFrame、当日 `TypeError` 均无法证明已经发布，不能写成“当日无上榜”。当前 SDK 不能可靠区分未发布与其他 `TypeError`，统一保守提示“可能尚未发布或请求失败”。

| 状态 | 判据 |
| --- | --- |
| `ok` | 目标日本地已知交易日的完整日榜或该日有效缓存 |
| `fallback_prev` | 目标日未取得完整日榜或为非交易日，返回不晚于目标日的上一期完整榜单，明确真实日期 |
| `no_data` | 目标日及以前没有本地交易日，也没有新源缓存候选日期；不等于零只上榜 |
| `source_unavailable` | 有候选日期，但插件不可用、请求失败、未发布或校验失败，且找不到可用榜单 |

候选日期来自本地日 K 分区与新源缓存。一次请求最多尝试三个本地交易日的上游抓取，此后仍可读取更早成功缓存；无缓存且需要更早日期时显式选择日期。不会猜测节假日或拉取目标日之后的数据。缓存命中不请求网络；失败不覆盖成功文件。只读文件系统下仍可返回已验证的完整内存结果，但不会持久化。并发写入各自使用唯一临时文件，读取者只看到完整快照；不在实时线程内执行这些请求。

前端集中查询键为 `QK.dragonTiger(date)`，含 `akshare-v1` 来源隔离；浏览器端点超时为 100 秒，覆盖后端三次 30 秒请求和 10 秒余量；保留五分钟 staleTime，切换日期使用独立查询。旧前端刷新后加载新卡片。AI 使用市场总览实际解析的复盘日期，通过线程调用同一服务；只引用成功日榜及真实日期，回退时明确上一期，不把缺口编成当日结论。已保存的历史 AI 报告不改写。

## 竞价扫描接线与上线门槛

- 新入口 `GET /api/market-recap/auction-scan?date=YYYY-MM-DD` 只读同日已验收分区，返回 `state/trade_date/dates/rows/message` 及来源、规则和覆盖元数据。指定日期不回退；完整零命中、未采集、不可用各自有状态。异动页使用此入口，不再请求旧 `/auction-benchmark`，旧端点仍返回 `source_unavailable`。
- 扩展表 `ext_auction_scan/timeseries/date=YYYY-MM-DD/complete.json` 记录来源、规则版本、阈值、样本数、覆盖、失败批次数及 Parquet 校验值。写入先准备候选与新旧校验记录，再原子替换正式 Parquet；读取只接受当前字节匹配且规则受支持的分区。无标记、异源或校验失败的旧分区不会显示为成功。
- 发布门槛为当日 `[09:25,09:30)` 有效快照、零失败批次、总体及每个板块相对本地目录至少 95% 覆盖。筛选价格已确定为 09:25 `CallTrend` 末笔 `RefPrice`，以 `(参考价−昨收价)/昨收价` 计算涨幅；09:30 最终开盘价只作对照。竞价量比要求目标日前完整五个交易日的正成交量。默认规则是参考价较昨收涨幅至少 5% 且竞价量比至少 10；命中数不固定，不能称作同花顺筛选名单或继承旧回测收益。现有 `open_gap_pct` 字段与 `min_open_gap_pct` 配置键保留兼容，实际含义为 09:25 参考价涨幅。
- GXQuotes 尚未提供经过现场验收的稳定竞价快照方法；行情门面拒绝把通用 `open/last_price/volume` 擅自解释成竞价终值，因此按钮启用也不会发布未经核实的名单。扩展采集器保持默认关闭。
- 今日真实只读回查已取得全市场 56 批、5,582 只股票的 09:25 `CallTrend`，零失败；相对本地目录覆盖率约 97.21%，各板块均达到 95%。10 只抽样中 6 只末笔参考价与最终开盘价不同，符合已选价格口径的预期差异；09:30 首笔分时的 5,530 只正量证券与快照开盘价、竞价金额一致。下午回查仍不能证明早间实时价格和 `MatchedVol` 的可用时刻、映射及覆盖率，尚未通过生产验收。

详细参数、按板块计数、字段单位、测试与现场剩余步骤见[竞价扫描验收记录](gxquotes-auction-scan-acceptance.md)。

## 龙虎榜实际验证

2026-12-07 在独立工作区授权只读抽样，未读取用户数据目录、未调用行情网关、未保存原始响应：

| 2026-12-04 榜单 | 行数 | 去重代码 | 日期/名称/金额核验 |
| --- | ---: | ---: | --- |
| 总榜 | 87 | 76 | 全部日期一致、名称非空、买卖差与净额一致 |
| 机构榜 | 50 | 46 | 同上 |
| 营业部 | 237 | 234 | 同上；36 行买入金额为空、42 行卖出金额为空，对应股票数均为零 |

金额关系容差为 1 元，缺失侧仅在关系核验中按零参与，缓存和响应仍保留 `null`。总榜涨跌幅除以 100 的数值核验通过。样本不证明所有历史日期覆盖、持续可访问性或上游最终更正版本。

执行命令（仓库根目录）：

```bash
uv run --directory backend --extra dev --extra open-data pytest \
  tests/test_akshare_dragon_tiger.py tests/test_dragon_tiger.py \
  tests/test_auction_benchmark.py tests/test_market_recap_prompt.py \
  tests/test_ext_pull_pagination.py tests/test_open_data_plugins.py \
  tests/test_akshare_financials.py -q
pnpm --dir frontend exec vitest run src/custom/review/DragonTiger.nullThscode.test.tsx src/lib/api.dragonTiger.test.ts
pnpm --dir frontend build
git diff --check
```

- 后端上述定向与相邻插件回归：139 passed。包括三榜失败、字段/单位/日期、零行判据、未知/多义市场、同股多原因、历史/周末回退、未来缓存隔离、旧缓存隔离、并发完整发布、只读磁盘、REST 和 AI 日期传递。
- 前端组件与请求封装：10 passed。新增场景先失败再通过；模拟计时器验证 90 秒后回退响应仍能返回、100 秒超时仍能终止请求；保留旧空 `thscode` 渲染与点击兼容。Vitest 有既有 React Router 和 jsdom `window.scrollTo` 提示。
- `pnpm build` 成功；保留既有 Browserslist 过期和大资源块提示。
- Ruff 对改动范围检查通过，命令级仅豁免基线已存在的 API 三条 `B904` 及 `market_recap.py` 的 `UP035/I001/RUF100`；没有修改项目检查配置。`git diff --check` 通过。
- 临时 FastAPI 真实 REST + Vite 卡片联调通过：加载、日期切换、排序、三榜切换、回退真实日期、刷新、无本地交易日、源不可用、传输错误和重试控件；后端数据来自替身与隔离临时目录。
- Chromium 中使用合成数据检查收起/展开、总榜/营业部切换及窄屏布局；组件测试覆盖排序和不丢行；无页面异常或页面级横向溢出。截图仅含合成数据：[修改前总榜](../design/superpowers/evidence/akshare-dragon-tiger/before-stocks.png)、[修改前第三页](../design/superpowers/evidence/akshare-dragon-tiger/before-brokerages.png)、[浅色总榜多原因](../design/superpowers/evidence/akshare-dragon-tiger/after-light-stocks.png)、[深色营业部](../design/superpowers/evidence/akshare-dragon-tiger/after-dark-brokerages.png)、[窄屏营业部](../design/superpowers/evidence/akshare-dragon-tiger/after-narrow-brokerages.png)。

## 兼容边界与剩余风险

龙虎榜接线属于 L3 小范围改动：修改既有服务/API 调用参数、插件专题方法、卡片和 API 类型；不新增通用行情路由、用户偏好或数据库迁移。旧竞价基准仍返回 `source_unavailable`；独立竞价扫描的接线及验收状态见上节。

未部署，未在用户真实证券目录或生产 AI 模型上联调；浏览器检查使用合成样本，真实接口仅做只读字段验证。未执行全仓测试、跨操作系统 GUI 验证或长时限流实验。上游首份完整榜单缓存后不自动覆盖后续更正；冷缓存回退最多三次网络请求（单次 30 秒）。总榜真实零行因缺少发布证据会保守显示不可用，这是明确限制。

上游升级须复核 AKShare 中文字段、分页、缺失值、日期语义，及 `get_dragon_tiger(repo, target)` / `build_recap_context(repo, target)` 的调用方。`_local_trading_days` 保留供扩展回填使用。回滚龙虎榜接线会恢复不可用提示，新缓存可留存；不需要删除用户数据，也不会重启退役来源。两个专题尚未部署。

## 独立复审与修复

独立只读复审基于 `ba69ccc..e7272d21`，原结论为“修改后合并”：P1 金额缺少恒等关系校验、P2 浏览器 30 秒超时早于后端回退预算。作者分别新增 6 个后端失败用例和 2 个请求封装失败用例，观察失败后修复；最新上述回归 139 / 10 项通过。坏缓存金额不能再进入榜单，零股票侧的合法缺失仍保留 `null`。修复后由作者按失败用例复核，未宣称再次独立复审或已经合并。

非阻断 P3 暂缓：达到三次网络抓取上限后，服务仍可能对较早本地交易日尝试打开不存在的缓存文件；只会增加文件系统探测，不新增上游请求。后续可只遍历已枚举的缓存日期。

龙虎榜独立复审未覆盖竞价扫描；竞价扫描的独立验证与剩余风险见上节及其验收记录。生产上游持续可用性仍需跨日观测。
