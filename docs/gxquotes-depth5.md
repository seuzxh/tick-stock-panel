# GXQuotes 五档盘口处置

QUANT-141；2026-11-29；交给 Review 和 QUANT-124。
结论：GXQuotes 五档暂不可用。
所有五档业务入口禁止请求旧源；不宣称真实行情接入。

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

## 实现与兼容

五档矩阵固定 effective=gxquotes、usable=false、候选为空。
保留原偏好作配置记录，不写运行配置。
即使旧偏好为 TickFlow/Fuyao，或插件自行声明 depth5，也无法解锁。
服务直接取数同样返回空结果，禁止绕过门控。
其他数据集仍由各自任务处理。

手动修正、启用监控、轮询间隔和定版时间接口统一返回 HTTP 503。
错误说明 GXQuotes 五档尚未核验；关闭监控仍可执行。
看板、连板梯队、配置卡和封单提示统一显示不可用。
缺能力时内存、历史文件、就绪状态和数据年龄均不作为可用盘口展示。
保留历史文件，不迁移、不删除。

合成夹具解除能力门控后，验证底层缓存行为：
- 无涨跌停目标属于成功空快照，不再遮蔽历史。
- enriched 为空属于输入尚未就绪，不标记行情源故障。
- 有目标但源返回空或异常，标记不可用；有效返回可恢复。
- 委托量保存为 Float64，2.35 手和 0.25 手重启后不截断。
- 旧 Int64 文件仍可读取。文件路径、字段名、原子写机制不变。

未新增 GXQuotes 适配器、依赖、数据库表或轮询器。
本次属于核心服务修复；外部插件无法修复宿主缓存与门控。

## 审核、修复与复测

首次交付：76d473b0。
首次审核评论：01a2209e-4fe2-7955-b2fe-30e38bad8277。
结论未通过：空名单误判故障、Int64 截断手数。
另需统一设置接口门控、提示和审核记录。
后续验收明确禁止显式旧源调用。

冲突修复：097b06a4，合入 main@732f85d2。
采用 QUANT-145 的 _configured_provider，保留显式配置。
该轮 86 项后端、9 项前端通过，但未修审核问题。

本轮合入 main@62ed118a，无文本冲突。
先补回归测试：7 项失败、11 项通过。
失败覆盖空名单、小数落盘和五种路由绕过。
修复后扩展输入为空、设置写入前阻断、关闭监控及旧文件兼容。
相关后端共 94 项通过。
旧源批量路由测试改为禁止请求断言；通用字段映射测试保留。
本轮开发自测通过，独立复审仍待 Review；不代写审核通过。

## 验证命令

在仓库根目录执行：

```bash
uv run --frozen --project backend pytest \
  backend/tests/test_gxquotes_depth5.py \
  backend/tests/test_custom_depth_provider.py \
  backend/tests/test_depth_continuous_trading.py \
  backend/tests/test_capability_matrix.py \
  backend/tests/test_capability_augment.py \
  backend/tests/test_limit_ladder_names.py \
  backend/tests/test_limit_ladder_ext_timeseries.py \
  backend/tests/test_provider_routing_no_fallback.py -q
# 94 passed
pnpm --dir frontend install --frozen-lockfile
pnpm --dir frontend exec vitest run src/components/data/DepthConfigCard.test.tsx src/pages/settings/DataSources.routing.test.tsx
pnpm --dir frontend build
git diff --check
```

前端 3 项测试通过；TypeScript 与 Vite 构建通过。
保留现有 React act、Browserslist 陈旧及大分块提示。
差异空白检查通过。
新增及改动测试、depth_service.py、capabilities.py 的 Ruff 通过。
settings.py 仍有四项原有告警，未改无关代码。
测试使用合成夹具，不证明真实网关覆盖。

## 未验证与回滚

真实网关、盘中更新、停牌、多市场、浏览器截图与窄屏人工操作未验证。
五档维持不可用，等待独立审核；未合并 PR、未部署。
后续启用需补足上述行情证据及适配验证。
回滚可还原代码，无历史文件迁移。
旧代码会恢复旧源调用和缓存风险，不能视作 GXQuotes 上线许可。
