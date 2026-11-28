# 龙虎榜与竞价基准处置

QUANT-147，核验日期 2026-11-28。
结论：两项能力尚未核验，关闭取数入口。
接口、页面和复盘摘要均明确说明不可用。
不声明 GXQuotes 永久不支持这些能力。

## 输入与来源

- TSP 基准：`2b1dfeedb56499ac1bf483f0802085df210ca8a1`。
- 方案：`2b9be6adb4c70c75667d8064c9d60033c9109e3e` 的 `docs/gxquotes-integration-research.md`，第 2.2、6 节。
- 能力清单：`ee8d02ce03e2e3779f36a6ff5abd2344a19d72b1` 的 `docs/gxquotes-capability-matrix.md`。
- GXQuotes：`2bbda33a940d6a53a1a5a0ece12191add03a4541`。
- 文档依据：[接口功能清单](https://github.com/seuzxh/GXQuotes/blob/2bbda33a940d6a53a1a5a0ece12191add03a4541/docs/API/接口功能清单.md)。本次经 GitHub API 读取固定版本。

项目要求未支持能力明确不可用。
本单范围允许无证据时关闭入口。
本次未请求真实行情网关，不假造接口号或样本。

## 逐入口决策

| 入口 | 旧来源 | GXQuotes 证据与缺口 | 当前行为 |
| --- | --- | --- | --- |
| `GET /api/market-recap/dragon-tiger` | fuyao 的 `dragon_tiger` 三榜 | 项目接口清单未列龙虎榜；无三榜字段、席位、榜单日期的验证样本 | 返回 `source_unavailable`，附龙虎榜未核验说明 |
| `GET /api/market-recap/auction-benchmark` | fuyao 的 `short_term_benchmark` | `10001` 提供单标的竞价分时；未证明提供筛选名单、规则及标签 | 返回 `source_unavailable`，附竞价基准未核验说明 |
| 复盘页龙虎榜卡片 | 上述龙虎榜接口 | 同上 | 展示后端说明；移除启用 fuyao 的引导 |
| 异动页盘前风向标 | 上述竞价基准接口 | 同上 | 明确不可用；未取得数据时不展示旧名单回测说明 |
| `market_recap.recap_market_stream` 的两个摘要调用 | 两个服务的 `build_recap_context` | 同上 | 提供缺口说明，不读取旧缓存，不生成虚构榜单摘要 |

`10001` 的 `pre_market` 提供参考价和配对量。
这些数据不能等价替换服务端筛选名单。
能力清单中的竞价分时样本不证明竞价基准可用。
独立全市场竞价扫描扩展不属于本单。

## 代码与兼容

属于 L3：直接关闭已有服务内的直连逻辑。
现有插件不能拦截这些服务及其缓存读取。
无需新增依赖、路由、配置或通用抽象。

保留两个 `get_*` 和 `build_recap_context` 函数签名。
沿用 HTTP 200 和现有 `source_unavailable` 状态。
`message` 已在前端类型中定义，无须新增字段。
日期格式错误仍返回 HTTP 400。
返回结果不含名单、收益或行情日期。

关闭旧源加载、跨日回退和旧 JSON 缓存读写。
已有缓存留在原位置，不删除或迁移用户数据。
前端查询键加入 `gxquotes-unverified`，隔离内存旧结果。
已打开的旧前端需刷新后加载新版本。
已保存的历史复盘报告保持原样。

`dragon_tiger._local_trading_days` 保留。
`ext_pull.backfill_history` 仍依赖该日期扫描函数。
已验证扩展数据回填兼容性。
其他旧源插件本身保留，未更改无关调用。

## 验证证据

测试日期 2026-11-28；全部使用隔离临时目录及替身。
复用已安装的测试环境，没有新增依赖。
以下命令在仓库根目录执行，前端命令除外。

```bash
PYTHONPATH=backend python -m pytest \
  backend/tests/test_dragon_tiger.py \
  backend/tests/test_auction_benchmark.py \
  backend/tests/test_market_recap_prompt.py \
  backend/tests/test_ext_pull_pagination.py -q

python -m ruff check \
  backend/app/services/dragon_tiger.py \
  backend/app/services/auction_benchmark.py \
  backend/app/api/market_recap.py \
  backend/tests/test_dragon_tiger.py \
  backend/tests/test_auction_benchmark.py \
  --per-file-ignores 'backend/app/api/market_recap.py:B904'

git diff --check

# frontend/ 下
pnpm exec vitest run \
  src/custom/review/DragonTiger.nullThscode.test.tsx \
  src/custom/abnormal/BenchmarkCard.test.tsx
pnpm build
```

- 已验证：修复前两组新回归测试为 `26 failed, 4 passed`。
- 已验证：修复后后端 `52 passed`。
- 已验证：正常、空响应、异常旧源均不加载；旧成功缓存不返回且不改写。
- 已验证：默认日期、历史日、周末、非法日期及不存在的数据目录。
- 已验证：两个 HTTP 入口和复盘摘要均显式说明缺口。
- 已验证：前端 `5 passed`，包含原有空证券代码兼容测试。
- 已验证：静态检查在上述基线豁免下通过；`git diff --check` 通过。
- 原始 Ruff：API 文件有 3 条 `B904`。基准版本同样有这 3 条，本次未引入；豁免只在命令中使用，未修改检查配置。
- 前端测试有既有 React Router 提示及 jsdom `window.scrollTo` 提示，断言通过。
- 已验证：`pnpm build` 退出码 0；资源块体积提示不构成失败。

## 未验证与回滚

- 未验证：真实 GXQuotes 龙虎榜、竞价筛选名单及授权范围。
- 未验证：浏览器截图、真实页面联调及全链路测试。
- 未部署；部署另行确认。全链路交给 QUANT-124。
- 上游升级应复核两个服务入口、页面查询键及日期扫描调用。
- 后续启用需补齐接口、字段、样本、错误语义和来源隔离测试。
- 回滚可回退本单代码提交；旧缓存与数据库未改动。
- 回退旧实现会恢复旧源访问，须重新评估项目禁止回退要求。

## 审核历史与事后补正

本节是 QUANT-149 于 2026-11-28 的事后补录，不改变 QUANT-147 当时的审核结论。
原交付版本为 `4ec25dc598d59769806ad4d582adb2d77f74586f`；
PR #8 于 2026-11-28 14:15:17（北京时间）合并为
`dae97b44bd04ee4dc4b7fb57b92eede1c6cf459f`。
本次补正以主分支 `732f85d25d8871ca752f3f5ecf38546a07cba32e` 为基线；
补正前文档 blob 为 `e35cc06c43e9dc5cb382bad3d4a7c4ed1bc2a207`。

| 北京时间 | 记录 | 证据与结论 |
| --- | --- | --- |
| 2026-11-28 13:26:59 | QUANT-147 原交付 | PR #8 提交 `4ec25dc5`；原文档仅记录处置与测试，未记录审核和复审。 |
| 2026-11-28 13:31:48 | 原独立审核 | QUANT-147 评论及附件 `quant-147-review-report.md`（附件 ID `01a220a3-6139-7135-98a3-f0b96b94073a`）结论为**未通过，补正后复审**。阻断原因是 `docs/gxquotes-market-recap.md` 缺审核结论、修复记录与复审章节；代码与所列测试虽通过，不能据此改写审核结论。 |
| 2026-11-28 14:15:17 | PR #8 合并 | 合并提交 `dae97b44` 含原文档，原阻断项当时尚未补正。合并事实不代表原审核通过。 |
| 2026-11-28 14:35:17 | 范围确认与状态更正 | QUANT-147 评论记录赵祥辉接受两项功能暂时不可用，且不回退旧源、不展示旧缓存；同时明确复审仍未通过，部署仍需单独确认。 |

合并前没有另一条通过的复审记录；不能为不存在的复审填写通过时间。

本次补正版本记为 **QUANT-149 文档补正 v1**。
它仅补录审核事实、已合并行为和恢复条件；未修改 PR #8 的功能代码或测试。
原审核报告曾要求在 PR #8 分支补录，实际该 PR 已先合并，因此改由独立 PR 补正。

### 与已合并版本逐项对照

| 确认的行为 | 合并提交 `dae97b44` 的证据 | 本次复核 |
| --- | --- | --- |
| 龙虎榜三榜暂时不可用 | `backend/app/services/dragon_tiger.py` 的 `get_dragon_tiger` 固定返回 `source_unavailable`，`build_recap_context` 返回缺口说明 | 不调用旧源，不读取或改写旧 JSON 缓存；既有缓存文件留存但不展示 |
| 竞价基准暂时不可用 | `backend/app/services/auction_benchmark.py` 的同名取数和摘要函数固定返回 `source_unavailable` 或缺口说明 | 不调用旧源，不读取或改写旧 JSON 缓存；不能将单标的竞价分时当作筛选名单 |
| 接口与复盘摘要说明缺口 | `backend/app/api/market_recap.py` 保持日期校验与 HTTP 200 结构；`backend/app/services/market_recap.py` 调用两个摘要函数 | 无名单、收益或行情日期被伪装成可用结果 |
| 页面不展示旧缓存 | `frontend/src/custom/review/Page.tsx` 与 `frontend/src/custom/abnormal/Page.tsx` 的查询键均加入 `gxquotes-unverified`，不可用分支展示说明 | 与旧持久化查询键隔离；已打开的旧页面仍须刷新，新旧页面并存和浏览器联调未在本单验证 |

恢复龙虎榜三榜或竞价基准前，须分别核实 GXQuotes 对应接口、字段口径和使用授权，
并验证实际接口、页面、复盘摘要及缓存隔离入口。
在这些证据齐备前，两项功能继续明确不可用，不能调用或回退 TickFlow、Fuyao 等旧源，
也不能展示旧缓存。当前文档不推定 GXQuotes 永久缺少这些接口。

### QUANT-149 复审记录

复审对象：QUANT-149 文档补正 v1，以及已合并提交 `dae97b44` 的相关代码。
补正作者已逐项核对本节表格；独立复审由 Review Agent 在本单审核阶段给出结论。
在独立复审明确通过前，原审核结论保持“未通过”，本补正不作为 QUANT-124 已验收输入。

- 已验证：在仓库根目录执行 `git diff --check`，退出码 0。
- 已验证：在 `backend/` 执行 `uv run --frozen --extra dev pytest tests/test_dragon_tiger.py tests/test_auction_benchmark.py tests/test_market_recap_prompt.py tests/test_ext_pull_pagination.py -q`，结果 `52 passed`。
- 已验证：对两个服务、接口和两组关联测试执行 `uv run --frozen --extra dev ruff check`，仅对 `app/api/market_recap.py:B904` 使用原审核确认的基线豁免，结果 `All checks passed!`。
- 已验证：对两个服务和接口执行 `uv run --frozen --extra dev mypy`，结果 `Success: no issues found in 3 source files`。
- 未验证：真实 GXQuotes 对应能力、浏览器联调、旧会话刷新与全链路验证；交 QUANT-124。部署未获本单授权。
