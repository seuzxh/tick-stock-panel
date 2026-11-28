# 指数与 ETF 标的清单处置

## 交付结论

QUANT-143 关闭清单同步的隐式 TickFlow 路径。
GXQuotes 完整名册未核验，当前同步明确不可用。
不以核心四指数、ETF 单品或排行榜冒充完整名册。

基准：`2b1dfeedb56499ac1bf483f0802085df210ca8a1`。
本次采用 L3 最小源码修改，沿用原仓库和存储。
新接口声明只控制指数、ETF 清单，不改变股票清单。
未部署；日 K 来源修复由其他开发任务负责。

## 输入与来源

- QUANT-119：`2b9be6adb4c70c75667d8064c9d60033c9109e3e`，`docs/gxquotes-integration-research.md` 第 2.2、2.3、4、6.1 节。I2、I3 跟随日 K 源；禁止隐式回退。
- QUANT-120：`ee8d02ce03e2e3779f36a6ff5abd2344a19d72b1`，`docs/gxquotes-capability-matrix.md` 第 2、5、7 节。ETF 全量未验证；排行客户端限制不能证明完整名册。
- 上游 GXQuotes 文档基准：`2bbda33a940d6a53a1a5a0ece12191add03a4541`。上述清单引用 `docs/API/market_rank_api.md`，本次使用已交付核验结论，没有重跑网关。
- QUANT-119 的用户确认纳入 I2、I3。父任务要求按接口实施。

## 市场、代码与覆盖

| 类型 | 输入及输出 | 已知覆盖 | 当前处置 |
| --- | --- | --- | --- |
| 指数 | `get_instruments("index")`；`000001.SH` 等 | 上游只验证核心四指数行情，不是全指数名册 | 未声明完整性则报不可用 |
| ETF | `get_instruments("etf")`；`510300.SH` 等 | 上游仅验证单只 ETF 日 K；沪深全量未核验 | 未声明完整性则报不可用 |
| 显式 TickFlow | 按 SH、SZ、BJ 读取类型目录 | 保留既有交易所目录协议，未新做实盘覆盖验证 | 仅显式选择时调用，不再使用行情池补名册 |

标准代码为六位数字加 `.SH/.SZ/.BJ`。
市场由后缀区分，名称不得为空。
代码格式校验不能证明证券身份或目录完整性。
提供的 `type`、`asset_type` 必须与请求一致。
未知市场、缺字段或异常行会拒绝整批结果。

插件可声明 `complete_instrument_types = ("index", "etf")`。
该声明是核验后的承诺，不是自动检测覆盖率。
须先核验市场、分页、重复代码及更新语义。
缺省为空；GXQuotes 当前不得声明这两类。
完整契约见 `docs/plugin-development.md`。

## 同步及错误契约

- 使用 `configured_daily_data_provider()` 读取显式选择。
  即使旧偏好 getter 回退，也不改变清单来源。
- 一次请求固定来源；按开关只读取所需类型。
  所有目录获取和校验成功后，才开始写入。
- 相同记录去重并按代码排序；同代码不同名称报错。
- 每次以完整当前快照替换对应维表，移除不再返回的标的。
  不混入排行榜，不将旧清单拼接为新清单。
- 沿用 `save_index_instruments`、`save_etf_instruments`。
  保留原子单文件写入、名称缓存失效与视图刷新。
- 空目录、缺方法、加载失败、上游异常均抛
  `InstrumentCatalogUnavailableError`。
  文本包含 `INSTRUMENT_CATALOG_UNAVAILABLE`、来源及类型。
  不向调用方透传供应商异常文本。

HTTP（超文本传输协议）入口：
`POST /api/index/sync_instruments`、`POST /api/index/sync_daily`
在清单不可用时返回 503；`detail` 为可读错误字符串。
成功响应结构不变，原请求封装可直接显示错误。
`sync_daily` 既有日 K 能力门禁不在本次修改范围。

后台 `daily_pipeline.run_now` 沿用 `stage_errors`。
清单错误产生 `PipelineStageError`，上层任务记录失败。
空本地 ETF 目录触发补清单时，同样失败且不请求 TickFlow。

## 数据、缓存与兼容

没有修改表结构、生产配置或依赖清单。
失败不清空旧维表，旧读接口仍可读取历史清单。
旧清单不代表新源已同步，界面需结合任务失败状态判断。
仓库写入会清除标的和名称缓存，再刷新 DuckDB 视图。
后台沿用原失效广播；HTTP 成功结构和前端类型不变。
未进入实时行情线程，没有性能提升主张。

旧插件未声明完整性时，指数、ETF 清单同步改为不可用。
其他能力不受新声明控制。
组合同步先校验全部输入，避免上游失败后只替换一类。
两张维表仍分别原子写入，不承诺跨文件事务。
若第二张维表发生磁盘写入错误，第一张可能已更新。
修复存储后可重复同步；没有新增事务或迁移机制。

## 验证记录

日期：2026-11-28。环境：Linux，Python 3.13.15。
依赖严格按既有锁文件恢复，没有增加依赖或改锁文件。

修复前回归：19 项中 18 失败、1 通过。
路由测试捕获 `unexpected TickFlow request`。
其余失败包括缺少预期错误类型和 HTTP 失败状态。

修复后执行：

```bash
cd backend
uv run --frozen pytest tests/test_index_instruments_provider.py tests/test_index_sync_custom_daily.py tests/test_repository_index.py tests/test_index_daily_live.py tests/test_index_minute_api.py tests/test_etf_adj_factor.py tests/test_daily_pipeline_minute_gate.py -q
uv run --frozen ruff check tests/test_index_instruments_provider.py
uv run --frozen ruff check app/services/index_sync.py app/api/indices.py
cd ..
git diff --check
```

- 已验证：新增 24 项测试覆盖完整性缺失、错误结构、空目录、重复代码、市场格式、资产类型、加载失败、请求异常脱敏、显式 TickFlow、API 成败、管道失败、失败后重试。
- 已验证：真实仓库重复写入结果一致，失败后 Parquet 文件逐字节不变，旧读取结果保留。
- 已验证：新增测试文件 Ruff 通过；修改源码无新增告警。
- 静态检查局限：源码整文件仍有 6 项基准告警。`index_sync.py` 有 2 项 BLE001；`indices.py` 有 2 项 UP045、1 项 RUF100、1 项 B008。与 HEAD 的 Ruff JSON 按规则和信息比对，无新增项。
- 未验证：真实 GXQuotes 完整名册、生产部署、浏览器展示、跨平台磁盘故障。未修改前端，未运行前端构建。

最终相关回归：53 项通过，耗时 2.38 秒。
有 1 条既有 Polars 分组排序检查警告。
`git diff --check` 通过。

## 回滚及后续验收

代码回滚无需数据迁移；旧表结构保持兼容。
但回退旧代码会重新开放隐式 TickFlow 路径。
项目要求禁止回退，因此遇到故障应停用清单同步。
不得把恢复旧取数行为当成获批部署方案。

QUANT-124 应在合并全部接口任务后验证真实入口。
GXQuotes 插件完成完整名册核验后，才可增加对应声明。
日 K、交易日和偏好总路由缺陷不由本单修复。

## 审核记录

本次完成作者自检，尚待整任务审核。
不能将 mock（测试替身）通过视为真实市场覆盖已验证。
