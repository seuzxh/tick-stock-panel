# 免费基本面、资讯和低频数据 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用无需额外积分或购买的公开接口提供可验证的财务、资讯、日历和除权数据。

**Architecture:** 沿用内置插件清单、财务同步服务和扩展采集器。AKShare 负责资料、五张子表及资讯，BaoStock 提供日历、成分、季度交叉核对和独立事件。

**Tech Stack:** Python、uv、Polars、Parquet、AKShare 1.20.74、BaoStock 0.9.4、pytest。

**Spec:** [完整移除 TickFlow 的设计与验收范围](../specs/2026-12-06-remove-tickflow-design.md)

## Global Constraints

- 在 `feat/gxquotes-default` 的独立 worktree 实施。以含内置 GXQuotes 的 0.4.4 开发工作区为起点，先区分既有改动与本任务提交。
- 后端 `requires-python = ">=3.11"`、`polars>=1.44,<1.45`，使用 uv。前端使用 pnpm。独立包禁止导入 `app`。
- 九项工作台能力按数据集路由。失效、空选、限流和无权限均显式报告，跨源切换必须由配置决定。
- 日线和分钟入库为原价，价格和金额用元，成交量及挂单量用手，明细和股本用股，比率用小数。沪深京代码带交易所和资产类型。
- 自动测试使用离线样本和临时数据目录。真实验证限授权只读请求，日志、文档、快照和测试夹具只保留脱敏信息。

## Review Focus

- 缺少 SDK 时工作台可启动，插件发现零网络请求（任务 1）。
- 银行和非金融企业的归母列名不同，股本单位和日期也需逐项验证（任务 2）。
- 更正值与无证据股本不能提前用于回测（任务 3）。
- 日历缺失和首条因子缺锚点都应报告未知或失败（任务 4、5）。
- 同一秒的两份公告同时保留，重复拉取幂等（任务 6）。

---

## 文件与实施顺序

`backend/app/plugins/akshare`、`backend/app/plugins/baostock` 封装上游，`services/financial_versions.py` 管理版本，`custom/market_news` 接入扩展表。任务 1–3 完成财务，4–5 完成参考数据与因子，6 可独立发布。任务 1 只需原工作区。

命令均从仓库根目录运行。下列测试片段给出断言，按文件清单导入对应对象。先确认新增断言按预期失败，原有基线失败另记。每次提交前用 `git diff --cached` 核对范围，已有改动按块暂存，新文件只加入当次列出的路径。

### Task 1: 注册两个可独立启用的后台数据源

**Files:**

- Create: `backend/app/plugins/akshare/{__init__.py,plugin.yaml,provider.py}`、`backend/app/plugins/baostock/{__init__.py,plugin.yaml,provider.py,session.py}`
- Modify: `backend/pyproject.toml:53-74`、`backend/uv.lock`、`backend/app/data_providers/custom/loader.py:605-716`
- Test: `backend/tests/test_open_data_plugins.py`

**Interfaces:**

- Consumes: `custom.load_all()`、`custom.list_plugins()`、`ManagedProvider.close()`。
- Produces: 两插件各自导出 `availability() -> tuple[bool, str]`、`Provider.close() -> None`。`session.query(method: str, **params: object) -> list[dict]` 限定允许的 BaoStock 只读方法。

- [ ] **Step 1: 写入回归测试**

```python
def test_free_plugins_discovered_offline(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(socket.socket, "connect", Mock(side_effect=AssertionError))
    custom.load_all()
    assert {"akshare", "baostock"} <= {p["name"] for p in custom.list_plugins()}
    socket.socket.connect.assert_not_called()

def test_missing_akshare(monkeypatch):
    monkeypatch.setattr(ak_provider, "find_spec", lambda _: None)
    assert ak_provider.availability()[0] is False
```

- [ ] **Step 2: 确认失败**

运行 `uv run --directory backend --extra dev pytest tests/test_open_data_plugins.py -q`，预期 插件未注册或导入失败。

- [ ] **Step 3: 声明完整安装依赖**

在 `backend/pyproject.toml` 添加 `open-data = ["akshare==1.20.74", "baostock==0.9.4"]`，运行 `uv lock --directory backend`。清单按 `app.plugins.<name>.provider:Provider` 加载，使用 `runtime: none` 表示依赖随构建安装。发现阶段只检查包是否存在。

- [ ] **Step 4: 限制 SDK 生命周期**

两个清单初始 `datasets: []`，对应测试通过后再声明能力。`Provider.config.datasets` 与清单同步，采用 GXQuotes 的 `SimpleNamespace(datasets=...)` 契约。`session.query` 以进程内锁串行执行匿名登录、查询、逐行检查错误码、finally 登出。SDK 调用使用可终止的独立工作进程，单次超时 30 秒，失败返回脱敏错误。检查内置同名 YAML/外部包冲突，冲突项置为不可用并关闭旧句柄。

- [ ] **Step 5: 验证通过**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_open_data_plugins.py -q`，预期全部通过。

- [ ] **Step 6: 提交本任务**

```bash
git commit -m "feat: register optional open data providers"
```

### Task 2: 归一化 AKShare 五表与公司资料

**Files:**

- Create: `backend/app/plugins/akshare/{financials.py,profile.py}`
- Modify: `backend/app/plugins/akshare/{provider.py,plugin.yaml}`、`docs/development/plugin-development.md`
- Test: `backend/tests/test_akshare_financials.py`

**Interfaces:**

- Consumes: 任务 1 的 `Provider`。字段名对照 `backend/app/plugins/fuyao/provider.py:917-958` 及接口清单 §1.4。
- Produces: `Provider.get_financials(self, table: str, symbols: list[str], *, latest_only: bool) -> pl.DataFrame`、`get_profile(self, symbol: str) -> dict`。`normalize(table: str, symbol: str, row: dict) -> dict` 输出业务字段及版本证据。

- [ ] **Step 1: 写入回归测试**

```python
def test_bank_and_industrial_columns():
    for field in ("归属于母公司的净利润", "归属于母公司所有者的净利润"):
        r = normalize("income", "000001.SZ", {"报告日":"20240930", "公告日期":"20241030", field:45, "净利润":51})
        assert (r["net_income_attributable"], r["net_income"]) == (45, 51)

def test_shares_unit_and_dates():
    r = normalize("shares", "000001.SZ", {"变动日期":"2024-12-31","公告日期":"2025-03-15",
        "总股本":"1940591.8198","已流通股份":"1940557.1850","境外上市外资股-H股":0,"境内上市外资股-B股":0})
    assert (r["total_shares"], r["float_shares"]) == (19405918198, 19405571850)
    assert str(r["period_end"]) == "2024-12-31" and str(r["announce_date"]) == "2025-03-15"
```

- [ ] **Step 2: 确认失败**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_akshare_financials.py -q`，预期 标准化入口缺失。

- [ ] **Step 3: 按表映射字段**

`financials.py` 按清单使用 `stock_financial_analysis_indicator_em`、`stock_financial_report_sina` 的三种 indicator、`stock_share_change_cninfo`。报告期和公告日用 `date`，更新日按原始精度保留。金额为元，ROE 百分数除以 100。万股用 Decimal 乘 10000 后校验整数。混有 B/H 股且无法确认流通 A 股时取 `stock_zh_a_gbjg_em` 同一变动日的已上市流通 A 股，证据不足置空。样本中 `公告日期` 若与原披露索引冲突，保留 `revision_date` 和首次采集 `observed_at`，只有核实原始公告后才可赋予更早的 `announce_date`。

- [ ] **Step 4: 提供插件接口**

`Provider.get_financials` 及 `get_profile` 在可终止的后台工作进程中执行，任务取消或超时后回收对应进程。`get_financials` 只接受五个标准表名，每个证券独立分页和排序，`latest_only=True` 每证券取最新有效报告期。空输入返回有类型空表，失败批次上报证券与表名。`get_profile` 用 `stock_profile_cninfo` 返回上市日、公司名、主营业务，`stock_zygc_em` 构成单独保留报告期。清单声明 `datasets: [financial]`，文档记录依赖、研究用途和缺列规则。

- [ ] **Step 5: 验证通过**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_akshare_financials.py -q`，预期全部通过。

- [ ] **Step 6: 提交本任务**

```bash
git commit -m "feat: map AKShare financial statements and share changes"
```

### Task 3: 保护财务版本与历史股本

**Files:**

- Create: `backend/app/services/financial_versions.py`
- Modify: `backend/app/services/financial_sync.py:64-301`、`backend/app/share_capital.py:27-109`、`backend/app/services/instrument_sync.py:164-221`、`backend/app/api/financials.py:34-70`
- Test: `backend/tests/test_financial_versions.py`、`backend/tests/test_financial_shares.py`

**Interfaces:**

- Consumes: 任务 2 的五表与资料，`financial_sync.get_financial_df(data_dir, table)`。
- Produces: `select_known(frame: pl.DataFrame, as_of: datetime) -> pl.DataFrame`、`publish_versions(root: Path, table: str, source: str, frame: pl.DataFrame) -> int`。

- [ ] **Step 1: 写入回归测试**

```python
def test_revised_report_stays_out_of_earlier_backtest():
    frame = pl.DataFrame({"symbol":["600519.SH"], "period_end":[date(2025,9,30)],
        "announce_date":[date(2025,10,30)], "revision_date":[date(2026,10,31)],
        "observed_at":[datetime(2026,11,1,tzinfo=UTC)], "net_income":[20.]})
    assert select_known(frame, datetime(2025,11,1,tzinfo=UTC)).is_empty()
    assert select_known(frame, datetime(2026,11,2,tzinfo=UTC))["net_income"].to_list() == [20.]

def test_unproven_version_is_excluded():
    f = pl.DataFrame({"symbol":["000001.SZ"],"period_end":[date(2024,12,31)],"float_shares":[1]})
    assert select_known(f, datetime(2025,4,1,tzinfo=UTC)).is_empty()
```

- [ ] **Step 2: 确认失败**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_financial_versions.py -q`，预期 缺少按版本选择的函数。

- [ ] **Step 3: 发布带证据的批次**

在 `financial_sync.py` 为已启用的 AKShare 按证券更新公司资料缓存，目录同步只读取持久化的成功结果。`financial_versions.py` 按来源、表、证券、报告期和内容摘要保留首次观察时间，更新版另存。`financial_sync.py` 预写版本分区后原子替换最新视图。超时、部分证券缺失或换源时保留旧成功版本，状态记录缺口和来源。按标的批次保留断点，默认单工作进程，失败项下一轮重试。任务进入队列时锁定来源与配置指纹，发布时重验，避免换源后的旧任务覆盖新批次。

- [ ] **Step 4: 区分已知时间与当前展示**

`select_known` 按首次观察时间、版本更新时间、公告日、股本生效日的最晚有效边界过滤，只有日期时按北京时间次日零时生效，逐证券逐期选已知版本。历史股本路径缺证据返回空，去掉以当前股本补历史的行为。最新展示维持原有五表入口。目录按精确证券身份补齐缺失上市日，按已生效且已公告的最新股本记录补 `total_shares/float_shares`。历史查询走对应时点的股本版本。加入全新空库用例，断言 `000001.SZ` 的股本按任务 2 的单位落盘，同码指数 `000001.SH` 不得继承该数据。接入 `financial_status` 展示表级覆盖。

- [ ] **Step 5: 验证通过**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_financial_versions.py tests/test_financial_shares.py tests/test_custom_financial_provider.py -q`，预期全部通过。

- [ ] **Step 6: 提交本任务**

```bash
git commit -m "feat: retain financial revisions and enforce as-of shares"
```

### Task 4: 接通日历、指数成分与股本核对

**Files:**

- Create: `backend/app/plugins/baostock/reference.py`
- Modify: `backend/app/services/trading_day.py:62-125`、`backend/app/services/preferences.py`、`backend/app/api/settings.py`、`backend/app/plugins/baostock/provider.py`、`backend/app/services/financial_versions.py`
- Test: `backend/tests/test_baostock_reference.py`、`backend/tests/test_trading_day.py`

**Interfaces:**

- Consumes: 任务 1 的 `session.query`，任务 3 的 `publish_versions`。
- Produces: `trading_day_on(day: date) -> bool | None`、`constituents(pool_id: str, day: date) -> list[str]`、`quarter_shares(symbol: str, year: int, quarter: int) -> dict`。

- [ ] **Step 1: 写入回归测试**

```python
def test_missing_calendar_is_unknown(monkeypatch):
    monkeypatch.setattr(reference, "query", lambda *a, **kw: [])
    assert reference.trading_day_on(date(2026,12,4)) is None

def test_calendar_holiday(monkeypatch):
    monkeypatch.setattr(reference, "query", lambda *a, **kw: [
        {"calendar_date":"2026-10-01","is_trading_day":"0"}])
    assert reference.trading_day_on(date(2026,10,1)) is False
```

- [ ] **Step 2: 确认失败**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_baostock_reference.py -q`，预期 日历解析缺失。

- [ ] **Step 3: 接入三态日历**

使用 `query_trade_dates` 同日精确匹配，空、冲突、超时返回 `None`。设置增加 `trading_calendar_provider`，可选 `baostock`、`fuyao` 和空值，未设置时沿用已配置 Fuyao，否则选 BaoStock。复用现有 TTL 与 `reset_cache`，变更来源时清缓存。

- [ ] **Step 4: 补齐参考数据**

`CSI300/CSI500/SSE50` 分别映射 `query_hs300_stocks/query_zz500_stocks/query_sz50_stocks`，按成员日期验证范围，证券代码从 `sh.600519` 转 `600519.SH`。`query_profit_data` 仅在请求核对时比对同报告期的 `statDate/pubDate/totalShare/liqaShare`。冲突记录到状态，保留来源原值。

- [ ] **Step 5: 验证通过**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_baostock_reference.py tests/test_trading_day.py -q`，预期全部通过。

- [ ] **Step 6: 提交本任务**

```bash
git commit -m "feat: add BaoStock calendar and reference checks"
```

### Task 5: 从累计值生成单次除权事件

**Files:**

- Create: `backend/app/plugins/baostock/factors.py`、`backend/tests/test_baostock_live.py`
- Modify: `backend/app/plugins/baostock/{plugin.yaml,provider.py}`、`backend/app/services/kline_sync.py:653-797`、`docs/development/market-data-interface-catalog.md`
- Test: `backend/tests/test_baostock_factors.py`

**Interfaces:**

- Consumes: 任务 1 的 `session.query` 及工作台 `symbol,trade_date,ex_factor` 原价事件契约。
- Produces: `event_ratio(previous: Decimal | None, current: Decimal) -> Decimal`、`Provider.get_adj_factors(self, symbols, start_time, end_time, asset_type="stock", on_chunk_done=None) -> pl.DataFrame`。

- [ ] **Step 1: 写入回归测试**

```python
def test_inclusive_start_requires_previous_anchor():
    assert event_ratio(Decimal("5"), Decimal("6.25")) == Decimal("1.25")
    for prev in (None, Decimal(0), Decimal("NaN")):
        with pytest.raises(ValueError):
            event_ratio(prev, Decimal("6.25"))

def test_etf_fails_before_network():
    with pytest.raises(ProviderRequestError):
        Provider().get_adj_factors(["510300.SH"], date(2025,1,1), date(2025,1,31), asset_type="etf")
```

- [ ] **Step 2: 确认失败**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_baostock_factors.py -q`，预期 事件转换缺失。

- [ ] **Step 3: 校验事件区间**

`factors.py` 从 `query_adjust_factor` 取起点前锚点和区间事件，逐证券按日期升序，以当次 `backAdjustFactor` 除以上次有效值。仅接受有限正数。同日冲突、缺锚、非成功错误码和超时抛出 `ProviderRequestError`，成功无事件返回有类型空表。拒绝未经核验的资产及市场，旧分区按来源隔离。

- [ ] **Step 4: 执行脱敏对照**

在 `test_baostock_live.py` 加 `RUN_BAOSTOCK_LIVE=1` 控制的只读测试。用 `600519.SH`、`000001.SZ` 在 2024–2025 年的已确认事件逐日与原价前收和除权参考价核对，含起点即事件、无事件及重复查询。运行 `RUN_BAOSTOCK_LIVE=1 uv run --directory backend --extra dev --extra open-data pytest tests/test_baostock_live.py -q`，要求两股各至少一例，换算参考价误差至多 0.01 元。

- [ ] **Step 5: 发布已验收能力**

通过对照才在清单声明 `adj_factor`。未通过时保持候选停用，原价可读，记录具体差异并修正到复验通过。保留 ETF 独立因子存储，按资产向上层报告缺口。

- [ ] **Step 6: 验证通过**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_baostock_factors.py -q`，预期全部通过。

- [ ] **Step 7: 提交本任务**

```bash
git commit -m "feat: derive verified BaoStock event ratios"
```

### Task 6: 按事件发布公告和资讯

**Files:**

- Create: `backend/app/custom/market_news/__init__.py`、`backend/app/plugins/akshare/news.py`
- Modify: `backend/app/services/ext_data.py:915-1032`、`backend/app/services/ext_pull.py:488-604`、`docs/development/market-data-interface-catalog.md`
- Test: `backend/tests/test_market_news.py`、`backend/tests/test_ext_collector.py`

**Interfaces:**

- Consumes: `ExtCollectorContext`、`ExtCollectorResult`、`write_ext_parquet`。参照 `backend/app/custom/auction_scan/__init__.py:291-338` 的注册方式。
- Produces: `event_id(source: str, url: str, title: str, published_at: str) -> str`、`MarketNewsCollector.collect(self, context: ExtCollectorContext) -> ExtCollectorResult`、`setup(registrar) -> None`、`startup(context) -> None`。

- [ ] **Step 1: 写入回归测试**

```python
def test_simultaneous_bulletins_keep_distinct_links():
    stamp = "2025-04-30T00:00:00+08:00"
    a = event_id("cninfo", "https://example.org/1", "季报", stamp)
    assert a == event_id("cninfo", "https://example.org/1", "标题更新", stamp)
    assert a != event_id("cninfo", "https://example.org/2", "季报", stamp)
    assert event_id("cls", "", "甲", stamp) != event_id("cls", "", "乙", stamp)
```

- [ ] **Step 2: 确认失败**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_market_news.py -q`，预期 资讯去重入口缺失。

- [ ] **Step 3: 注册可选采集器**

以 `market_news.events` 注册，建立默认关闭的 `announcements/stock_news/market_briefs/research_reports` 四个配置。按清单 §1.4 调用巨潮、东方财富和财联社，取证券、标题、来源、链接、发布时间、时间精度与首次观察时间。个股按选中列表查询，市场快讯用独立市场范围。公告允许日期回补，滚动窗口只收实际可见记录。

- [ ] **Step 4: 保留同一时刻的多个事件**

用来源与规范化 URL 算 SHA-256，缺链接则用来源、标题和时间。资讯分区以范围、证券和 `event_id` 为键，`replace_partition=False`，同键保留首次观察时间。仅对该采集器启用事件合并，市场快讯用 `scope=market` 和空证券，绕开证券代码强制映射。部分失败通过 `partial_errors` 返回。

- [ ] **Step 5: 验证通过**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_market_news.py tests/test_ext_collector.py -q`，预期全部通过。

- [ ] **Step 6: 提交本任务**

```bash
git commit -m "feat: collect disclosures news and research indexes"
```
