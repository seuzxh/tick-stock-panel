# 多源板块存储全面接入 TSP 与旧概念链路清理方案

> **状态**：**已实施并合入 `main`（`359d36f5`，2026-12-23）**。本文保留作为分阶段实施与清理的对照记录；现行契约与运维基线以 [多源板块-股票统一存储（board_store）](../architecture/multi-source-board-store.md) 为准。
> **实际完成摘要**：
> - 阶段 1（后端计算层切换 + `overview.py` 死代码清理）：`ff35208f`
> - 阶段 2（概念页接入 + `iFinD` 单一授权收口 + 行业 L1/L2/L3 与 GXQuotes 扁平行业接入 + `ext_presets.py` / `ifind.boards` / `is_retired_concept` / `ext_gn_ths` / `ext_hy_ths` 退场）：`4fb84759`、`ea70f7aa`、`555d11fd`、`359d36f5`
> - 阶段 3 仍待按需推进：盘后定时增量同步任务、`PATCH /api/boards/aliases` 人工复核写接口。
> **前提规范**：[多源板块-股票统一存储（board_store）](../architecture/multi-source-board-store.md)。

## 1. 核心结论：替换后老的 `ext_data` 能下线吗？

**不能整体下线 `ext_data`，但可以彻底下线「概念板块预设及退避补丁」那一层。**

`ext_data` 是 TSP 的**通用扩展表平台**，除概念板块外还承载了大量无关核心业务：

- 公告/资讯/研报/新闻采集器（`backend/app/custom/market_news`：`announcements`、`market_briefs`、`research_reports`、`stock_news`）
- 竞价扫描采集器（`backend/app/custom/auction_scan`：`ext_auction_scan`）
- 扩展因子引擎（`backend/app/factors/ext_factors.py`）
- 回测自定义扩展表输入（`backend/app/backtest/entry_inputs.py`）
- 用户自定义导入 CSV/Parquet、声明式扩展页（`ext_pages`）、AI 助手查表工具（`assistant/tools.py`）
- 行业扩展预设 `ext_hy_ths`（若尚未迁入 `board_store` 的 `industry` 分类）

因此正确的目标是：**双轨收口、只拆概念旧链路，保留通用 `ext_data` 引擎不变。**

---

## 2. 当前接入现状与改造全景

```mermaid
flowchart LR
    subgraph BS["data/board_store/ (已就绪)"]
        IFIND["ifind (60日, concept=390 / featured=2 / index_sample=5)"]
        GX["gxquotes (concept=429)"]
        ALIAS["alias_map (324 候选)"]
    end

    subgraph DONE["✅ 已接入"]
        RPS["rps_rotation._load_concept_map_df"]
        ML["market_mainline"]
        SR["sector_rotation"]
        API["GET /api/boards/*"]
    end

    subgraph TODO["⏳ 待改造接入"]
        OV["market_overview_builder"]
        SM["sector_monitor"]
        UI["concept-analysis/Page.tsx"]
        MON["monitor / AlertToast / preferences.py"]
        HIST["按交易日读 date=* 历史分区"]
        SCHED["定时同步 + refresh_token 配置页对接"]
    end

    subgraph LEGACY["🧹 可清理的概念旧链路"]
        P1["ext_gn_ths 预设与播种逻辑"]
        P2["is_retired_concept 4处守卫"]
        P3["overview.py:48-185 死代码"]
        P4["ext_gn_gx 宽表导入过渡代码"]
    end

    BS --> RPS
    RPS --> ML
    RPS --> SR
    BS --> API
    BS -.->|"P1-P3 接入"| TODO
    TODO -.->|"切换完成后删除"| LEGACY
```

---

## 3. 分阶段接入方案

### 阶段 1：后端计算层全面切至 `BoardStore`

| 模块 | 文件与位置 | 当前依赖 | 改造方案 |
| --- | --- | --- | --- |
| 市场总览 / 情绪分主线维度 | `backend/app/services/market_overview_builder.py:160-310` | 扫 `ExtConfigStore`，调 `is_retired_concept` | `kind="concept"` 时优先读取 `BoardStore(data_dir).get_membership_df(provider=DEFAULT_BOARD_PROVIDER, category="concept", as_of_date=...)`（无数据时回退 `ExtConfigStore`）；`industry` 暂维持现有路径或同步迁入 `board_store` |
| 板块监控 | `backend/app/services/sector_monitor.py:172-240` | 扫 `ExtConfigStore`，调 `is_retired_concept` | 概念目标目录改为由 `BoardStore.list_boards(provider, category="concept")` + `BoardStore.get_board_members()` 构建，消除分号拆分与正则 |
| 历史时点对齐（启用 60 日分区） | `backend/app/services/market_mainline.py:148`、`rps_rotation.py:98-145` | 固定读取 `latest` | 为 `_load_concept_map_df` 增加可选 `as_of_date: date \| None = None`；`market_mainline` 回填或查询历史日时优先读 `date=YYYY-MM-DD/` 分区，缺失再显式记录并回退 `latest` |
| `provider` 可选切换 | `backend/app/api/rps.py`、`sector_rotation.py`、`boards.py` | 固定默认 `ifind` | 暴露可选 query 参数 `provider: str = DEFAULT_BOARD_PROVIDER`（仅允许 `ifind` / `gxquotes` 等已落盘源），缓存键带上 `provider`，禁止静默混源 |

### 阶段 2：前端页面与通知字段收口

| 模块 | 文件与位置 | 当前依赖 | 改造方案 |
| --- | --- | --- | --- |
| 概念分析页 | `frontend/src/custom/concept-analysis/Page.tsx:36, 276` | 硬编码 `PRESET_CONCEPT_ID = 'ext_gn_ths'`，调 `/api/ext-data/*` | 改为请求 `/api/boards/{provider}/catalog` 与 `/members`，顶部提供 `ifind` / `gxquotes` 数据源切换（默认 `ifind`） |
| 成分股与分时弹窗 | `frontend/src/components/DimensionMembersDialog*.tsx`、`backend/app/api/ext_data.py:786, 1022` | 调 `/api/ext-data/{id}/dimension-members` 正则匹配 | 概念维度改为调用 `/api/boards/{provider}/members`（零正则）；`dimension-intraday` 可继续复用成分股集合，或在 `/api/boards/{provider}/intraday` 封装薄路由 |
| 监控/通知/默认偏好 | `backend/app/services/preferences.py:189`、`frontend/src/components/AlertToast.tsx:110`、`frontend/src/custom/monitor/Page.tsx:151` | 默认 `"concept": "ext_gn_ths.所属概念"` | 方案 A（推荐）：通知与个股标签直查 `BoardStore.get_stock_boards()` 内存索引；方案 B（最小改动）：保留 `ext_columns` 接口契约但在出口支持 `board_store` 虚拟投影列 |

### 阶段 3：调度与运维收口

1. **iFinD 令牌对接**：对接另一分支的 `refresh_token` 配置页，向 `IfindClient(refresh_token_provider=...)` 注入回调，移除命令行临时环境变量依赖。
2. **定时增量更新**：盘后定时任务调用 `collect_ifind_concept_snapshot`（有 `instruments.parquet` 时用 `universe_mode="local"`，单日约 1.2 万 cells；否则 `"ifind"`，约 3.5 万 cells），中焯按需调用 `publish_gxquotes_from_items`。
3. **跨源对齐复核**：视需求为 `alias_map` 增加人工复核写接口（`PATCH /api/boards/aliases`），更新 `verify_status` 为 `manual_verified` / `rejected`。

---

## 4. 替换完成后可删除 / 须保留 / 待确认代码清单

### 4.1 可直接删除（现在就能删的死代码）

| 文件 / 位置 | 说明 | 风险 |
| --- | --- | --- |
| `backend/app/api/overview.py:48-185` | 平行的旧 `_dimension_field` / `_ext_files` / `_read_ext_rows` / `_dimension_values` / `_symbol_keys` / `_dimension_rank` 实现；`:351-363` 已全部委托给 `market_overview_builder.build_market_overview`，且此处缺少 `is_retired_concept` 守卫 | 低（确认无外部 import 后可立即删） |

### 4.2 阶段 1–2 切换完成后可删除（概念旧链路）

| 文件 / 位置 | 说明 | 前置条件 |
| --- | --- | --- |
| `backend/app/services/ext_data.py:1168-1172` | `is_retired_concept()` 整个函数 | 所有消费者已切到 `BoardStore` |
| `backend/app/api/ext_data.py:267-270` | `is_retired_concept` 409 拦截 | 同上 |
| `backend/app/services/ext_pull.py:559-562` | `is_retired_concept` 拉取拦截 | 同上 |
| `backend/app/services/market_overview_builder.py:186-189` | `is_retired_concept` 跳过拦截 | `market_overview_builder` 切到 `BoardStore` |
| `backend/app/services/sector_monitor.py:236-239` | `is_retired_concept` 跳过拦截 | `sector_monitor` 切到 `BoardStore` |
| `backend/app/services/ext_presets.py:54, 70-120, 179` | `ext_gn_ths` 概念预设定义、`_PRESET_IDS` 中的 `"ext_gn_ths"` 及对应 `fuyao` 种子 | 确认不再自动种入 `ext_gn_ths` |
| `backend/app/services/rps_rotation.py:149-151` | 跳过 `gxquotes.concept.members` 的旧特判 | 不再回退读取 `ext_gn_gx` |
| `backend/app/services/gxquotes_board_adapter.py:145-219` | `sync_gxquotes_from_ext_parquet` 及 `ORIGIN_API_EXT_IMPORT`（仅用于旧宽表一次性迁移） | 中焯采集直连 `publish_gxquotes_from_items` |
| `backend/app/services/preferences.py:189` | `"concept": "ext_gn_ths.所属概念"` 默认值 | 阶段 2 监控/通知接入 `BoardStore` |
| `frontend/src/custom/concept-analysis/Page.tsx:36, 276` | `PRESET_CONCEPT_ID = 'ext_gn_ths'` 及一键拉取预设逻辑 | 概念分析页接入 `/api/boards/*` |
| `frontend/src/components/AlertToast.tsx:110`、`frontend/src/custom/monitor/Page.tsx:151` | 硬编码 `'ext_gn_ths.所属概念'` 兜底 | 阶段 2 监控/通知接入 `BoardStore` |
| `backend/tests/test_gxquotes_concept.py:135-150` | 针对 `is_retired_concept` 与 `ext_gn_ths` 停用的旧断言 | 随 `is_retired_concept` 一并清理/替换 |
| `backend/tests/test_ext_presets_startup.py` | 涉及 `ext_gn_ths` 的测试用例（若保留 `ext_hy_ths` 则改为只测 `ext_hy_ths`） | 随 `ext_presets.py` 移除 `ext_gn_ths` |
| `frontend/src/custom/limit-ladder/Page.test.ts`、`frontend/src/extensions/runtimeSlots.test.tsx:83-84`、`frontend/src/components/DimensionMembersDialog.tsx:9` | 测试用例和注释中的 `ext_gn_ths` / `ext_gn_gx` 示例字符串 | 替换为通用自定义表名示例 |

> **历史注释顺手更新**：`backend/app/services/market_mainline.py:8` 注释仍写着「概念成分来自 ext_gn_ths 快照」，阶段 1 改造时一并更新。

### 4.3 必须保留（通用平台能力，不要误删）

| 模块 | 保留原因 |
| --- | --- |
| `backend/app/services/ext_data.py`（除 `is_retired_concept`） | 通用扩展表存储、schema 归一化、`normalize_symbol` / `build_code_lookup`（`board_store` 也在复用） |
| `backend/app/api/ext_data.py`（除 `is_retired_concept` 守卫） | 用户导入、公告/资讯、竞价扫描、自定义扩展页通用 API |
| `backend/app/services/ext_pull.py`（除 `is_retired_concept` 守卫） | `PullScheduler` 与扩展采集器调度底座 |
| `backend/app/factors/ext_factors.py` | 扩展因子引擎 |
| `backend/app/backtest/entry_inputs.py` | 回测扩展表输入 |
| `backend/app/api/screener.py`、`watchlist.py` 的 `_load_ext_value_maps` | 通用扩展列投影（非概念专属） |
| `backend/app/custom/market_news`、`auction_scan`、`assistant/tools.py` | 公告资讯、竞价扫描、AI 查表工具 |
| `extensions/gxquotes-concept/backend/service.py` | 中焯 `10007` 目录、`10005` 成分与 `10002` 指数 K 线透传仍被 `gxquotes_board_adapter` 与中焯概念页复用 |

### 4.4 待决策后再定是否删除

| 模块 | 说明 | 决策建议 |
| --- | --- | --- |
| `backend/app/services/ext_presets.py` 中的 `ext_hy_ths`（行业预设） | 目前 `board_store` 尚未同步 `industry` 分类 | 若计划把 `ifind` 行业（`081001109001`）或中焯行业（`subtype=0`）也迁入 `board_store`，完成后可连同 `ext_presets.py` 整文件退场；否则先保留 `ext_hy_ths` |
| `backend/app/services/ext_fanout.py` | 通用「目录 → 明细」两级拉取引擎 | 只要 `ext_hy_ths` 或用户自定义 `fanout` 数据源还在用就保留；确认无任何预设/文档引用后再删 |
| `extensions/gxquotes-concept/backend/service.py` 中的 `GXQuotesConceptMembersCollector` 与 `ext_gn_gx` 宽表落盘 | 过渡期双轨兼容 | 当 `BoardStore` 接管所有消费方且 `gxquotes` 同步直调 `publish_gxquotes_from_items` 后，可停写 `ext_gn_gx/part.parquet`（保留指数 K 线透传路由） |
| `backend/app/api/ext_data.py` 的 `dimension-members` / `dimension-intraday` | 仍用于**行业**或用户自定义扩展表维度下钻 | **保留端点本身**，但概念页不再调用它们 |

---

## 5. 迁移与删除验收原则

1. **先切读、再停写、最后删代码**：每个消费者切到 `BoardStore` 并通过对照验证后，才移除对应的旧代码与测试。
2. **禁止静默混源**：切换 `provider` 必须显式传参，默认 `ifind`；`index_sample`（`883300.TI`–`883304.TI`）与 `featured` 默认排除出题材轮动/主线。
3. **保护用户既有数据**：移除 `ext_gn_ths` 播种逻辑时，不自动删除用户磁盘上已存在的 `data/ext_data/ext_gn_ths/` 或 `ext_gn_gx/` 旧目录，只停止新建与消费。
4. **验证命令**：每阶段完成后运行 `board_store` 相关 4 个单测 + `rps_rotation` / `market_mainline` / `sector_rotation` / `sector_monitor` / `gxquotes_concept` / `ext_presets_startup` 回归测试，以及前端 `concept-analysis` / `monitor` / `limit-ladder` 构建与测试。
