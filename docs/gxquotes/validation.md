# GXQuotes 实施与验证记录

> 以下为外部插件阶段的验证记录。当前工作台已内置 GXQuotes，配置与迁移见[使用说明](usage-and-layout.md)。

日期：2026-11-30，接口补充验证更新于 2026-12-02。目标宿主为 TSP 0.4.3；源码基线 `4ad94c75`，实现分支 `feat/gxquotes-provider`，并已同步 `main@62ed118a`。GXQuotes 协议参考 `b3a6a896`；本轮使用 [quotes-agent](https://github.com/seuzxh/tztapi-agent) 的官方文档和验证规范（安装基线 `84896946`）。网关由用户授权提供，地址不进入代码、文档和 ZIP。

## 交付范围

已实现 [外部插件源码及安装说明](../../examples/gxquotes-data-source/README.md)：`instruments`、`daily`、`minute`、`realtime`、`full_minute`、`depth5`、`trade_detail`，并提供板块目录、板块成分和个股反向板块关系扩展方法。逐接口的 TZT 请求格式、响应示例、字段换算和失败语义统一收录在 [GXQuotes 接口文档索引](README.md)。插件负责取数、限流和供应商响应规范化；TSP 核心负责能力路由、行情持久化以及标准 REST 出口。未安装到生产环境、未改变生产路由。

本轮属于外部数据源扩展，其中 Action 10003 只按 **L1 聚合成交明细**接入，不能称为 Level-2 逐笔。同步 `main@62ed118a` 后，原有仅支持沪深个股 1 分钟 K 的 `gxquotes_minute` 示例包已移除；仓库只保留本页所述的 `gxquotes` Provider，统一使用 `KLINE_API_BASE_URL`，并通过独立能力路由按需接管目录、日 K、分钟、快照、全量分钟、五档和成交明细。安装仍不会自动切换生产路由。

| 组件 | 行为 |
| --- | --- |
| client | HTTP 连接复用、进程内共享请求启动间隔 0.1 秒、超时及有界重试、线程范围内抑制 HTTP 库的敏感请求日志 |
| normalize | 显式交易所、原价、元/手/比例转换、北京墙钟时间；拒绝畸形列与非有限数值 |
| universe | 10006 按代码顺序分页，核验总数/重复/排序，按北京时间每天原子刷新 |
| provider | 股票/ETF/指数独立目录，有界日线/分钟迭代，完整快照及指数/ETF 补拉，批量分钟修复/最新更新 |
| boards | 10007 四类目录、10005 正向成分、10000 的 900/901/923 反向关系；板块身份不冒充交易所证券 |
| depth5 | Gear10 前五档标准化；价格为元、量为手、时间为 Unix 毫秒；非整数手不截断 |
| trade_detail | Action 10003 / 属性 504 当日聚合记录；标准服务与 REST 路由；无 TickFlow 静默兜底 |
| build/probe | ZIP 文件白名单打包；只读、小样本或显式全市场探测，输出脱敏 JSON |

### 能力结论

| 分类 | GXQuotes 能力 | 当前结论 |
| --- | --- | --- |
| 已接入并有协议样本 | 股票/ETF/普通指数目录，日 K、1/5/15/30/60 分钟 K、实时快照、全市场当日分钟、五档盘口、L1 聚合成交明细，四类板块目录/成分/反向关系 | 插件声明并实现；仍须在实际部署环境切换路由后做现场验收 |
| 已知限制 | 成交明细历史日期、板块通用路由 | `504.date` 样本未生效，因此成交明细只声明当前交易日；板块方法是插件扩展接口，尚未加入宿主通用能力矩阵和自动调度 |
| 待确认后再规划 | 集合竞价成交明细 | 尚未完成目标字段、日期、分页和宿主标准契约验证，不进入插件清单 |
| 当前不可替换 | 除权因子、财务数据、Level-2 逐笔成交/逐笔委托/委托队列 | 没有已验证的等价协议与标准映射；Action 10003 不是 Level-2 证据 |

## 请求与字段依据

官方文件随 quotes-agent 安装，以下为文档名称与章节，避免把 SDK 习惯参数当作协议。

| 请求/字段 | 文档出处 | 当前实现与证据 |
| --- | --- | --- |
| 10000 固定代码列表 | `通用业务接口文档_v197.txt`「基础数据接口（多股票）」及「参数格式说明」 | 【实测确认】`codes=code|market,...`、`routemarkets`、`count`、`props`、`outtype=1`，每批 100 只可用 |
| 10006 证券枚举 | 同文档「市场个股排行」；属性表 §2 的 0 `StockCode` | 【实测确认】`JHSASH` 得到 5,581 只股票；`HSEFUND` 得到 1,747 只 ETF；`JHSIND` 得到 1,208 项原始指数、过滤 184 个不符合宿主六位数字代码契约的供应商代码后得到 1,024 只可寻址普通指数；数量均为本轮快照，不是常量 |
| 10002 日/分钟 | 同文档「K线接口」及 locator/count 说明 | 【实测确认】日线日期范围、分钟 locator、`cqtype=0`；显式请求原价 |
| 501 批量分钟 | 属性表 §2 的 `Min1KLine`；10000 的 `[propID].count` 与通用 `cqtype` | 【实测确认】10000 `props=...|501`、`501.count=-3` 和 `-300` 的响应形式；修复轮完整性需结合各标的状态 |
| 价格/金额/量/百分比 | `行情3.0股票属性ID_v1.229.md` §1.2、§2 | 【文档确认】原始价格÷1e6、金额÷1e4、量为股、百分比÷1e5得小数；TSP 进一步将股÷100转手 |
| 595 / 27 时间 | 同属性表 §2：`HQDateTime` / `TimeStamp` | 【实测确认】该网关午休时 595 保持 11:29:59，27 接近服务器当前时间；采用 595，不把 27 当行情更新证明 |
| 30 / 33 / 34 | 同属性表 §2：`NowTrdPhase` / `Instrument` / `SuspFlag` | 【实测确认】3 只停牌股开高低/量额为 -999999，交易阶段为 4，停牌标志为 2/3；映射为空，保留证券身份 |
| 1500 上市日期 | 同属性表 §2：`ListDate`，字符串 | 【文档确认】用于已确认上市边界；【实测确认】本轮 600519 返回空字符串，不能视作通用可用的股票上市日来源 |
| 24 Gear10 | 同属性表 §2：十档买卖盘口 | 【实测确认】600519 返回十档；标准 `depth5` 截取前五档，价格÷1e6、量÷100，2551 股保留为 25.51 手 |
| 10003 / 504 DetailsOp | 通用业务接口文档的成交明细 Action；属性表 §2 的 `DetailsOp` | 【实测确认】`detailtypes=504`、负 `504.count` 返回当日聚合记录及分页元数据；字段含时分秒、价、量、累计量、成交笔数和原始 Sign |
| 其他分钟频率 | 同属性表 §2：502/565/566/567 | 【实测确认】600519 当日 5/15/30 分钟为 48/16/8 根；60 分钟统一使用 `-1000 + locator`，取得 1,848 根不重复数据，覆盖 2025-01-02 10:30 至 2026-11-30 15:00 |
| 10007 板块目录 | 通用业务接口文档「板块菜单排行接口」 | 【实测确认】market 44 的 subtype 0/1/2/3 分别得到行业 86、概念 429、地域 31、风格 67 项；属性 906 返回领涨股 |
| 10005 板块成分 | 同文档「板块菜单排行接口」及 block 参数说明 | 【实测确认】`block.type=1, block.include=0` 对行业板块 991002 得到 48 只唯一成分，不含板块自身 |
| 900/901/923 反向关系 | 属性表 §2 的 CoIndBlkIdx / CoBlkIdx / RegionBlkIdx | 【实测确认】必须配置各属性的 `.props=0|1|2`；600667 得到 20 条去重关系，行业正反向交叉一致 |

### ETF、普通指数与板块目录接口

以下能力已在插件中实现。`instruments` 是独立标准数据集，可分别路由股票、ETF 和普通指数目录；板块方法仍属于插件扩展接口，不会因为安装插件就自动发布到宿主扩展表。

| 目录/关系 | 最小参数 | 证据与当前状态 |
| --- | --- | --- |
| A 股目录 | `Action=10006, markettype=JHSASH, routemarkets=0,1,103, props=0|1|2` | 【实测确认】5,581 只，已接入独立 `instruments` 路由并供实时轮询复用 |
| 沪深 ETF 目录 | `Action=10006, markettype=HSEFUND, routemarkets=0,1, props=0|1|2` | 【实测确认】1,747 只，代码唯一且名称非空；510300 的日 K、分钟 K、按需快照均通过 |
| 京沪深普通指数目录 | `Action=10006, markettype=JHSIND, routemarkets=0,1,103, props=0|1|2` | 【实测确认】1,024 只可寻址指数；六个代表指数命中，000001.SH 的日 K、分钟 K、按需快照均通过 |
| 行业/概念/地域/风格板块 | `Action=10007, market=44, routemarkets=44, subtype=0/1/2/3` | 【实测确认】四类目录分别 86/429/31/67 项，身份为 `gxquotes:{category}:{code}` |
| 板块成分股 | `Action=10005, block.type=1, block.include=0` | 【实测确认】991002 得到 48 只成分；分页按代码稳定推进并去重 |
| 个股所属板块 | `Action=10000, props=900|901|923` 并配套 `[propID].props=0|1|2` | 【实测确认】600667 得到 20 条唯一关系，行业/地域关系可与目录和正向成员交叉核验 |

目录分页应按代码等稳定字段排序并在同一轮核验 `max`、起始位置、唯一性与顺序；不能用实时涨跌幅排序的多页结果证明完整证券池。普通指数目录与 10007 板块指数目录必须分开存储和标记。

## 实测记录

本轮 GET 只读请求使用授权网关，无交易操作。早期 10000 两股/五资产样本确认股票、指数、ETF、北证编码；后续全市场测试显式限制为 100 只一批。

【实测确认】原价/后复权 A/B：10000 与 10002 对 600519 同一根分钟 K，`cqtype=0` 原始 `ClosePrice=1464570000`；`cqtype=2` 为 `8965169000`，两种 Action 一致。这里只证明该组合的复权参数有效，不代表复权因子能力已接入。

【实测确认】2026-11-30 收盘后对 600519 的最小盘口请求返回完整 Gear10。标准化取前五档，价格由微元转元，数量由股转手；样本中的 2551 股得到 25.51 手，证明持久层必须使用浮点量而不是整数截断。

【实测确认】2026-11-30 收盘后 Action 10003、属性 504、`504.count=-5` 返回 `DetailsOp` 以及 `504.index_start/maxcount/locator`。每行包含 `TimeH/TimeM/TimeS/Price/Volume/Sign/TotalVolume/NumTrades`。追加 `504.date=20261127` 的样本仍返回 2026-11-30，因此当前实现只开放当日查询；`Sign` 缺少已验证枚举语义，保留原始整数而不推测主动买卖方向。

【实测确认】分钟历史样本：600519，2026-11-20 09:31 至 2026-11-30 11:30，共 1,560 行；固定五标的当日修复请求曾返回 600 行，均为当前日，股票/指数/ETF/北证均有返回。

【实测确认】2026-11-30 收盘后，600519 的 5/15/30 分钟当日分别返回 48/16/8 根，首根为 09:35/09:45/10:00，末根均为 15:00，无重复时间。

【文档存疑】同股 60 分钟 `Action=10002,klinetype=567,cqtype=0`，仅改变 count 的对照中，官方允许的 `567.count=-1500` 没有返回最近 1,500 根。2026-12-01 对 600519 的单变量复测定位出当前数据段边界：`-1092` 返回 1,092 根并覆盖至 2026-11-30；`-1093` 只返回旧段 1 根，`-1100/-1200/-1400/-1500` 分别只返回 8/108/308/408 根，均等于“请求数减 1,092”，最后停在 2025-10-16 14:44。`1,092` 是该证券在该时点的实测分段长度，不能硬编码为协议上限，也不能推断其他网关或证券相同。

【实测确认】所有分钟周期已统一使用单页 1,000 根，持续用 locator 向前翻页，再按 `(symbol, datetime)` 去重和区间裁剪。600519 的 60 分钟只读验证取得 1,848 根不重复数据，覆盖 2025-01-02 10:30 至 2026-11-30 15:00；重复 locator、无时间前进、首屏完全早于请求范围或超过 256 页都会明确失败。

| 午休单轮观测 | 初版 | 优化批量解析后 |
| --- | ---: | ---: |
| 证券枚举 | 5,581 只 / 6.869 秒 | 5,581 只 / 6.700 秒 |
| 全市场快照 | 5,581 行 / 7.158 秒 | 5,581 行 / 6.686 秒 |
| 最新 3 根分钟 | 16,734 行 / 22.153 秒 | 16,734 行 / 9.389 秒 |
| 分钟覆盖证券 | 5,578，3 只停牌无当日分钟 | 5,578 |

逐证券构造 Polars 小表的开销已改为逐批构造，保持规范化与去重语义。上述为单次网络与计算耗时，不是 P95、连续交易表现，也不是页面更新周期；实际周期还包括宿主计算与调度等待。秒级配置不等于全市场 1 秒 SLA。

【实测确认】审查修复后，2026-11-30 13:06 的交易时段单轮探测：证券枚举 5,581 只 / 6.801 秒；完整快照 5,581 行 / 6.521 秒，缺失行情时间 0 行、停牌空量 3 行；最新分钟 16,734 行、5,578 只 / 10.669 秒。五标的小样本覆盖股票、指数、ETF、北证，四类能力均无报错。此结果仍不代替完整交易时段验收。

【实测确认】新建临时数据目录完成真实网关 → Provider → 宿主日线同步/分钟写入 → Parquet → DuckDB 查询验证：两只股票日线写入与查询均为 14 行；每只请求最近 300 根分钟并裁剪当日，合计 404 行。重复写入后查询仍为 404 行，无重复。日线流式写入后按宿主流程刷新视图；原价标记仅用于本次新建空库。临时目录已清理，未触及生产数据。

## 审查修复

独立审查发现并以先失败后通过的测试修复：HTTP 库泄露网关日志；无行情时间快照可能进入当日日 K；活跃证券缺当日分钟被视为成功；已确认上市边界仍被当作历史截断。另将探测脚本全部代码覆盖和逐页取消检查按影响提升为必须修复项。

- 完整快照缺少可用 595 时间时拒绝整轮，补拉失败返回 `None`。
- 批量分钟同时请求时间、量和停牌状态；活跃且已成交证券的空/旧日分钟不会静默成功。
- 上市日期有证明时调整覆盖目标；没有证明时仍报范围未覆盖，避免伪造完整历史。
- 每页之间检查宿主取消回调；CLI 分组请求全部指定样本，避免默认 ETF/北证被截断。
- 完整扩展快照的零列空帧按声明字段写成零行 Parquet；个股多板块关系用 `(symbol, board_id)` 去重，不再丢失一对多关系。
- 板块成分在请求前核对分类目录；直接 YAML 源不能声明仅 Python Provider 实现的成交明细能力。
- 成交明细核对预期交易所场次，K 线在 Provider 边界校验 OHLC 必须位于最高/最低价包络内。
- 最终 PR Review 后补齐：目录同步读取原始选择并检查能力，所选源缺失时禁止回退 TickFlow 覆盖旧目录；股票同步池排除 ETF，GXQuotes 日 K 同时校验资产目录。
- 板块成分严格解析分页整数并拒绝跨分类同码；存储验收把空证券/日期业务键列为失败。
- API 验收调用日 K 时显式 `allow_bootstrap=false`，冷库检查不会触发供应商请求、Parquet 写入或视图刷新。

## 测试记录与环境边界

- 初版 0.1.0 至 0.4.0 的阶段性验证记录保留在 Git 历史；本节以 0.5.0 的最终工作树为准。
- GXQuotes Provider 定向测试覆盖 60 分钟分页、三类证券目录、四类板块目录、板块成分及反向关系；相关能力、同步和扩展数据定向回归 **114 项通过**。
- PR 审查修复后的 GXQuotes、完整快照、YAML 能力门禁、能力路由、成交明细和插件包联合回归 **183 项通过**。
- 合并到 `docs/market-data-architecture` 后，连同 Parquet 原子写入、能力矩阵、证券同步、索引路由及最终 PR Review 修复的扩大联合回归 **251 项通过**；Pages 严格构建通过。
- 同步 `main@62ed118a` 并移除旧 `gxquotes_minute` 包后，GXQuotes、独立能力路由、指数/ETF 目录、全量分钟门禁、扩展表写入和插件安装兼容回归 **393 项通过**；前端能力路由 **11 项通过**。
- 前端能力路由 Vitest 与生产构建均纳入最终验证。
- 最小真实调用：600519 Gear10 正常产出五档并保留非整数手；Action 10003 返回 5 条、8 个标准字段，证券身份一致。请求地址和完整响应未写入报告或仓库。
- 同步 main 与兼容修复完成后，独立 CPython 3.13.3 完整后端回归：**5,361 项通过、7 项跳过、1 项预期失败、557 条警告**，耗时 796.92 秒；进程退出码为 0。运行时以空的 `TICKFLOW_ENV_FILE` 隔离开发机 `.env`，并允许测试绑定本机临时端口、读取构建缓存及检查子进程。
- 新增/相关 Python 文件 Ruff E/F/I 检查与 `compileall` 通过；MkDocs 严格构建通过；源码 ZIP 已生成。生产路由未切换。

完整回归执行 `python -m pytest -q`。第一次完整运行跨越北京时间午夜，捕获了一个测试日期冻结问题，同时“所有路由”测试暴露共享 HTTP 配置尚未识别第八个标准能力；分别确认根因后只补齐共享数据集契约，统一日期下单测通过。最终复核时，受限执行环境因禁止回环端口、构建缓存和进程枚举产生权限型假失败；切换到正常本机测试权限后，完整回归退出码为 0。

安装包版本 `0.5.0`，要求宿主 `>=0.4.3,<0.5`；白名单内源码、清单和说明文件由构建脚本逐项校验。同步 main 后重新生成的交付 ZIP SHA-256：`690e5e8d37b31c2c83d6c2e2e94f84fe7ea752203c6d5336f86ebfb8903edcb0`；重新打包因 ZIP 时间戳可能得到不同摘要，须重新核验。网关配置不包含在包中。

首次全量测试的失败项清单保留在本文末尾，以区别于本插件的定向测试结果。

## 实施决策与影响

| 决策 | 原因与限制 |
| --- | --- |
| 保留原文档工作区，在独立分支实现 | 避免覆盖原有未提交文档；后续合并需保留远端其他新增内容 |
| 先离线实现，再依据网关证据声明实时与全量分钟能力 | 完整性和容量不能只靠协议推断；实测只代表当前网关与观测时段 |
| 完整快照失败抛异常 | 宿主会对空列表执行补拉，可能把失败全轮变成部分成功；异常保留旧快照，但旧数据须按新鲜度识别 |
| 使用 595 行情时间，缺失时拒绝完整快照 | 避免将服务器时间或无时间报价写为当日日 K；缺时间证券会阻止整轮发布 |
| 确认停牌后才映射负值哨兵为空 | 防止伪造蜡烛；其他异常负值仍失败，不将未知状态一概当停牌 |
| 适配测试集中在单一文件 | 复用 HTTP 与 ZIP 夹具；规模增长后可能需要拆分 |
| 取消检查与 CLI 样本覆盖纳入必须修复 | 控制长分页的取消延迟，确保默认五标的都实际测试 |
| 旧分钟价格基准迁移交给宿主 | 插件不替用户重写历史；未迁移即混写会破坏价格口径 |
| 所有分钟周期统一 1,000 根分页 | `-1000 + locator` 已实测绕过当前网关的 60 分钟跨段异常；统一的进展、页数和覆盖检查避免空结果被误认为无行情 |
| 板块完整快照使用替换语义 | 板块成员会退出；增量合并会残留幽灵成员。扩展快照写入支持 `replace_snapshot=True` 并继续原子替换 |
| 板块暂不加入通用能力矩阵 | 当前宿主尚无通用 boards 能力与调度契约；先提供插件扩展方法，避免把 GXQuotes 专用类型写入核心路由 |

独立审查中的重要问题均有回归测试覆盖；无延后处理的轻微审查项。完整时段、发行环境和生产切换属于下方现场验收范围。

## 上线前必须完成

1. 备份历史数据，先在隔离目录安装 ZIP 和逐能力试拉。
2. 旧分钟库必须通过宿主 `POST /api/kline/minute-migrate` 完成原价基准迁移，确认 `marked=true` 后再启用分钟路由。禁止直接给旧前复权文件补 `.raw_basis`；空库也使用宿主原价初始化流程。
3. 保留且验证现有除权因子来源；插件未声明 `adj_factor`，不能用 GXQuotes 的后复权/原价累计比值直接替换单事件因子。
4. 【未验证】完整交易时段、跨日重启、网络波动、长期内存和 Docker/桌面发行包安装尚待现场验收。对生产切换、生产数据重写和公开发布均未执行。
5. 【未验证】证券池日内变化、上市日元数据不足、实际最大分钟历史深度、跨进程限流；当前行为已明确失败或注明边界，不保证无限历史或分布式额度。

## 复现命令

从仓库根目录：

```bash
backend/.venv/bin/python scripts/probe_gxquotes.py
backend/.venv/bin/python scripts/probe_gxquotes.py --full-market --output /tmp/gxquotes-report.json
python3 scripts/build_gxquotes_plugin.py --output /tmp/gxquotes-0.5.0.zip
```

`KLINE_API_BASE_URL` 必须配置在运行命令的环境；不要把地址粘进仓库文件。`--full-market` 会进行完整证券枚举和行情轮询。测试在 backend 目录执行 `python -m pytest tests/test_gxquotes_provider.py -q`。

若遇到本文所述 Homebrew 符号链接问题，可用 uv 的独立解释器复现验证环境：

```bash
uv python install 3.13.3
cd backend
UV_MANAGED_PYTHON=1 UV_PROJECT_ENVIRONMENT=.venv-managed uv sync --frozen --extra dev --python 3.13.3
.venv-managed/bin/python -m pytest -q
.venv-managed/bin/python -m pytest tests/test_gxquotes_provider.py tests/test_external_source_routing.py -q
```

测试中的本机 HTTP 服务和引擎子进程需要相应执行权限；不要通过删测试或绕过引擎完整性校验使环境报错消失。

## 自动化数据检查

`scripts/check_market_data.py` 把发布流水线和现场验收需要的只读检查统一为一份 JSON 报告：

- `--mode api`：经 TSP 服务检查健康状态、数据源加载、`daily` / `minute` / `realtime` / `full_minute` / `depth5` / `trade_detail` 的最终路由、分钟刷新状态，以及样本日 K、分钟 K 和最多 20 条 L1 聚合成交明细。日 K 请求固定 `allow_bootstrap=false`，只读本地结果，不会在验收过程中回补被检查的数据。它不绕过宿主直接访问 GXQuotes，因此能证明实际服务路由，而不只是供应商接口可达。
- `--mode storage`：扫描日线股票、指数、ETF 和分钟股票、ETF 的 Parquet，检查日期覆盖、证券/日期业务键非空、业务键重复、OHLCV 合法性、分区日期和样本标的历史分钟完整性。当日分钟可能仍在形成，完整性检查会跳过当前交易日。
- `--mode all`：同时执行上述两类检查。`--strict` 会让任何警告阻断发布。

示例：

```bash
TSP_API_BASE_URL=http://127.0.0.1:3018 \
  backend/.venv/bin/python scripts/check_market_data.py \
  --mode api --expect-provider gxquotes \
  --symbols 600519.SH,000001.SZ \
  --output /tmp/market-data-api.json

DATA_DIR=/path/to/tsp-data \
  backend/.venv/bin/python scripts/check_market_data.py \
  --mode storage --strict \
  --output /tmp/market-data-storage.json
```

API 模式读取 `TSP_API_BASE_URL`，storage 模式读取 `DATA_DIR`；二者都可用同名命令行参数覆盖。这里的 TSP 地址不同于供应商插件读取的 `KLINE_API_BASE_URL`。报告会脱敏，不记录服务 URL、网关 URL或数据目录绝对路径。退出码 `0` 表示通过，`1` 表示数据失败或严格模式警告，`2` 表示配置、连接、响应或文件读取错误。

该脚本是运行态和最终落盘抽查，不替代 `probe_gxquotes.py` 的供应商协议探测，也不宣称完成全市场、完整交易时段或长期稳定性验收。流水线使用前应准备已启动的 TSP 服务和代表性数据目录；详细命令、GitHub Actions artifact 示例及运维边界见[插件说明](../../examples/gxquotes-data-source/README.md#运行时数据检查)。

<details>
<summary>首次 Homebrew 环境全量测试失败项（后续以隔离解释器复测）</summary>

```text
FAILED tests/backtest/test_worker_process.py::test_strategy_stream_reuses_published_daily_snapshot_after_source_updates
FAILED tests/test_engine_native_data.py::test_source_update_between_job_submission_and_spawn
FAILED tests/test_engine_repository_daily.py::test_v1_writer_to_hosted_capture_and_independent_reader
FAILED tests/test_engine_repository_daily.py::test_host_persists_decimal_source_location_and_replays_before_and_after_repair
FAILED tests/test_engine_repository_factors.py::test_repository_writers_to_research_worker_and_both_free_backtest_views
FAILED tests/test_engine_repository_factors.py::test_raw_factor_failure_reports_the_same_source_row_in_cli_and_workbench
FAILED tests/test_engine_repository_minute.py::test_v1_minute_store_to_worker_and_standalone_minute_fills[False]
FAILED tests/test_engine_repository_minute.py::test_v1_minute_store_to_worker_and_standalone_minute_fills[True]
FAILED tests/test_engine_routed_daily.py::test_different_daily_and_factor_sources_reach_both_free_views_through_workers[tickflow]
FAILED tests/test_engine_routed_daily.py::test_different_daily_and_factor_sources_reach_both_free_views_through_workers[dividends]
FAILED tests/test_engine_routed_daily.py::test_different_daily_and_factor_sources_reach_both_free_views_through_workers[fuyao]
FAILED tests/test_engine_routed_daily.py::test_different_daily_and_factor_sources_reach_both_free_views_through_workers[tdxquant]
FAILED tests/test_engine_routed_daily.py::test_capture_through_api_spawn_and_export[desk]
FAILED tests/test_engine_routed_daily.py::test_capture_through_api_spawn_and_export[tickflow]
FAILED tests/test_engine_routed_daily.py::test_capture_through_api_spawn_and_export[fuyao]
FAILED tests/test_engine_routed_daily.py::test_capture_through_api_spawn_and_export[tdxquant]
FAILED tests/test_engine_routed_daily.py::test_new_observation_needed_only_for_unsealed_live_sync
FAILED tests/test_engine_routed_daily.py::test_retry_after_publication_failure_reuses_sealed_facts
FAILED tests/test_tivelo_execution_integration.py::test_published_data_snapshot_drives_the_independent_daily_runner
ERROR tests/test_engine_extension_fields.py::test_tsp_ranking_capture_changes_real_fill_only_after_publication[python]
ERROR tests/test_engine_extension_fields.py::test_tsp_ranking_capture_changes_real_fill_only_after_publication[controlled]
ERROR tests/test_engine_jobs.py::test_real_spawn_dag_records_reports_and_reuses_after_restart
ERROR tests/test_engine_jobs.py::test_failed_node_blocks_dependents_and_retry_reuses_verified_parent
ERROR tests/test_engine_jobs.py::test_recovery_checks_live_lock_and_fences_delayed_dispatch
ERROR tests/test_engine_jobs.py::test_recovery_keeps_a_committed_result_after_lost_worker_ack
ERROR tests/test_engine_jobs.py::test_cancel_before_execution_and_after_final_commit_have_distinct_outcomes
ERROR tests/test_engine_jobs.py::test_missing_facts_fail_without_reusing_old_output
ERROR tests/test_engine_jobs.py::test_final_commit_is_recovered_when_state_write_did_not_happen
ERROR tests/test_engine_jobs.py::test_preview_catalog_and_checked_submission
ERROR tests/test_engine_jobs.py::test_save_price_variant_retains_input_and_runs_checked_new_basis
ERROR tests/test_engine_jobs.py::test_changed_valid_run_metadata_rejects_the_checked_plan
ERROR tests/test_engine_jobs.py::test_preview_budget_change_requires_another_check
ERROR tests/test_engine_jobs.py::test_catalog_is_bounded_and_rejects_symlinks_and_broken_metadata
ERROR tests/test_engine_jobs.py::test_api_schema_submission_reports_errors_and_missing_service
ERROR tests/test_engine_jobs.py::test_effective_memory_policy_is_frozen_on_submission
ERROR tests/test_engine_jobs.py::test_real_spawn_rss_rejection_stops_process_and_preserves_failure
ERROR tests/test_engine_jobs.py::test_real_spawn_timeout_stops_noncooperative_strategy
ERROR tests/test_engine_jobs.py::test_cancel_running_process_stops_before_report_and_releases_capacity
ERROR tests/test_engine_jobs.py::test_cancel_between_parent_check_and_dispatch_remains_cancelled
ERROR tests/test_engine_jobs.py::test_scheduler_shutdown_keeps_owner_until_active_work_exits
ERROR tests/test_engine_jobs.py::test_data_preparation_runs_full_chain_and_captures_definition
ERROR tests/test_engine_jobs.py::test_portable_market_events_are_published_by_the_research_worker[order_book_observation]
ERROR tests/test_engine_jobs.py::test_portable_market_events_are_published_by_the_research_worker[trade_print]
ERROR tests/test_engine_jobs.py::test_preparation_opens_only_after_admission_and_closes_each_source_once[False]
ERROR tests/test_engine_jobs.py::test_preparation_opens_only_after_admission_and_closes_each_source_once[True]
ERROR tests/test_engine_jobs.py::test_preparation_retry_keeps_published_sources_and_rejects_changed_input
ERROR tests/test_engine_jobs.py::test_empty_source_without_explicit_event_coverage_blocks_backtest
ERROR tests/test_engine_jobs.py::test_published_dataset_survives_lost_ack_and_snapshot_pin_is_released
ERROR tests/test_engine_jobs.py::test_cancel_during_workbench_snapshot_export_releases_reference
ERROR tests/test_engine_jobs.py::test_workbench_and_cli_share_witnessed_continuous_run
ERROR tests/test_engine_publication_schedules.py::test_api_admits_each_version_once_across_restart_and_runs_exact_snapshot
ERROR tests/test_engine_publication_schedules.py::test_failed_admission_retries_original_receipt_and_mixed_graph_preserves_dependencies
ERROR tests/test_engine_publication_schedules.py::test_stream_replacement_is_local_to_the_subscription
ERROR tests/test_engine_publication_schedules.py::test_validate_subscription_graph_pins_and_historical_basis
ERROR tests/test_engine_publication_schedules.py::test_concurrent_claims_and_equal_timestamps_do_not_merge_publications
ERROR tests/test_engine_publication_schedules.py::test_different_fact_type_and_altered_event_never_admit_a_task
ERROR tests/test_engine_schedules.py::test_paused_creation_idempotence_and_immutable_definition
ERROR tests/test_engine_schedules.py::test_missed_slots_rollback_overlap_and_restart_keep_one_job
ERROR tests/test_engine_schedules.py::test_prepared_dispatch_survives_pause_restart_and_input_change
ERROR tests/test_engine_schedules.py::test_submitted_job_is_reconciled_without_reopening_changed_inputs
ERROR tests/test_engine_schedules.py::test_invalid_input_pauses_only_its_schedule_without_old_snapshot_fallback
ERROR tests/test_engine_schedules.py::test_end_boundary_and_bounded_lists - t...
ERROR tests/test_engine_schedules.py::test_unknown_schedule_schema_disables_only_schedules
ERROR tests/test_engine_schedules.py::test_schedule_api_and_paused_creation
ERROR tests/test_engine_schedules.py::test_background_trigger_runs_while_worker_is_busy_and_shutdown_holds_owner
ERROR tests/test_engine_schedules.py::test_unprepared_request_key_collision_is_not_adopted
ERROR tests/test_engine_schedules.py::test_queue_admission_failure_retains_locked_plan_and_pauses
ERROR tests/test_engine_schedules.py::test_pending_outbox_and_reference_paths_are_preserved
ERROR tests/test_engine_schedules.py::test_schedule_count_and_enabled_capacity_are_bounded
ERROR tests/test_engine_schedules.py::test_committed_job_wins_admission_acknowledgement_failure
ERROR tests/test_engine_schedules.py::test_shutdown_during_trigger_preserves_owner_and_prepared_dispatch
ERROR tests/test_engine_trading_schedules.py::test_market_holiday_catchup_restart_and_original_report
ERROR tests/test_engine_trading_schedules.py::test_trading_schedules_pin_venue_and_resolve_the_open_in_local_time
ERROR tests/test_engine_trading_schedules.py::test_concurrent_market_claims_and_lost_receipt_are_idempotent
ERROR tests/test_engine_trading_schedules.py::test_interval_compatibility_and_damaged_calendar_are_isolated
ERROR tests/test_engine_trading_schedules.py::test_market_day_drives_daily_capture_workers_from_separate_partitions
ERROR tests/test_engine_trading_schedules.py::test_market_capture_rejects_unbound_dates_and_unrelated_templates
```

</details>
