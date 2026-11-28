# GXQuotes 五档盘口处置

QUANT-141；2026-11-28；交给 QUANT-124 验证。
结论：五档暂不可用，不宣称完成真实行情接入。
采用现有能力矩阵门控，修复缺源回退及旧封单误用。

## 输入与证据

- 代码基准：`2b1dfeedb56499ac1bf483f0802085df210ca8a1`。
- 能力清单：`ee8d02ce03e2e3779f36a6ff5abd2344a19d72b1` 的 `docs/gxquotes-capability-matrix.md`，第 2、3、4.3、9 节。
- 方案：`2b9be6adb4c70c75667d8064c9d60033c9109e3e` 的 `docs/gxquotes-integration-research.md`，第 6.1 节；QUANT-119 用户已确认薄分支。
- GXQuotes 文档基准：`2bbda33a940d6a53a1a5a0ece12191add03a4541`。
  上游清单引用项目 `docs/API/中焯官方文档/行情3.0股票属性ID_v1.229.md`。
- 本轮依据上游清单判断缺口，未另调网关，未用 gxquotes 技能替代项目文档。

| 核对项 | 上游证据及局限 | 本次处置 |
| --- | --- | --- |
| 五档价格 | `10000/24 Gear10`，单股盘后前五档非零；后五档为零 | 不声明十档或全市场五档能力 |
| 数量 | GXQuotes 为股；TSP 盘口为手；235 股应为 2.35 手 | 不新增未验证转换器；测试保证既有小数手数不取整 |
| 时间戳 | 快照时间字段有冲突；服务器时间不能替代行情时间 | 不将查询时间包装为 GXQuotes 行情时间 |
| 停牌 | 无停牌样本证据 | 不将零量判为停牌或真封板 |
| 市场覆盖 | 仅单证券盘后样本；盘中、北交所等未验 | 五档维持不可用，不纳入上线范围 |

## 实现与入口

属于 L3：直接修改核心服务的失败与缓存读取语义。
外部插件无法修正宿主的旧缓存误用。
不新增依赖、表结构、存储层或轮询器。

1. `preferences.get_depth5_data_provider` 保留显式来源。
   即使 GXQuotes 未注册，也不会把它变成 TickFlow。
2. `DepthService` 在取数、读内存、读历史文件及就绪判断时检查当前来源能力。
   缺能力返回空映射及未就绪；旧文件保留，不删除。
3. 本轮无数据或异常，手动修正返回 `ok=false`。
   此前就绪的封单不继续显示为有效。
   下次有效取数恢复缓存、落盘及就绪状态。
4. 手动修正接口以能力矩阵为准。
   缺能力返回 HTTP 503，正文含“当前源不可用”。
   已进入取数时沿用 `{ok,count,msg}` 格式。
   成功与失败均清理看板总览缓存。
5. 看板、连板梯队、监控设置及五档配置卡读取矩阵的 `depth5.usable`。
   TickFlow 订阅权限不再使缺能力的 GXQuotes 入口显示可用。
   复用原有“该数据当前不可用”提示。

本次没有新增 GXQuotes `depth5` 声明或取数实现。
能力清单不足以授权启用该能力。

## 路由、缓存及兼容边界

- 部署切换时需显式将 `depth5_data_provider` 指向 GXQuotes。
  本次不改运行配置。未配置或主动选择 TickFlow 的旧实例仍按原路由运行。
- 已确认的一键套用只覆盖插件声明的能力。
  因而不能依靠一键套用关闭旧五档路由。
  QUANT-124/125 必须核对最终五档偏好和矩阵不可用状态。
- QUANT-145 处理共用偏好验证、源删除和卸载。
  本单仅修五档 getter，合并时保留“不得跨源回退”语义。
- 同名能力已声明但未验证的第三方插件不属于本单上线支持范围。
- 保留 Parquet 格式和历史文件。
  无能力或本进程本轮取数失败期间，封单历史查询也保守返回不可用。
  恢复后重新开放；没有追溯修改旧记录的来源。
- 更新通过既有 `depth_updated` 服务器发送事件通知连板梯队。
  看板后台缓存仍有原有有效期；手动修正立即失效。
- 本改动不承诺跨来源缓存溯源。
  部署需沿用方案的干净数据目录隔离验证。

## 验证记录

本轮 Linux、Python 3.13；锁文件未改。
测试数据是合成夹具，不是真实网关可用性的证明。

已验证：修复前新增测试复现六项失败断言。
覆盖显式 GXQuotes 被改成 TickFlow、缺能力读旧缓存、空数据及中断保留旧封单。
API 测试初版因重复路由前缀返回 404，修正夹具后验证 503 门控。

```bash
uv sync --frozen --extra dev  # 在 backend 目录安装已有锁定依赖
uv run --frozen --project backend pytest \
  backend/tests/test_gxquotes_depth5.py \
  backend/tests/test_custom_depth_provider.py \
  backend/tests/test_depth_continuous_trading.py \
  backend/tests/test_capability_matrix.py \
  backend/tests/test_capability_augment.py \
  backend/tests/test_limit_ladder_names.py \
  backend/tests/test_limit_ladder_ext_timeseries.py -q
# 61 passed
uv run --frozen --project backend ruff check backend/tests/test_gxquotes_depth5.py
# All checks passed!
pnpm --dir frontend exec vitest run src/components/data/DepthConfigCard.test.tsx
# 2 passed
pnpm --dir frontend build
# tsc 与 vite 通过；首次发现未使用变量，移除后重跑通过
# 现有提示：Browserslist 数据过期、部分构建块超过 500 kB
git diff --check
# 通过
```

静态检查全量结果：修改的三个生产 Python 文件有 11 项原有告警。
用 `git show HEAD:<文件>` 与工作树内容分别传给相同 Ruff 配置比较，新增告警为零。
`depth_service.py` 为 3 项，`preferences.py` 为 4 项，`settings.py` 为 4 项。
包括导入排序、未用导入、宽泛异常和原有 noqa 等；未顺手清理。
因此“全文件 Ruff 零告警”未通过，增量检查已通过。

## 遗留与回滚

未验证：真实网关、盘中持续更新、停牌、多市场、浏览器截图与窄屏人工联调。
界面验证仅含组件静态渲染和完整构建。
全链路及部署由 QUANT-124、QUANT-125 执行。

本单交付的是可审核的不可用处置，不是五档上线许可。
回滚可还原本单代码；无数据迁移。
回滚会恢复原来的回退和旧缓存风险，不建议在 GXQuotes 已切换后直接使用。

审核状态：待 Review 审核代码、测试、文档及上述局限。

## 2026-11-28 冲突修复与重试

本轮按用户“修复 conflict 后重试”处理 PR #5。
合并目标为 `main@732f85d2`，使用合并提交，不重写分支历史。
唯一文本冲突在 `preferences.get_depth5_data_provider`。
采用 QUANT-145 已合入的 `_configured_provider`，保留未知源、空值及旧非法值。
移除测试对已被主分支删除的 `_allowed_data_providers` 的替换。
五档服务与界面改动保留。

已验证：原五档回归加 `test_provider_routing_no_fallback.py`，共 86 项通过。
前端五档配置与路由测试共 9 项通过。
新增五档测试 Ruff 通过，合并差异检查通过，无未解决冲突。

本轮只处理合并兼容，不代表审核问题已修复。
首次审核（评论 `01a2209e-4fe2-7955-b2fe-30e38bad8277`）结论为未通过：
无涨跌停股误标不可用并遮蔽历史封单；Int64 落盘截断小数手数。
上述两项仍待修复，设置接口门控与旧提示亦待收敛。
新增验收要求所有入口只用 GXQuotes；旧默认源仍需关闭。
因此前文“显式 TickFlow 保留”仅记录当前实现，不再满足最新验收。
未重试合并 PR、未部署；本轮重试指重新验证并推送分支。

本轮 `pnpm build` 通过。保留浏览器数据陈旧与大分块提示。
