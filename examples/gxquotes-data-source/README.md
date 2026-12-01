# GXQuotes 外部行情源插件

TSP Provider v1 源码包，适配 GXQuotes 使用的中焯 HTTP 网关。使用宿主已有的 `httpx` 和 `polars`，不要求安装 `tzt-api`。历史 K 线继续沿用宿主缓存与数据库；五档及 L1 聚合成交明细通过标准能力路由接入。

## 能力

- `instruments`：独立于日 K 的标的目录路由；股票使用 `JHSASH`，ETF 使用 `HSEFUND`，普通指数使用 `JHSIND`，均通过 Action 10006 按代码稳定分页，返回代码、名称、交易所和资产类型。
- `daily`：不复权日 K，显式日期区间按不超过 365 个自然日分段；`iter_daily` 有界返回。
- `minute`：1/5/15/30 分钟已实测，宿主分钟归档使用 1 分钟。所有分钟周期统一以 1,000 根为首屏，并通过 locator 向前翻页、去重和裁剪区间；该页长规避了当前网关 60 分钟合法大窗口返回旧数据段的问题。
- `realtime`：按代码排序枚举全 A 股证券池，再分批取完整快照；支持自选/详情股票、ETF 及指数补拉。
- `full_minute`：批量当日 1 分钟修复和最新几根增量更新。每批最多 100 只，复用请求限流；活跃且已成交证券缺少当日分钟时整轮报错，停牌、无成交或休市记录需有元数据佐证。
- `depth5`：Action 10000 属性 24 `Gear10` 的前五档，价格转元、数量由股转手；保留零碎股形成的非整数手数。
- `trade_detail`：Action 10003 属性 504 `DetailsOp` 的当日 L1 聚合成交明细。它是网关按价格/时刻聚合的记录，不是 Level-2 逐笔成交。
- 板块扩展方法：`get_board_catalog(category)` 使用 Action 10007 返回 `industry/concept/region/style` 四类目录；`get_board_members(category, code)` 使用 Action 10005 返回完整成分；`get_stock_boards(symbols)` 使用 Action 10000 的 900/901/923 属性返回个股所属行业、概念、地域和风格。板块身份固定为 `gxquotes:{category}:{code}`，市场 44 不会被伪装为 `.SH`。这些方法尚不属于通用能力矩阵，调用方应将完整结果作为快照原子替换，不能与旧成员增量合并。

不提供 `adj_factor` 或 `financial`。复权继续使用单独配置的、已验证可用的因子来源。首版验证限于 macOS 源码环境，Docker/桌面制品和完整交易时段稳定性尚未验收。

| 状态 | 能力 | 边界 |
| --- | --- | --- |
| 已接入 | 股票/ETF/普通指数目录，三类资产的日 K/分钟 K/按需实时快照，全 A 股实时快照与当日分钟，五档盘口、L1 聚合成交明细 | ETF/指数盘中全市场分钟未纳入 `full_minute` 自动归档；成交明细仅当前交易日 |
| 待协议与实测确认 | 集合竞价明细、可指定历史日期的成交明细 | 当前网关对 `504.date` 的样本请求仍返回当日，不能声明历史能力 |
| 不可由当前实现替换 | 除权因子、财务数据、Level-2 逐笔/委托队列 | Action 10003 不能冒充 Level-2 逐笔 |

## 构建、安装

在 TSP 仓库根目录执行：

```bash
python3 scripts/build_gxquotes_plugin.py --output /tmp/gxquotes-0.5.0.zip
```

1. 在 **后端进程** 环境配置 `KLINE_API_BASE_URL` 为自己的授权网关地址，不带 `/reqxml`。不要将地址写进 ZIP 或 Git。Docker 使用部署环境配置；桌面进程也必须实际继承该变量。
2. 在「设置 → 导入与备份」上传 ZIP，预览并安装。
3. 在数据源详情逐能力试拉。行情类试拉最多 3 个标的；标的目录试拉会完整枚举对应资产目录，以验证分页完整性。
4. 先在隔离数据目录验收，再选择需要切换的能力。安装本身不自动切换路由。
5. **启用 `minute` / `full_minute` 前必须检查旧分钟库价格基准。** 已有未标记为 raw 的分钟分区可能是前复权数据，先通过宿主 `POST /api/kline/minute-migrate` 完成标准迁移并确认 `marked=true`；空库也通过宿主初始化 raw 基准。不要直接给旧文件补 `.raw_basis` 标记，不要在迁移前混写原始价。迁移会写历史文件，应先备份、在隔离目录验证。
6. 升级/回退插件版本后完整重启；切回旧源不会撤销已经写入的历史行情。

清单限定 TSP `>=0.4.1,<0.5`、Python `>=3.11`、Polars `>=1.44,<1.45`。这里的 `0.4.1` 指包含本次宿主改造的源码构建；已发布的同名 `v0.4.1` 安装器尚不认识 `instruments` 与 `trade_detail`，不能安装本包。正式发布时必须把宿主版本和 `requires_app` 一并提升到首个实际支持版本。ZIP 不安装依赖；非源码发行环境需要单独做安装验证。缺少网关配置时显示不可用，不进行隐式跨源请求。

## 数据口径与失败行为

价格为元、成交额为元、成交量由股转手；实时涨跌幅和换手率为小数。所有 K 线显式 `cqtype=0`。分钟时间为北京时间 naive datetime。

快照使用属性 595 `HQDateTime` 转 Unix 毫秒。2026-11-30 午休实测中，属性 27 `TimeStamp` 接近服务器当前时间，不能替代该网关的行情归属时间；缺少 595 时拒绝该轮快照，补拉返回失败；避免宿主把无时间报价写成当日日 K。

停牌标志确认的记录中，开高低/成交量 `-999999` 转为空值，不补假 OHLC；TSP 过滤无效日 K。未知负价格、缺列、响应证券集合不匹配会使本轮失败。完整快照失败抛 `ProviderRequestError`，使宿主保留旧快照；补拉失败返回 `None`。

分钟显式起始范围未覆盖、locator 重复、无进展或超过 256 页时明确失败；已经流式落盘的帧由宿主保留，重试补齐。上市日期属性 1500 `ListDate` 有效时，以它校正上市前的覆盖范围；当前网关的茅台样本为空，不能假定所有股票都有上市日期。缺少上市日期证明时，上市前范围与源端历史截断仍按未覆盖报错。历史深度取决于网关，本插件未把未知深度声明成固定天数；TSP 界面默认值不能作为深度保证。无起始日期时只提供有界近期数据，日 K 最多最近 1500 根；需要确定历史区间时请显式传起止时间。

证券池按北京时间每天首次使用重新枚举，轮内校验总数、代码顺序和唯一性；日内证券池变化需重建 Provider。固定池保证标的覆盖，不保证各批数据处于同一时刻。

盘口使用属性 24 的十档结构，但标准 `depth5` 只截取一至五档。五档数量单位为手，2551 股必须保留为 25.51 手。盘口时间使用属性 595，并按北京时间转换为 Unix 毫秒；证券集合不一致或任一证券少于五档时整批失败。

成交明细请求固定为 Action 10003、`detailtypes=504`、负 `504.count`，单次最多 1500 条。输出字段为 `symbol/sequence/timestamp/price/volume_shares/cumulative_volume_shares/trade_count/sign`；量保持股单位，`sign` 保留网关原始整数，不推测买卖方向。证券身份、交易日或行结构不一致会失败。宿主接口为 `GET /api/intraday/trade-details`，响应 `kind` 固定为 `l1_aggregated`，明确区别于 Level-2。

## 验证与性能

在仓库根目录使用后端环境：

```bash
backend/.venv/bin/python scripts/probe_gxquotes.py
backend/.venv/bin/python scripts/probe_gxquotes.py --full-market --output /tmp/gxquotes-report.json
```

`--full-market` 显式开启全市场证券枚举、快照及最新 3 根分钟测试；CLI 默认测试 5 个标的，覆盖沪深股票、指数、ETF 和北证，按每组最多 3 个调用宿主试拉方法；`--symbols` 最多接受 10 个显式代码。请求使用 GET，默认超时 10 秒、请求启动间隔至少 0.1 秒；网络/JSON 失败有界重试，业务错误直接上报。各 Provider 实例共享本模块的进程内限流；多进程/多插件版本不提供分布式额度协调。

【实测确认，2026-11-30 午休，单次观测】5,581 只 A 股，完整快照约 6.7 秒；最新 3 根分钟覆盖 5,578 只非停牌证券、16,734 行，约 9.4 秒。不是 P95 或连续交易验收，不承诺全市场 1 秒刷新。全量分钟建议按分钟节奏更新；历史补数与实时抓取共享预算。

【实测确认，2026-12-01，600519】60 分钟 `567.count=-1092` 仍返回包含最新数据的完整 1,092 根；从 `-1093` 起只返回跨段溢出的旧数据，`-1500` 因而只返回 408 根。当前版本使用 `-1000` 取最新页并透传 locator 继续取得更早数据，边界重叠按时间去重；只读验证取得 1,848 根不重复数据，覆盖 2025-01-02 10:30 至 2026-11-30 15:00。`-1500` 符合官方单次 1,500 根上限，异常属于当前网关处理合法大窗口的行为差异；1,092 不是通用协议常量。

【实测确认，2026-12-01，Action 10006/JHSASH】独立股票目录路由按 100 只分页完整取得 5,581 只，代码唯一、名称非空，范围为 `000001.SZ` 至 `920992.BJ`。数量是本轮网关证券池快照，不作为长期硬编码断言。

【实测确认，2026-12-01，Action 10006/HSEFUND】ETF 目录使用沪深路由取得 1,747 只，代码唯一且名称非空。`510300.SH` 同轮验证得到 7 根日 K、2026-11-30 完整 240 根 1 分钟 K 和 1 条按需快照。ETF 与股票使用相同标准字段，但目录和仓库存储由 `asset_type` 隔离；本轮数量不作为长期硬编码断言。

【实测确认，2026-12-01，Action 10006/JHSIND】上游目录共 1,208 项，其中 184 项为 `CES100`、`H11030` 等字母数字混合供应商代码，不符合 TSP 的“六位数字 + 交易所后缀”持久化契约，因此明确排除而不伪装成股票；最终可寻址普通指数为 1,024 只，代码唯一且名称非空。上证指数、沪深300、深证成指、创业板指、北证50、中证2000 均命中；`000001.SH` 同轮验证得到 7 根日 K、240 根 1 分钟 K 和 1 条按需快照。本轮数量不作为长期硬编码断言。

【实测确认，2026-12-01，Action 10007/market 44】行业、概念、地域、风格四类目录分别取得 86、429、31、67 项，四类内部主键唯一且每项均有领涨股。请求固定 `subtype=0/1/2/3`、`props=0|1|2|514|906` 与 `906.props=0|1|2`；涨跌幅按协议原值除以 100,000 输出小数。上述数量属于本轮动态目录快照，不作为长期硬编码断言。

【实测确认，2026-12-01，Action 10005/10000】行业板块 `991002` 以 `block.type=1, block.include=0` 取得 48 只唯一成分，结果不含板块自身且包含样本股 `600667.SH`。对该样本股请求属性 900/901/923，合并得到 20 条唯一板块关系；行业反向关系与 10005 成分正向关系一致，地域关系得到 1 条。分页按代码稳定推进，重复或无进展会明确失败。

【实测确认，2026-11-30 收盘后，600519】Gear10 返回完整十档；五档适配可保留 2551 股为 25.51 手。Action 10003 属性 504 返回 `TimeH/TimeM/TimeS/Price/Volume/Sign/TotalVolume/NumTrades`；指定历史日期的样本仍返回 2026-11-30，因此当前只声明当日聚合明细。

实际验证记录、已知边界及测试结果见仓库 `docs/gxquotes/validation.md`。本包尚未自动安装到生产工作台，也没有切换其数据路由。

## 运行时数据检查

仓库根目录的 `scripts/check_market_data.py` 可在发布流水线或人工验收时只读检查宿主 API、最终能力路由和 Parquet 落盘结果。它通过 TSP API 验证 GXQuotes 是否真正成为生效路由，日 K 请求固定 `allow_bootstrap=false`，不会因冷库而调用供应商或写入行情文件；也不会刷新缓存或拉取全市场。

```bash
# 检查运行中的 TSP 服务、六项能力路由、刷新状态、样本日/分钟 K 和成交明细
TSP_API_BASE_URL=http://127.0.0.1:3018 \
  backend/.venv/bin/python scripts/check_market_data.py \
  --mode api --expect-provider gxquotes \
  --symbols 600519.SH,000001.SZ \
  --output /tmp/market-data-api.json

# 检查本地 Parquet 覆盖、重复、OHLCV、分区和历史分钟完整性
DATA_DIR=/path/to/tsp-data \
  backend/.venv/bin/python scripts/check_market_data.py \
  --mode storage --strict \
  --output /tmp/market-data-storage.json

# 发布前同时执行两类检查
TSP_API_BASE_URL=http://127.0.0.1:3018 DATA_DIR=/path/to/tsp-data \
  backend/.venv/bin/python scripts/check_market_data.py \
  --mode all --strict --expect-provider gxquotes \
  --output market-data-check.json
```

`TSP_API_BASE_URL` 是运行中的 TSP 后端地址；它与插件使用的 `KLINE_API_BASE_URL` 不是同一个配置。`DATA_DIR` 指向 TSP 行情数据根目录。也可分别使用 `--api-base-url` 和 `--data-dir`；命令行参数优先。报告不会写入 API 地址、GXQuotes 网关地址或数据目录绝对路径。

状态分为 `pass`、`warn`、`fail`、`error` 和 `skip`。默认警告不阻断发布；`--strict` 将警告升级为失败。退出码约定如下：

| 退出码 | 含义 |
| ---: | --- |
| 0 | 所有检查通过，或仅有非严格模式警告 |
| 1 | 数据检查失败，或严格模式下出现警告 |
| 2 | 配置、连接、响应格式或读取执行错误 |

GitHub Actions 可把 JSON 保存为流水线 artifact。API 模式要求 TSP 后端已启动；storage 模式要求流水线能访问待发布的数据目录。若某一条件不具备，应明确只运行另一模式，不能用空目录冒充完整验收。

```yaml
- name: Check market data
  env:
    TSP_API_BASE_URL: ${{ secrets.TSP_API_BASE_URL }}
    DATA_DIR: ${{ runner.temp }}/tsp-data
  run: |
    backend/.venv/bin/python scripts/check_market_data.py \
      --mode all --strict --expect-provider gxquotes \
      --output market-data-check.json

- name: Upload market-data report
  if: always()
  uses: actions/upload-artifact@v4
  with:
    name: market-data-check
    path: market-data-check.json
```
