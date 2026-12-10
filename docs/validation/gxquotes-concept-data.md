# GXQuotes 概念数据交付记录

2026-11-28，QUANT-123。实现与本地验证已完成。赵祥辉已授权提交、推送及创建 PR；未部署。

## 基准与依据

- 宿主基准：`2b1dfeedb56499ac1bf483f0802085df210ca8a1`。
- 方案：`2b9be6adb4c70c75667d8064c9d60033c9109e3e` 的 `docs/gxquotes-integration-research.md` 第6.1节。
- 能力清单：`ee8d02ce03e2e3779f36a6ff5abd2344a19d72b1` 的 `docs/gxquotes-capability-matrix.md`。
- GXQuotes 文档：`2bbda33a940d6a53a1a5a0ece12191add03a4541` 的 `docs/API/concept_plate_api.md`、`docs/API/中焯官方文档/README.md`。按协议文档实现，未复制供应商源码。
- 赵祥辉已确认独立概念页及停用同花顺预设。上游清单只验证小样本；全量完整性、盘中鲜度和留存权限仍不构成上线证据。

## 实现与接口

采用现有外部扩展包和采集器机制。源码位于 `extensions/gxquotes-concept/`。
包通过设置页导入，独立页面为 `/gxquotes-concepts`。
配套宿主修改必须同时交付，单独安装扩展包不能阻止旧入口读取。

接口前缀：`/api/extensions/gxquotes.concept`。

| 入口 | 协议与口径 |
| --- | --- |
| `/catalog` | 10007，market=44、subtype=1；分页去重，中焯分类 |
| `/plates/{code}/members` | 10005；排除板块自身，按非板块行推进分页，证券代码与市场联合映射 |
| `/plates/{code}/kline?period=daily` | 10002/500，不复权指数点数 |
| `/plates/{code}/kline?period=1m` | 10002/501，北京墙钟，locator 翻页去重 |
| `/plates/{code}/trend` | 501：概念分时未经能力核验 |
| `/plates/{code}/history-members` | 501：不支持历史时点成分 |
| `/status` | 配置状态、能力说明及旧数据存档提示；配置存在不代表网关在线 |

行情价格除1,000,000，金额除10,000。
成交量保留股，并提供除100后的手数。
涨跌幅除100,000，输出小数制。
可选字段缺失保留空值，不补零。
必要列缺失拒绝，不将坏响应视为合法空结果。

`observed_at` 表示采集时间。
`TimeStamp` 与 `HQDateTime` 保留各自含义。
不以采集时间代替行情时间。
多页排行不保证强一致快照。

## 存储、同步与隔离

采集器 `gxquotes.concept.members` 复用 `ExtCollector`、`PullScheduler` 和现有 Parquet 写入。
默认创建 `ext_gn_gx`，自动拉取关闭。
全量成功才替换快照，重复证券合并。
重复采集删除已退出成分，不保留旧成员。
部分失败、目录为空或无法映射证券时，保留旧快照。
目标日期必须是当天，历史和未来日期均拒绝。

旧 `ext_gn_ths` 自动拉取停用，文件保留。
宿主以 `ext_gn_gx/config.json` 存在作为切换标记。
旧扩展表查询返回409并说明已停用。
旧手动拉取明确失败；市场总览及板块监控不读取旧成分。
历史轮动不使用 GXQuotes 当前成分构造历史样本。
个股标签使用宿主扩展表接口，并传入证券过滤条件。

写入沿用宿主扩展数据缓存失效机制。
行情页面按请求代次丢弃过期详情响应。
不新增数据库表、依赖声明或独立缓存层。
请求失败时保留当前来源；上游错误文本不直接回传。

## 本地验证

复现命令均从仓库根目录运行，Python 使用已有后端环境。

```sh
backend/.venv/bin/python -m pytest backend/tests/test_gxquotes_concept.py backend/tests/test_ext_collector.py backend/tests/test_sector_monitor.py backend/tests/test_rps_rotation_map_cache.py backend/tests/test_rps_rotation_intraday.py backend/tests/test_rps_rotation_days_cache.py backend/tests/test_ext_data_rows_date_guard.py backend/tests/test_ext_data_dimension_members.py backend/tests/test_ext_data_latest_sync_timezone.py -q
backend/.venv/bin/ruff check --config backend/pyproject.toml extensions/gxquotes-concept backend/tests/test_gxquotes_concept.py
pnpm --dir frontend exec vitest run src/extensions/runtimeSlots.test.tsx
pnpm --dir frontend build
node --check extensions/gxquotes-concept/frontend/extension.mjs
git diff --check
```

已验证：后端上述组合55项通过。
回归先复现5项草稿缺陷，再修复通过。
覆盖空成分、重复证券、变更替换、部分失败保留旧文件、缺字段、单位、分页、日期拒绝及业务错误脱敏。
外部包安装、采集器注册及两次启动测试通过。

扩展包既有测试首次运行：41项通过、1项完整应用启动超时。
在 backend 目录明确 `PYTHONPATH=.` 单独重跑启动用例：1项通过，7.12秒。
首次超时原因未确定，不宣称已修复宿主性能。

新扩展与新测试 Ruff 检查通过。
六个宿主文件存在34条基线告警。
逐文件对比基准的告警代码与内容，无新增告警。
前端按原锁文件恢复依赖，未变更依赖声明。
前端接口及运行时插槽测试3项通过。
前端构建通过；保留已有浏览器数据过期及大包提示。

## 交付与限制

补丁附件包含宿主、扩展、测试及本文。
ZIP 扩展包仅供隔离验证，不能代替宿主补丁。
新术语沿用 `docs/product/术语表.md`，本任务不引入新术语。

未验证：真实网关、全量概念完整性、盘中漂移、页面视觉与窄屏人工检查。
未部署，未操作生产配置或旧数据。
全链路入口审核交由 QUANT-124。
部署及留存授权交由 QUANT-125。

提交权限：赵祥辉在 QUANT-123 评论 `01a220c8-4844-737d-8e79-8593d97bebdf` 明确授权。
目标分支为 main，交付后进入审核，不自动合并或部署。
人工页面验证与真实网关联调尚未完成，不以本地测试代替整单验收。

回滚：停止使用新扩展，保留备份与两套数据。
移除扩展包不会自动恢复旧概念拉取。
恢复旧方案需人工确认切换标记及预设，避免隐式恢复旧数据源。

## 授权后复验

本轮在 backend 目录运行：

```sh
PYTHONPATH=. .venv/bin/python -m pytest tests/test_gxquotes_concept.py tests/test_ext_collector.py tests/test_extension_packages.py tests/test_sector_monitor.py tests/test_rps_rotation_map_cache.py tests/test_rps_rotation_intraday.py tests/test_rps_rotation_days_cache.py tests/test_ext_data_rows_date_guard.py tests/test_ext_data_dimension_members.py tests/test_ext_data_latest_sync_timezone.py -q
```

结果：73项通过，4.91秒，包含完整应用启动用例。
前端运行时插槽测试3项通过，构建通过。
新扩展与新测试 Ruff 检查通过，`git diff --check` 通过。
本轮不改变功能代码，更新授权和验证记录。
提交时仅对该命令跳过自动 AI 署名钩子，保留 DCO 签署。
已核对该仓库没有其他生效的 Git 钩子，不修改共享配置。
