# 标的、日 K 与复权接入

QUANT-121，2026-12-01。外部数据源包提供原价日 K。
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
网关优先读取 GXQUOTES_BASE_URL，兼容 KLINE_API_BASE_URL。
请求为 GET /reqxml，Action=10002、klinetype=500、cqtype=0。
市场为 SH=1、SZ=0、BJ=103，证券键保留市场后缀。
按年拆分日期窗口，每年最多 366 个自然日，低于 1500 条上限。
输出按日期排序、裁剪请求窗口、按日期去重。
价格除以 1e6，成交量除以 100 得手，金额除以 1e4 得元。
空数据保留标准帧类型；格式错误、网络错误及业务错误显式失败。
移除宿主未使用的证券解析方法，不提供搜索接口。
完整股票、指数和 ETF 名册均未核验。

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
恢复条件为完成除权事件因子核验、实现插件能力并验证历史缓存更新。
回滚代码不改表结构，但会重新开放旧源路径，须另行审批。

## 验证与局限

六项门禁回归先失败，修复后通过。
离线测试验证单位、日期、空响应、超时脱敏和无回退。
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

未验证：真实网关、生产数据、跨平台安装和浏览器界面。
旧源成功调用测试改为拒绝断言；宿主数值测试使用显式因子能力夹具。
原有生产配置、依赖清单、数据库结构均未修改。

## 第一轮审核与修复

审核对象为 PR #14 的 `4b32ec48`。审核未通过，不能沿用首次交付的通过结论。
首次报告的 Ruff 结论有误，本轮重新检查并附原始输出。

| 审核项 | 本轮处理 |
| --- | --- |
| P1-1 全仓回归 | 为来源无关的计算与存储测试显式声明因子能力；旧源调用测试改为拒绝；见后续验证记录 |
| P1-2 管道中止 | 缺名册、因子、复权计算时显式跳过；继续原价股票与指数日 K；盘前同步同样报告跳过 |
| P1-3 分钟原价降级 | 四个分钟读取入口透传复权错误，不返回伪复权数据 |
| P2-1 指数补历史 | 显式传递 asset_type=index，保留指数无需复权的契约 |
| P2-2 单股失败整批丢失 | 逐股隔离请求错误；沿用共享迭代适配器，兼容 iter_daily/get_daily；成功结果按原分区机制落盘；failed_out 返回失败股，无出参时持久化后抛明确错误 |
| P2-3 空窗口 | ErrorNo=0 且缺 DayKLine 按空结果；键存在但形状异常仍失败；真实网关形状待核验 |
| P2-4 能力矩阵 | daily、adj_factor 不再宣称旧源可用；服务端能力解析同口径 |
| P2-5 错误泛化 | K 线 API 将准入错误交给全局处理器，保留 409/502 与可读原因 |
| P2-6 静态检查 | 修正新增导入排序；比较修改前后的诊断，保留无关既有告警 |
| P2-7 配置不一致 | 接受两个环境变量，GXQUOTES_BASE_URL 优先 |
| P2-8 请求节奏 | 单客户端并发请求起点间隔至少 0.1 秒；传输异常最多三次，退避 0.2/0.4 秒；HTTP、业务、结构错误不重试 |
| P2-9 来源问题 | 删除无宿主调用方的 resolve/resolve_instrument；日期按十四位协议字段使用标准日期解析器校验 |

### 过渡期管道行为

保留原有维表。缺完整名册不发起目录请求。
股票原价日 K 与指数日 K 可继续同步。
因子不可用时跳过修补重算、enriched 和依赖它的聚合。
模拟盘结算依赖除权事件，因此也明确跳过。
结果包含 skipped_stages 和 skip_reasons，不把跳过算作成功更新。
缺指数名册时继续读取本地指数维表；空库不会伪造完整目录。
ETF 日 K 当前仍不可用，勾选后记录 sync_etf 跳过状态。
历史缓存保留，复权读取入口继续校验能力。

### 包分工、节流与局限

日 K 选择 gxquotes；分钟选择 gxquotes_minute。
两个包独立安装，共用网关环境变量约定。
当前没有跨包、跨进程的公共节流状态。
盘后任务按日 K、分钟顺序执行，没有该任务内部的并行请求。
其他任务并发时仍可能叠加请求；0.1 秒是保守客户端策略，非已核验网关配额。
本轮不新增跨插件全局调度设施；部署前需实测网关限频与并发。

当前环境未配置上述两种网关地址，未发送真实网关请求。
没有复制或继续保留参考客户端的证券解析算法。
真实授权与部署仍由部署任务确认；本轮未操作生产数据。

### 测试边界

新增 tests/test_gxquotes_review_regressions.py 覆盖真实读取入口与管道。
五项入口回归首次全部失败，修复后通过；后续扩展到四个分钟读取方法。
空应答、环境变量兼容、部分落盘和重试各有失败后修复的测试记录。
API 错误透传测试验证实际 HTTP 响应。

verified_adjustment 是显式选择的测试夹具，不是全仓自动放行。
仅数值、缓存和存储测试使用，准入与插件测试不用它。
它声明测试因子能力，不代表真实 GXQuotes 已具备因子。
流式持久化原有测试直接测试持久化层，保留分区、重复写入和中断回滚断言。
旧源适配器的本地转换测试保留，宿主请求则断言拒绝。

## 本轮验证记录

最终命令与输出见本任务附件。独立复审未完成，未合并、未部署。

本轮分组结果（Linux、Python 3.13.15）：

- 原审核涉及的 39 个文件，加能力矩阵及 GXQuotes 用例：536 通过、2 失败、1 跳过。
- 两项失败均属于 `test_ext_pull_time_window.py`。
  基线 `62ed118a` 独立复跑同文件：3 通过、同样 2 项失败。
  因此不把这两项计入本次新增回归，也不在本单修复。
- 外部包安装与 GXQuotes 回归：81 通过。
- 双宿主安装示例与入口回归：13 通过。
- 后续补充拒绝原因与跳过原因断言后，能力矩阵、入口及分钟调度回归：28 通过。
- 逐股同步迭代接口兼容性补充验证：41 通过。
- 最终入口、插件、分钟源保护及迭代接口回归：84 通过。
- 最终宿主范围回归（排除 test_engine*.py）：5135 通过、7 失败、14 跳过、1 预期失败。
  六项失败已在基线独立复现：缓存失效、两项外部数据日期、任务保留顺序、
  孤儿任务回收、回滚快照。
  另一项 test_intraday_signals 的信号定义缓存失效断言未稳定复现：
  本次单独复跑通过；基线单独复跑十次通过。
  其根因尚未确定，不能宣称全量无新增失败；交独立复审核对。
- 新增代码与新增测试的 Ruff 检查通过。
  对全部修改 Python 文件比较 `4b32ec48` 的诊断：无新增告警。
- `git diff --check` 通过。

上述测试有重复覆盖，不相加当作独立用例总数。
警告包括既有 Polars streaming 弃用提示和旧代码的时间 API 弃用提示。

复现新增测试与静态检查：

```bash
cd backend
uv run --frozen pytest tests/test_gxquotes_review_regressions.py tests/test_capability_matrix.py -q
uv run --frozen pytest tests/test_source_packages.py tests/test_gxquotes_gates.py tests/test_gxquotes_provider.py tests/test_gxquotes_review_regressions.py -q
uv run --frozen ruff check app/data_providers/capabilities.py app/services/base_market_policy.py tests/test_gxquotes_gates.py tests/test_gxquotes_provider.py tests/test_gxquotes_review_regressions.py tests/conftest.py ../examples/gxquotes-data-source
```

架构分级：外部数据源包沿用既有扩展契约；宿主修复属于最小源码接线。
未新增框架、依赖、数据表或第二套缓存。
新增管道结果字段 `skip_reasons` 为可选补充，现有消费者仍可读取 `skipped_stages`。
未来合并上游时须复核管道阶段、分钟异常捕获和能力矩阵三处改动。

全仓验证限制：已尝试完整后端测试，但引擎任务的递归产物核验持续耗时，
未收集到完整终态；基线相同引擎用例单独运行也未完成。
中断不算测试失败，也不算通过。后续宿主大范围回归排除
`tests/test_engine*.py`，不以此代替引擎或全仓验收。
独立引擎未修改，完整 CI 结果由原 PR 持续集成与独立复审核对。

范围外依赖：交易日探针及完整性扫描中的旧 Fuyao 日历路径由 QUANT-153 处理。
本轮未接管该任务；管道涉及的最终旧源隔离结论须在其合入后由 QUANT-124 验证。
当前报告证明本单的标的、日 K、因子准入与复权读取行为，不代表全部行情入口已替换。

本轮扩展回归发现的范围外失败已在基线独立复现：
缓存失效（test_ext_config_load_all_cache）、任务保留顺序（test_pipeline_status）、
回滚快照及散列异常（test_upgrade_guard）。
其中任务顺序和散列异常存在间歇性，不以单次通过断言已修复。
上述缓存、任务与快照生产模块及测试未修改，失败日志与基线对照随报告附上。
盘中信号测试仅新增数值测试使用的因子能力夹具，缓存相关实现和断言未改。
该项未复现失败单列为未验证，不归入已确认的基线失败。
