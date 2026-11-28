# GXQuotes 财务接口处置

任务：QUANT-142。日期：2026-11-28。
结论：GXQuotes 财务五表尚未核验，入口明确不可用。
本次交付拒绝同步与隔离读取，不宣称财务数据接入成功。

## 固定输入与依据

- 代码基准：`2b1dfeedb56499ac1bf483f0802085df210ca8a1`。
- [QUANT-119 方案](https://github.com/seuzxh/tick-stock-panel/blob/2b9be6adb4c70c75667d8064c9d60033c9109e3e/docs/gxquotes-integration-research.md)：第 6.1 节确认薄分支及保留未声明能力路由。
- [QUANT-120 能力清单](https://github.com/seuzxh/tick-stock-panel/blob/ee8d02ce03e2e3779f36a6ff5abd2344a19d72b1/docs/gxquotes-capability-matrix.md)：第 2、4.3、9.4 节记录财务缺口。
- 上游核验的 GXQuotes 版本：`2bbda33a940d6a53a1a5a0ece12191add03a4541`。

本次使用上述固定报告，不重复调用真实网关。
报告中属性映射只是候选，不是本次实测结果。

| 标准表 | 上游候选属性 | 缺失证据与处置 |
| --- | --- | --- |
| `metrics` | FinanceDate、近四季度每股收益 | 指标覆盖、报告期、公告日、历史及修订口径未验；拒绝同步 |
| `income` | 近四季度盈利标量 | 缺单期收入、成本及报告版本；拒绝同步 |
| `balance_sheet` | Last4QNetAsset | 缺资产负债明细及生效时间；拒绝同步 |
| `cash_flow` | Last4QOperCash | 缺单期、投资及筹资现金流；拒绝同步 |
| `shares` | TotalEquity、TradableAShares | 当前股本不能代替历史股本；缺变动生效日及公告日；拒绝同步 |

FinanceDate 不等于公告日。
LastNoticeDate 的文档范围不能推广到全部 A 股。
重新开放前，须逐表核验字段、单位与时间。
还须证明历史版本及更正公告的可追踪性。

## 根因与最小实现

原偏好 getter 会把失效来源改成 TickFlow。
财务 API 又优先检查 TickFlow 套餐权限。
两者叠加后，可能放行错误来源。
因子与历史股本还会直接读取本地旧文件。

本次属于 L3 核心小改动。
插件无法阻断宿主的路由及缓存读取，因此需修改宿主。
共用 `app/data_providers/financial.py` 做来源检查。
不新增依赖、数据库或表结构。

| 入口 | 当前行为 |
| --- | --- |
| `get_financial_provider()` | 保留所选来源；失效、空值及未知来源不改成 TickFlow |
| 能力矩阵 | GXQuotes 即使自报 financial，也不成为财务候选 |
| `GET /api/financials/status` | `available=false`，`tables={}` |
| 五表查询、分析及同步 API | 返回 HTTP 503；detail 提示财务不可用及证据缺口 |
| `POST /api/financials/sync/{table}` | 五表及 all 均在后台线程启动前拒绝 |
| 同步服务与定时循环 | 再检查来源；拒绝时不更新同步时间 |
| 同步写入前 | 再检查来源，防止请求期间切换到 GXQuotes 后写入 |
| 本地财务读取 | 不读取旧财务文件，返回空表 |
| 财务因子快照 | 返回 None，沿用上层缺数据处理，不补零 |
| 历史股本及仓库缓存 | 返回空表并撤销内存缓存，文件保留 |

现有财务页面使用能力矩阵，已有“财务数据不可用”提示。
本次不变更前端类型或成功响应格式。
调用方须按既有请求封装处理 503，不能将其当作成功空数据。

已明确选择 TickFlow 的旧配置仍沿用原能力检查。
这是 QUANT-119 已确认的独立路由行为，不是失败后的回退。
其他已声明财务能力的来源保留原契约。
其请求异常改为同步失败，避免把故障当作空表。
空响应不覆盖旧表，也不刷新成功时间。

## 数据、缓存与兼容边界

旧 Parquet 保留，不删除、不迁移、不伪造来源。
选择 GXQuotes 时，财务消费路径拒绝使用这些文件。
恢复已验证来源后，重新走原读取流程。
历史文件没有逐行来源，不能据此证明其本身同源。
本补丁不认证其他来源的历史缓存。

历史股本缓存每次访问先检查来源。
财务快照加载器每次加载也检查来源。
既有历史换手率的维表降级行为未修改。
存量研究结果、已经完成的回测结果不重算。
原始数据管理页的文件统计仍可见，用于保留与管理旧文件。
这些统计不表示财务能力可用。

恢复旧版代码会恢复原门控行为。
回滚前应保持未核验财务能力关闭。
本任务不执行部署或数据清理。

## 验证记录

测试运行于隔离的 DATA_DIR。
使用锁文件安装既有开发依赖，没有新增依赖。

首次新增的 13 个回归测试在未修复代码上全部失败。
复现包括同步返回 200、失效来源回退及旧缓存可读。

最终命令（在 backend 目录运行）：

```bash
DATA_DIR="$PWD/.test-data" uv run --frozen pytest \
  tests/test_gxquotes_financial.py tests/test_financial_shares.py \
  tests/test_fundamental_factors.py tests/test_custom_financial_provider.py \
  tests/test_fuyao_financial.py tests/test_capability_matrix.py \
  tests/test_assistant_financials_order.py tests/test_external_source_routing.py -q --tb=short
```

已验证：73 passed（6.93 秒）。
其中新增 22 项用例覆盖：

- 五表与 all 的拒绝及重复请求。
- 旧文件隔离、历史股本缓存失效。
- 调度初始化及运行中的定时任务拒绝。
- 自报能力、失效来源及能力检查异常。
- 已验证来源的正常、空响应及请求异常。
- 同步中切换来源后拒绝写入。
- 拒绝与失败后文件内容、修改时间及同步时间不变。

静态检查命令：

```bash
uv run --frozen ruff check app/data_providers/financial.py \
  tests/test_gxquotes_financial.py tests/test_financial_shares.py \
  app/data_providers/capabilities.py
git diff --check
```

以上检查通过。
修改文件的完整 Ruff 检查仍有 27 项既有告警。
基准有 28 项；本次局部导入调整消除其中一项。
按文件、规则和消息对照基准，未新增告警。
未扩大修改范围去清理既有告警。

## 审核与遗留

已完成作者自查；外部任务审核待进行。
供 QUANT-124 复用本报告与测试入口。
没有把测试替身结果当作真实财务能力证据。

未验证：真实网关财务五表、浏览器实机展示、部署环境。
未执行：全仓测试、部署、历史数据重算及数据清理。
真实财务能力仍受 QUANT-120 的证据缺口限制。
后续重新开放须另交逐表核验结果及审核记录。

## 2026-11-28 合并冲突处置

用户要求解决 PR #6 合并冲突。
合入主分支 `9a70fdfd`，不重写已推送历史。
唯一文本冲突位于 `get_financial_provider()`。
采用主分支 `_configured_provider()` 共用实现。
该函数保留失效来源，不回退 TickFlow。
财务来源检查、API 拒绝和缓存隔离继续保留。

验证：上述财务回归 73 项通过。
另运行以下路由和偏好测试，42 项通过：

```bash
DATA_DIR="$PWD/.test-data" uv run --frozen pytest \
  tests/test_provider_routing_no_fallback.py tests/test_preferences_cache.py \
  tests/test_preferences_concurrent_write.py -q --tb=short
```

指定文件 Ruff 与 `git diff --cached --check` 通过。
本轮未做浏览器验证或部署。

审核状态：此前审核未通过，本轮不宣称已复审通过。
`policy.py` 授能与助手同步状态的审核项仍待补正。
任务新增的“禁止调用全部旧源”验收也须继续落实。
本文前述保留旧源的行为仅描述初版，不代表满足新验收。
本轮按用户要求仅解决冲突，未扩展业务行为。
