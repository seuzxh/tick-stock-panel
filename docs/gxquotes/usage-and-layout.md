# GXQuotes 默认行情源与旧库迁移

工作台 0.4.4 开发版内置 GXQuotes。全新数据目录的七项行情路由默认使用 GXQuotes，财务数据和复权因子留空。原有工作台升级后继续使用原来的选择，包括旧版未显式保存的 TickFlow 默认项。工作台的设置不会为独立研究引擎增加新的在线接入方式。

## 首次配置

1. 在首次使用向导或「设置 → 数据源」填写获授权的网关根地址，省略 `/reqxml`、查询参数和凭据。优先使用 HTTPS。选择「测试连接」只读取一只股票的快照，选择「验证并保存」才会写入当前工作台。
2. 本地配置写入 `DATA_DIR/user_data/secrets.json`，接口仅返回掩码。保存或清除后重新加载 GXQuotes 并刷新能力和缓存。清除后使用后端的 `KLINE_API_BASE_URL`。源码和 Docker Compose 均可在 `.env` 中设置，变更环境变量后重启后端或重建容器。桌面端可直接在设置页配置。内网网关由部署者通过环境变量配置。
3. 在「能力路由」核实来源和可用状态，再到数据页按需同步。网关地址缺失时七项能力等待配置。单次快照成功只证明这一请求可用，其他资产、历史区间、全市场容量还需单独核验。

复权因子为空时使用原价，财务源为空时停止财务更新。已有财务文件、因子文件和独立研究快照会保留。需要持续复权或财务更新时，单独选择有权限的来源。未选中 TickFlow 时，启动、常规刷新与数据补拉不会自动请求它。显式选择、验证 Key 或手动重探 TickFlow 仍可访问该服务。

## 插件目录与外围工具

```text
backend/app/plugins/gxquotes/
├── plugin.yaml   内置清单、入口和七项能力
├── gateway.py    网关选择、地址检查、快照验证及内置入口
├── provider.py   标准能力、分页、批次和失败语义
├── client.py     HTTP 请求、超时、重试、限流和日志保护
├── normalize.py  代码、价格、量、时间及响应结构转换
├── universe.py   股票、ETF、普通指数证券池与分页完整性检查
└── boards.py     板块目录、成员和个股所属板块

backend/app/services/provider_routing.py  首次识别、迁移及重启恢复
backend/app/api/gxquotes.py                网关管理
backend/app/api/settings.py                路由和迁移接口
examples/gxquotes-data-source/            旧宿主 ZIP 的清单及说明
scripts/build_gxquotes_plugin.py           复用内置源码构建旧宿主 ZIP
scripts/probe_gxquotes.py                  只读试拉
scripts/check_market_data.py              工作台 API 与落盘数据检查
extensions/gxquotes-concept/               独立概念数据扩展
```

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

复权因子和财务需要单独选源。板块接口的存在不等于安装行情插件就自动生成板块页面或扩展表。相关集成还需核对 [概念数据说明](../gxquotes-concept-data.md)。

## 旧工作台升级与迁移

1. 停止其他共享目录的写入进程，备份完整的 `DATA_DIR`，预留分钟库副本、日线指标重算及临时文件所需的磁盘空间。建议先在备份副本上验证。
2. 升级启动后查看网关和同名插件状态。系统按文件内容识别旧的 0.5.0 完整包和桌面兼容包，保留原件和停用状态。遇到未知版本、待处理升级、停用或同名 YAML 冲突，先备份，再停机将冲突目录或配置移出 `DATA_DIR/plugins` 或 `DATA_DIR/data_sources`，重启核对。不要重复导入同名 ZIP。
3. 配置并测试网关。在「设置 → 数据源」选择「预览迁移至 GXQuotes」，逐项核对九个目标。七项中的 TickFlow 或空选择切换到 GXQuotes，已有第三方选择保留。默认停用原 TickFlow 财务和复权因子，可勾选继续使用这两项。取消预览不会修改路由。
4. 确认后，后端检查预览是否仍有效、是否有任务占用，并以当前网关试拉快照。未标原价的股票和 ETF 分钟库会一起复制到临时目录。按证券和交易日核对 15 时收盘与原始日 K 收盘，换算开高低收，原始成交额和成交量保持不变。空库自动初始化。缺少日 K、收盘分钟或使用不支持的旧分区时会停止迁移，保留原文件和路由。请补齐后重试，切勿手工创建 `.raw_basis`。
5. 停用原有复权因子时，在临时目录以原始日线重算已有股票、ETF 日线指标，核对旧分区的标的覆盖。全部通过后才替换相关目录并保存新路由。若需继续使用复权历史，可保留原因子源。日后单独调整因子源也应重算历史并核对回测价格口径。
6. 刷新能力矩阵，检查每日收盘与最后一根分钟、代表性除权日期、盘口数量和成交明细。迁移不会自动补齐缺失的历史行情。日后使用「恢复默认」会覆盖全部九项选择，单个来源的「一键套用」只修改其支持的能力。

### 恢复与回退

写入失败时恢复已替换的目录。若进程中断，下次启动会在行情任务开始前检查迁移标记。已提交的配置保留，未提交的恢复旧库并把本次临时目录归档到 `provider_migrations/aborted-*`。偏好文件损坏时先从备份恢复，避免误判迁移状态。

配置备份不包含历史分区。导入配置时保留本机的路由版本，旧分钟库仍须先完成迁移。

迁移成功后，`DATA_DIR/provider_migrations/gxquotes-v2/previous/` 留有 `routes.json` 和被替换的原分区。它只覆盖本次改动。需要完整回退时先关闭程序，另存迁移后目录，再将迁移前完整备份恢复至独立目录，用原版本指向该目录启动，核对原路由、数据日期和分钟价格。切换路由不会撤销已经写入的行情，后续新增数据应单独核对再补拉。

### 旧宿主打包

仅在没有内置 GXQuotes 的兼容宿主上使用旧版外部清单。构建命令复用当前适配器源码，包中不含网关配置。

```bash
python3 scripts/build_gxquotes_plugin.py --output /tmp/gxquotes-0.5.0.zip
```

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

在授权的测试环境执行以下命令。网关脚本从进程环境读取地址，工作台检查脚本从 API 读取配置与样本。

```bash
# 少量标的网关试拉；全市场仅在显式加 --full-market 时启用
backend/.venv/bin/python scripts/probe_gxquotes.py

# 核对宿主实际路由与样本读取
TSP_API_BASE_URL=http://127.0.0.1:3018 \
  backend/.venv/bin/python scripts/check_market_data.py \
  --mode api --expect-gxquotes-defaults \
  --symbols 600519.SH,000001.SZ --output /tmp/market-data-api.json
```

`TSP_API_BASE_URL` 是工作台 API，`KLINE_API_BASE_URL` 是供应商网关，两者不能混用。检查脚本的 API 日 K 查询关闭 bootstrap，避免冷库检查触发上游下载。文件检查用 `--mode storage` 并显式配置 `DATA_DIR`；`--strict` 将警告升级为失败。完整参数见 [插件 README](../../examples/gxquotes-data-source/README.md)。

请求默认超时 10 秒、启动间隔至少 0.1 秒，有限重试；限流在当前模块进程内共享，不提供跨进程额度协调。历史补数与实时请求会争用预算。

[既有验证记录](validation.md) 中，2026-11-30 午休单次观测全 A 股快照约 6.7 秒、最新 3 根分钟约 9.4 秒。这是既有样本，不是本次测量或持续交易时段的性能承诺。配置 1 秒轮询不能把这个批量 HTTP 实现变成全市场 1 秒数据源；分钟归档宜按分钟节奏评估。

默认路由检查适用于已配置网关的新库。保留第三方路由的旧库应对照确认时的预览逐项检查。正式发布前至少观察一个完整交易日，记录全市场快照和最新分钟窗口的 P95 耗时，建议验收上限分别为 15 秒与 30 秒。按证券池核实缺口和时间戳，检查盘中增量、跨午休恢复、收盘补齐与重启回退。单股连通性测试不能替代这些检查。

| 现象 | 首先核对 |
| --- | --- |
| 已配置却没用 GXQuotes | 对应能力 source/usable，而非只看插件列表 |
| 插件不可用 | 后端环境变量、兼容版本、依赖与加载错误 |
| 快照不更新 | 行情时间、交易阶段、完整批次失败及请求预算 |
| 分钟同步失败 | raw 基准、请求范围、locator 和真实历史覆盖 |
| 指数/ETF 缺失 | 资产类别、按需补拉及宿主支持范围 |
| 历史回退后仍异常 | 路由回退不会回滚已落盘文件 |

接口字段详见 [GXQuotes 接口导航](README.md)；宿主各层职责见 [源码导读](../code-guide/README.md)。
