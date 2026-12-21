# 行情源路由、升级与故障处理

工作台按能力独立选源。在「设置 → 数据源」查看每一行的默认来源、当前选择、生效来源和可用状态。先验证网关，再同步少量证券，最后按需开启全市场轮询。详见[配置指南](configuration.md)。

## 九项路由

| 分类 | 能力 | 偏好字段 | 新库默认来源 | 边界 |
| --- | --- | --- | --- | --- |
| 目录 | `instruments` | `instruments_data_provider` | GXQuotes | 股票、ETF、普通指数分开枚举 |
| 低频 | `daily` | `daily_data_provider` | GXQuotes | 原价，按日期分段 |
| 低频 | `adj_factor` | `adj_factor_provider` | BaoStock | 沪深 A 股除权日的单次价格比值 |
| 高频 | `minute` | `minute_data_provider` | GXQuotes | 原价，1、5、15、30、60 分钟 |
| 高频 | `full_minute` | `full_minute_data_provider` | GXQuotes | 股票当日分钟修复与增量 |
| 高频 | `realtime` | `realtime_data_provider` | GXQuotes | 全市场快照及按码、按资产补拉 |
| 盘口 | `depth5` | `depth5_data_provider` | GXQuotes | 买卖各五档，数量为手 |
| 成交 | `trade_detail` | `trade_detail_data_provider` | GXQuotes | L1 聚合成交，数量为股。未接入 L2 逐笔 |
| 基本面 | `financial` | `financial_data_provider` | AKShare | 指标、三大报表和历史股本 |

交易日历、指数成分、公司资料和公告资讯使用独立入口。参数、单位、采集周期与已核验范围见[行情接口清单](../development/market-data-interface-catalog.md)。研究引擎创建新在线输入前，需显式保存匹配的来源。已冻结快照可继续离线读取。

## 选择和升级规则

- 新库写入路由版本 3。未设置的字段采用默认值。显式留空表示停用该能力。来源失效时保留选择，并提示缺少的配置、依赖或授权。
- 「一键套用」只改插件声明的能力。「恢复默认」重设九项。普通切换因子来源时，先用原价重建历史，旧因子单独备份。历史分钟的价格基准不明时，直接切换会被拦截。
- v1、v2 或仍带已停用来源的工作台先在「设置 → 数据源」选择「预览数据源迁移」。旧 Fuyao 的复权因子、财务和显式指定的日历迁至内置 iFinD，行情迁至 GXQuotes。其他已停用来源按上表默认值迁移。保留第三方选择、显式留空和 v2 缺省的复权、财务空值。
- 确认迁移前先配置预览要求的来源。迁移成功后清理已停用来源的本地凭据，环境变量需要在部署配置中另行移除。仅剩旧密钥时可用 `python -m app.services.ifind_migration --data-dir <工作区>` 停服预览，核对 `remove_retired_key` 和其他变更后再决定是否执行。
- 迁移前停止其他写入并完整备份 `DATA_DIR`。系统核对原价、网关和路由版本，在临时目录重建分区，通过后才发布。失败时检查原始日线、收盘分钟、磁盘空间和运行中的任务。详见[恢复与回退](gxquotes-usage-and-layout.md#恢复与回退)。

## 盘后同步和切源

股票原价日线和复权因子分别采集。若 BaoStock 暂时不可用，盘后作业会记录复权阶段失败，其他可继续的步骤仍会执行。已核验的同源除权事件可继续使用，缺少因子的标的保留原价。恢复连接后补齐缺口，重新核对受影响标的的历史指标。不能仅凭日线已更新判断复权已完成。

调整来源或网关后，进行中的旧日线请求可能会被丢弃。请等待路由稳定后重试，并比对有效来源、最新交易日和历史区间。恢复配置时若提示本机已有复权历史，请先在数据源设置中切换复权来源，完成历史重建后再恢复。详见[配置备份和回退](gxquotes-usage-and-layout.md#恢复与回退)。

## 接口与自检

管理接口按当前工作台的管理权限调用。查询 `GET /api/settings/capability-matrix` 并核对 `default`、`current`、`effective` 和 `usable`。修改能力使用 `PUT /api/settings/preferences/data-providers`，仅提交需要改变的字段。手动重新检测使用 `POST /api/capabilities/redetect`。检测不会自动向未选来源发起联网探测。

```bash
# 从仓库根目录检查运行时代码和发行配置
python3 scripts/check_retired_market_source.py

# 新工作台配置好网关、安装公开数据依赖后，检查实际九项默认路由
TSP_API_BASE_URL=http://127.0.0.1:3018 backend/.venv/bin/python scripts/check_market_data.py \
  --mode api --expect-gxquotes-defaults --symbols 600519.SH,000001.SZ
```

使用自定义路由时去掉 `--expect-gxquotes-defaults`，按实际生效来源逐项核对。网络请求、离线回归与发布验证范围见[验证记录](../validation/gxquotes-provider.md)。
