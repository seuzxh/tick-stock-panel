# GXQuotes 行情源接入计划

> 这份计划记录早期外部插件的实施过程。工作台已内置 GXQuotes。当前配置见[使用与迁移指南](../operations/gxquotes-usage-and-layout.md)，九项能力分工见[路由表](../operations/gxquotes-routing.md)。

> 状态（2026-12-01 更新）：已实现外部插件和只读网关探测；60 分钟分页已修复，股票/ETF/普通指数目录及行情已接入，行业/概念/地域/风格板块目录、成分和个股反向关系已作为可选 Provider 方法实现并实测，仍需外部调用与快照发布器。交付与最新测试记录见 [实施验证记录](../validation/gxquotes-provider.md)。下文保留原实施计划，未勾选条目不代表最新完成状态。完整交易时段和生产上线验收仍待完成。
> 本文保留设计依据和原始验收清单；后续执行者先查下表及验证记录，避免重复实施已完成项。

| 阶段 | 当前状态 | 剩余现场验收 |
| --- | --- | --- |
| P0 网关探测 | 固定代码批量、5,581 只证券枚举、原价 A/B、日 K/分钟/快照已实测 | 长期历史深度、上市首日及除权日的跨来源一致性 |
| P1 客户端与安装包 | 客户端、规范化、Provider v1 ZIP 及安装测试已完成 | Docker/桌面发行环境安装 |
| P2 日 K | 原价、分段迭代、日期裁剪、宿主落盘与查询已验证 | 生产历史回填及与现有因子源联合验收 |
| P3 分钟 K | locator、去重、覆盖检查、取消、分钟落盘与重复写入已验证；所有周期已统一 1,000 根分页，60 分钟真实历史验证通过 | 长期历史边界及停牌跨日连续性 |
| P4 完整快照 | 证券池、分批完整性、真实行情时间与补拉失败隔离已验证 | 完整交易时段、冷启动/重连及 P50/P95 |
| P5 全市场分钟 | 批量当日分钟和最新窗口已验证；原价迁移与回退说明已补充 | 生产切换、跨日缺口回补及与历史补数并行时的容量 |
| P6 目录与板块 | 股票/ETF/普通指数独立目录，四类板块目录、正向成分和反向关系已实现并实测 | 宿主通用板块能力、自动刷新调度和生产扩展表发布 |

**目标：** 通过 TSP 已有外部数据源插件接入 GXQuotes，覆盖秒级行情快照、分钟 K 线和日 K 线。

**架构：** 使用 `plugin_api_version: 1` 的 Python Provider ZIP，复用能力路由、Polars 计算、Parquet 落盘和 DuckDB 查询。优先验证 GXQuotes 所用中焯网关的固定证券列表批量查询，避免把实时排行翻页误作完整快照。

**技术栈：** Python ≥3.11、TSP Provider v1、HTTP、Polars；现有 GXQuotes Python 包名为 `tzt-api`，版本 2.1.0。

**需求与契约：** [已有架构调研](../architecture/market-data-architecture.md)、[Provider 契约](../development/plugin-development.md)、[外部 ZIP 安装](../product/external-data-source-packages.md)、[HTTP YAML 契约](../development/custom-data-source.md)、[二次开发边界](../development/secondary-development.md)。本文落实用户的“秒级快照、分钟和日 K 线”需求；全市场分钟归档单独验收。

调研日期：2026-11-29。TSP 源码基线 `4ad94c756d8b3b16c89dd9ea92bb059bb39dcabd`；GXQuotes 基线 [`b3a6a896c4523dc6d3b1f1ecbccce11181d1dbb2`](https://github.com/seuzxh/GXQuotes/commit/b3a6a896c4523dc6d3b1f1ecbccce11181d1dbb2)。下文区分已经实现的接口、官方文档描述和仍需实测的能力。

## 1. 接入方式与已有能力

推荐 **Python 外部插件 ZIP**。HTTP YAML 适合简单映射；本次需要处理证券池、跨批完整性、分钟 locator、失败语义和共享限流，Python Provider 更合适。第一阶段不增加独立中间服务，不改行情存储架构，也不要求同时开发 Tivelo v2 适配器。

GXQuotes 是主动 HTTP 拉取客户端，传输层调用 `GET {base_url}/reqxml`，未发现已实现的 WebSocket 订阅入口。`KLINE_API_BASE_URL` 指向实际网关；仓库地址不是行情服务地址。当前配置没有独立 API Key 契约，不应为了套模板虚构 `GXQUOTES_API_KEY`。

| 需求 | GXQuotes 当前证据 | TSP 对接点 | 结论 |
| --- | --- | --- | --- |
| 日 K | `KLineFetcher.fetch_day_kline(..., begindate, enddate, adjust)` | `get_daily`、可选 `iter_daily` | 可适配；显式 `adjust="none"` |
| 分钟 K | `MinKLineFetcher.fetch_min_kline(..., freq, count, pages, adjust)`，locator 翻页 | `get_minute`、`iter_minute` | 可适配；需增加日期范围裁剪、历史覆盖检查和有界迭代 |
| 股票快照 | `MarketRankFetcher.get_market_rank()`，单页最多 100 只 | `get_realtime` | 排行不是完整快照接口，不能直接全量替换 |
| 固定列表批量快照 | 官方文档有 `Action=10000` 多股票接口；SDK 已用它取单股板块关联属性 | `get_realtime`、`get_realtime_symbols` | 优先探测；批量行情公开方法尚需实现 |
| 指数、ETF 快照 | 10000 是候选入口；`all_a` 排行不代表指数/ETF 覆盖 | `get_realtime_indices`、`get_realtime_symbols` | 必须分资产验证，不能宣称已支持 |
| 全市场分钟更新 | 现有公开分钟方法按单标的请求；10000 批量分钟尚未验证 | `get_intraday_batch`、可选 `get_intraday_latest` | 独立性能门槛，后置启用 `full_minute` |
| 除权因子 | `fetch_day_kline_with_factor()` 返回后复权价和累计比值 | `get_adj_factors` | 不能直接映射为 TSP 单事件 `ex_factor` |

依据：[GXQuotes README](https://github.com/seuzxh/GXQuotes/blob/b3a6a896c4523dc6d3b1f1ecbccce11181d1dbb2/README.md)、[HTTP 传输层](https://github.com/seuzxh/GXQuotes/blob/b3a6a896c4523dc6d3b1f1ecbccce11181d1dbb2/tzt_api/_transport.py)、[K 线实现](https://github.com/seuzxh/GXQuotes/blob/b3a6a896c4523dc6d3b1f1ecbccce11181d1dbb2/tzt_api/_base.py)、[排行契约](https://github.com/seuzxh/GXQuotes/blob/b3a6a896c4523dc6d3b1f1ecbccce11181d1dbb2/docs/API/market_rank_api.md)。

## 2. 目标链路

```mermaid
flowchart TD
    GW["中焯 HTTP 网关<br/>GXQuotes 使用的行情源"]
    CL["gxquotes 插件 client<br/>连接复用、共享限流、分页、错误分类"]
    POOL["证券池版本<br/>固定代码列表、交易所、资产类型"]
    RT["实时适配<br/>按固定列表分批拉取<br/>校验覆盖率与行情时间"]
    BAR["K 线适配<br/>不复权、股转手、日期裁剪<br/>有界 Polars 帧"]
    ROUTE["TSP Provider 与能力路由"]
    HOT["实时行情服务<br/>Polars 快照与 enriched 缓存"]
    SYNC["TSP 日线 / 分钟同步服务"]
    PQ[("Parquet 文件")]
    DUCK["DuckDB 视图 / SQL 查询"]
    UI["API、SSE、图表与策略"]
    GW --> CL
    POOL --> RT
    CL --> RT
    CL --> BAR
    RT --> ROUTE
    BAR --> ROUTE
    ROUTE --> HOT
    ROUTE --> SYNC
    SYNC --> PQ
    PQ --> DUCK
    HOT --> UI
    DUCK --> UI
```

插件负责取数和规范化；TSP 负责既有缓存、历史写入和视图刷新。不要让插件自行写核心 Parquet、创建另一套 DuckDB，或为每个页面重复请求网关。秒级刷新当前快照与保存每一秒的历史快照是两个需求：本次接入不自动增加逐秒快照归档。

## 3. 数据契约与关键风险

### 3.1 字段映射

下表以 **GXQuotes 已换算的 Python 返回值** 为起点。若插件直接读网关原始字段，必须先按 GXQuotes 字段定义换算，避免重复缩放。

| GXQuotes 字段 | TSP 字段 | 转换规则 |
| --- | --- | --- |
| `sh600519`、`sz000001`、`bj920001` | `symbol` | 转成 `600519.SH`、`000001.SZ`、`920001.BJ`；反向请求保留显式市场 |
| `price` | `last_price` | 元，直接使用 |
| `previous_close` | `prev_close` | 元；与报价基准价 `reference_price` 区分，除权日用样本核对 |
| `change` | `change_amount` | 元 |
| `change_pct`、`turnover_rate` | 同名字段 | 百分数除以 100：`3.66 → 0.0366`；量比不除以 100 |
| `open/high/low/close` | 同名字段 | K 线必须显式请求不复权 |
| `volume` | `volume` | 股除以 100 转手；快照为当日累计量，分钟为该根成交量 |
| `amount` | `amount` | 已是元，直接使用 |
| 日 K `date` | `date` | `pl.Date`，按请求区间过滤 |
| 分钟 `date` + `time` | `datetime` | 北京墙钟 naive datetime；验证分钟起止标签、午休及集合竞价 |
| 候选原始属性 27 `TimeStamp` / 595 `HQDateTime` | 实时 `timestamp` | 验证真实单位与时区后转换为 Unix 毫秒；行情时间与接收时间分开 |

原始价格除以 `1_000_000`、原始金额除以 `10_000`；原始百分比除以 `1_000` 得到百分数，再除以 100 才是 TSP 入口小数。以实际转换代码和官方单位表为准，GXQuotes `_base.py` 的部分单位文字与数值系数不一致，不按注释名称猜测。

依据：[字段定义与转换](https://github.com/seuzxh/GXQuotes/blob/b3a6a896c4523dc6d3b1f1ecbccce11181d1dbb2/tzt_api/quote_fields.py)、[官方属性表](https://github.com/seuzxh/GXQuotes/blob/b3a6a896c4523dc6d3b1f1ecbccce11181d1dbb2/docs/API/中焯官方文档/行情3.0股票属性ID_v1.229.md)。排行当前固定字段不包含上述行情时间，不能拿本地抓取时间证明行情新鲜。

### 3.2 完整快照与证券池

`get_realtime()` 面向全市场快照。10006 根据实时变动字段排序，翻页时标的可能移动；即使最后去重，也可能遗漏证券。多翻几页不能证明完整性。

实施要求：

1. 建立带版本的证券池，来源必须有可验证的枚举规则。P0 探测网关静态证券枚举；若不支持，使用经核验的外部证券清单，并记录清单日期和来源。不得以盘中排行一次翻页作为完整名单。
2. 固定本轮证券池后，用 10000 按代码列表分批拉取。SDK 的单股例子是 `codes="600519|1"`；多股格式、市场组合、批量上限均需实测。
3. 核对返回代码集合、重复、未知市场、字段完整性、行情时间；停牌标的单独识别，不能简单按无成交判定漏股。
4. 任一批失败，首版不发布该轮部分结果；保留上一轮有效状态并报告失败。冷启动未取得有效完整结果时显示不可用。
5. 完整证券覆盖不等于所有证券同一时刻快照；记录本轮时间跨度和各标的行情时间，按实测确认秒级指标。

### 3.3 日 K 与复权

GXQuotes 配置默认 `cqtype=2`，即后复权。所有日 K 和分钟 K 请求必须显式 `adjust="none"` / `cqtype=0`，不能依赖配置默认值。

`fetch_day_kline_with_factor()` 会返回后复权 OHLC，并调整 volume；其中 `factor=hfq_close/raw_close` 是累计比值。首版不使用该方法生成 TSP 原始日 K，也不声明 `adj_factor`。保留已配置且验证可用的因子来源，检验除权前后价格与因子匹配；若没有可用因子源，明确复权功能未验收，不把原始价冒充复权价。

后续如接入 GXQuotes 因子，优先验证除权事件属性的实际响应，单独形成事件日期、比例方向和精度测试；不能直接把累计比值改名为 `ex_factor`。

### 3.4 分钟历史与全市场更新

现有 SDK 按 count / pages 从近往远取数，没有直接传入分钟起止时间的公开方法。适配器需要从 locator 连续翻页，到覆盖 `start_time` 或确认到达实际历史边界后结束，再裁剪 `[start_time,end_time]`。只取单页不能代表完成任意历史区间。

【实测确认，2026-12-01】当前网关对 600519 的 60 分钟属性 567 在单页跨过当时 1,092 根数据段后只返回旧段溢出部分；`-1500` 虽符合官方上限，却只返回 408 根旧数据。`-1000` 首页面向最新数据，透传起始 locator 能继续取得更早页面。因此各分钟周期统一使用 1,000 根页长更容易维护，也能避开当前已知分段问题；页间仍须校验 locator 前进、时间向早推进、边界去重和请求区间覆盖。1,092 只属于该样本和时点，不写成协议常量。

大任务用 `iter_minute` 逐页或逐标的产出有界 DataFrame；不要先让 SDK 积累所有页再一次转表。记录重复 locator、无进展、页数上限和历史缺口，区分正常历史边界与请求失败。`strict=True` 可改善传输错误语义，但 SDK 的缺失响应字段仍可能返回 `None`，需要额外校验。

TSP 分钟流中途失败会保留已保存帧，重试应按 `(symbol,datetime)` 幂等补齐；日线流则使用暂存并在正常结束后提交。取消异常透传，客户端在在途迭代结束后释放。

`minute` 与 `full_minute` 分别启用。只有当日分钟修复和持续更新均满足需求后才声明 `full_minute`；不能把“逐股拉最新 3 根”包装成高效的全市场增量接口。

### 3.5 秒级目标的可行性门槛

GXQuotes 当前默认请求间隔为 0.1 秒，限流在同一进程的客户端实例间共享；不是每新建一个实例就多一份额度。多进程仍需另行控制总预算。

设证券数为 `N`，实测批量大小为 `B`，每轮请求数约为 `ceil(N/B)`。启动请求的限流间隔成本约为 `(ceil(N/B)-1)×0.1s`，另加网络、重试、规范化和 TSP 计算成本。行情轮询间隔设置并不等于端到端更新时延。

例如仅用于估算的 `N=5000、B=100`，50 批仅启动间隔就约 4.9 秒；默认 6 秒刷新需要实测，不能直接承诺全市场 1 秒。若分钟仍逐股请求，5000 次启动间隔约 500 秒，无法支撑全市场每分钟更新。

官方通用接口文档写明多股票接口默认上限 100、服务端可配置至 200；K 线等记录数上限 1500。这是文档上限，不是当前网关的实测权限。P0 同时探测 10000 是否能批量返回分钟属性；失败时保留按需分钟与后台补历史，全市场分钟接入作为未完成项明确列出。

依据：[通用业务接口文档](https://github.com/seuzxh/GXQuotes/blob/b3a6a896c4523dc6d3b1f1ecbccce11181d1dbb2/docs/API/中焯官方文档/通用业务接口文档_v197.txt)。

## 4. 插件交付与文件边界

计划新增以下目录；当前文档任务不创建实现文件：

```text
examples/gxquotes-data-source/
├── plugin.yaml              # 能力、版本、宿主依赖
├── provider.py              # TSP 方法、可用性检查、试拉、close
├── client.py                # 网关请求、共享限流、分页、错误分类
├── normalize.py             # 市场、单位、日期、字段校验
├── universe.py              # 证券池版本与完整性核对
└── README.md                # 安装、网关配置、能力范围、回退
backend/tests/
├── test_gxquotes_normalize.py
├── test_gxquotes_client.py
├── test_gxquotes_provider.py
└── test_gxquotes_package.py
```

首选交付为使用宿主 `httpx` 的薄网关客户端，按 GXQuotes 已验证的协议和转换规则实现所需子集；不复制其板块、Skill 等无关功能。原因是外部 ZIP 不安装依赖，TSP 直接声明了 `httpx` 和 `PyYAML`，但未直接声明 GXQuotes 依赖的 `requests`。不能假设某个间接依赖或本机开发环境等同于所有发行包。

若部署明确维护预装 `tzt-api==2.1.0` 的 Python 环境，可以直接复用 SDK 并在 `requires` 声明版本；其批量快照、分钟流式和响应完整性缺口仍要补齐。两种交付选一种，不维护两套并行客户端。若随 ZIP 携带 GXQuotes 的纯 Python 模块，需改为包内相对导入并保留来源版本，不能直接复制带绝对 `from tzt_api...` 导入的目录后宣称可运行。

全局约束：

- ZIP 根目录直接放 `plugin.yaml`；`name: gxquotes`、`entry: provider:Provider`、`plugin_api_version: 1`。先检查名称冲突。
- Manifest、`Provider.name` 和 `config.datasets` 一致；按验收进度声明 `daily`、`minute`、`realtime`，`full_minute` 后置，`adj_factor` 首版不声明。
- `requires_app` 写实际测试支持范围；Python ≥3.11。`requires` 声明采用的宿主依赖；不自动 pip 安装、不捆绑原生库。
- 网关地址从部署环境或配置读取，安装文档说明它必须配置在后端进程；不写入 ZIP、示例或日志。当前无 Key 契约，不声明 `api_key_env`。
- 构造函数和 `availability()` 只做本地检查；`test_dataset(dataset,symbols)` 使用有界请求，返回标准预览；`close()` 释放连接。
- 源码引用 GXQuotes 固定提交；包版本升级和协议样本变化一起记录。主程序缓存、存储和服务路由不做首版改造。

## 5. 分阶段实施与验收

重点审查五类容易遗漏的输入：`000001` 股票/指数歧义；除权日原价与因子；跨页漏股和中途失败；分钟重复 locator/历史截断；缺失行情时间导致的虚假新鲜度。以下任务分别覆盖。

### P0：网关能力探测，决定性能边界

文件：计划新增 `scripts/probe_gxquotes.py`、`docs/validation/gxquotes-provider.md`；脱敏响应存入 `backend/tests/fixtures/gxquotes/`。

- [ ] 编写有界探测脚本，只输出脱敏字段、数量、时间和错误分类；默认小样本，不自动全市场循环。
- [ ] 验证 10000 固定证券列表、代码/市场编码、标量字段、属性 27/595、沪深北股票、指数及 ETF。确认批量上限、响应缺股和鉴权要求。
- [ ] 验证证券清单的完整来源；盘中排行不能作为唯一依据。记录清单版本、资产范围和停牌处理。
- [ ] 验证日 K 不复权响应、日期区间上限、分钟 locator 与可达历史深度；探测 10000 批量分钟是否可用。
- [ ] 对照网关日 K、分钟和快照的量价单位；使用包含除权日、停牌、上市首日及 `000001.SH` / `000001.SZ` 的样本。
- [ ] 记录批量大小、请求延迟、覆盖率、限流错误和全轮预估。明确可实现的刷新目标，保留安全余量；低于目标则记录缺口，不降低完整性标准。

交付：字段映射样本、能力/权限/历史深度矩阵、性能记录。通过条件：固定列表批量与证券池可闭合，或者明确实时能力暂不能启用；日 K/分钟可以独立继续适配。

### P1：客户端、规范化与可安装外壳

文件：`client.py`、`normalize.py`、`plugin.yaml`、`provider.py`，对应 `test_gxquotes_client.py`、`test_gxquotes_normalize.py`、`test_gxquotes_package.py`。

- [ ] 先写失败测试：`sh600519 → 600519.SH`、`sz000001 → 000001.SZ`、`3.66% → 0.0366`、`10000股 → 100手`、金额不重复缩放；输入缺必需列时明确报错。
- [ ] 增加超时、业务错误、坏 JSON、限流共享、配置缺失和 URL 脱敏测试；所有方法共用同一请求预算，不对同步 Session 做无保护并发访问。
- [ ] 实现 `Client.request(params: dict) -> dict`、`close()` 及规范化函数；传输失败转换为脱敏错误，不伪装成合法空数据。
- [ ] 实现 `Provider` 生命周期、`availability()`、`test_dataset(dataset,symbols)`；只声明已能执行的能力。
- [ ] 验证 ZIP inspect/install、模块相对导入、依赖检查、名称冲突和卸载释放；先用假网关，避免试装修改生产行情。

验证命令（在 `backend` 下）：`uv run pytest tests/test_gxquotes_client.py tests/test_gxquotes_normalize.py tests/test_gxquotes_package.py -q`。预期为全部通过；当前尚无这些测试文件，不能把命令列出视为测试完成。

### P2：日 K 历史接入

接口：`get_daily(symbols,start_time,end_time,asset_type="stock",on_chunk_done=None)` 和同签名 `iter_daily`，返回标准 Polars 表/表迭代器。

- [ ] 在 `test_gxquotes_provider.py` 增加 `test_daily_requests_raw_prices`，断言请求 `cqtype=0`、日期区间正确、volume 股转手；包含超过单页记录范围的输入。
- [ ] 实现按标的及时间窗口有界取数、区间裁剪、排序去重；不足范围不能静默标为全量成功。
- [ ] 验证日线流后半段失败时不提交暂存结果，取消原样传播。
- [ ] 在隔离数据目录跑小样本同步，核对 Parquet 和 DuckDB 查询结果；对除权日检查既有因子来源与新原价配套。
- [ ] 运行新增测试及 `test_kline_daily_provider_route.py`；通过后交付仅声明已验收能力的 ZIP。

### P3：分钟 K 历史与按需查询

接口：`get_minute(symbols,start_time,end_time,asset_type="stock",on_chunk_done=None,freq="1m")`；`iter_minute(symbols,start_time,end_time,asset_type="stock",freq="1m",on_chunk_done=None)`。

- [ ] 增加 `test_minute_locator_progress`、`test_minute_range_coverage`、`test_minute_beijing_wall_time`、`test_minute_failure_keeps_written_frames`，断言重复定位符中止、缺口可见、时区无偏移、重试不重复。
- [ ] 实现 `1m → 1min` 等已验证频率映射、locator 有界迭代、范围裁剪和实际 `minute_history_days` 声明；不能用默认假深度。
- [ ] 验证午休、集合竞价、跨交易日、最新未完结 K 线重拉覆盖；不从秒级快照硬凑官方分钟 K。
- [ ] 运行新增测试及 `test_minute_provider_stream.py`；隔离目录验证图表查询和重复同步。

### P4：全市场实时快照

接口：`get_realtime() -> list[dict]`；`get_realtime_symbols(symbols,*,asset_type="stock") -> list[dict] | None`；`get_realtime_indices(symbols) -> list[dict] | None`。

- [ ] 在 `universe.py` / `provider.py` 对应测试中增加 `test_realtime_partial_batch_is_not_published`、`test_unknown_quote_time_is_not_live`、`test_snapshot_pool_version`、`test_index_stock_code_collision`。
- [ ] 使用 P0 验证的固定证券列表批量接口；每轮在临时结果中组装，完整性通过后一次返回。失败按宿主实时调用契约返回失败结果，不用部分列表替换完整快照。
- [ ] 补拉指数与 ETF，验证其独立市场/代码；无法覆盖则在插件描述中标注降级。TSP 的 `realtime` 是数据集级路由，不能假设股票自动走 GXQuotes、指数自动走其他实时源。
- [ ] 核对原始行情时间、接收时间和 `quote_freshness`；无真实行情时间不能通过秒级新鲜度验收。
- [ ] 运行新增测试和 `test_custom_provider_indices.py`；至少覆盖一个完整交易时段及午休/重连/冷启动。先按现有默认节奏观测，再在实测容量内缩短间隔。

验收记录包含：每轮请求数、应有/实有/缺失证券数、总耗时 P50/P95、行情年龄、最大跨批时间跨度、错误率、CPU/RSS 和历史补数同时运行时的退化。秒级目标以这些数据判定，不能以配置中写了 1 秒或 6 秒判定。

### P5：全市场分钟更新与上线回退

- [ ] P0 若确认批量分钟能力和容量充足，再实现 `get_intraday_batch(symbols,count=300,asset_type="stock")`，可选 `get_intraday_latest(symbols=None,count=3)`。批量能力不成立则不声明 `full_minute`，明确本阶段尚未完成。
- [ ] 测试盘中未完结分钟覆盖、跨日、断线后缺口回补及最新几根重叠；观察分钟采集与实时快照竞争请求预算的影响。
- [ ] 扩展 `test_external_source_routing.py` 的测试模式：假网关安装、试拉、逐能力切换、实际服务调用、更新后重启生效、回退、在途迭代资源释放。
- [ ] 在目标 Docker/桌面发行环境做 ZIP 安装冒烟；源码环境通过不代表所有发行包可用。
- [ ] 正式切换前备份受影响行情文件，记录区间与来源；先日线/分钟小范围，再切实时，最后全量分钟。
- [ ] 回退时分别处理路由、插件版本和行情文件。切回旧源不撤销已写入的 GXQuotes 数据，配置备份也不包含行情 Parquet。插件升级/回退需完整重启生效。

每阶段通过定向检查后再制作版本并按仓库要求 DCO 签署提交；本计划本身不触发生产路由切换。

## 6. 当前结论与下一步

现有外部 Provider 机制可以作为接入入口。日 K、分钟 K 有明确的已实现上游方法；秒级全市场快照与全市场分钟更新，需要先补齐并验证固定列表批量请求、证券池完整性、真实行情时间和请求容量。

下一步执行 P0，需要实际运行环境中的 `KLINE_API_BASE_URL` 及其可访问网络。仓库公开资料已足以制定本计划，但无法代替网关权限和盘中性能验证。不要把敏感网关地址提交到文档或代码仓库。
