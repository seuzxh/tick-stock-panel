# 工作台与发行版彻底移除 TickFlow Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 使工作台、历史升级、后台任务、界面、独立包与发布产物在零 TickFlow 依赖、零访问的环境中运行。

**Architecture:** 先迁出公共存储与能力类型，再把老库迁入 v3 路由。工作台统一经托管插件取数，清理专属入口后从干净环境验证发布包。

**Tech Stack:** FastAPI、DuckDB、Polars、React、TypeScript、Vitest、pytest、uv、pnpm、Docker、PyInstaller。

**Spec:** [完整移除 TickFlow 的设计与验收范围](../specs/2026-12-06-remove-tickflow-design.md)

## Global Constraints

- 在 `feat/gxquotes-default` 的独立 worktree 实施。以含内置 GXQuotes 的 0.4.4 开发工作区为起点，先区分既有改动与本任务提交。
- 后端 `requires-python = ">=3.11"`、`polars>=1.44,<1.45`，使用 uv。前端使用 pnpm。独立包禁止导入 `app`。
- 九项工作台能力按数据集路由。失效、空选、限流和无权限均显式报告，跨源切换必须由配置决定。
- 日线和分钟入库为原价，价格和金额用元，成交量及挂单量用手，明细和股本用股，比率用小数。沪深京代码带交易所和资产类型。
- 自动测试使用离线样本和临时数据目录。真实验证限授权只读请求，日志、文档、快照和测试夹具只保留脱敏信息。

## Review Focus

- 旧分区缺少来源时应显示 unknown，已带来源的数据保留真实来源（任务 1）。
- v1 隐式默认、v2 主动留空、失效第三方路由分别处理（任务 2）。
- 预览后设置改变或 ETF 转换不完整，发布必须拒绝并恢复（任务 3）。
- 网关切换时丢弃旧请求，插件失效时阻止跨源调用（任务 4、5）。
- 无网关、残留旧环境变量或旧备份的安装仍能离线启动，无旧域名访问（任务 6、8、9）。

---

## 文件与实施顺序

执行基础为 [A · 免费来源](2026-12-06-open-fundamentals-and-news.md) 与 [B · 研究引擎](2026-12-06-research-provider-replacement.md)。`market_repository.py` 管存储，`data_providers/runtime.py` 管能力快照，`services/legacy_market.py` 只识别旧配置，`services/provider_routing.py` 负责发布和恢复。各服务只取本数据集选中的句柄。前端使用服务端预览，构建和 CI 负责证明依赖、命令、访问均已清理。

命令均从仓库根目录运行。下列测试片段给出断言，按文件清单导入对应对象。先确认新增断言按预期失败，原有基线失败另记。每次提交前用 `git diff --cached` 核对范围，已有改动按块暂存，新文件只加入当次列出的路径。

### Task 1: 迁出共享存储及基础类型，修正来源列

**Files:**

- Move: `backend/app/tickflow/repository.py` → `backend/app/market_repository.py`，`backend/app/tickflow/capabilities.py` → `backend/app/data_providers/runtime.py`，`backend/app/tickflow/rate_limits.py` → `backend/app/data_providers/rate_limits.py`
- Modify: `backend/app/main.py`、`backend/app/backtest/{engine,entry_inputs,factor,worker}.py`、`backend/app/indicators/pipeline.py`、`backend/app/services/{backtest,config_backup,fs_utils,kline_sync,index_sync,instrument_sync,minute_refresh}.py` 及下方导入清单命中的调用者。
- Test: `backend/tests/test_market_repository_origin.py`

**Interfaces:**

- Consumes: `DataStore(data_dir: Path | None = None, *, defer_database: bool = False)`、`KlineRepository`、`Cap`、`CapabilitySet` 和现有公共存储函数。
- Produces: `app.market_repository.source_expr(columns: set[str]) -> str`，通用类型和存储对象的新导入路径。

- [ ] **Step 1: 写入回归测试**

```python
def test_unknown_history_and_known_vendor():
    db = duckdb.connect()
    assert db.execute("select " + source_expr(set())).fetchone() == ("unknown",)
    sql = "select " + source_expr({"source"}) + " from (select 'gxquotes' as source)"
    assert db.execute(sql).fetchone() == ("gxquotes",)
```

- [ ] **Step 2: 确认失败**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_market_repository_origin.py -q`，预期 中立仓库模块缺失。

- [ ] **Step 3: 迁移公共对象**

用 `rg -l 'app\.tickflow\.(repository|capabilities|rate_limits)' backend` 生成完整导入清单，连同延迟导入、测试 patch、脚本和 `app.tickflow` 内部调用一次改完。移动类时保留方法与并发锁，保留速率工具中仍有调用的通用函数。

- [ ] **Step 4: 纠正跨分区来源**

`market_repository.py` 原 250–299 行按可用列生成 `COALESCE(NULLIF(source,''),'unknown') AS source` 或常量 unknown。enriched 避免重复列。目录、日 K、分钟新写入按实际有效路由补 `source`，混合历史合并按行保留原值。覆盖股票、ETF、指数、空目录与旧分区。

- [ ] **Step 5: 验证通过**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_market_repository_origin.py tests/test_enriched_generation.py tests/test_config_backup.py -q`，预期全部通过。

- [ ] **Step 6: 提交本任务**

```bash
git commit -m "refactor: move shared storage and preserve market data origins"
```

### Task 2: 为旧配置建立 v3 路由预览

**Files:**

- Create: `backend/app/services/legacy_market.py`
- Modify: `backend/app/services/provider_routing.py:44-98`、`backend/app/services/preferences.py:373-434`、`backend/app/data_providers/capabilities.py:26-110`、`backend/app/data_providers/custom/{loader,packages,provider}.py`、`backend/app/plugins/gxquotes/{gateway,client}.py`、`backend/app/api/settings.py:732-764,950-1018`
- Test: `backend/tests/test_market_routes_v3.py`、`backend/tests/test_gxquotes_default.py`

**Interfaces:**

- Consumes: 任务 1 的运行类型，A 的 `akshare`、`baostock` 清单，既有 `CAPABILITY_REGISTRY` 和 `preferences.load()`。
- Produces: `plan_routes(saved: dict, *, legacy: bool, factors_verified: bool) -> dict[str,str]` 返回九个偏好字段。`legacy_market.is_retired_url(url: str) -> bool` 识别旧网关主机。`migration_preview(root: Path) -> dict` 返回 `pending, revision, target, blockers`。

- [ ] **Step 1: 写入回归测试**

```python
@pytest.mark.parametrize("version", [1, 2])
def test_only_retired_and_implicit_routes_change(version):
    saved = dict(provider_routes_version=version, realtime_data_provider="desk",
                 financial_data_provider="", daily_data_provider="tickflow")
    routes = plan_routes(saved, legacy=True, factors_verified=True)
    assert len(routes) == 9 and routes["daily_data_provider"] == "gxquotes"
    assert routes["realtime_data_provider"] == "desk" and routes["financial_data_provider"] == ""
    assert routes["adj_factor_provider"] == ("baostock" if version == 1 else "")

def test_new_install_without_factor_proof():
    result = plan_routes({}, legacy=False, factors_verified=False)
    assert list(result.values()).count("gxquotes") == 7
    assert result["financial_data_provider"] == "akshare"
    assert result["adj_factor_provider"] == ""

@pytest.mark.parametrize("url", ["https://api.tickflow.org", "https://TICKFLOW.ORG./v1"])
def test_retired_endpoint_is_blocked(url):
    assert is_retired_url(url)
    assert not is_retired_url("https://tickflow.org.example.net")
```

- [ ] **Step 2: 确认失败**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_market_routes_v3.py -q`，预期 旧路由按档位或旧默认解析。

- [ ] **Step 3: 固定旧默认与显式空值语义**

在 `legacy_market.py` 固化 v1 旧隐式选择、v2 七项 GX 与两项默认空、v3 新默认。无版本且含实际旧数据按 v1 解释。A 任务 5 的已验收清单决定 `factors_verified`，与临时联网状态分开。未知版本或损坏 JSON 报错。v3 无变更时重复启动幂等。

- [ ] **Step 4: 对外提供安全预览**

`initialize_routes(root)` 先处理旧发布日志。全新库写版本 3 并标记空分钟原价，七个缺省路由保留隐式选择，研究入口仅接受用户显式指定的来源，升级库需迁移时仅返回预览，阻断市场写入并允许设置、备份与历史读取。`revision` 对路由、版本、网关指纹和原价标志做摘要。能力矩阵增加 `migration`，待迁移旧源对运行时视为不可用。

- [ ] **Step 5: 封住旧值重新进入的入口**

偏好更新、YAML 名称、插件包导入、卸载恢复默认、来源测试统一经 `legacy_market.is_retired(name: str) -> bool`，去空白后大小写无关。对宿主管理的 YAML 与网关 URL 校验解析后的主机，拒绝 `tickflow.org` 及其子域名，处理末尾点、大小写、别名配置和重定向目的地址。受影响的旧配置进入待修复状态，避免它们被自动调度。提交旧来源返回 422，声明其他插件未就绪时保留其选择。把研究计划 B 的退役判断复用到这里。

- [ ] **Step 6: 验证通过**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_market_routes_v3.py tests/test_gxquotes_default.py tests/test_source_packages.py -q`，预期全部通过。

- [ ] **Step 7: 提交本任务**

```bash
git commit -m "feat: preview versioned routes without retired defaults"
```

### Task 3: 原子迁移旧库和备份，失败后可继续

**Files:**

- Modify: `backend/app/services/provider_routing.py:100-275`、`backend/app/services/config_backup.py:292-369,541-825`、`backend/app/services/minute_adjust.py:219-324`、`backend/app/secrets_store.py`、`backend/app/api/settings.py:949-989`、`backend/app/main.py`
- Test: `backend/tests/test_gxquotes_migration.py`、`backend/tests/test_config_backup.py`

**Interfaces:**

- Consumes: 任务 2 的 `migration_preview`，原 `client`、`_sample`、`_pause_writers`、`_recover_interrupted` 和 `invalidate_market_caches`。
- Produces: `migrate_routes(state, expected_revision: str) -> dict[str,str]`。`POST /api/settings/gxquotes/migrate` 接收 `{expected_revision: string}`，成功返回九项路由。

- [ ] **Step 1: 写入回归测试**

```python
def test_stale_preview_rejected(tmp_path, client):
    rev = provider_routing.migration_preview(tmp_path)["revision"]
    preferences.save({"daily_data_provider":"changed"})
    assert client.post(URL, json={"expected_revision":rev}).status_code == 409
    assert preferences.load()["daily_data_provider"] == "changed"

def test_incomplete_etf_rolls_back_both(tmp_path, client):
    parts = [_sample(tmp_path), _sample(tmp_path, etf=True, partial=True)]
    before = [p.read_bytes() for p in parts]
    rev = provider_routing.migration_preview(tmp_path)["revision"]
    assert client.post(URL, json={"expected_revision":rev}).status_code == 409
    assert [p.read_bytes() for p in parts] == before
    assert preferences.load().get("provider_routes_version") != 3
```

- [ ] **Step 2: 确认失败**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_gxquotes_migration.py -q`，预期 请求仍要求 `expected_routes` 或允许保留旧源。

- [ ] **Step 3: 执行可恢复发布**

复用迁移锁和原价转换，将日志目录按版本和事务 ID 隔离。冻结路由与网关版本，逐证券校验日线锚点、股票/ETF 分钟与来源切换后的因子。重建受影响的衍生表，再原子切换分区，最后写 `provider_routes_version=3`。失败恢复旧路由和各原分区，成功后刷新缓存。旧版未完成事务先按旧格式恢复。

- [ ] **Step 4: 隔离旧凭据与导入**

`config_backup._backup_secrets` 和 `apply_archive` 过滤旧 Key、端点及可恢复旧路由的字段，旧偏好经任务 2 预览。只在发布成功后清理受管 `tickflow_api_key`、`tickflow_base_url` 和旧 `capabilities.json`，保留 AI、网关及其他插件凭据。清理中断通过日志重试，备份与错误消息禁止含明文 Key。

- [ ] **Step 5: 插入故障恢复用例**

沿用本文件改名失败测试，逐一注入股票目录已切、ETF 尚未切、偏好持久化失败和清理中断。重启两次，断言同一事务只发布一次或完整恢复。将旧 `keep_tickflow_extras` 参数化用例改为 v1/v2 预览并检查迁移后九项状态。

- [ ] **Step 6: 验证通过**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_gxquotes_migration.py tests/test_config_backup.py tests/test_minute_adjust.py -q`，预期全部通过。

- [ ] **Step 7: 提交本任务**

```bash
git commit -m "feat: migrate market workspaces atomically and sanitize legacy backups"
```

### Task 4: 统一股票池、盘后同步与财务取数

**Files:**

- Move: `backend/app/tickflow/pools.py` → `backend/app/services/market_pools.py`
- Modify: `backend/app/services/{instrument_sync,index_sync,kline_sync,extend_history,repair_daily,financial_sync,minute_adjust}.py`、`backend/app/jobs/daily_pipeline.py`、`backend/app/api/{kline,financials,data,pipeline}.py`、`backend/app/data_providers/registry.py`
- Test: `backend/tests/test_market_routing_isolation.py`、`backend/tests/test_provider_routing_no_fallback.py`

**Interfaces:**

- Consumes: A 的 `constituents`、`get_financials`、`get_adj_factors`，任务 2 的九项偏好，`custom.provider_has_dataset(name,dataset)`。
- Produces: `require_provider(dataset: str) -> ManagedProvider` 在 `registry.py` 解析当前路由，缺失抛 `ProviderRequestError`。`get_pool(pool_id: PoolId, refresh: bool=False) -> list[str]` 保留原接口。

- [ ] **Step 1: 写入回归测试**

```python
@pytest.mark.parametrize("dataset", ["instruments","daily","adj_factor","financial","minute"])
def test_unavailable_provider_never_opens(monkeypatch, dataset):
    opened = Mock(side_effect=AssertionError)
    monkeypatch.setattr(custom, "provider_has_dataset", lambda *args: False)
    monkeypatch.setattr(custom, "get_provider", opened)
    with pytest.raises(ProviderRequestError):
        require_provider(dataset)
    opened.assert_not_called()

def test_watchlist_stays_local(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    assert get_pool("watchlist") == []
```

- [ ] **Step 2: 确认失败**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_market_routing_isolation.py -q`，预期 缺统一的来源解析器。

- [ ] **Step 3: 收口目录和标的池**

显式按 `CAPABILITY_REGISTRY` 的 field 取 `current_routing()`。`require_provider` 先校验选择与声明，再取托管句柄。全 A 和指数从已校验目录读取，自选走用户文件，三类成分池按 A 任务 4 查询并缓存来源与日期。清除 universe 猜测、盘后报价代替日线、`None/-1` 切换到 SDK 的旧分支。

- [ ] **Step 4: 切换历史和财务服务**

日 K、ETF、指数、补历史、修复、分钟单股与批量、财务与因子逐项使用所选 Provider。保留流式分页、分区原子写入、取消和原价检查。`financial_available` 与 `_fetch_table` 只依赖有效财务选择。日线同步和历史读取可在缺因子时按原价工作。更新 `test_market_routing_isolation.py` 中绑定旧客户端的 fixture 为拒绝打开错误来源的 spy。

- [ ] **Step 5: 验证通过**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_market_routing_isolation.py tests/test_provider_routing_no_fallback.py tests/test_precise_daily_repair.py tests/test_instrument_sync_share_fields.py tests/test_custom_financial_provider.py -q`，预期全部通过。

- [ ] **Step 6: 提交本任务**

```bash
git commit -m "refactor: route historical jobs through selected market providers"
```

### Task 5: 切换盘中行情、分时、盘口与扩展访问

**Files:**

- Modify: `backend/app/services/{quote_service,minute_refresh,depth_service,trade_detail_service,watchlist,kline_sync}.py`、`backend/app/extensions/market_access.py`、`backend/app/api/{indices,intraday,kline,monitor_rules}.py`、`backend/app/data_providers/{minute_normalizer,registry}.py`、`extensions/gxquotes-concept/backend/{client,service,extension}.py`、`extensions/gxquotes-concept/frontend/extension.mjs`
- Test: `backend/tests/test_market_routing_isolation.py`、`backend/tests/test_minute_source_guard.py`

**Interfaces:**

- Consumes: 任务 4 的 `require_provider`、`minute_config_fingerprint(name) -> bytes`、`ManagedProvider`。
- Produces: `QuoteService.realtime_mode() -> str` 返回 `none/full_market`，`CoreMarketAccess.get_realtime_stocks() -> tuple[list[dict], tuple[str,...]]`，`MinuteRefreshService.active_provider() -> str`。

- [ ] **Step 1: 写入回归测试**

```python
@pytest.mark.parametrize("dataset", ["realtime","full_minute","depth5","trade_detail"])
def test_live_route_missing(monkeypatch, dataset):
    monkeypatch.setattr(custom, "provider_has_dataset", lambda *args: False)
    with pytest.raises(ProviderRequestError):
        require_provider(dataset)
    assert QuoteService.realtime_mode() == "none"

def test_gx_switch_invalidates_in_flight(monkeypatch):
    monkeypatch.setattr(preferences, "get_minute_data_provider", lambda: "gxquotes")
    monkeypatch.setattr(custom, "minute_config_fingerprint", lambda _: b"before")
    before = kline_sync.minute_source_stamp()
    monkeypatch.setattr(custom, "minute_config_fingerprint", lambda _: b"after")
    assert before != kline_sync.minute_source_stamp()

def test_removed_burst_has_no_entrypoint():
    assert not hasattr(kline_sync, "fetch_intraday_full_market_burst")
    assert not hasattr(kline_sync, "fetch_intraday_universe_increment")
```

- [ ] **Step 2: 确认失败**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_market_routing_isolation.py -q`，预期 仍暴露直连分钟入口。

- [ ] **Step 3: 统一实时与按需补拉**

`quote_service.py`、`watchlist.py`、`market_access.py` 走 M04，快照、按码、指数和 ETF 补拉分别校验时间、身份、缺失项。M07、M08 独立调用，五档挂单保留小数手，明细保留股。移除付费客户端、套餐限速和旧源特殊提示，扩展返回 `fallback_policy="none"`。

- [ ] **Step 4: 保留盘中归档语义**

`minute_refresh.py`、`kline_sync.py` 与 `api/kline.py` 仅调用选中来源的批量修复和可选增量方法。写入前对比数据目录、路由和网关指纹，变更则抛弃旧响应。删除 SDK 两个分钟函数，同时更新旧函数测试为对正常服务入口的断言。`test_minute_source_guard.py` 既有锁等待测试换成 GXQuotes 网关修改，第二次落盘应拒绝，第一次成功分区字节应保持一致。普通指数补拉合并四只核心指数与监控规则中的额外指数，分别验证 `None` 和空列表。

- [ ] **Step 5: 验证通过**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_market_routing_isolation.py tests/test_minute_source_guard.py tests/test_quote_demand.py tests/test_full_minute_capability.py tests/test_gxquotes_provider.py -q`，预期全部通过。

- [ ] **Step 6: 提交本任务**

```bash
git commit -m "refactor: use selected plugins for all intraday market access"
```

### Task 6: 移除权限探测、密钥和专用后端接口

**Files:**

- Delete: `backend/app/tickflow/` 下剩余文件、`backend/app/data_providers/tickflow_provider.py`
- Modify: `backend/app/data_providers/{__init__,runtime,capabilities,registry}.py`、`backend/app/{main,config,secrets_store}.py`、`backend/app/api/{settings,routes,gxquotes}.py`、`backend/app/custom/source_packages/routes.py`、`backend/app/jobs/daily_pipeline.py`、`backend/app/services/{financial_sync,provider_routing,tool_catalog}.py`
- Test: `backend/tests/test_capability_matrix.py`、`backend/tests/test_capability_augment.py`、`backend/tests/test_gxquotes_default.py`、`backend/tests/test_openapi_contract.py`

**Interfaces:**

- Consumes: 任务 1 的 `CapabilitySet`，任务 2 的 `migration_preview`，任务 4 的 Provider 入口。
- Produces: `build_capability_matrix(current: dict[str,str]) -> dict`、`resolve_capability_sources() -> list[dict]`、`capability_gate(cap_id: str) -> tuple[bool,str]`、`runtime.detect_capabilities(force: bool=False) -> CapabilitySet`。

- [ ] **Step 1: 写入回归测试**

```python
def test_provider_only_matrix():
    result = build_capability_matrix({})
    assert len(result["capabilities"]) == 9
    assert "tickflow_tier" not in result
    for row in result["capabilities"]:
        assert {"tf_tier","tf_available","tf_supported"}.isdisjoint(row)
        assert all(c["name"] != "tickflow" for c in row["candidates"])

def test_retired_endpoints_removed():
    from app.api.settings import router
    paths = {r.path for r in router.routes}
    for tail in ("tickflow-key","switch_endpoint","test_endpoint","endpoints"):
        assert "/api/settings/" + tail not in paths
```

- [ ] **Step 2: 确认失败**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_capability_matrix.py -q`，预期 矩阵仍有档位字段且路由存在。

- [ ] **Step 3: 由就绪数据集生成权限**

`runtime.py` 从九项路由的 `usable` 派生现用 Cap，复用原插件的映射。区分 `pending`、空选和失效。`GET /api/capabilities` 与 `POST /api/capabilities/redetect` 返回 `{label,capabilities}`，label 为「已就绪 N/9」，重检仅重载本地状态。`tool_catalog.list_data_capabilities()` 与 API 共用无档位的来源解析，AI、MCP 和 Open API 同查 `usable`。更新服务、财务调度器和网关变更回调，撤销定时档位探测。

- [ ] **Step 4: 删去专属接口和客户端**

移除设置中 Key、端点探测与切换、套餐、旧模式及 `tiers_yaml`。健康端点返回 `status/version/memory`。替换所有客户端关闭、注册表默认选源、旧升级和脚本引用。将 `app.tickflow` 的通用超时辅助仅在仍有调用时迁入 `backend/app/data_providers/request_guard.py`。扫描残余导入并迁移测试 patch，删除纯旧 SDK 用例前将重复覆盖的通用行为移至路由测试。

- [ ] **Step 5: 核对稳定 API**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_openapi_contract.py -q`，核对公开契约差异，只接受本任务明确列出的旧供应商接口变更。验证其他插件 Key、AI、认证、管理权限和首次配置仍可用。

- [ ] **Step 6: 验证通过**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_capability_matrix.py tests/test_capability_augment.py tests/test_gxquotes_default.py tests/test_openapi_contract.py tests/test_gxquotes_gateway.py -q`，预期全部通过。

- [ ] **Step 7: 提交本任务**

```bash
git commit -m "refactor: replace vendor tiers and API keys with provider readiness"
```

### Task 7: 前端按来源就绪状态展示与迁移

**Files:**

- Delete: `frontend/src/pages/settings/Keys.tsx`、`frontend/src/components/EndpointTestDialog.tsx`
- Modify: `frontend/src/lib/{api.ts,provider-routing.ts,queryKeys.ts,useSharedQueries.ts,capability-labels.tsx}`、`frontend/src/pages/settings/{DataSources,DataSourceEditor,GXGateway,Monitoring}.tsx`、`frontend/src/pages/{Onboarding,Dashboard,Data,Dev,Watchlist,Auth}.tsx`、`frontend/src/custom/{financials/Page,source-packages/extension,monitor/Page}.tsx`、`frontend/src/components/{Layout,StockIntradayChart,StockPreviewDialogContent,DimensionMembersDialogContent}.tsx`、`frontend/src/components/data/{AdjFactorSyncConfig,StatCard}.tsx`、`frontend/src/components/screener/StrategyBuilderDialog.tsx`
- Test: `frontend/src/pages/settings/DataSources.routing.test.tsx`、`frontend/src/lib/provider-routing.test.ts`

**Interfaces:**

- Consumes: 任务 2、3、6 的矩阵、预览和 `expected_revision` 请求。
- Produces: `api.migrateGX(expectedRevision: string): Promise<Partial<Record<ProviderField,string>>>`、`matrixRoutes(caps, mode: 'default' | 'current')`，迁移目标由服务端提供。

- [ ] **Step 1: 写入回归测试**

```tsx
// 在第二个设置页测试中替换旧预览和复选框断言
await click("预览迁移至 GXQuotes")
expect(node.textContent).not.toMatch(/TickFlow|保留旧源|切换端点/i)
expect(node.textContent).toContain('GXQuotes')
expect(node.textContent).toContain('AKShare')
expect(node.textContent).toContain('BaoStock')
api.migrateGX.mockRejectedValueOnce(Object.assign(new Error("设置已变更"), {status:409}))
await click("确认迁移")
await vi.waitFor(() => expect(node.textContent).toContain("设置已变更"))
expect(api.updateDataProviders).not.toHaveBeenCalled()
expect(api.migrateGX).toHaveBeenCalledWith('revision-3')
expect(api.migrateGX).toHaveBeenCalledTimes(1)
```

- [ ] **Step 2: 确认失败**

运行 `pnpm --dir frontend exec vitest run src/pages/settings/DataSources.routing.test.tsx`，预期 设置页仍展示旧选项和迁移复选框。

- [ ] **Step 3: 更新设置页契约**

为现有第二个测试设置 `migration={pending:true,revision:'revision-3',target,blockers:[]}`，target 使用九项预览，替代旧复选框操作。移除 Key 卡片、档位与端点 API，迁移通用 query 失效逻辑到 `useSharedQueries.ts`。使用服务端预览逐行呈现将替换、停用和保留的来源，出现 409 后刷新预览并重新确认。

- [ ] **Step 4: 按能力呈现可用性**

首启引导配置 GXQuotes，并提示财务首次启用的用途、日历选择和因子覆盖。实时、复权、财务、回测等消费页使用 `usable` 和原因。保持其它插件配置和安装动作。以 `rg -in 'tickflow|tf_available|tf_tier|tickflow_tier|tier_label' frontend/src` 检查旧文案、类型、链接和测试。

- [ ] **Step 5: 检查用户操作**

运行 `pnpm --dir frontend build`，期望构建成功。通过首启、无网关、已配置、失效源、旧库 409、成功后刷新、资讯空数据七种状态，核对按钮可操作、错误可恢复、API 请求符合预览。

- [ ] **Step 6: 验证通过**

运行 `pnpm --dir frontend exec vitest run`，预期全部通过。

- [ ] **Step 7: 提交本任务**

```bash
git commit -m "feat: show provider readiness and safe migration in settings"
```

### Task 8: 移除 SDK、构建资源、旧文案和维护脚本

**Files:**

- Delete: `tiers.yaml`、`backend/scripts/probe_tickflow_pro.py`、`backend/tests/test_probe_tickflow_pro_gate.py`、`backend/tests/test_probe_tickflow_pro_live.py`、`backend/tests/test_tickflow_minute_provider.py` 中已由通用分钟用例承接的专属测试
- Modify: `backend/pyproject.toml`、`backend/uv.lock`、`frontend/package.json`、`frontend/src/data/ossLicenses.ts`、`backend/app/config.py`、`backend/app/{__init__,main}.py`、`backend/scripts/{bench_optimizer_prepare,benchmark_cache_async,benchmark_remaining_hotpaths}.py`、`Dockerfile`、`docker-compose.yml`、`packaging/tsp.spec`、`.github/workflows/{ci,release}.yml`、`dev.sh`、`dev.ps1`、`.env.example`、`README.md`、`CONTRIBUTING.md`、`docs/{configuration,plugin-development,market-data-interface-catalog,gxquotes-routing}.md`、`docs/development/gxquotes/{README,usage-and-layout}.md`
- Test: `backend/tests/test_packaging_spec.py`、`backend/tests/test_no_retired_source.py`

**Interfaces:**

- Consumes: 计划 B 的独立包和任务 6、7 的无旧源运行时。
- Produces: `TSP_ENV_FILE` 为环境文件路径。后端包名 `tick-stock-panel-backend`，前端包名 `tick-stock-panel-frontend`。完整镜像与桌面构建包含 `open-data`。

- [ ] **Step 1: 写入回归测试**

```python
def test_distribution_dependencies():
    root = Path(__file__).resolve().parents[2]
    lock = tomllib.loads((root / "backend/uv.lock").read_text(encoding="utf-8"))
    assert "tickflow" not in {p["name"] for p in lock["package"]}
    assert not (root / "tiers.yaml").exists()
    assert not (root / "backend/app/tickflow").exists()
    assert importlib.util.find_spec("tickflow") is None
```

- [ ] **Step 2: 确认失败**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_no_retired_source.py -q`，预期 锁文件和环境仍包含 SDK。

- [ ] **Step 3: 重建锁文件及各类发行产物**

移除 `tickflow[all]`、tiers、SDK metadata、旧 Key 示例和探测脚本。执行 `uv lock --directory backend` 和 `uv sync --directory backend --frozen --extra dev --extra open-data`。`Dockerfile` 与 Compose 的 `BACKEND_EXTRAS` 默认包含 `open-data`，使用 `uv run --no-sync` 保留镜像内已装 extra。将 Docker、桌面及 CI 中资源拷贝、插件清单、动态加载的包、mini-racer 原生库与数据文件纳入打包检查。旧 CPU 与桌面 extra 继续组合测试。

- [ ] **Step 4: 完成配置和对外说明迁移**

切换环境文件变量，提供部署升级说明。更新用户手册、配置、插件契约、开源许可、通知与现行架构图。清除注册推广链接、`docs/sponsors/tickflow-logo.svg`、`packaging/tickflow-logo.svg` 和旧探测导航。将旧研究记录保存在历史文档中。以末尾清单复核调用路径和产品文案。外部签名协议标识、原始数据与历史记录按设计说明列入有限兼容范围，旧目录发现和安全 Cookie 拦截保留回归用例。

- [ ] **Step 5: 核验发布包**

运行 `docker build -t tsp-market-check .`，再执行 `docker run --rm --entrypoint /app/.venv/bin/python tsp-market-check -c "import importlib.util, akshare, baostock; assert importlib.util.find_spec('tickflow') is None"`。按 `.github/workflows/release.yml` 对 Linux、Windows、macOS 生成的独立发行包运行离线首启与插件加载用例，检查旧 SDK 模块与 metadata 数量为零。

- [ ] **Step 6: 验证通过**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_packaging_spec.py tests/test_no_retired_source.py tests/test_docker_data_dir.py tests/test_data_dir_upgrade.py -q`，预期全部通过。

- [ ] **Step 7: 提交本任务**

```bash
git commit -m "build: remove retired SDK and ship replacement sources"
```

### Task 9: 以新库、升级库和网络记录做最终验收

**Files:**

- Create: `scripts/check_retired_market_source.py`
- Modify: `backend/tests/test_no_retired_source.py`、`.github/workflows/ci.yml`、`docs/validation/gxquotes-provider.md`、`scripts/check_market_data.py`
- Test: `backend/tests/test_no_retired_source.py`、`backend/tests/test_gxquotes_migration.py`

**Interfaces:**

- Consumes: 任务 1–8 的安装结果，原项目 FastAPI lifespan 和管理接口，`scripts/check_market_data.py`。
- Produces: `python scripts/check_retired_market_source.py` 对受控源文件、配置、导入和构建依赖进行检查，发现残留返回 1，全通过返回 0。

- [ ] **Step 1: 写入回归测试**

```python
@pytest.mark.parametrize("text", ["import tickflow", "URL = 'https://api.tickflow.org'"])
def test_scan_detects_reintroduced_provider(tmp_path, text):
    root = Path(__file__).resolve().parents[2]
    target = tmp_path / "backend/app"
    target.mkdir(parents=True)
    (target / "bad.py").write_text(text, encoding="utf-8")
    scan = root / "scripts/check_retired_market_source.py"
    result = subprocess.run([sys.executable, str(scan), "--root", str(tmp_path)])
    assert result.returncode == 1

def test_start_and_redetect_are_offline(tmp_path, monkeypatch):
    from app.main import app
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setenv("TICKFLOW_API_KEY","obsolete-test-value")
    preferences._invalidate_cache()
    hosts = []
    def record(host, *args, **kwargs):
        hosts.append(str(host).lower().rstrip("."))
        raise OSError("offline")
    monkeypatch.setattr(socket, "getaddrinfo", record)
    monkeypatch.setattr("app.api.auth._client_ip", lambda request: "127.0.0.1")
    monkeypatch.setattr(settings, "auth_password", "")
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.post("/api/capabilities/redetect").status_code == 200
    assert not any(h == "tickflow.org" or h.endswith(".tickflow.org") for h in hosts)
    assert all("tickflow" not in v for v in current_routing().values())
```

- [ ] **Step 2: 确认失败**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests/test_no_retired_source.py -q`，预期 首个禁止项变体应使扫描失败，正常离线用例须通过。

- [ ] **Step 3: 加入静态和请求双重断言**

扫描工具支持 `--root PATH`，默认仓库根，跳过缺失目录。扫描 Python AST 的 import、模块名与动态加载字符串，前端 URL、包清单、锁、镜像及环境示例。用临时目录插入 `import tickflow` 与旧域名断言退出 1。测试夹具同时拦截 HTTP 客户端与 DNS，记录代理转发、失败及重试。按已有管理认证测试方式登录临时工作区，仅放行本地 mock，触发启动、手动重检、定时任务、请求补拉、插件重载、研究冻结及配置恢复。

- [ ] **Step 4: 执行发布验收**

依次执行下方命令，在 CI 接入扫描。对 v1 和 v2 还原副本分别执行预览、失败、恢复、成功、再启动，校验自选股、历史价格、股本、研究快照和第三方路由。将 9 项能力、全市场实测及包检查结果连同未覆盖项记录到 `docs/validation/gxquotes-provider.md`。

- [ ] **Step 5: 验证通过**

运行 `uv run --directory backend --extra dev --extra open-data pytest tests -q`，预期全部通过。

- [ ] **Step 6: 提交本任务**

```bash
git commit -m "test: enforce retirement across startup upgrades and release artifacts"
```

## 集成验证与回退

```bash
python3 scripts/check_retired_market_source.py
uv run --directory backend --extra dev --extra open-data pytest tests ../packages/tivelo-data/tests -q
pnpm --dir frontend exec vitest run
pnpm --dir frontend build
uv run --no-project --with-requirements requirements-docs.txt mkdocs build --strict
git diff --check
```

每条命令退出码为 0。诊断历史失败时使用相同 Python、依赖和临时目录约束对照基线。另用精简环境运行启动测试，确认缺少两个可选包时插件明确显示待安装。采用 [GXQuotes 交易日验证流程](../../../operations/gxquotes-usage-and-layout.md) 抽查沪深京、ETF、普通指数和停牌股，记录开盘、午休、尾盘、断网恢复与重启后的覆盖和延迟。

扫描范围包含 `backend/app`、`backend/scripts`、`frontend/src`、`packages`、`extensions`、`scripts`、`packaging`、`.github`、根目录部署文件与运行配置。测试夹具、归档材料和按文件及字符串精确列明的兼容标识单列。检查 `backend/app/services/{ai_provider,email_adapter,webhook_adapter,mining_process_lock,data_dir_upgrade,ext_pull}.py`、`frontend/src/lib/updateCheck.ts`、`assets/{architecture.svg,readme/architecture-overview.svg}`、`操作说明书.md`、`docs/README.md` 和 `mkdocs.yml`。兼容项逐项核对用途，出现新命中时 CI 失败。

验收记录须附上扫描命中例外、拒绝请求计数和安装产物清单。若迁移失败，先恢复事务备份并比对原分区和路由。若发布后需要回退，停止写入并用上一发行版打开迁移前副本，验证版本与快照摘要，再恢复调度。分别记录可运行性、退役扫描、真实市场覆盖和仍受限能力。
