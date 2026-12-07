# 龙虎榜与竞价基准处置

2026-12-07 更新：竞价页使用独立项目规则扫描，旧竞价基准接口仍不可用。
原 QUANT-147 的 2026-11-28 处置与历史证据保留如下；新扫描实盘门槛尚未通过。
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
| 异动页竞价扫描 | `ext_auction_scan` 成功分区 | 09:25 真实批量价量语义待现场验收 | 经原插槽展示新只读接口，不请求旧名单、不展示旧收益结论 |
| `market_recap.recap_market_stream` 的两个摘要调用 | 龙虎榜服务与竞价扫描只读服务 | 两者传入复盘日期；竞价仅使用同日完整成功分区 | 未采集、失败或未验收的竞价上下文为空串；完整零命中明确说明 |

`10001` 的 `pre_market` 提供参考价和配对量。
这些数据不能等价替换服务端筛选名单。
能力清单中的竞价分时样本不证明竞价基准可用。
新全市场竞价扫描的完整性链路已实现，现场验收仍待完成，见下节。

## 2026-12-07 竞价扫描实施与上线门槛

实施基线 `ba69ccc09ef428848e93c56d37908319d2423276`，分支 `feat/gxquotes-auction-scan`。
L2 复用 `ExtCollector`、扩展表及 `abnormal.auction.extra` 插槽；L3 仅在采集发布、复盘日期与新 HTTP 入口接线。

- `GET /api/market-recap/auction-scan?date=YYYY-MM-DD` 只读本地已验收分区，返回 `state/trade_date/dates/rows/message` 及来源、规则、覆盖元数据。`success` 有命中，`empty` 完整零命中，`not_collected` 指定日无成功分区，`source_unavailable` 默认查询无可用记录。省略日期取最新成功日；指定日绝不回退。
- `ext_auction_scan/timeseries/date=YYYY-MM-DD/complete.json` 含同日来源、规则版本、阈值、样本数、目录分母、板块覆盖、零失败批次数和 Parquet SHA-256。先在不匹配 Parquet glob 的临时文件准备完整候选，再原子准备含旧版与候选校验记录的 v2 标记（最多两条），最后原子替换规范 `part.parquet` 作为唯一提交点。读侧只接受与当前 Parquet 字节匹配的记录；提交前后或进程中断均保留一版完整已验收分区，普通数据破坏仍拒读。旧无标记/异源/未知规则分区不展示，v1 合法标记兼容读取。发布前核对落盘字段类型、证券及值未被用户映射改变。
- 被接受快照均须在北京时间当日 `[09:25,09:30)`；发布前、落盘后均复核窗口。总体及每个目录板块均至少 95% 覆盖，零失败批次。不能把重复证券或缺时间行算作有效覆盖。
- 量基准按所选交易日历确定目标日前五个交易日，每日均须有有限正量，同日重复不重复计数；少于五天、日历未知、目标日数据、缺失最近日或冲突的日量不能补成 MA5。
- 稳定竞价字段独立于通用 `open/last_price/volume`；GXQuotes 未实现已验收竞价方法，行情门面明确提示“待现场验收”，未做未经证实的映射。按钮启用不能绕过该门槛，默认仍关闭。
- 默认名单规则固定为高开 ≥5% 且量比 ≥10。派生扩展表仍可自定义阈值；默认表若被改成其他阈值则不能发布成此名单。命中数量不固定，无旧名单或历史回测收益承诺。
- 缓存：沿用扩展表写入失效、仓库视图刷新与 SSE；轻量校验缓存每个日期保留一条当前文件签名，行数据缓存另有 128 分区上限。指定日 AI 直接读取该日且在工作线程执行，不遍历历史；日期列表不反序列化全部历史行。前端查询键集中在 `QK`，含日期及最近运行时间，加入扩展数据 SSE 失效范围；关闭自动采集仍可读成功历史。
- 未删除或回填旧历史，不改旧 `/auction-benchmark` 的 `source_unavailable` 契约。升级需复核 `MarketAccess`、`ExtCollectorResult.completion_metadata`、`ext_pull` 发布入口、页面插槽及复盘日期接线。

[现场验收记录与可重复操作步骤](validation/gxquotes-auction-scan-acceptance.md)。当前没有本次实盘成功记录，不宣称生产可用；待现场核实字段后另行完成适配器映射与真实页面/扩展表/AI 三方对照。

## 原 QUANT-147 代码与兼容（历史记录）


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
