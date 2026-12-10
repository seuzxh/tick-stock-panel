# 研究引擎行情替换 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让研究任务显式采集 GXQuotes 原价日线和经核验的 BaoStock 除权事件，并从独立包移除 TickFlow。

**Architecture:** 工作台桥接已有独立观察器，保持数据包的单向依赖。CLI 清理六个旧的在线命令，历史快照继续由版本读取器处理。

**Tech Stack:** Tivelo Data、Pydantic、Polars、Decimal、uv、pytest。

**Spec:** [完整移除 TickFlow 的设计与验收范围](../specs/2026-12-06-remove-tickflow-design.md)

## Global Constraints

- 在 `feat/gxquotes-default` 的独立 worktree 实施。以含内置 GXQuotes 的 0.4.4 开发工作区为起点，先区分既有改动与本任务提交。
- 后端 `requires-python = ">=3.11"`、`polars>=1.44,<1.45`，使用 uv。前端使用 pnpm。独立包禁止导入 `app`。
- 九项工作台能力按数据集路由。失效、空选、限流和无权限均显式报告，跨源切换必须由配置决定。
- 日线和分钟入库为原价，价格和金额用元，成交量及挂单量用手，明细和股本用股，比率用小数。沪深京代码带交易所和资产类型。
- 自动测试使用离线样本和临时数据目录。真实验证限授权只读请求，日志、文档、快照和测试夹具只保留脱敏信息。

## Review Focus

- 默认路由没有用户明确选择时拒绝研究采集（任务 1）。
- 日线缺一天时发布 partial，12.5 手只换算一次（任务 1）。
- 缺失区间与经确认的空事件有不同覆盖含义（任务 2）。
- 任务创建后换源必须返回 DATA_CONFLICT（任务 2）。
- 旧在线输入拒绝联网，CLI 帮助与已安装包移除旧选项（任务 3）。

---

## 文件与实施顺序

任务 1、2 各增加一个 `backend/app/services/engine_jobs` 观察器，路由集中在 `routed_daily.py`。任务 3 统一清理 `packages/tivelo-data` 与分发检查。使用 A 的依赖组，任务 2 在 A 的除权核验通过后执行。

命令均从仓库根目录运行。下列测试片段给出断言，按文件清单导入对应对象。先确认新增断言按预期失败，原有基线失败另记。每次提交前用 `git diff --cached` 核对范围，已有改动按块暂存，新文件只加入当次列出的路径。

### Task 1: 让研究日线采集走显式选择的 GXQuotes

**Files:**

- Create: `backend/app/services/engine_jobs/gx_daily.py`
- Modify: `backend/app/services/engine_jobs/routed_daily.py:163-204`、`backend/app/services/engine_jobs/preparation.py:139-175`、`docs/operations/gxquotes-engine-daily.md`
- Test: `backend/tests/test_engine_routed_daily.py`

**Interfaces:**

- Consumes: `RoutedDailyInput`、既有 `feed` 和 `routed()`、`data_plan(store, spec)`，`BuiltinProvider.get_daily`，`CNDailyObservation` 与 `V1BarAdapter`。
- Produces: `GXDailyObservation(source: RoutedDailyInput, *, now: Callable[[], datetime])`，实现 `describe() -> ProviderDescriptor`、`_read(days, symbols, context) -> tuple`、`close() -> None` 和 `configuration_digest: str`。

- [ ] **Step 1: 写入回归测试**

```python
def test_gx_capture_has_real_coverage(feed, monkeypatch):
    monkeypatch.setenv("KLINE_API_BASE_URL", "https://sample.invalid")
    loader.load_bundled_manifest("gxquotes")
    preferences.save({"daily_data_provider":"gxquotes"})
    spec = routed().model_copy(update={"expected_provider":"gxquotes"})
    row = dict(symbol="600000.SH", date=date(2025,7,1), open=10., high=11.,
               low=9., close=10.5, volume=12.5, amount=13125.)
    monkeypatch.setattr(BuiltinProvider, "get_daily", lambda *a, **kw: pl.DataFrame([row]))
    provider, engine, plan = data_plan(feed.store, spec)
    version = engine.publish(engine.sync(plan))
    assert version.contents.knowledge_basis == "latest_reconstruction"
    assert version.contents.coverage.status == "partial"
    assert version.contents.coverage.completed_units == 1
    snapshot = engine.create_snapshot((version.version_id,))
    with engine.open_reader(snapshot.snapshot_id) as reader:
        q = BarQuery(instrument_ids=spec.request.instrument_ids, timeframe="1d",
                     start=spec.request.start, end=spec.request.end, as_of=datetime.now(UTC))
        (bar,) = reader.bars(q)
        assert bar.volume == Decimal("1250")
        assert reader.bars(q.model_copy(update={"as_of": spec.request.end})) == ()
    assert "sample.invalid" not in provider.configuration_digest
    provider.close()

def test_gx_requires_selection(feed):
    preferences.save({"daily_data_provider":""})
    with pytest.raises(TiveloError) as err:
        open_daily_source(feed.store, routed().model_copy(update={"expected_provider":"gxquotes"}))
    assert err.value.code == ErrorCode.SOURCE_UNAVAILABLE
```

- [ ] **Step 2: 确认失败**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_engine_routed_daily.py -k gx_capture -q`，预期 现有 GXQuotes 分支抛出 `UNSUPPORTED_CAPABILITY`。

- [ ] **Step 3: 实现同一观察契约**

参照 `packages/tivelo-data/src/tivelo_data/http/cn_daily.py:78-162`，按交易日分页，建立独立 `BuiltinProvider`，使用其原价日 K，严格检查证券绑定、重复、越界、正价格与每个交易日覆盖。用 `volume_unit="lot"`、`quantity_unit="share"`、每手 100 股转换一次。历史可见时间采用实际采集时间。给已有单位与可见性测试增加 GXQuotes 参数，断言 12.5 手输出 1250 股。

- [ ] **Step 4: 将配置固定到研究输入**

在 `open_daily_source` 通过工作区、显式选择与 `usable` 校验后创建观察器。摘要包含网关配置指纹、适配器版本和原价口径，隐藏 URL 与密钥。`freeze` 为 gxquotes 锁定 httpx 和 tivelo-market-cn，保留 `FUTURE_INFORMATION` 规则。为 `test_engine_routed_daily.py` 的 `feed` 延用临时数据目录，使用 `monkeypatch` 清除已有本地网关覆盖。替换原来固定拒绝 GXQuotes 的断言，保留外部 Python 插件拒绝用例。

- [ ] **Step 5: 验证通过**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_engine_routed_daily.py -q`，预期全部通过。

- [ ] **Step 6: 提交本任务**

```bash
git commit -m "feat: capture explicit GXQuotes daily observations"
```

### Task 2: 接入 BaoStock 事件并拒绝失配的研究输入

**Files:**

- Create: `backend/app/services/engine_jobs/bao_factors.py`
- Modify: `backend/app/services/engine_jobs/routed_daily.py:119-162`、`backend/app/services/engine_jobs/preparation.py:139-175`
- Test: `backend/tests/test_engine_routed_daily.py`

**Interfaces:**

- Consumes: A 任务 5 的 `Provider.get_adj_factors`、`RoutedFactorInput`、`CNFactorObservation`、`collect_events(rows, symbols, start, end, context)`。
- Produces: `BaoFactorObservation(source: RoutedFactorInput, *, now: Callable[[], datetime])`，实现 `_read_window(symbols, lower, upper, context) -> dict` 和 `close() -> None`。`factor_rows(frame: pl.DataFrame, confirmed_empty: set[str]) -> list[tuple[str, date | None, Decimal | None]]`。

- [ ] **Step 1: 写入回归测试**

```python
def test_confirmed_empty_is_distinct_from_missing():
    assert factor_rows(pl.DataFrame(), set()) == []
    assert factor_rows(pl.DataFrame(), {"600000.SH"}) == [("600000.SH", None, None)]
    f = pl.DataFrame({"symbol":["600000.SH"],"trade_date":[date(2025,7,1)],"ex_factor":[1.25]})
    assert factor_rows(f, set()) == [("600000.SH", date(2025,7,1), Decimal("1.25"))]

def test_factor_selection_changed(feed):
    preferences.save({"adj_factor_provider":"other"})
    spec = factor_input(routed()).model_copy(update={"expected_provider":"baostock"})
    with pytest.raises(TiveloError) as err:
        open_factor_source(feed.store, spec)
    assert err.value.code == ErrorCode.DATA_CONFLICT
```

- [ ] **Step 2: 确认失败**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_engine_routed_daily.py -q`，预期 转换函数缺失。

- [ ] **Step 3: 适配半开区间**

`bao_factors.py` 将研究区间 `[lower,upper)` 换成插件包含结束日的区间。逐证券确认成功空集后才生成空历史标记。通过 `collect_events` 验证范围、日期与 Decimal 比率。由 `CNFactorObservation` 根据 `representation` 和 `baseline_date` 构造输出，避免再次累计。

- [ ] **Step 4: 锁定来源并验证变更**

`open_factor_source` 显式比较偏好、注册来源与可用状态，接入 `BaoFactorObservation`。`freeze` 为其登记 `baostock` 和 `tivelo-market-cn`，保存版本和口径摘要。沿用已有混合源端到端测试，加入 GXQuotes 与 BaoStock 组合，核对更换网关、取消、重试和句柄关闭。

- [ ] **Step 5: 验证通过**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_engine_routed_daily.py tests/test_engine_jobs.py -q`，预期全部通过。

- [ ] **Step 6: 提交本任务**

```bash
git commit -m "feat: capture verified BaoStock factor events"
```

### Task 3: 移除独立包和 CLI 的旧在线适配器

**Files:**

- Delete: `packages/tivelo-data/src/tivelo_data/{tickflow_connection,tickflow_daily,tickflow_factors}.py`
- Modify: `packages/tivelo-data/src/tivelo_data/cli.py:82-120,230-271`、`packages/tivelo-data/src/tivelo_data/legacy/{base,normalizer}.py`、`packages/tivelo-data/pyproject.toml`、`packages/tivelo-data/README.md`、`scripts/verify_tivelo_distribution.py`、`backend/app/desktop_engines/bundle.py`、`backend/pyproject.toml`、`backend/uv.lock`、`backend/app/services/engine_jobs/{preparation,routed_daily}.py`
- Replace: `packages/tivelo-data/tests/test_tickflow_daily.py` 的通用行为用例迁至下列分发测试。
- Test: `backend/tests/test_engine_routed_daily.py`、`packages/tivelo-data/tests/test_retired_profiles.py`

**Interfaces:**

- Consumes: 任务 1、2 的新观察器，现有 `tivelo_data.cli.main(argv=None, *, map_paths=None) -> int` 与 `source_provider(store, source, *, pin=None)`。
- Produces: `open_daily_source` 和 `open_factor_source` 对退役在线来源抛 `TiveloError(ErrorCode.SOURCE_UNAVAILABLE, ...)`。旧快照按原校验值读取。

- [ ] **Step 1: 写入回归测试**

```python
def test_retired_online_input_never_opens(feed):
    spec = routed().model_copy(update={"expected_provider":"tickflow"})
    with pytest.raises(TiveloError) as err:
        open_daily_source(feed.store, spec)
    assert err.value.code == ErrorCode.SOURCE_UNAVAILABLE
    assert feed.calls == []

# packages/tivelo-data/tests/test_retired_profiles.py
def test_only_supported_profiles(capsys):
    with pytest.raises(SystemExit) as result:
        main(["--help"])
    help_text = capsys.readouterr().out
    assert result.value.code == 0 and "tickflow" not in help_text.lower()
    assert all(x in help_text for x in ("plan-repository","sync-http","import-fuyao"))
    assert importlib.util.find_spec("tivelo_data.tickflow_daily") is None
```

- [ ] **Step 2: 确认失败**

运行 `uv run --directory backend --extra dev --extra open-data pytest ../packages/tivelo-data/tests/test_retired_profiles.py -q`，预期 仍能发现旧模块或命令。

- [ ] **Step 3: 清理研究执行入口**

删除 `_tickflow_source`、权限缓存导入、专属异常分支和 `freeze` 的旧依赖。通过通用退役来源检查拒绝旧在线输入，早于打开任何连接。把现有路由用例中的旧源成功场景迁到新观察器，保留旧输入拒绝、缺失选择、任务快照复用和严格回测拒绝的断言。

- [ ] **Step 4: 清理独立发行配置**

在 `cli.py` 按受支持来源显式分派，避免未知 profile 进入 TdxQuant 分支。移除三个文件、`cn-tickflow` extra、所有 `plan/sync/import` 的旧源和旧因子命令、验证脚本 profile 和桌面 extra。`normalize_daily` 等默认 `source="unknown"`，其他来源显式传入 ID。保留独立包的 HTTP、Fuyao、TdxQuant、JSONL、本地与扩展路径。运行 `uv lock --directory backend` 更新依赖图。

- [ ] **Step 5: 从构建产物验证**

依次执行本计划末尾的独立包命令，期望 wheel 与源码包验证通过，压缩包文件表和元数据中旧模块、extra 与依赖数均为零。

- [ ] **Step 6: 验证通过**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_engine_routed_daily.py tests/test_engine_jobs.py ../packages/tivelo-data/tests -q`，预期全部通过。

- [ ] **Step 7: 提交本任务**

```bash
git commit -m "refactor: retire TickFlow profiles from research and distribution"
```

## 独立包验证命令

沿用 `.github/workflows/ci.yml` 的独立构建环境，使用本次新建的输出目录。

```bash
uv build packages/tivelo-contracts --out-dir dist/retire/contracts
uv build packages/tivelo-data --out-dir dist/retire/data
uv run --no-project --python 3.12 python scripts/verify_tivelo_distribution.py --package packages/tivelo-data --dist dist/retire/data --with-wheel dist/retire/contracts --python 3.12
```

验收时打开历史已发布的快照，比较执行前后的 `snapshot_id` 与版本摘要。对同一旧在线输入发起新采集，期望返回 `SOURCE_UNAVAILABLE`，网络记录为零。
