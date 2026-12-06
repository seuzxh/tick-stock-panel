# 行情源路由回退修复

> 本文保留 2026-11-28 的修复基线。0.4.4 开发版新增了九项路由的版本识别、默认 GXQuotes 和旧库确认迁移，当前行为见[使用与回退说明](gxquotes/usage-and-layout.md)。

## 结果与范围

QUANT-145 关闭 L1—L3 的路由改写。
基准为 `main@2b1dfeedb56499ac1bf483f0802085df210ca8a1`。
本次属于源码二次开发 L3。该分级与回退清单的 L1—L3 编号无关。
现有插件扩展点无法改变偏好读取及设置页写入，因此直接修复宿主入口。

设计依据：QUANT-119 已确认方案第 6.1 节第 2、5、6 项。
固定文档位于 `2b9be6adb4c70c75667d8064c9d60033c9109e3e`：
`docs/gxquotes-integration-research.md`。
术语沿用该版本的 `docs/术语表.md`，本次未新增领域术语。

| 路径 | 原行为 | 修复行为 |
| --- | --- | --- |
| L1 偏好读取 | 未注册源改为 TickFlow | 七项能力均保留源名，矩阵标记不可用 |
| L2 一键套用 | 未声明能力写回 TickFlow | 只提交已声明能力；确认框列明切换与保留项 |
| L3 删除自定义源 | 删除后改写部分路由 | 检查七项原始偏好；存在引用则拒绝删除 |
| L3 卸载内置依赖 | 卸载后改写部分路由 | 存在引用则拒绝卸载；失败不修改偏好 |

## 接口及调用方

- `services/preferences.py` 的 getter 保留失效源名。
  缺少字段才沿用 TickFlow 默认值。
  不再查询加载器白名单，避免加载失败改变路由。
- `GET /api/settings/capability-matrix` 保留 `current/effective`。
  不可用来源返回 `usable=false`，不新增响应字段。
- 两个删除入口返回 HTTP 409，并列出引用能力。
  路径为 `DELETE /api/settings/data-sources/{name}` 和
  `DELETE /api/settings/plugins/{name}/install`。
  用户须先在能力路由中切换来源，再删除或卸载。
- 引用检查复用外部包的 `referenced_by`。
  先持有包管理锁，再持有偏好写锁。
  检查、移除和重载处于同一临界区。
  并发偏好写入不会穿过检查与移除之间。
- `PUT /api/settings/preferences/data-providers` 仍为部分合并。
  前端一键套用仅发送已声明能力，不发送原路由快照。
  因此未声明能力的并发更新也不会被旧快照覆盖。
- 设置页复用共享 `Modal`。取消不写入；保存失败展示错误；成功关闭。
  删除失败显示后端提示。
  能力卡展示失效源名，除权旧值不再伪装为“跟随日K”。
- 外部数据源包维持默认拒绝卸载。
  其既有 `reset_routes=true` 显式确认接口未改动。
  显式选择 TickFlow 或点击恢复默认仍属用户主动切换。

## 旧配置与回滚

不执行配置迁移，不删除或改写已有配置。

| 旧值 | 读取结果 | 用户操作 |
| --- | --- | --- |
| 字段不存在 | `tickflow` | 可保留默认，也可显式选源 |
| 显式 `tickflow` | `tickflow` | 不变 |
| 正常已注册源 | 原源名 | 不变 |
| 插件失效、未注册源 | 原源名；能力不可用 | 修复插件或显式选源 |
| `same_as_daily` | 原值；能力不可用 | 单独选择除权来源 |
| 空串或 null | 空串；能力不可用 | 显式选源 |

配置读取仍使用现有文件签名缓存，写入仍原子合并。
重启清空内存后仍读取相同选择，不执行隐式迁移。
旧版本已经写成 TickFlow 的配置无法自动还原原来源。

回滚代码不会修改配置文件或行情分区，但会恢复旧版隐式回退行为。
回滚前须确认已选来源可用；不能将回滚视为禁止回退的保障。

## 验证

2026-11-28，在 Linux 本地工作区验证，使用锁文件依赖。
不访问真实网关，不安装新项目依赖，不部署。

已验证：修复前新增后端回归测试为 21 失败、1 通过；
前端路由测试为 4 失败、3 通过。
失败覆盖失效来源、七项引用删除、部分套用及未声明能力。

复现命令（在对应目录执行）：

```bash
# backend/
uv run --frozen pytest tests/test_provider_routing_no_fallback.py tests/test_preferences_cache.py tests/test_capability_matrix.py tests/test_source_packages.py tests/test_custom_loader_install.py tests/test_external_source_routing.py tests/test_engine_routed_daily.py -q
uv run --frozen ruff check app/services/preferences.py app/api/settings.py app/data_providers/capabilities.py tests/test_provider_routing_no_fallback.py tests/test_engine_routed_daily.py tests/test_capability_matrix.py

# frontend/
pnpm exec vitest run src/pages/settings/DataSources.routing.test.tsx src/lib/provider-routing.test.ts src/pages/settings/DataSourceEditor.test.tsx src/components/Modal.test.tsx
pnpm build

# 仓库根目录
git diff --check
```

后端相关测试 140 项通过，耗时 108.90 秒。
保留一项 Polars 日期转换弃用警告。
前端自动测试 11 项通过，覆盖实际设置页确认、取消、错误与重试。
`pnpm build` 通过，Vite 构建耗时 12.08 秒。
构建保留原有大分块及浏览器数据陈旧提示。
`git diff --check` 通过。
Ruff 未新增告警；受检文件仍有 8 项历史告警。
完整 Ruff 命令因历史告警返回非零，不能称为全量检查通过。
新回归测试自身检查通过。历史告警未顺手修复。

## 集成边界与未验证项

- 本单证明路由不被 L1—L3 改写，不代表全链路已禁止回退。
  日K、除权、财务、全量分钟等调用方仍有独立回退点。
  由 QUANT-121、140、142 等任务处理，QUANT-124 合并验证。
- 只修改引擎测试中旧 getter 返回值的断言。
  独立引擎实现仍归 QUANT-146，未扩展其支持能力。
- 行情分区、DuckDB 视图及历史数据不迁移。
  不清空已有行情、筛选或回测缓存。
  前端仍按原查询键刷新偏好、能力矩阵、源清单和行情状态。
- 无浏览器工具，未取得桌面/窄屏截图。
  未进行真实网关联调和部署验证。
- 被引用源的卸载不触发底层删除。
  未被引用的内置依赖卸载仍沿用原操作，可能耗时较长。
  持锁期间其他偏好写入会等待；未声称性能提升。

## 约定差异与审核

本任务已确认方案覆盖 CONTRIBUTING 中“非法值回退默认自愈”的旧规则。
本次按任务优先级保留非法值并明确不可用。
默认字段缺失、显式选择及外部包显式重置不属于隐式回退。

作者已核对改动范围与接口兼容；整张任务待 Review 审核。
审核结论应包含代码、测试和本报告，不能只审核文档。
