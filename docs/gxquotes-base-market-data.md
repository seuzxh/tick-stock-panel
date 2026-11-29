# 标的、日 K 与复权接入

QUANT-121，2026-11-30。外部数据源包提供原价日 K。
未核验的完整名册和除权事件因子明确不可用。
未部署。独立审核待完成，不代表上线验收通过。

## 固定输入

- 宿主基准：`62ed118aeaed207ebb0069010072cf9886c1ac49`。
- QUANT-119 方案：`2b9be6adb4c70c75667d8064c9d60033c9109e3e`，`docs/gxquotes-integration-research.md`。
- QUANT-120 清单：`ee8d02ce03e2e3779f36a6ff5abd2344a19d72b1`，`docs/gxquotes-capability-matrix.md`。
- GXQuotes 文档：`2bbda33a940d6a53a1a5a0ece12191add03a4541`，`docs/API/中焯官方文档/通用业务接口文档_v197.txt`。

## 接口与口径

`examples/gxquotes-data-source` 是带 plugin.yaml 的外部数据源包。
宿主通过现有加载器管理生命周期，仅声明 daily。
配置沿用 KLINE_API_BASE_URL 环境变量。
请求为 GET /reqxml，Action=10002、klinetype=500、cqtype=0。
市场为 SH=1、SZ=0、BJ=103，证券键保留市场后缀。
按年拆分日期窗口，每年最多 366 个自然日，低于 1500 条上限。
输出按日期排序、裁剪请求窗口、按日期去重。
价格除以 1e6，成交量除以 100 得手，金额除以 1e4 得元。
空数据保留标准帧类型；格式错误、网络错误及业务错误显式失败。
插件可选证券解析方法使用 10032，保留市场歧义。
它不冒充完整股票、指数或 ETF 名册，也未替换本地搜索服务。

## 缺失能力与旧源门禁

全量标的目录未核验，同步失败保留原维表。
ETF 日 K 当前明确不可用；股票和指数原价可同步。
不把累计复权比值写入 ex_factor，不调整原始成交量。

base_market_policy 统一限制标的、日 K、因子路由。
显式旧源选择在加载前拒绝；旧 SDK 日 K 直连接口直接拒绝。
自定义日 K 空结果不回退，缺能力报错。
因子空结果不写入伪造因子，也不跨源请求。

复权读取和计算要求 GXQuotes 声明 adj_factor。
当前外部包未声明该能力，因此相关功能明确停用。
门禁覆盖仓库 enriched 读取、预备日 K 缓存、日 K 计算、
实时 enriched 计算、盘后管道、修补重算及分钟复权投影。
检查发生在缓存返回前，旧缓存不会绕过门禁。
指数复权豁免通过 asset_type 显式传递，不猜测证券类型。
沿用全局错误响应：旧源请求 502/provider_request，
复权不可用 409/daily_integrity；detail 包含可读原因。

## 插件方案自检

| 方案要求 | 实现 |
| --- | --- |
| 外部数据源包 | plugin.yaml + provider.py + client.py；不安装新依赖 |
| 后端扩展包 | 本单无需新增；概念功能由独立任务交付 |
| 宿主最小改动 | 同步分流及集中门禁；不复制仓库或缓存 |
| 数据库与缓存 | 沿用 Parquet、DuckDB、原子写入、视图刷新；不修改表结构 |
| 不支持能力 | 全量目录、ETF、除权事件因子明确不可用 |
| 无旧源回退 | 同步入口、直接 SDK 日 K 入口、因子入口均拦截 |
| 重启与重复同步 | 真实包安装、重新发现及重复写入测试覆盖 |

安装时把上述三文件放在 ZIP 根目录，通过已有外部数据源包入口导入。
本轮仅在临时测试目录安装，没有操作生产配置。
旧源配置不会自动迁移；须在设置页选择 GXQuotes。
因子未核验前，不应启用依赖前复权的分析或回测。
恢复条件为完成事件因子核验、实现插件能力并验证历史缓存更新。
回滚代码不改表结构，但会重新开放旧源路径，须另行审批。

## 验证与局限

六项门禁回归先失败，修复后通过。
离线测试验证单位、日期、空响应、超时脱敏、歧义和无回退。
安装测试使用真实 ZIP、宿主安装器与重新发现机制，网络为测试替身。
重复同步两次后仅保存一行，价格与成交量符合契约。
固定 ETF 数值样本继续验证历史复权公式；测试替身声明因子能力，
不代表 GXQuotes 的真实因子已核验。

复现命令：

```bash
cd backend
uv run --frozen --offline --extra dev pytest tests/test_gxquotes_gates.py tests/test_gxquotes_provider.py tests/test_index_sync_custom_daily.py tests/test_etf_adj_factor.py tests/test_index_instruments_provider.py tests/test_instrument_sync_share_fields.py tests/test_kline_sync_bare_symbols.py tests/test_source_packages.py -q
uv run --frozen --offline ruff check app/services/base_market_policy.py tests/test_gxquotes_gates.py tests/test_gxquotes_provider.py ../examples/gxquotes-data-source
cd ..
git diff --check
```

未验证：真实网关、生产数据、跨平台安装、浏览器界面及全仓测试。
功能范围收紧，旧源成功调用测试不再是本项目的兼容要求。
原有生产配置、依赖清单、数据库结构均未修改。

最终相关回归：129 项通过，1 条既有 Polars 排序警告。
新增模块、插件和新增测试 Ruff 通过。
修改文件与基准按规则和消息比对，无新增静态告警。
原宿主文件仍有既有告警，本轮没有全仓清理。
`git diff --check` 通过。

## 审核记录

本轮为首次开发交付，待独立审核。
此前 104 项通过为阶段记录；最终结果以本轮验证记录为准。
Git 网络问题已通过 gh 凭据解决，不再作为阻塞。
