# GXQuotes 竞价扫描接线 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用 GXQuotes 的 09:25 真实竞价数据支撑现有全市场竞价扫描，在异动页展示项目规则筛出的股票；移除旧同花顺风向标的误导性文案。

**Architecture:** 复用 `ext_auction_scan` 采集器、扩展表分区及 `abnormal.auction.extra` 页面入口。先验证实时批量快照与属性 46 `CallTrend` 的 09:25 语义，再校正适配层与采集发布门槛。增加只读竞价扫描接口，对页面与 AI 统一校验每日期分区完成标记。旧 `/api/market-recap/auction-benchmark` 保留明确不可用状态，不把新名单伪装成旧接口的同花顺名单。

**Tech Stack:** GXQuotes 行情 3.0、Python 3.11.5+、FastAPI、Polars、pytest、React、TypeScript、Vitest。

**Spec:** [龙虎榜与竞价专题恢复设计](../specs/2026-12-07-market-special-data-recovery-design.md)

## Global Constraints

- 在 `feat/gxquotes-default` 独立 worktree 实施；采集器保持默认关闭，直至 Task 1 的实盘门槛通过。
- 项目筛选价格口径已明确为 09:25 `CallTrend` 末笔 `RefPrice`，按其相对昨收价涨幅 ≥ 5% 且竞价量比 ≥ 10 筛选，命中数量不固定。09:30 最终开盘价只作对照，不能作为价格相等验收门槛；现有 `open_gap_pct`/`min_open_gap_pct` 字段名保留兼容。不声称复原同花顺私有名单或继承其历史收益结论。
- 只允许在交易日 09:25–09:30 发布当天完整扫描。历史属性 46 某些日期返回空，不能倒填或伪造扫描历史。
- 竞价量比使用竞价成交量（手）与**此前完整 5 个交易日**日均量（手），不能将股数当手数，也不能用少于 5 天的均量冒充 MA5。
- 失败、快照过期、批次不全、覆盖率不足时不写当天空分区；成功执行且确实零命中时才写有类型的空分区。每个成功日期须有可核验的完成标记，旧分区无标记不展示为成功。保留最后一次成功记录并显示真实日期。
- 项目提交用 `git commit -s`；网关地址、令牌、原始响应不得入库。

## Review Focus

- 现有 `scan_auction_snapshots` 取 `open`，否则 `last_price`，取 `volume` 计算竞价量；这些字段在 09:25 的 GXQuotes 实际含义尚未实盘核对（Task 1、2）。
- 现有 `_snapshots_all_stale` 只有“全部非当日”才拦截；同日 09:30 后、部分过期及缺时间戳也可能混入（Task 2）。
- 现有 `ExtCollectorResult(partial_errors=...)` 会先写入部分结果再记 `partial`；全市场名单不得将漏批结果当完整榜单（Task 2）。
- 旧 `BenchmarkCard` 仍发起不可用接口请求，并显示“5–6 只”与旧 60 日回测文案；必须移除（Task 3）。

---

### Task 1: 交易日 09:25 实盘语义验收

**Files:**
- Create: `docs/validation/gxquotes-auction-scan-acceptance.md`（只写字段、数值范围、计数和结论，不写敏感数据）
- Inspect: `backend/app/plugins/gxquotes/provider.py`、`backend/app/plugins/gxquotes/normalize.py`、`backend/app/extensions/market_access.py`

**Acceptance gate:** 在下一次实际交易日 09:25–09:30，用已配置的 GXQuotes 网关读取全市场 `realtime`，同时抽取沪、深、创业板、科创板及可用的北交所样本的属性 46 `CallTrend` 最后一笔；核对报价时间、`RefPrice`、`MatchedVol`、`open/last_price/volume` 的单位及含义。以本地可交易 A 股目录为分母记录覆盖率、失败批次数和各板块覆盖率。预设最低覆盖率 95%，并要求零失败批次、被接受行全部落在 09:25–09:30；未支持板块须在页面明确范围。抽样中竞价价、竞价量映射应一致，差异逐项解释；任何一项不通过，停止发布并保持默认关闭。

- [x] 写可重复的只读核验脚本或操作步骤，所有日志只保存脱敏摘要；前一日历史 `CallTrend` 样本只用于预检字段结构，不能代替 09:25 现场验收。
- [ ] 实盘记录样本时间、批量快照总数、按板块覆盖、失败批次和价量映射；比较属性 46 的 09:25 `RefPrice/MatchedVol` 与快照字段，不拿最终日 K 开盘价代替竞价价。
- [ ] 明确通过或不通过。若通用快照无法给出真实竞价价/量，先在 GXQuotes 适配器补独立竞价字段或补充已核验的批量请求，再重新验收；不要用逐股 10001 对全市场做数千次 N+1 请求。

### Task 2: 采集器只发布完整、当日且可计算的扫描

**Files:**
- Modify: `backend/app/custom/auction_scan/__init__.py`、`backend/app/extensions/market_access.py`、`backend/app/services/ext_pull.py`
- Modify if Task 1 requires: `backend/app/plugins/gxquotes/provider.py`、`backend/app/plugins/gxquotes/normalize.py`
- Test: `backend/tests/test_auction_scan_extension.py`、`backend/tests/test_gxquotes_provider.py`

**Interfaces:**
- Preserve: `scan_auction_snapshots(...) -> (rows, ScanStats)` 与 `ext_auction_scan` 的既有行字段。
- Require: 同日窗口内有可验证时间戳、无失败批次、覆盖率达标、竞价价量已确认、每只证券至少 5 个有效历史交易日量基准。

- [x] 先写失败测试：09:24/09:30 后/前日/缺时间戳、某批次失败、覆盖不足、竞价价与最终开盘价不同、量单位为股、MA5 只有 1–4 日、恰好 5% 与 10 倍边界；同时保留“完整扫描零命中”测试。旧分区无成功标记时不得回显为已验收历史。
- [x] 跑 `uv run --directory backend --extra dev pytest tests/test_auction_scan_extension.py tests/test_gxquotes_provider.py -q`，确认新增断言先失败。
- [ ] 将 GXQuotes 核验后的竞价价、撮合量和时间映射进稳定的快照契约；根据样本决定是否需要单独字段，避免将收盘价/最终开盘价误作竞价参考价。
- [ ] 在写入 `ExtCollectorResult` 前验证整批数据；有失败批次或质量门槛不达标时抛出可诊断错误，保留旧分区；仅完整扫描允许 `allow_empty=True` 与 `replace_partition=True`。量基准必须严格排除目标日并要求 5 个有效交易日。在扩展表成功原子写入后，为当日原子写入带来源、规则版本、样本数及 Parquet 校验值的完成标记；失败或旧的部分结果无标记。
- [x] 重跑测试，核对同一天重复调度的幂等、成功零命中与失败保留上次成功结果；DCO 签署提交。

### Task 3: 异动页使用真实扫描卡片

**Files:**
- Create: `backend/app/services/auction_scan_context.py`
- Modify: `backend/app/api/market_recap.py`、`frontend/src/lib/api.ts`、`frontend/src/custom/abnormal/Page.tsx`、`frontend/src/custom/auction-scan/AuctionScanCard.tsx`
- Test: `backend/tests/test_auction_scan_api.py`、`frontend/src/custom/auction-scan/AuctionScanCard.test.tsx`、`frontend/src/custom/abnormal/BenchmarkCard.test.tsx`

**Interfaces:**
- Add: `GET /api/market-recap/auction-scan?date=YYYY-MM-DD`，返回 `state/trade_date/dates/rows/message`；`state` 区分成功有命中、成功零命中、指定日未采集、来源不可用。`date` 缺省选最新已验收日期；指定日期不偷偷回退。
- Read: 仅接受同日完成标记与 Parquet 校验值一致、来源为 GXQuotes、规则版本受支持的 `ext_auction_scan` 分区。旧无标记分区不列入 `dates`。

- [x] 先写 API 与组件测试：异动竞价页不请求 `/api/market-recap/auction-benchmark`；未启用、采集失败、指定历史日、成功零命中、真实命中各有不同说明；日期和规则在列表旁可见。旧无标记分区、校验值不符、异源分区均不得读取。
- [x] 跑 `pnpm --dir frontend exec vitest run src/custom/auction-scan/AuctionScanCard.test.tsx src/custom/abnormal/BenchmarkCard.test.tsx`，确认新增断言先失败。
- [x] 实现只读服务和新接口；卡片改读已验收名单，配置开关仍复用扩展数据 API。移除 `BenchmarkCard` 使用及旧“同花顺风向标”、固定 5–6 只、60 日收益/追高结论；通过既有扩展插槽将 `AuctionScanCard` 作为竞价页主内容。移除失效的组件测试或改为页面行为测试。
- [x] 让卡片在源未验收、窗口外运行或质量失败时显示真实状态；关闭自动采集时仍能按日期查看已有成功分区。重跑组件测试和 `pnpm --dir frontend build`；DCO 签署提交。

### Task 4: AI 摘要与端到端验收

**Files:**
- Modify: `backend/app/services/market_recap.py`
- Test: `backend/tests/test_market_recap_prompt.py`、`backend/tests/test_auction_scan_extension.py`
- Modify: `docs/development/market-data-interface-catalog.md`、`docs/validation/gxquotes-market-recap.md`

**Interfaces:**
- Read: Task 3 的只读竞价扫描服务；不可将“最新分区”直接当成用户指定复盘日。
- Retain: `GET /api/market-recap/auction-benchmark` 的 `source_unavailable` 旧契约，只从新的扩展表路径展示项目名单。

- [x] 先写测试：AI 指定日期只读同日成功扫描；无分区/失败/部分批次/空但完整扫描时各自行为明确；不泄漏旧同花顺名单或历史回测结论。
- [x] 复用 Task 3 的只读服务构建指定日期摘要，注明 GXQuotes、09:25 及 5%/10 倍规则；失败或缺数据返回空串，不调用旧 `auction_benchmark.build_recap_context`。将复盘 `as_of` 传入龙虎榜与竞价上下文。
- [x] 用 Task 1 通过后的样本验证页面、扩展表查询、AI 摘要日期和价格/手数；若交易日现场条件暂未满足，记录阻断项并保持采集器关闭，不宣称生产可用。
- [x] 运行 `uv run --directory backend --extra dev pytest tests/test_auction_scan_extension.py tests/test_market_recap_prompt.py tests/test_auction_benchmark.py -q`、`pnpm --dir frontend exec vitest run src/custom/auction-scan/AuctionScanCard.test.tsx`、`pnpm --dir frontend build`、`git diff --check`；更新文档状态与验收记录，DCO 签署提交。

## 2026-12-07 执行状态

本次按用户指定在独立 `feat/gxquotes-auction-scan` 分支实施，覆盖上文旧的
`feat/gxquotes-default` 分支约束。

- Task 1：完成官方协议/当前适配器预检和可重复只读步骤；13:14 开始时已过交易窗口，**现场验收未执行**。
- Task 2：完成整批完整性门槛、严格前五交易日量基准、原子成功标记与回归；GXQuotes 独立竞价字段映射**仍待现场证明**，行情门面拒绝未验收竞价能力，配置保持默认关闭。
- Task 3：完成只读接口、已验收日期选择、状态区分与原插槽主卡片，移除旧名单及收益文案。
- Task 4：完成同日 AI 摘要、离线接口/组件验证及文档；**真实页面/扩展表/AI 端到端对照仍待 Task 1 通过**。

后续产品口径确认：筛选采用 09:25 参考价，验收改为现场核对同股同日 09:25 `RefPrice` 与归一化 `auction_price`；与最终开盘价不同属预期差异。`MatchedVol` 的实时映射、单位、可用时刻和前五日基准仍须单独通过现场验收。

[现场验收及离线证据](../../../validation/gxquotes-auction-scan-acceptance.md)；历史样本与合成测试均不作为生产门槛通过依据。

发布顺序按复审结果调整为“预备新旧校验记录 → 原子替换规范 Parquet”，避免进程中断丢失上一成功分区；详见验收记录中的实施取舍。未勾选的现场采样和已验证 GXQuotes 字段映射仍待完成，不能从离线通过推导实盘通过。
