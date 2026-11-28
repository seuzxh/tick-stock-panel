# GXQuotes 接入方案调研

任务 QUANT-119。状态：方案已确认，补正后待复审；未开发、未部署。调研日期 2026-11-27，决策与补正日期 2026-11-28。

## 结论

推荐用「外部数据源包 + 外部后端扩展包」接入，另用薄分支关闭隐式回退。只靠外部包满足不了「禁用静默回退」：隐式路径共 19 处（口径见 2.3 节），外部包一处也关不掉。赵祥辉已确认全部方案决策，包括纳入薄分支、以 `main@2b1dfeed` 为目标版本，以及将指数、交易型开放式指数基金（ETF）清单与交易日判定纳入禁止回退范围。

## 1 架构基准

### 1.1 版本

| 对象 | 固定提交 | 说明 |
| --- | --- | --- |
| TSP（Tick Stock Panel）基准 | `2b1dfeedb56499ac1bf483f0802085df210ca8a1` | `seuzxh/tick-stock-panel` 的 `main`，`VERSION` 为 `v0.4.3`，提交时间 2026-11-27 |
| 上游发布标签 | `175a24ed669dda59f3408afc7860d9fd082ae628` | `shy3130/tick-stock-panel` 的 `v0.4.3` |
| 待评审方案 | `76cd4161ea935792adc7d724e2ee18cec7f10134` | 分支 `docs/gxquotes-integration`，基线等于 TSP 基准 |
| GXQuotes | `2bbda33a940d6a53a1a5a0ece12191add03a4541` | `seuzxh/GXQuotes` 的 `master`，等于标签 `v2.1.2`，提交时间 2026-08-28 |

- 基准比上游标签多 2 个提交，即 1 个修复提交和它的合并提交。`git diff --stat 175a24ed 2b1dfeed` 显示差别只有 5 个文件，全部是 tdxquant 插件、它的测试和 `packaging/tsp.spec`。Provider 契约、标的维表、K 线规范化的文件两者一致。
- 待评审方案只比基准多 1 个文件 `docs/gxquotes-integration.md`。它把基线写作 `2b1dfee`，与本次核对一致。
- GXQuotes 有未合并分支 `docs/agent-endpoint-guide-20261123`（`2398cc0222534d4c574041f18f6704410bc7635b`，领先 `master` 4 个提交），改了 4 个文档文件。本调研未采用。
- 目标版本已定为 `seuzxh/tick-stock-panel` 的 `main@2b1dfeed`，部署仍须另行确认。既有公开版实例按 QUANT-94 的描述部署于 `ef5d6382fa3ffd8d2e04f1240043cdb72ac8d06f`。该提交的 `VERSION` 是 `v0.4.1`，比基准少 20 个提交。实例的实际运行版本未核实。

### 1.2 架构与数据流

TSP 是 FastAPI + Polars 的单体后端加 React 前端。行情链路是：数据源 → 同步与规范化 → Parquet 与 DuckDB 视图 → enriched → 策略、监控、回测 → API 与 SSE → 页面（`CONTRIBUTING.md` §2.2）。enriched 指附带指标的前复权数据。

能力路由有三个要点：

- 七项能力各有一个偏好字段，默认值都是 `tickflow`（`backend/app/data_providers/capabilities.py:28-89`）。七项是日K、除权因子、实时行情、分钟K、五档盘口、财务数据、全量分钟。
- `provider_has_dataset` 判断所选源是否声明了该数据集（`backend/app/data_providers/custom/loader.py:370-378`）。未声明时各入口自行决定去向，多数落到 TickFlow。
- 能力集由 TickFlow 档位与外部源补授合成（`backend/app/tickflow/policy.py:298-321`）。设置页能力矩阵的 `usable` 是页面门控的依据。

外部包有两种，都在「设置 → 导入与备份」安装，重启后生效：外部数据源包带 `plugin.yaml`，外部后端扩展包带 `extension.yaml`。

### 1.3 GXQuotes 协议形态

依据 GXQuotes 仓库的 `docs/API/中焯官方文档/README.md` 与 `docs/API/接口功能清单.md`，固定于 `2bbda33`。本节引用的路径都在 GXQuotes 仓库内。

- 传输是 HTTP GET。路径是 `/reqxml`，参数是 `Action` 与 `outtype=1`，响应为 JSON（`tzt_api/_transport.py:97-118`）。
- 客户端代码不带 Key、鉴权头或签名。网关地址由环境变量 `KLINE_API_BASE_URL` 指定（`tzt_api/_transport.py:87-95`）。授权方式未核实。
- 接口号：10000 通用属性，10001 分时，10002 K 线，10005 板块菜单，10006 市场排行，10007 板块指数排行。
- 单位：价格除以 1e6 得元，金额除以 1e4 得元，百分比除以 1e5，量的单位是股。
- 官方约束：K 线、分时、明细单次最多 1500 条；排行与列表的 `count` 上限是 100。
- 0.1 秒的请求间隔是客户端自设的，不是供应商配额（`tzt_api/_transport.py:13`、`:75-82`）。官方限频未核实。
- 客户端 `tzt-api` 只依赖 `requests` 与 `PyYAML`，协议本身用纯 HTTP 即可调用（`pyproject.toml:6-12`）。TSP 宿主有 `httpx`，没有 `requests`（`backend/uv.lock`）。
- 仓库没有 LICENSE 文件。接入代码须按文档自行实现，不复制其源码。

接口能力、字段与限频的逐项核验属于 QUANT-120。GXQuotes 的已实现接口清单未列五项：全市场标的枚举、指数快照、五档、逐笔、财务数据。

### 1.4 文档与源码路径

| 用途 | 路径 |
| --- | --- |
| 数据源契约 | `docs/plugin-development.md`、`docs/custom-data-source.md` |
| 外部包安装、升级与回退 | `docs/external-data-source-packages.md`、`docs/extension-packages.md` |
| 二次开发分级与升级预检 | `docs/secondary-development.md`、`scripts/upgrade_check.py` |
| 能力注册表与路由矩阵 | `backend/app/data_providers/capabilities.py` |
| 源注册与 `provider_has_dataset` | `backend/app/data_providers/custom/loader.py` |
| 外部数据源包校验与生命周期 | `backend/app/data_providers/custom/packages.py`、`backend/app/services/package_archive.py` |
| 偏好取值与回退 | `backend/app/services/preferences.py` |
| 日K、除权、分钟同步 | `backend/app/services/kline_sync.py` |
| 实时行情 | `backend/app/services/quote_service.py` |
| 外部包测试范本 | `backend/tests/test_external_source_routing.py`、`backend/tests/test_source_packages.py` |
| GXQuotes 协议与字段 | `docs/API/中焯官方文档/README.md`、`docs/API/接口功能清单.md`（GXQuotes 仓库） |

### 1.5 未核实局限

- 既有实例的实际运行版本与部署环境；目标版本已确定，部署操作未获授权。
- 授权网关的位置、授权方式、限频与留存权限，由 QUANT-120 核验。
- TickFlow 免费服务器对 `exchanges.get_instruments` 与 `quotes.get` 的实际响应。
- 外部包在桌面安装包与 Docker 镜像上的安装冒烟。
- 本文只做静态代码阅读。未运行 TSP，未发起任何行情请求。

## 2 行情入口与回退点

### 2.1 行情入口

路径相对 `backend/app/`。入口行号取自基准提交。

| 能力 | 偏好字段 | 入口 | 取数函数 |
| --- | --- | --- | --- |
| 日K（股票） | `daily_data_provider` | `POST /api/kline/sync`、`/sync_batch`、`/extend_history`、`/repair_daily`（`api/kline.py:1336,1353,1800,1879`）；盘后管道 `jobs/daily_pipeline.py`；`GET /api/kline/daily` 本地缺数时（`api/kline.py:478`）；`POST /api/watchlist/prepare`（`api/watchlist.py:160`） | `sync_and_persist_daily_batch`（`services/kline_sync.py:336`）、`iter_daily_frames`（`services/kline_sync.py:295`） |
| 日K（指数、ETF） | 同上 | 盘后管道 2.3 步；`POST /api/index/sync_daily`（`api/indices.py:139`）；`GET /api/index/daily`（`api/indices.py:40`） | `services/index_sync.py:229`；`api/indices.py:62` |
| 除权因子 | `adj_factor_provider` | 盘后管道 1.5 步；`POST /api/pipeline/adj-factor/run`（`api/pipeline.py:110`）；单标的补齐 | `sync_adj_factor`（`services/kline_sync.py:685`）、`fetch_adj_factor_single`（`services/kline_sync.py:1433`） |
| 实时行情 | `realtime_data_provider` | 行情线程（`main.py:237`）；`POST /api/intraday/refresh`（`api/intraday.py:246`）；`GET /api/intraday/indices`（`api/intraday.py:132`）；订阅租约（`api/intraday.py:27`） | `_fetch_full_market_quotes`（`services/quote_service.py:855`） |
| 分钟K | `minute_data_provider` | `GET /api/kline/minute`（`api/kline.py:1158`）；`POST /api/kline/minute-batch`、`/sync_minute`、`/repair_minute_gaps`、`/reload_minute_day`、`/sync_minute_single`（`api/kline.py:834,1380,1421,1459,1659`）；`GET /api/index/minute`（`api/indices.py:78`）；盘后管道 2.5 步 | `_try_custom_minute`（`services/kline_sync.py:895`）、`fetch_minute_single`（`services/kline_sync.py:1370`） |
| 全量分钟 | `full_minute_data_provider` | 后台线程（`main.py:274-278`） | `services/minute_refresh.py` |
| 五档盘口 | `depth5_data_provider` | 盘中轮询、手动修正、盘后定版 | `_call_depth_batch`（`services/depth_service.py:303`） |
| 财务数据 | `financial_data_provider` | `POST /api/financials/sync/{table}`（`api/financials.py:144`）；每周自动同步 | `_fetch_table`（`services/financial_sync.py:63`） |

### 2.2 不经能力路由的行情依赖

| 依赖 | 位置 | 当前来源 | 是否到达 TickFlow |
| --- | --- | --- | --- |
| 指数与 ETF 标的清单 | `services/index_sync.py:85-100`、`:148-154` | TickFlow 接口 | 是，无条件 |
| 交易日判定 | `services/trading_day.py:85-120` | 先查 fuyao 日历，再用 TickFlow 快照时间戳探测 | 是 |
| 概念与行业的目录、成分 | `services/ext_presets.py:43-52`、`:90-112` | 同花顺 fuyao 接口，凭据复用 `fuyao_api_key`；落在 `data/ext_data/ext_gn_ths` 与 `ext_hy_ths` | 否 |
| 概念涨幅 | `services/rps_rotation.py:222-231` | 成分股涨跌幅的等权均值，不是供应商的概念指数 | 否 |
| 龙虎榜、短线基准 | `services/dragon_tiger.py:70-75` | 写死 fuyao 插件 | 否 |
| 市场总览、轮动、阶段、选股、回测、模拟盘 | `services/` 下各分析服务 | 本地 Parquet 与 enriched | 不直接调用，但数据可能是 TickFlow 写入的 |
| 独立引擎研究任务 | `services/engine_jobs/routed_daily.py:116-180` | 只接受 tickflow、fuyao、tdxquant 与 YAML HTTP 源 | 仅当选 tickflow |
| 能力探测 | `tickflow/policy.py:110-261` | 配置了 TickFlow Key 才调用付费接口 | 仅已配置 Key |

### 2.3 可能到达 TickFlow 的路径

口径：按文件与分支分别计数，直接请求 TickFlow 的 17 处，间接读入 TickFlow 数据的 2 处；不含用户显式选择 tickflow 与能力探测两类；时点是基准提交。路径相对 `backend/app/`，前端写全路径。

前置事实：`get_client()` 在无 Key 或 none、free 档时返回免费客户端 `TickFlow.free()`（`tickflow/client.py:60-73`）。`tiers.yaml` 的 none 档带日K批量能力。所以只删 `TICKFLOW_API_KEY` 拦不住 D1–D4 与 I1–I4 的请求。

| 编号 | 位置 | 触发条件 | 行为 | 可见性 |
| --- | --- | --- | --- | --- |
| L1 | `services/preferences.py:382-393` | 所选源不在可用列表，例如内置插件缺 Key | 取值改为 `tickflow` | 仅日志 |
| L2 | `frontend/src/lib/provider-routing.ts:4-12,33-37` | 设置页点「一键套用」 | 插件未声明的能力写回 `tickflow` | 确认框可见，默认值指向 TickFlow |
| L3 | `api/settings.py:857-881,935-946` | 删除正被引用的自定义源，或卸载正被引用的内置插件依赖 | 日K、分钟K、实时行情、财务数据、除权因子中的相关项写回 `tickflow` | 无提示 |
| D1 | `services/kline_sync.py:386-430` | 日K源未声明 `daily`，或因 L1 回退 | 走 TickFlow 批量日K | 仅注释，无日志 |
| D2 | `services/kline_sync.py:307-325` | 未声明 `daily`；或 ETF、指数零帧 | 修补改走 TickFlow | 仅日志 |
| D3 | `services/index_sync.py:229-254`；总门 `jobs/daily_pipeline.py:553-556` | 未声明 `daily`；或指数、ETF 零行 | 本轮改走 TickFlow。总门在 TickFlow 有日K能力时放行，无 Key 时恒成立 | 未声明时无日志；零行时仅日志 |
| D4 | `api/indices.py:62-73` | 本地指数日K为空 | 不看偏好，直接请求 TickFlow；响应标 `source:"live"` | 无来源提示 |
| A1 | `services/kline_sync.py:701-731` | 除权源未声明 `adj_factor` | 走 TickFlow 除权 | 仅注释，无日志 |
| A2 | `services/kline_sync.py:713-723` | 自定义源对 ETF 返回空帧 | 改走 TickFlow | 仅日志 |
| A3 | `services/kline_sync.py:1441-1453` | 未声明 `adj_factor`，或 ETF 空帧 | 走 TickFlow 除权 | 无日志 |
| I1 | `services/instrument_sync.py:81-95` | 日K源是 tickflow、未注册、未实现 `get_instruments`，或调用抛异常 | 直连 TickFlow 取标的维表 | 仅日志 |
| I2 | `services/index_sync.py:85-100` | 无条件 | 直连 TickFlow 取指数、ETF 清单 | 仅日志 |
| I3 | `services/index_sync.py:148-154` | TickFlow 有 `QUOTE_POOL` 能力 | 直连 TickFlow 补指数清单 | 无 |
| I4 | `services/trading_day.py:85-120` | fuyao 日历不可用 | 用 TickFlow 快照时间戳判定交易日 | 无 |
| Q1 | `api/intraday.py:132-148` | 指数行情缓存为空 | 读本地指数日K兜底，间接读入 TickFlow 数据 | 响应标 `source:"index_daily"` |
| M1 | `services/quote_service.py:1747-1754`、`api/kline.py:912` | 本地分钟库已有数据 | 本地优先，分区可能由 TickFlow 的全量分钟写入 | 无 |
| P1 | `services/preferences.py:382-393` → `services/depth_service.py:307-312` | 已选五档源失效 | 偏好回退后走 TickFlow 五档 | 仅日志 |
| P2 | `services/financial_sync.py:63-93` | 已选源未声明 `financial`，且 TickFlow 有财务能力 | 走 TickFlow 财务 | 仅日志 |

三点归纳：

- 19 处全部无法由外部包关闭。原因是它们都在宿主代码里，插件只能避免触发，不能改写。
- D4、I2、I3、I4 无视数据源偏好。L3 由删除数据源或卸载插件依赖触发。其余 14 处按「触发条件」列的条件触发。
- A1、A3 在无 Key 时被能力门拦下，不发请求。但缺因子时 enriched 按原始价计算且不提示（`indicators/pipeline.py:259-260`、`:1077-1078`）。这是静默降级，不是回退。

### 2.4 已核实不跨源的路径

- 实时行情：所选源未声明或未注册时，保留已有行情并返回（`services/quote_service.py:863-868`、`:931-932`）。偏好回退被识别并改回已存源名。
- 实时补拉与指数快照：只用同一个源。失败时保留旧数据或沿用上轮缓存（`services/quote_service.py:879-916`）。
- 扩展采集器的行情门面：同口径，未声明即抛错（`extensions/market_access.py:53-68`）。
- 分钟K：只有显式选 tickflow 才请求 TickFlow（`services/kline_sync.py:833-839`、`:867-889`）。
- 五档：未声明即跳过本轮，单批失败隔离（`services/depth_service.py:312-327`）。
- 独立引擎研究任务：外部 Python 包直接报 `UNSUPPORTED_CAPABILITY`，不回退（`services/engine_jobs/routed_daily.py:168-175`）。

### 2.5 数据库与缓存如何沿用

- 存储与数据源无关。行情按日落 Parquet 分区，DuckDB 只建内存视图（`tickflow/repository.py:172-179`）。新源经同一仓库接口写入，表结构不变。
- 写入链路不变。步骤是：provider 帧 → 合并去重，后写覆盖 → 原子替换 → 刷新视图 → 更新 enriched 世代号 → SSE → 前端查询失效。
- 逐行来源不落盘。`DAILY_STORAGE_SCHEMA` 没有 `source` 列（`parquet.py:13-23`）。统一视图把 `source` 写死为 `'tickflow'`（`tickflow/repository.py:250-299`）。
- 旧历史直接拼接。日K从本地最新日增量拉取（`jobs/daily_pipeline.py:328-345`），换源前的 TickFlow 历史保留。拼接处没有价格基准检查。
- 切换不清缓存。`PUT /api/preferences/data-providers` 只写偏好并重探能力（`api/settings.py:977-991`）。enriched、筛选、回测的缓存键不含数据源。
- 分钟库以原始价落盘，读取时做前复权投影（`docs/plugin-development.md:289-292`）。
- 配置备份不含行情（`docs/extension-packages.md:17`）。切换前须手工备份 `data/` 下的 `kline_*`、`adj_factor*`、`instruments*`、`financials`、`depth5`、`user_data`、`ext_data`、`research`。

## 3 接入方案比较

| 维度 | 方案一：HTTP + YAML 自定义源 | 方案二：外部包，不改源码 | 方案三：外部包 + 薄分支 |
| --- | --- | --- | --- |
| 改动范围 | 1 个 YAML 文件，放 `data/data_sources/` | 新建外部数据源包与外部后端扩展包；TSP 源码零改动 | 方案二，加最多 11 个文件的分流条件改动与回归测试 |
| 能否禁用静默回退 | 否 | 否，19 处都关不掉 | 是，逐处改为明确不可用 |
| 协议适配 | 数值变换只有乘 100、除 100、除 10000；无游标字段；无标的维表、指数快照、按标的补拉 | 纯 Python，用宿主已有的 `httpx`；不许带原生库与 wheel | 同方案二 |
| 兼容与升级 | 不受版本影响 | `requires_app` 约束版本；主程序升级不影响 | 薄分支须随上游升级重放；有 `scripts/upgrade_check.py` 预检 |
| 测试 | 设置页试拉 | 假客户端契约测试；有多进程安装集成用例范本 | 另加每个回退点的回归测试 |
| 回滚成本 | 删 YAML，偏好写回 tickflow | 停用或卸载，重启生效；可回退上一版本 | 方案二，加重新部署上游版本 |
| 独立引擎研究任务 | 可用 | 不可用，明确报错 | 首版同方案二 |

方案一的依据：变换清单在 `packages/tivelo-data/src/tivelo_data/http/mapper.py:62-67`，数据集配置无游标字段（`packages/tivelo-data/src/tivelo_data/http/config.py:33-52`），`GenericHTTPProvider` 没有上述三个方法（`backend/app/data_providers/custom/provider.py:108-520`）。GXQuotes 价格要除以 1e6，现有变换凑不出；K 线超过 1500 条要用游标。方案一只适合验证字段。

方案二的依据：外部数据源包只收源码文件，不装依赖，`datasets` 限定七项（`backend/app/services/package_archive.py:18-19`、`backend/app/data_providers/custom/packages.py:29-32`）。概念数据可以走外部后端扩展包：外置包与源码扩展共用同一个注册器，可注册采集器（`backend/app/extensions/packages.py:314-352`）。

## 4 推荐方案

采用方案三，分两步交付。薄分支指基于固定提交、只含最小补丁的分支。

1. **外部包先落地，不改 TSP 源码。** 外部数据源包按核实结果声明数据集，候选是日K、除权因子、实时行情、分钟K。另按需实现标的维表、指数快照两个可选方法。概念目录、成分与概念指数用外部后端扩展包，新增独立页面。此步能验证字段、口径与安装链路。
2. **薄分支关闭隐式回退。** 以 `2b1dfeed` 为基线单独成 PR，逐项处理 2.3 表：
   - L1、P1：偏好不再回退，改为保留源名并按不可用处理。沿用实时与分钟已有的做法（`services/quote_service.py:863-868`、`services/kline_sync.py:833-839`）。
   - D1、D2、D3、A1、A2、A3、P2：未声明或空结果时返回不可用，不落到 TickFlow 分支。D3 的管道总门同时去掉「TickFlow 有日K能力」这一支。
   - D4、I2、I3：改为跟随日K源，调用插件的 `get_daily` 与 `get_instruments`。
   - I1：失败时明确报错，保留旧维表。
   - I4：fuyao 日历不可用时明确返回不可用，不再用 TickFlow 快照探测交易日。
   - L2：「一键套用」只更新已声明能力；未声明能力保留原路由，并在确认框列明，不写回 `tickflow`。
   - L3：自定义源删除或内置插件依赖卸载仍被引用时拒绝操作，提示先切换来源。外部数据源包沿用现有默认拒绝逻辑（`backend/app/custom/source_packages/routes.py:59-72`、`backend/app/data_providers/custom/packages.py:292-316`）。

推荐理由有三条：

- 插件机制成熟，契约清楚。实时行情、分钟K、全量分钟、五档已明确不跨源。
- 项目要求「禁用静默回退」。19 处隐式路径都在宿主代码里，只有改源码才能关闭。
- 薄分支只改分流条件，不触碰策略、回测与存储。

薄分支须在全链路验证（QUANT-124）之前合入，否则「无静默回退」的验收过不了。

## 5 风险

| 风险 | 依据 | 对策 |
| --- | --- | --- |
| 新旧数据混存且不可追溯 | `source` 列不落盘，视图写死 tickflow | 用干净数据目录做隔离验证；现网切换前备份 `data/`；在拼接日抽样比对两个来源 |
| 除权因子口径不一致 | GXQuotes 给累计比例，TSP 要单事件因子；缺因子时静默按原始价计算 | QUANT-120 先验证；未验证前不声明 `adj_factor`，薄分支在因子缺失时明确提示 |
| 指数、ETF 日K零行即回退 | D3 | 插件覆盖指数与 ETF 日K，或由薄分支关闭 |
| 全量分钟吞吐不足 | GXQuotes 只有逐标的分钟接口 | 首版不声明 `full_minute`，界面明确不可用 |
| 侵权 | GXQuotes 仓库无许可证 | 按协议文档自行实现，不复制源码 |
| 网关授权与限频不明 | 1.3 节 | QUANT-120 核验后再定采集节奏 |
| 外置包注册采集器缺专门测试 | 未找到针对外置包注册采集器的测试，现有 `backend/tests/test_ext_collector.py` 只覆盖源码扩展 | 概念扩展包自带安装与采集测试 |
| 既有实例落后于目标版本 | 既有实例比基准少 20 个提交 | 外部包用 `requires_app` 约束；部署前另获确认并先升级 |

## 6 决策记录与待决策项

### 6.1 已确认

2026-11-28，赵祥辉在 QUANT-119 确认：

1. 授权本文提交并推送到 `docs/gxquotes-integration` 分支，提交带 DCO 签署。
2. 薄分支纳入推荐方案，单独提 PR。
3. 目标版本以 `seuzxh/tick-stock-panel` 的 `main@2b1dfeed` 为准。既有实例需先从 `ef5d6382` 升级，部署另行确认。
4. 指数、ETF 清单与交易日判定纳入禁止回退范围，对应 I2、I3、I4。

首次审核后，赵祥辉确认以下补正方案：

5. L2 的「一键套用」只更新已声明能力；未声明能力保留原路由并在确认框列明，不写回 `tickflow`。
6. L3 的自定义源删除与内置插件依赖卸载仍被引用时拒绝操作，提示先切换来源；外部数据源包沿用现有默认拒绝逻辑。
7. 除权因子先由 QUANT-120 验证；不能提供时，界面明确显示除权因子不可用，并停用依赖前复权的功能。
8. 概念页采用独立页面，并停用同花顺概念预设 `ext_gn_ths`。原因是带「概念」字样的扩展表会被自动合并进轮动与板块监控（`services/market_overview_builder.py:160-167`、`services/sector_monitor.py:38-45`）。原地替换 `/concept-analysis` 必须改核心源码。
9. 独立引擎研究任务首版不支持外部 Python 包，界面明确不可用。
10. 合并 QUANT-119 与 QUANT-120 的术语，统一落入 `docs/术语表.md`。

### 6.2 待决策

无。

## 7 术语

本项目术语以 `docs/术语表.md` 为唯一事实源。QUANT-119 与 QUANT-120 的术语已合并，后续变更只维护该文件。

## 8 核验记录

**做了什么。** 检出基准提交并固定版本。阅读数据源契约与外部包文档。清点七项能力的入口、不经路由的依赖与全部回退路径。核对数据库与缓存的沿用方式。比较三种接入方案并给出推荐。核对 GXQuotes 项目说明文档的路径、版本与协议形态。

清点方法：先派 8 个只读子任务分领域检索，再对引用位置逐条复核。复核中修正 2 处：标的维表源返回空列表时返回 0 并保留旧维表，不回退；管道总门是放行条件，不是回退分支，已并入 D3。

**验证了什么。**

- 版本事实由 `git` 与 GitHub 接口直接取得：基准、上游标签、待评审方案、GXQuotes 的提交、标签、分支与许可证。
- 1.3 节的传输、依赖、单位与条数上限，已对照 GXQuotes 固定提交下的 `tzt_api/_transport.py`、`pyproject.toml` 与官方文档 README 复核。
- 2.3 表 19 处、2.4 节 6 处与 2.5 节的代码位置，已逐行阅读源码复核。
- 2.1 节的路由行号由检索路由装饰器取得。
- 全文引用的文件与行号已用脚本核对，全部存在且在行数范围内。

**遗留什么。**

- 未运行验证：没有启动 TSP，没有安装外部包，没有调用 GXQuotes 网关。见 1.5 节。
- 未逐行复核：2.2 节各分析服务的读取方式、2.5 节写入链路的各环节与缓存键的构成、数据目录的完整布局、能力探测的调用点、除权以外的接口字段口径。这些由领域检索得出，引用位置供复核。
- 范围外发现，未处理：多个接口的 403 文案含「Pro+ 权限」字样，如 `backend/app/api/kline.py:1823`、`:1910`、`backend/app/api/indices.py:148`，与能力层中立的要求不符。`backend/app/api/kline.py:1169` 的注释仍写「回退 TickFlow」，与代码不符。

## 9 审核、修复与复审记录

### 9.1 首次审核

2026-11-28，Review@Mac Studio 审核提交 `3ff3e470f0a5db3ac1fa27398c67edae387892cb`，结论为「未通过，需补正后复审」。完整审核报告见 QUANT-119 评论附件 `quant-119-review-report.md`。

| 审核发现 | 修复结果 |
| --- | --- |
| 文档未记录审核结论、修复与复审 | 更新文档状态，新增本节；复审结果待复审后补录 |
| 第 4 节引用 L2、L3，但第 6 节遗漏 | 在第 4、6 节补齐处置；内置插件依赖卸载纳入 L3，隐式路径由 18 处改为 19 处，并同步全部统计 |
| `docs/术语表.md` 未落盘 | 合并 QUANT-119 与 QUANT-120 的术语，新增统一术语表，第 7 节改为引用该文件 |

### 9.2 复审

待 Review@Mac Studio 复审。复审结论、对应提交与遗留项在复审后补录。
