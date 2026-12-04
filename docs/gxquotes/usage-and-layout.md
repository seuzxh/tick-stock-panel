# GXQuotes 插件使用与目录结构

GXQuotes 当前是一个可打包的 TSP Provider v1 Python 插件，源码在 `examples/gxquotes-data-source/`。它通过 HTTP 主动拉取中焯网关数据，由宿主负责历史落盘、缓存、指标和页面消费。本文按源码基线 `c5c493c1` 和插件清单 `0.5.0` 整理；安装状态和有效路由以实际部署为准。

## 插件目录与外围工具

```text
examples/gxquotes-data-source/
├── plugin.yaml   插件身份、入口、兼容版本与 datasets
├── provider.py   对宿主公开方法，组织分页、批次和失败语义
├── client.py     HTTP 请求、超时、重试、进程内限流和日志保护
├── normalize.py  代码、价格、量、时间及响应结构转换
├── universe.py   股票、ETF、普通指数证券池与分页完整性检查
├── boards.py     板块目录、成员和个股所属板块
└── README.md     构建、安装、口径和实测边界

scripts/build_gxquotes_plugin.py   只打包清单列出的上述源码文件
scripts/probe_gxquotes.py          授权网关只读试拉
scripts/check_market_data.py      宿主 API 与落盘数据检查
backend/app/data_providers/custom/ 宿主加载、托管与 ZIP 管理
extensions/gxquotes-concept/       概念数据扩展，独立于行情插件本体
docs/gxquotes/                     各接口协议和验证记录
```

宿主的外部插件根目录为 `DATA_DIR/plugins`，YAML 自定义行情源根目录为 `DATA_DIR/data_sources`；源码示例目录不是安装目录。安装后的版本组织由宿主包管理器负责，避免手工覆盖已加载文件。

## 内部架构

```mermaid
flowchart LR
  S["宿主 Services 与能力路由"] --> P["provider.py 标准能力方法"]
  P --> U["universe.py 证券池"]
  P --> B["boards.py 板块扩展"]
  P --> C["client.py 共享请求预算"]
  U --> C
  B --> C
  C --> GW["授权 HTTP 网关"]
  GW --> N["normalize.py 标准化与校验"]
  N --> P
  P --> OUT["DataFrame / 标准行情记录"]
  OUT --> H["宿主仓库、实时帧与指标"]
```

`get_realtime()` 使用完整 A 股池分批请求；`get_realtime_symbols()` 与 `get_realtime_indices()` 用于按需补拉。`Universe` 在北京时间每日首次使用重建目录，校验总数、顺序与唯一性。日内目录变化需要重建 Provider；固定证券池不意味着各批行情在同一毫秒采集。

## 能力与方法

| 能力 | 入口 | 使用边界 |
| --- | --- | --- |
| `instruments` | `get_instruments` | 股票、ETF、普通指数目录独立路由 |
| `daily` | `iter_daily` / `get_daily` | 不复权日 K，显式区间有界分段 |
| `minute` | `iter_minute` / `get_minute` | 原价分钟 K，locator 分页、去重、覆盖检查 |
| `realtime` | `get_realtime` 及按需补拉 | 全 A 股快照；ETF、指数等按宿主需求补充 |
| `full_minute` | `get_intraday_batch` / `get_intraday_latest` | 股票当日修复与最新窗口；ETF/指数未纳入全市场自动归档 |
| `depth5` | `get_depth_batch` | 前五档，数量为手 |
| `trade_detail` | `get_trade_details` | 当日 L1 聚合成交，量为股，非 Level-2 逐笔 |
| 可选板块方法 | `get_board_catalog` / `get_board_members` / `get_stock_boards` | 不属于通用能力矩阵，需调用方和完整快照发布流程 |

不提供 `adj_factor`、`financial`；分别保留已验证来源。板块接口的存在不等于安装行情插件就自动生成板块页面或扩展表。相关集成还需核对 [概念数据说明](../gxquotes-concept-data.md)。

## 从构建到生效

```mermaid
flowchart TD
  A["源码构建 ZIP"] --> B["后端环境配置授权网关"]
  B --> C["设置中的导入与备份：预览并安装"]
  C --> D["检查版本、依赖和 availability"]
  D --> E["逐能力试拉和单位核对"]
  E --> F{"启用 minute 或 full_minute?"}
  F -->|是| M["备份并核对分钟原价基准，必要时宿主迁移"]
  F -->|否| G["独立选择各项能力路由"]
  M --> G
  G --> H["检查 capability-matrix 的 source 和 usable"]
  H --> I["检查行情新鲜度、覆盖、文件与页面"]
```

在仓库根目录构建：

```bash
python3 scripts/build_gxquotes_plugin.py --output /tmp/gxquotes-0.5.0.zip
```

1. 给**实际运行后端的进程**设置 `KLINE_API_BASE_URL`，值为授权网关根地址，不带 `/reqxml`。不要将地址或凭据打入 ZIP；桌面启动和 Docker 环境须分别确认变量确实传入。
2. 在“设置 → 导入与备份”上传、预览、安装 ZIP。清单要求宿主 `>=0.4.3,<0.5`、Python `>=3.11`、Polars `>=1.44,<1.45`。插件 `0.5.0` 是插件版本，不能据此推断兼容宿主 `0.5`。ZIP 不负责安装依赖。
3. 在数据源详情逐能力试拉。行情试拉最多 3 个标的；目录试拉会完整枚举所选资产目录，耗时与小样本不同。
4. 在隔离数据目录验证后，逐项切换所需能力。安装不会自动切换，日 K 也不会带动分钟、因子或实时路由。
5. 启用分钟能力前检查旧分区价格基准。旧分钟库如未标记为 raw，先备份并通过宿主 `POST /api/kline/minute-migrate` 迁移，确认 `marked=true`；空库也使用宿主初始化。不能直接创建 `.raw_basis` 来伪装完成迁移。
6. 升级或回退插件后完整重启。切回旧源只改变后续取数，不撤销此前已写入的历史数据。

## 单位与失败语义

K 线使用原价，价格和成交额为元，成交量由股转手；实时涨跌幅、换手率为小数。分钟时间是北京时间 naive；快照使用属性 595 对应的行情时间转 Unix 毫秒，不能用服务器当前时间冒充行情时间。

```mermaid
flowchart TD
  R["请求一批证券"] --> I{"证券身份、字段和时间有效?"}
  I -->|否| ERR["报告请求或数据错误"]
  I -->|是| V{"范围覆盖、分页与单位有效?"}
  V -->|否| ERR
  V -->|是| OK["返回标准结果给宿主"]
  ERR --> F["完整快照抛 ProviderRequestError"]
  ERR --> S["补拉按约定返回失败 None"]
  F --> KEEP["宿主保留上一有效快照"]
```

日/分钟历史分页出现游标重复、无进展或覆盖不足时明确失败。流式历史同步可能已经落盘前面成功的帧，失败不意味着本次所有数据自动回滚；应通过宿主重试与完整性检查补齐。停牌或无成交不是任意缺失数据的通用豁免，需要源端元数据佐证。

## 运行验证与容量

以下命令会访问网关或宿主，应在配置完整的测试环境执行；本文此次补文档未执行真实网关探测。

```bash
# 少量标的网关试拉；全市场仅在显式加 --full-market 时启用
backend/.venv/bin/python scripts/probe_gxquotes.py

# 核对宿主实际路由与样本读取
TSP_API_BASE_URL=http://127.0.0.1:3018 \
  backend/.venv/bin/python scripts/check_market_data.py \
  --mode api --expect-provider gxquotes \
  --symbols 600519.SH,000001.SZ --output /tmp/market-data-api.json
```

`TSP_API_BASE_URL` 是工作台 API，`KLINE_API_BASE_URL` 是供应商网关，两者不能混用。检查脚本的 API 日 K 查询关闭 bootstrap，避免冷库检查触发上游下载。文件检查用 `--mode storage` 并显式配置 `DATA_DIR`；`--strict` 将警告升级为失败。完整参数见 [插件 README](../../examples/gxquotes-data-source/README.md)。

请求默认超时 10 秒、启动间隔至少 0.1 秒，有限重试；限流在当前模块进程内共享，不提供跨进程额度协调。历史补数与实时请求会争用预算。

[既有验证记录](validation.md) 中，2026-11-30 午休单次观测全 A 股快照约 6.7 秒、最新 3 根分钟约 9.4 秒。这是既有样本，不是本次测量或持续交易时段的性能承诺。配置 1 秒轮询不能把这个批量 HTTP 实现变成全市场 1 秒数据源；分钟归档宜按分钟节奏评估。

| 现象 | 首先核对 |
| --- | --- |
| 已安装却没用 GXQuotes | 对应能力 source/usable，而非只看插件列表 |
| 插件不可用 | 后端环境变量、兼容版本、依赖与加载错误 |
| 快照不更新 | 行情时间、交易阶段、完整批次失败及请求预算 |
| 分钟同步失败 | raw 基准、请求范围、locator 和真实历史覆盖 |
| 指数/ETF 缺失 | 资产类别、按需补拉及宿主支持范围 |
| 历史回退后仍异常 | 路由回退不会回滚已落盘文件 |

接口字段详见 [GXQuotes 接口导航](README.md)；宿主各层职责见 [源码导读](../code-guide/README.md)。
