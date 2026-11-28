# GXQuotes 全市场分钟接口处置

QUANT-140；基准 `2b1dfeedb56499ac1bf483f0802085df210ca8a1`。
验证日期：2026-11-28。状态：实现与本地验证完成，待审核。

## 结论与证据

首版不声明 `full_minute`（全量分钟）。
单股分钟可用不能证明全市场覆盖与时效。
本次交付缺能力时的实际入口拒绝，不实现全市场抓取。

- QUANT-119 已确认方案第 5 节要求首版不声明该能力。
  固定文档：[接入调研](https://github.com/seuzxh/tick-stock-panel/blob/2b9be6adb4c70c75667d8064c9d60033c9109e3e/docs/gxquotes-integration-research.md)。
- QUANT-120 的 `docs/gxquotes-capability-matrix.md` 第 2、4.5 节：
  GXQuotes 固定版本 `2bbda33a940d6a53a1a5a0ece12191add03a4541`。
  2026-11-27 盘后样本只验证单股分钟。
  `sz000001` 返回 240 根，不能代表全市场。
  全市场增量接口、吞吐、服务端配额与盘中时效均未验证。
  清单及 `capability-verification-summary.json` 见 QUANT-120 附件。
- 全量分钟术语沿用已交付的 `docs/术语表.md`。
  上游文档尚未进入基准 main，不复制或改写其审核记录。

## 调用链与根因

`full_minute_data_provider` 决定独立路由。
`MinuteRefreshService` 经 `kline_sync` 解析提供方。
提供方必须声明 `full_minute`，仅声明 `minute` 不足。
取数复用修复轮、增量轮及原有分钟分区写入。

基准已有两层保护：

1. `active_provider()` 比对保存值与偏好读取结果。
   已卸载来源即使被读取器转为 TickFlow，也会标记不可用。
2. `_resolve_full_minute_provider()` 拒绝未声明能力的来源。
   `_run_round()` 不请求 TickFlow，也不写分钟分区。

但 `capability_ok()` 只查共享能力快照。
旧来源的能力残留会让调度放行。
`trigger_manual_round()` 也会先返回成功，再在后台失败。
`is_healthy()` 仅检查时间和线程，可能把旧成功轮次当作健康。

本次在能力门控与健康判断复用现有来源解析。
插件缺失、卸载或未声明能力时，统一拒绝。
采用核心源码最小修复，不新增插件框架或依赖。
外部包无法修正宿主的健康判断，因此采用 L3 二次开发。

## 实际入口与调用方契约

| 入口 | 缺少能力时的结果 |
| --- | --- |
| 后台循环 `_gate_reason()` | 开关开启时返回 `capability`，不探测交易日、不启动取数 |
| `trigger_manual_round()` | 返回 `ok=false`，不启动线程；开关开启时原因为 `capability` |
| 直接 `_run_round()` | 保持来源不可用错误，请求数为零，不落盘 |
| `GET /api/settings/minute-refresh/status` | `capability_ok=false`、`healthy=false`、`provider_effective=unavailable:gxquotes` |
| 分时读侧 `is_healthy()` | 不把旧轮次当作当前来源可用的证据 |

状态接口的 `available=true` 仅表示服务实例存在。
调用方应读取 `capability_ok` 与 `healthy` 判断能力。
字段结构和原有 `capability` 原因值均保持兼容。
手动方法目前没有独立 HTTP 路由，测试覆盖服务方法。
设置页能力矩阵继续按数据集声明显示不可用。
本次未修改前端，也未声称完成页面人工验收。

集成前必须逐项核对路由。
日 K 或单股分钟切换，不会自动改全量分钟路由。
若仍明确配置 TickFlow，该来源继续按既有逻辑工作。
这不是 GXQuotes 失败后的回退，也不能算完成迁移。
GXQuotes 首版不得声明 `full_minute` 来解锁配置。
切换验收需关闭全量分钟开关，并核对保留的旧路由。
禁止回退的偏好及一键套用规则由 QUANT-145 负责。

## 存储、缓存与兼容性

保持分钟分区、写锁、幂等合并与原始数据不变。
缺能力的请求在取数前被拒绝，不清理历史数据。
不改变分区格式、数据库结构、配置文件或生产开关。
本次只影响服务内存中的能力与健康判定。
未引入缓存、全市场扫描或网络探测。
恢复完整能力后，可重新调度；缺能力期间不产生新鲜度证据。

具有完整声明的测试提供方仍走原取数与写入路径。
正常、空数据、限频、连接中断都不会改用 TickFlow。
空数据与异常继续沿用 `no data` 错误及空轮重试语义。
没有将模拟提供方的成功解释为 GXQuotes 能力验证。

## 验证记录

环境：Linux，Python 3.13.15，仓库锁定依赖。
使用 `uv sync --frozen --extra dev` 创建隔离测试环境。
没有新增依赖或改动锁文件。

先运行新增测试：修复前 **3 失败、8 通过**。
失败点为能力误判、状态接口误判及卸载后误判。

修复后执行：

```bash
cd backend
uv run --frozen pytest tests/test_gxquotes_full_minute.py tests/test_minute_refresh.py tests/test_full_minute_capability.py tests/test_minute_routing.py tests/test_minute_integrity_fixes.py tests/test_capability_matrix.py tests/test_capability_augment.py tests/test_trading_day.py -q
uv run --frozen ruff check app/services/minute_refresh.py tests/test_gxquotes_full_minute.py
cd ..
git diff --check
```

结果：**134 passed in 2.63s**；Ruff 通过；差异检查通过。
新增 11 个用例覆盖缺能力、旧快照、卸载恢复及状态接口。
修复轮和增量轮分别覆盖正常、空数据、限频、连接中断与恢复。
测试将 TickFlow 两个边界函数设为一旦调用即失败。
缺能力与异常不写分区，恢复后仍使用同一来源。

## 局限、回滚与审核

已验证：离线提供方、状态 HTTP 接口与相关回归测试。
未验证：真实 GXQuotes 全市场覆盖、吞吐、盘中时效与限频。
未验证：浏览器、生产服务重启与真实网关联调。
这些限制不阻塞“明确不可用”的交付，但禁止宣称全量能力可用。
部署由 QUANT-125 单独确认，全链路由 QUANT-124 验证。

回滚只需撤回本次代码补丁，无数据迁移。
回滚会恢复旧能力快照误判，因此不建议以此开启采集。
合并上游时重点复核 `capability_ok`、`is_healthy` 与来源解析契约。

自检：实现、测试和文档已核对；未部署。
正式审核：待 Review Agent 审核整张任务，未预填通过结论。
