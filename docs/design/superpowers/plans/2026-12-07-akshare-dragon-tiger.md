# AKShare 龙虎榜与营业部榜 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 恢复复盘页龙虎榜总榜、机构榜，并以真实营业部榜替代原“游资”标签。

**Architecture:** 在现有 AkShare 插件内增加只读专题方法，由 `dragon_tiger` 服务完成字段归一、按交易日缓存及回退。继续使用原 REST 入口和复盘卡片，第三页新字段明确命名 `brokerages`。不读取旧源缓存。

**Tech Stack:** Python 3.11.5+、AkShare 1.20.74、FastAPI、Polars、pytest、React、TypeScript、Vitest。

**Spec:** [龙虎榜与竞价专题恢复设计](../specs/2026-12-07-market-special-data-recovery-design.md)

## Global Constraints

- 按本次执行指令，仅在 `feat/akshare-dragon-tiger` 独立 worktree 实施；不恢复任何已退役行情源。
- AkShare SDK 请求复用 `app.plugins.sdk_worker.run_isolated` 的超时、取消与脱敏异常策略。
- 总榜、机构榜、营业部榜独立于九项通用行情路由；本阶段不添加未经实现的 `dragon_tiger` dataset。
- 金额为元，涨跌幅与净买占比在 REST 返回小数比率；保留数据来源和真实榜单日期。
- 旧 `data/dragon_tiger/` JSON 不作为新源数据读取；新缓存仅在三份接口成功、日期一致且校验通过时原子发布，合法零行与未发布须分清。
- 项目提交用 `git commit -s`；真实样本与上游 URL 不写入仓库。

## Review Focus

- 同股同日不同上榜原因：保留两行，前端 key 和排序不丢行（Task 2、3）。
- 当日未发布时 AkShare 抛 `TypeError`：显示带真实日期的上一期，不能声称当日无上榜（Task 2）。
- 某一榜失败或超时：不发布半成品；不覆盖上一期成功缓存（Task 1、2）。
- 股票代码与本地目录不唯一或不存在：跳过不确定映射并报告数量，不猜交易所（Task 2）。
- 营业部只有名称和日汇总：不生成游资别名或逐股净买额（Task 2、3）。

---

### Task 1: AKShare 日榜只读适配

**Files:**
- Create: `backend/app/plugins/akshare/dragon_tiger.py`
- Modify: `backend/app/plugins/akshare/provider.py`
- Test: `backend/tests/test_akshare_dragon_tiger.py`

**Interfaces:**
- Produce: `fetch_dragon_tiger_day(trade_date: str) -> dict[str, list[dict]]`，`trade_date` 为 `YYYYMMDD`；键为 `all/org/brokerages`。
- Produce: `Provider.get_dragon_tiger_day(self, trade_date: date) -> dict[str, list[dict]]`，只通过 `run_isolated` 调用上述模块级函数。

- [x] 写测试：三接口使用同一日期；异常或未发布结果不构成完整榜单，合法零行有明确判据；不将 SDK 异常、完整请求 URL 透传给 API。
- [x] 运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_akshare_dragon_tiger.py -q`，确认新测试先失败。
- [x] 最小实现：调用 `stock_lhb_detail_em`、`stock_lhb_jgmmtj_em`、`stock_lhb_hyyyb_em`，保留原始上榜原因和营业部代码；不要逐股 N+1 查询席位。
- [x] 重跑上述测试，确认全部通过；提交 `feat: fetch AKShare dragon tiger and brokerage daily lists`。

### Task 2: 归一、按日缓存及回退

**Files:**
- Modify: `backend/app/services/dragon_tiger.py`、`backend/app/api/market_recap.py`、`backend/app/services/market_recap.py`
- Test: `backend/tests/test_dragon_tiger.py`、`backend/tests/test_auction_benchmark.py`、`backend/tests/test_market_recap_prompt.py`

**Interfaces:**
- Change: `get_dragon_tiger(repo: MarketRepository, target: date | None = None) -> dict`；`build_recap_context(repo: MarketRepository, target: date | None = None) -> str`。
- Preserve: `_local_trading_days(data_dir: Path) -> list[date]`，扩展数据历史回填仍调用它。
- Cache: `data_dir/dragon_tiger_akshare/date=YYYY-MM-DD.json`，包含 `source/trade_date/fetched_at/all/org/brokerages`；同目录临时文件写完后原子替换。

- [x] 先写测试断言：总榜 `count=87`、`stock_count=76` 一类“行数≠证券数”口径；同股不同原因保留；金额直读元、百分数字段除以 100；未知上榜周期不标“当日”。
- [x] 写测试覆盖：目标日未发布、周末、上游错误、单榜失败、无本地交易日、旧缓存存在、并发读取半文件、市场代码无法唯一匹配。回退只能选不晚于目标日的成功榜单；明确 `ok/fallback_prev/source_unavailable/no_data` 的触发条件。
- [x] 运行上述三组测试确认新断言失败；实现源隔离缓存、按本地 `repo.get_instruments()` 唯一映射代码、候选交易日回退，复盘摘要只引用成功榜单及真实 `trade_date`。
- [x] 重跑上述测试；确认 `GET /api/market-recap/dragon-tiger?date=YYYY-MM-DD` 保留日期校验与 HTTP 契约；提交 `feat: restore dated dragon tiger lists from AKShare`。

### Task 3: 将“游资”明确改为“营业部”

**Files:**
- Modify: `frontend/src/lib/api.ts`、`frontend/src/custom/review/Page.tsx`
- Test: `frontend/src/custom/review/DragonTiger.nullThscode.test.tsx`；新增营业部及重复上榜原因场景。

**Interfaces:**
- Add: `DragonTigerBrokerage` 的 `name/buy_value/sell_value/net_value/buy_stock_count/sell_stock_count`；`DragonTigerPayload.brokerages`。
- Add: `DragonTigerStockItem.listing_reason?: string | null` 与 `range_days?: number | null`，仅能证明 1/3 日时赋值。
- Retain: 旧可选 `hot_money` 字段仅供旧客户端兼容，AkShare 响应不填充它。

- [x] 写组件测试：第三页标题和空态是“营业部”；显示净额及买卖额，不出现“游资”或虚构的关联股票；同股不同上榜原因都可见。
- [x] 运行 `pnpm --dir frontend exec vitest run src/custom/review/DragonTiger.nullThscode.test.tsx` 确认新测试失败。
- [x] 修改页面和类型，营业部按净额排序；总榜以证券代码、上榜原因构造稳定 key，显示真实榜期/原因。
- [x] 重跑组件测试与 `pnpm --dir frontend build`，确认通过；提交 `feat: show brokerage names in dragon tiger card`。

### Task 4: 集成验收与文档

**Files:**
- Modify: `docs/development/market-data-interface-catalog.md`、`docs/validation/gxquotes-market-recap.md`
- Test: Task 1–3 的后端与前端测试，以及 `backend/tests/test_ext_pull_pagination.py`。

- [x] 用隔离临时数据和替身覆盖 `ok/fallback_prev/source_unavailable`、API 与 AI 摘要；只读实时抽样核对 AkShare 一日三榜的行数、日期、关键金额和营业部名称，不写用户数据目录。
- [x] 运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_akshare_dragon_tiger.py tests/test_dragon_tiger.py tests/test_auction_benchmark.py tests/test_market_recap_prompt.py tests/test_ext_pull_pagination.py -q`、`pnpm --dir frontend build`、`git diff --check`；逐项记录结果。
- [x] 更新文档中的可用状态、来源、缓存与缺口；自审真实分页/日期/单位及旧缓存隔离；DCO 签署提交。

## 执行记录（2026-12-07）

四项实现与验证已执行，详见[验收与边界](../../../validation/gxquotes-market-recap.md)。实现基线为 `ba69ccc09ef428848e93c56d37908319d2423276`。按任务签署提交，仅推送 fork 同名分支，不合并。

- 适配器新增测试：14 failed → 14 passed。
- 服务/API/AI 第一轮新增断言：18 failed / 30 passed → 48 passed；后续补充并发、缓存、只读磁盘、HTTP、AI 目标日与真实缺失值回归。
- 前端第一轮：4 failed / 3 passed → 7 passed；重复营业部代码补充回归：1 failed / 7 passed → 8 passed。
- 最终范围增加已有 open-data 与财务插件测试，复审修复后共 139 passed；前端组件与请求封装共 10 passed，构建通过。未宣称全仓测试或生产部署验收。
- 实时抽样发现营业部某侧股票数为零时金额为空；该侧金额契约允许 `null`，页面/AI 显示“—”。237 行包含 234 个营业部代码，不按代码去重。
- 无可靠发布标记的总榜零行与 `TypeError` 保守视为未取得完整榜单；结构完整且总榜非空时，其他两榜零行合法。缺缓存时最多尝试三个已知本地交易日，再允许读取更早成功缓存；不猜交易日。
- 新查询键集中放在 `queryKeys.ts`；插件专题契约同步到 `docs/development/plugin-development.md`。界面证据使用合成数据，真实响应未保存。

独立复审发现两项阻断已以失败回归修复：三榜净额关系校验（1 元容差），浏览器端点超时覆盖后端最多三日预算（100 秒）。非阻断的历史缓存文件探测优化暂缓；详情见验收文档。
