# 多源板块-股票统一存储（board_store）

本文说明多源概念/板块存储层（`data/board_store/`）、同花顺 iFinD 采集器、中焯（GXQuotes）适配器、`/api/boards` 只读查询 API 以及 `rps_rotation` 回退链路的整体架构、表契约、关键设计决策与故障门禁。

相邻文档：[行情数据架构与 gxquotes 接入](market-data-architecture.md) · [关联与聚合分析处理流程](market-data-analysis-flow.md) · [GXQuotes 概念数据交付记录](../validation/gxquotes-concept-data.md)。

## 1. 整体架构

`board_store` 将不同数据源的概念/板块目录与成分关系按 `provider` 物理隔离存储，通过统一的三表 Parquet 契约和内存不可变 `BoardIndex` 快照提供零正则、`O(1)` 双向查询。查询时显式指定 `provider`（默认 `ifind`），禁止静默混源。`fuyao` 明确不在本模块接入范围内。

```mermaid
flowchart LR
    IFind["iFinD Data API (data_pool / basic_data_service / get_trade_dates)"] --> IFindClient["IFindClient (限流 / 退避重试 / 单次令牌刷新)"]
    IFindClient --> IFindCollector["ifind_board_collector (.TI 概念 + L1/L2/L3 行业树)"]
    GXRaw["GXQuotes 10005 接口结果 或 ext_gn_gx/part.parquet"] --> GXAdapter["gxquotes_board_adapter"]
    Excluded["fuyao (明确排除, 不接入)"] -.->|"不接入"| Store

    IFindCollector -->|"atomic_write + 门禁"| Store[("data/board_store/ (按 provider 物理隔离)")]
    GXAdapter -->|"atomic_write + 门禁"| Store

    Store --> Index["BoardStore 不可变 BoardIndex (mtime_ns, size 签名失效)"]
    Index --> Api["GET /api/boards/* (只读查询 API)"]
    Index --> Rps["rps_rotation._load_concept_map_df (默认 ifind / concept)"]
    ExtFallback[("data/ext_data/ (旧扩展快照)")] -.->|"board_store 为空时回退"| Rps
```

目录布局（位于 `data/board_store/`，`BOARD_STORE_DIRNAME = "board_store"`）：

```text
data/board_store/
├── catalog/
│   └── provider=<p>/
│       ├── latest/part.parquet
│       └── date=<YYYY-MM-DD>/part.parquet
├── membership/
│   └── provider=<p>/
│       ├── latest/part.parquet
│       └── date=<YYYY-MM-DD>/part.parquet
├── alias_map/
│   └── part.parquet
└── meta/
    └── <p>.sync_state.json
```

路径段校验：

- `provider` 必须匹配 `^[a-z0-9][a-z0-9_-]{0,47}$`（防路径穿越），非法值抛出 `BoardStoreError`。
- 历史日期分区目录必须匹配 `^date=(\d{4}-\d{2}-\d{2})$` 且包含 `part.parquet`。
- `board_id` 统一格式为 `provider:category:raw_code`（例如 `ifind:concept:885728.TI`、`gxquotes:concept:993583`）。
- 允许的 `category`（`ALLOWED_CATEGORIES`）：`concept`、`index_sample`、`concept_tag`、`industry`、`region`、`style`、`theme`、`featured`。

### 1.1 双源官方分类字典（2026-12-22 实测，严禁按代码前缀猜分类）

实测证明两家数据源均存在**同一代码前缀跨多个分类**的情况，因此必须统一依据官方目录节点分类并写入 `board_catalog.source_block_id`。以下为已核验的完整节点清单，后续开发无需重复探测接口。

#### 同花顺 iFinD 官方指数节点（`data_pool` `reportname="p03291"`）

调用路径：`POST /api/v1/data_pool`，`functionpara={"date":"YYYYMMDD","blockname":"<节点ID>","iv_type":"allcontract"}`，`outputpara="p03291_f001,p03291_f002,p03291_f003"`。

| 官方节点 ID | 官方分类名称（`get_blocks market=指数`） | 2026-12-21 数量 | 代码前缀 | 样本 | `board_store` 映射 |
| --- | --- | --- | --- | --- | --- |
| `081001109001` | 同花顺行业指数 | `1,594` | `700 / 703 / 861 / 871 / 881 / 884` | `700301.TI 能源(A股)`、`700302.TI 材料(A股)` | `industry`（辅助节点） |
| `081001109002` | 同花顺概念指数（全市场含港/美） | `872` | `865 / 875 / 883 / 885 / 886` | `865001.TI 水利[US]`、`883300.TI 沪深300样本股` | 不直接拉取（用 `008` 限定 A 股） |
| `081001109003` | 同花顺地域指数 | `33` | `882` | `882001.TI 安徽`、`882002.TI 北京` | `region`（辅助节点） |
| `081001109004` | 同花顺特色指数 | `108` | `873 / 883 / 991` | `883400.TI 昨日ST首板股表现`、`883436.TI 周期`、`883443.TI 同花顺算力主题精选` | `featured`（辅助节点） |
| `081001109005` | 同花顺宽基/规模指数 | `77` | `700 / 703` | `700001.TI 同花顺全A(加权)`、`700004.TI 同花顺主板` | 未接入（规模指数） |
| `081001109006` | 同花顺主题指数 | `250` | `700 / 703` | `700051.TI 同花顺金仓30`、`700052.TI 同花顺金仓50` | `theme`（辅助节点） |
| `081001109007` | 同花顺风格指数 | `26` | `700` | `700030.TI 同花顺小盘`、`700032.TI 同花顺低估值` | `style`（辅助节点） |
| `081001109008` | **同花顺 A 股概念指数（主目录）** | **`395`** | **`883 / 885 / 886`** | `885728.TI 人工智能`、`886072.TI 高股息精选` | **`concept`（主目录）** |
| `081001109009` | 同花顺港股概念指数 | `227` | `875` | `875001.TI 医疗器械[HK]` | 不接入（港股） |
| `081001109010` | 同花顺美股概念指数 | `250` | `865` | `865001.TI 水利[US]` | 不接入（美股） |
| `081001109011` | 同花顺 ESG 领先指数 | `44` | `700` | `700201.TI 同花顺A50 ESG领先` | 未接入（ESG） |

**iFinD 已知边界与踩坑备忘：**

- **`ths_index_category_index`（指数类别）无细分能力**：实测对行业/概念/地域/风格/主题/特色 13 个样本全部统一返回 `["股票指数"]`，不能用来区分细类。
- **前缀混用实锤**：`700*` 同时跨行业、宽基、主题、风格、ESG 五类；`883*` 同时跨 `081001109008`（概念样本股）与 `081001109004`（特色指数）。
- **`INDEX_SAMPLE_WHITELIST` 显式白名单**（均在 `081001109008` 内，`source_block_id="081001109008"`，标为 `index_sample`）：`883300.TI` 沪深300样本股、`883301.TI` 上证50样本股、`883302.TI` 上证180成份股、`883303.TI` 上证380成份股、`883304.TI` 中证500成份股。
- **典型目录外 `THS_BD` 返回代码**：
  - `883436.TI`（周期）、`883443.TI`（同花顺算力主题精选）→ 官方归属 **`081001109004`（`featured`）**，不再误标 `index_sample`。
  - `886109.TI`（2026一季报预增）→ 历史已切出、当前未命中任何官方节点，保留为 `concept` 且 `source_block_id=null` 以便审计。
- **其他节点区分**：`001042_XXXXXX` 是 A 股成分板块 ID（仅在 `data_pool` 查个股成分时使用，且历史日期存在未来信息泄露）；`081001109*` 是指数目录节点（查指数代码清单使用），二者用途不同、不可混用。

#### 中焯（GXQuotes）官方板块分类（`Action=10007, market=44`）

详见 [GXQuotes 板块目录接口](../development/gxquotes/board-catalog.md)。2026-12-22 实测 `subtype=0..7`：

| `subtype` | `board_store` 映射 | 2026-12-22 数量 | 代码前缀 | 样本 | 接入状态 |
| --- | --- | --- | --- | --- | --- |
| `0` | `industry`（行业板块） | `86` | `991` | `991002 工程咨询服务`、`991003 电力` | **已接入（`source_block_id="subtype=0"`，扁平行业 `level=null`）** |
| `1` | **`concept`（概念板块）** | **`429`** | **`993 / 994`** | `993075 次新股`、`993091 上海自贸`、`994714 自由贸易港` | **已接入（`source_block_id="subtype=1"`）** |
| `2` | `region`（地域板块） | `31` | `992` | `992000 安徽`、`992001 北京` | 待按需接入 |
| `3` | `style`（风格板块） | `67` | **`993 / 994 / 995`** | `993070 AH股`、`993072 ST股`、`993124 深成500`、`993751 百元股`、`993752 融资融券` | 已接入实时风格展示，未写入 `board_store` 成分或历史分区 |
| `4` | 未定义（新三板分层） | `2` | `996` | `996001 基础层`、`996002 创新层` | 仅调研记录，未接入 |
| `5`–`7` | 无效 | — | — | 返回 `ErrorNo=-2300` | — |

**中焯已知边界：**

- 实测 `subtype=0..4` 之间 **代码 100% 互斥（零重合）**。
- **`993*` 与 `994*` 前缀同时跨 `concept`（`subtype=1`）和 `style`（`subtype=3`）**，同样禁止靠代码前缀猜分类。

#### 双源分类对齐与口径差异速查

| 标准 `category` | iFinD 官方节点 | 中焯 `subtype` | 跨源使用注意事项 |
| --- | --- | --- | --- |
| `concept` | `081001109008` | `subtype=1` | `融资融券`/`深股通`/`沪股通`/`沪深300样本股` 在 iFinD 属概念节点，中焯把 `融资融券`/`深成500`/`ST股` 放在 `subtype=3` 风格 |
| `index_sample` | `INDEX_SAMPLE_WHITELIST` | 无单独对应 | 仅 iFinD 显式白名单 5 项，默认排除出题材轮动/主线 |
| `industry` | `081001109001` | `subtype=0` | iFinD 含多级/全市场，中焯为扁平 86 行业 |
| `region` | `081001109003` | `subtype=2` | 两源地域板块语义最接近 |
| `style` | `081001109007` | `subtype=3` | 语义差异较大：iFinD 为大小盘/估值因子风格；中焯含 AH/ST/融资融券/百元股等特征池 |
| `theme` | `081001109006` | 无单独对应 | 仅 iFinD 存在 |
| `featured` | `081001109004` | 无单独对应 | 仅 iFinD 存在 |

## 2. 已确认的 6 项核心决策

| # | 决策 | 实现落地 |
| --- | --- | --- |
| 1 | 默认主源为 `ifind` | `DEFAULT_BOARD_PROVIDER = "ifind"`；`/api/boards/providers` 标记 `is_default`；`rps_rotation` 优先读取 `ifind` 的 `concept` 分区。 |
| 2 | 官方节点分类 + 白名单 `index_sample` | 废除 `883*` 前缀猜测；`classify_ifind_code` 依据官方 `081001109*` 节点判定并记录 `source_block_id`，仅 `INDEX_SAMPLE_WHITELIST`（`883300.TI`–`883304.TI`）标为 `index_sample`，默认 `concept` 查询与 `rps_rotation` 自动排除。 |
| 3 | 仅采集 `.TI` 概念指数 | 正则严格校验 `^\d{6}\.TI$`，**不采集** `ths_the_concept_stock` 纯文本泛概念标签。 |
| 4 | 60 个交易日 `THS_BD` 幂等回补 | `DEFAULT_BACKFILL_DAYS = 60`；通过 `get_trade_dates` 解析最近 N 个交易日，`skip_existing=True` 跳过已有分区，单日失败记录并继续。 |
| 5 | 可注入 `refresh_token_provider` + 环境变量 | `IfindClient` 优先读取显式 `access_token`/`refresh_token` 或 `refresh_token_provider` 回调（便于后续接入独立配置页），未提供时回退环境变量。 |
| 6 | `alias_map` 只生成待复核候选 | `build_alias_candidates` 输出同名（`auto_name_match`）和高重合（`auto_overlap`，默认 `min_jaccard=0.35`）候选，绝不自动合并成分；持久化时保留 `manual_verified`、`rejected` 及非目标记录。 |

### 2.1 为何不使用 `data_pool(001042_XXXXXX, hist_date)`

- **历史未来信息泄露**：向 `data_pool` 传内部板块 ID（`001042_XXXXXX`）和历史日期时，存在使用未来成分股集合回填历史的风险。
- **内部 ID 维护成本高**：需要额外维护 395 个内部板块 ID 映射，无法与 `.TI` 概念指数直接对齐。
- **替代方案**：采用 `data_pool(reportname="p03291", blockname="081001109008")` 拉取当日 `.TI` 概念目录，再用 `basic_data_service`（`THS_BD`）批量查询 `ths_the_ths_concept_index_code_stock` 与 `ths_the_ths_concept_index_stock`，按日仅耗约 12k cells，且天然按 `date_iso` 请求「股票 → 概念指数」。

### 2.2 为何独立于 `data/ext_data/`

- `backend/app/services/ext_data.py` 中的 `rows_to_parquet()` 仅透传 `replace_partition`，**未接受也未传递 `replace_snapshot=True`** 给 `write_ext_parquet()`，不适合承担「完整快照原子替换 + 数量骤降门禁」语义。
- `board_store` 需要三表规范化模型（目录、成分边、跨源映射）、按 `provider` 物理隔离、历史日期分区（`date=YYYY-MM-DD`）、基于 `(mtime_ns, size)` 的不可变双索引内存缓存，以及 `ext_data` 无法表达的 `index_sample` / `is_pit` / `alias_map` 语义。
- 过渡期内 `gxquotes_board_adapter.sync_gxquotes_from_ext_parquet` 可从现有 `data/ext_data/ext_gn_gx/part.parquet` 无损导入，两套存储并行互不干扰。

## 3. 三表数据模型与 Schema

```mermaid
erDiagram
    board_catalog ||--o{ board_membership : "contains"
    board_catalog ||--o{ board_alias_map : "src_board_id"
    board_catalog ||--o{ board_alias_map : "dst_board_id"

    board_catalog {
        string board_id PK "provider:category:raw_code"
        string provider "数据源标识"
        string category "concept / index_sample 等"
        string raw_code "源原始板块代码"
        string name "板块名称"
        string display_name "展示名 可空"
        string parent_id "父节点ID 可空"
        int level "行业层级 1/2/3 可空"
        string source_block_id "官方分类节点ID 可空"
        int member_count "发布时由边表回填"
        boolean is_active "是否有效"
        date as_of_date "快照日期"
        string observed_at "ISO 时间戳"
    }

    board_membership {
        string board_id FK "关联 board_catalog"
        string provider "数据源标识"
        string category "板块分类"
        string symbol "标准股票代码 大写"
        string stock_name "股票名称 可空"
        string board_name "冗余板块名称 便于批 join"
        string origin_api "采集来源 API"
        date as_of_date "快照日期"
        string observed_at "ISO 时间戳"
        boolean is_pit "是否为时点快照"
    }

    board_alias_map {
        string src_board_id FK "源端 board_id"
        string dst_board_id FK "目标端 board_id"
        string mapping_scope "cross_provider / internal_id / tag_to_index"
        string relation "exact / subset / superset / equivalent / disjoint"
        string verify_status "manual_verified / auto_name_match / auto_overlap / rejected"
        float overlap_jaccard "成分股 Jaccard 重合度"
        string note "备注说明"
        string updated_at "ISO 时间戳"
    }
```

### 3.1 `board_catalog`（`CATALOG_SCHEMA`）

| 列名 | Polars 类型 | 说明 |
| --- | --- | --- |
| `board_id` | `pl.Utf8` | 主键，`provider:category:raw_code` |
| `provider` | `pl.Utf8` | 数据源标识（如 `ifind`、`gxquotes`） |
| `category` | `pl.Utf8` | 所属 `ALLOWED_CATEGORIES` |
| `raw_code` | `pl.Utf8` | 原始板块代码（如 `885728.TI`、`993583`） |
| `name` | `pl.Utf8` | 板块名称 |
| `display_name` | `pl.Utf8` | 展示名称（可空） |
| `parent_id` | `pl.Utf8` | 父级板块 ID（可空） |
| `level` | `pl.Int8` | 行业树层级（`1`/`2`/`3`，概念及扁平行业为 `null`） |
| `source_block_id` | `pl.Utf8` | 官方分类节点标识（iFinD 为 `081001109xxx`；中焯为 `subtype=1` 等；未命中官方节点时为 `null`） |
| `member_count` | `pl.Int32` | 发布时根据去重后 `board_membership` 实际行数回填 |
| `is_active` | `pl.Boolean` | 是否启用 |
| `as_of_date` | `pl.Date` | 快照日期 |
| `observed_at` | `pl.Utf8` | 观测时间（北京时间 ISO 字符串，去微秒） |

发布前按 `board_id` 去重（`keep="last"`），并按 `["category", "raw_code"]` 稳定排序。

### 3.2 `board_membership`（`MEMBERSHIP_SCHEMA`）

| 列名 | Polars 类型 | 说明 |
| --- | --- | --- |
| `board_id` | `pl.Utf8` | 所属板块 ID |
| `provider` | `pl.Utf8` | 数据源标识 |
| `category` | `pl.Utf8` | 板块分类 |
| `symbol` | `pl.Utf8` | 标准化股票代码（查询与索引时统一转大写） |
| `stock_name` | `pl.Utf8` | 股票简称（可空） |
| `board_name` | `pl.Utf8` | 冗余板块名称（方便 `rps_rotation` 直接 `select` 无需二次 join） |
| `origin_api` | `pl.Utf8` | 来源标记（`ths_bd_concept_index` / `gxquotes_10005` / `gxquotes_ext_gn_gx_import`） |
| `as_of_date` | `pl.Date` | 快照日期 |
| `observed_at` | `pl.Utf8` | 观测时间（北京时间 ISO 字符串） |
| `is_pit` | `pl.Boolean` | 是否时点快照 |

发布前按 `["board_id", "symbol"]` 去重（`keep="last"`），并按 `["category", "board_id", "symbol"]` 稳定排序以利于 Parquet 行组裁剪。

### 3.3 `board_alias_map`（`ALIAS_MAP_SCHEMA`）

| 列名 | Polars 类型 | 说明 |
| --- | --- | --- |
| `src_board_id` | `pl.Utf8` | 源端 `board_id` |
| `dst_board_id` | `pl.Utf8` | 目标端 `board_id` |
| `mapping_scope` | `pl.Utf8` | 映射作用域（`cross_provider` / `internal_id` / `tag_to_index`） |
| `relation` | `pl.Utf8` | 集合关系（`exact` / `subset` / `superset` / `equivalent` / `disjoint`） |
| `verify_status` | `pl.Utf8` | 核验状态（`manual_verified` / `auto_name_match` / `auto_overlap` / `rejected`） |
| `overlap_jaccard` | `pl.Float32` | 成分股交并比（保留 4 位小数） |
| `note` | `pl.Utf8` | 自动生成说明或人工备注 |
| `updated_at` | `pl.Utf8` | 更新时间（北京时间 ISO 字符串） |

保存时按 `["src_board_id", "dst_board_id", "mapping_scope"]` 去重（`keep="last"`），并按 `["mapping_scope", "src_board_id", "dst_board_id"]` 排序。

`build_alias_candidates` 名称归一化规则：去空白及 `-_（）()·、/` 等分隔符，若末尾是 `概念`、`板块`、`指数` 且去掉后非空则剥离后缀；对规范化同名板无论 Jaccard 是否达标都生成 `auto_name_match`，对非同名且 `jaccard >= min_jaccard`（默认 `0.35`）生成 `auto_overlap`。重新生成时保留非本 `(provider_a, provider_b, category)` 的所有记录，以及该组合内 `verify_status` 为 `manual_verified` 或 `rejected` 的已确认/已驳回记录。

## 4. iFinD 客户端与采集/回补流程

### 4.1 唯一授权与客户端（复用 `app.plugins.ifind`）

iFinD 的 token 接入授权全仓**唯一收口**于 `app.plugins.ifind.credentials.get_refresh_token()`，由官方 `app.plugins.ifind.client.IFindClient` 统一发请求（不依赖 `ifind-data-api` 技能目录脚本，也不再使用已废除的 `IFIND_API_REFRESH_TOKEN` / `services/ifind_client.py`）：

- **配置方式（二选一）**：
  1. 推荐：在 TSP 设置页「数据源 → iFinD」填写 `refresh_token`（持久化于 `secrets_store["ifind_api_key"]`）。
  2. 环境变量：`export IFIND_API_KEY="<IFIND_API_KEY>"`。
- **内置安全与并发保护**（由 `IFindClient` 提供）：
  - 线程级屏蔽 `httpx`/`httpcore` wire-debug 日志，防止请求头中的 token 写入日志。
  - `trust_env=False`、`follow_redirects=False`，防止代理或重定向泄漏凭证。
  - 每次读取凭证自动感知设置页 token 轮换；`Future` 共享单次并发刷新代数（错误码 `-1302`）。
- **采集层节流与重试**（`ifind_board_collector._request_with_retry`）：
  - 请求间隔 `_MIN_INTERVAL_S = 0.12`（安全低于试用版单函数 10 QPS），最多重试 `_MAX_RETRIES = 3` 次；仅对 `timeout` / `network` / HTTP `429` / `>= 500` 做指数退避。

### 4.2 采集与 60 交易日回补时序

```mermaid
sequenceDiagram
    participant Caller as 调用方 / 回补任务
    participant Col as ifind_board_collector
    participant Cli as IFindClient
    participant API as iFinD QuantAPI
    participant Store as BoardStore
    participant FS as data/board_store/

    Caller->>Col: backfill_ifind_concepts(trading_days=60, skip_existing=True)
    Col->>Cli: get_trade_dates(start, end, marketcode="212001")
    Cli->>API: POST /get_trade_dates
    API-->>Cli: 交易日列表 (升序取最后 N 天)

    loop 每个待回补交易日 d (跳过已存在分区)
        Col->>Cli: data_pool(p03291, 081001109008, d)
        Cli->>API: POST /data_pool (带 access_token)
        opt 首次 401 或鉴权错误码 (最多 1 次)
            Cli->>API: POST /get_access_token (refresh_token)
            API-->>Cli: 新 access_token (锁内更新)
            Cli->>API: 重试 POST /data_pool
        end
        API-->>Col: 原始概念目录响应
        Col->>Col: 校验非空, len(codes)==len(names), ^\d{6}\.TI$
        Col->>Col: load_stock_universe (local instruments.parquet 或 ifind 001005010)

        loop 每批 batch_size=200 只股票 (上限 1000)
            Col->>Cli: basic_data_service(batch, ths_the_ths_concept_index_code/name_stock)
            API-->>Col: 批次响应
            Col->>Col: 严格校验 len(codes)==len(names) 与 ^\d{6}\.TI$
            Note over Col: 任一批次失败或校验错误立即抛出 IfindCollectorError 并保留旧快照
        end

        Col->>Store: publish_provider_snapshot(ifind, cat_df, mem_df, d)
        Store->>Store: provider 隔离检查 / 去重 / 回填 member_count
        opt update_latest=True 且 enforce_regression_guard=True
            Store->>Store: 门禁 (cat >= prev*0.80, stocks >= prev*0.85)
        end
        Store->>FS: atomic_write_parquet (date 分区 / 可选 latest; 仅 update_latest 时写 sync_state.json)
        Store->>Store: invalidate("ifind")
    end
```

关键参数与门禁细节：

- **目录与股票池常量**：`CONCEPT_CATALOG_REPORT = "p03291"`、`CONCEPT_CATALOG_BLOCK = "081001109008"`、`ALL_A_UNIVERSE_BLOCK = "001005010"`、`CATALOG_OUTPUT_PARA = "p03291_f001,p03291_f002,p03291_f003,p03291_f004"`。
- **`universe_mode` 默认值差异**：单日采集 `collect_ifind_concept_snapshot` 默认 `"local"`（读取 `data/instruments/instruments.parquet` 中 `asset_type`/`type == "stock"`，不额外消耗 `data_vol`）；历史回补 `backfill_ifind_concepts` 默认 `"ifind"`（按历史交易日拉取当日全部 A 股 `001005010`）。
- **目录外代码兜底**：若 `THS_BD` 返回未出现在目录中的合规 `.TI` 代码，会记录 warning 并补充目录占位行（`catalog_rows.extend(extra_cat)`），不丢弃该成分边。
- **回归门禁**：`publish_provider_snapshot` 默认 `min_catalog_count=1`、`min_catalog_ratio=0.80`、`min_stock_ratio=0.85`、`enforce_regression_guard=True`。仅在 `enforce_regression_guard and update_latest` 时比对历史 `sync_state.json`；历史回补仅对窗口最新日且不早于已有 `latest` 时置 `should_update_latest=True`，避免更早日期天然股票数较少被误拦。

## 5. GXQuotes 适配器

`backend/app/services/gxquotes_board_adapter.py` 不侵入修改 `extensions/gxquotes-concept`，提供两种写入入口（`GXQUOTES_PROVIDER = "gxquotes"`、`GXQUOTES_CATEGORY = "concept"`）：

| 入口函数 | 来源 | `origin_api` | 核心校验 |
| --- | --- | --- | --- |
| `publish_gxquotes_from_items` | 直接传入概念目录列表与 `{plate_code: members}` | `gxquotes_10005`（可覆盖） | 拒绝空目录、无有效 `plate_code` 或 0 行成分；`is_pit = (target_date == cn_today())`；`update_latest=True` |
| `publish_gxquotes_industry_from_items` | 直接传入行业目录列表（`subtype=0`）与 `{plate_code: members}` | `gxquotes_10005`（可覆盖） | 写入 `category="industry"`、`level=null`（扁平行业），通过 `replace_categories={"industry"}` 与概念分区互不覆盖 |
| `sync_gxquotes_from_ext_parquet` | 读取 `data/ext_data/ext_gn_gx/part.parquet` | `gxquotes_ext_gn_gx_import` | 必填列 `symbol`、`所属中焯概念`、`概念代码`（可选 `股票简称`、`采集时间`）；按 `;` 拆分后若任一行名称与代码数量不等则整体拒绝导入 |

两个入口最终均通过 `BoardStore.publish_provider_snapshot` 原子发布并受回归门禁保护。

## 6. 读取路径、缓存失效与回退

```mermaid
flowchart TD
    Req["查询请求 (/api/boards 或 rps_rotation)"] --> CheckApi{"入口类型"}

    CheckApi -->|"API 双向查询"| Stat["读取 catalog / membership 文件签名 (mtime_ns, size)"]
    Stat --> LockCheck{"加锁检查内存缓存"}
    LockCheck -->|"as_of_date is None 且签名一致"| HitLatest["命中 _LATEST_CACHE 返回不可变 BoardIndex"]
    LockCheck -->|"历史日期且签名一致"| HitHist["命中 _HIST_CACHE (LRU, 上限 8) 并 move_to_end"]
    LockCheck -->|"未命中或签名变化"| Build["锁外读取 Parquet 构建新 BoardIndex"]
    Build --> StoreCache["加锁写入缓存 (历史超 8 条逐出最久未用)"]
    StoreCache --> Return["返回 O(1) 哈希索引结果"]

    CheckApi -->|"rps_rotation (kind=concept)"| MapTTL{"检查 _map_cache (TTL 600s + bs_sig)"}
    MapTTL -->|"命中"| ReturnMap["复用已缓存 (map_df, count)"]
    MapTTL -->|"未命中/过期"| ReadBS["调用 BoardStore.get_membership_df(provider=ifind, category=concept)"]
    ReadBS --> NonEmpty{"是否非空?"}
    NonEmpty -->|"是 (自动排除 883* index_sample)"| CacheBS["写入 _map_cache 并返回"]
    NonEmpty -->|"否 (未落盘/空)"| Fallback["平滑回退 ExtConfigStore (跳过 gxquotes.concept.members)"]
    Fallback --> CacheBS
```

并发与缓存特性：

- `BoardIndex` 为 `frozen=True` 的不可变快照，`by_board` 与 `by_symbol` 均存排序去重后的 `tuple[str, ...]`，避免读写线程撕裂。
- 磁盘 Parquet 读取放在 `_CACHE_LOCK` 锁外执行，避免阻塞并发命中缓存的请求。
- 发布完成后 `BoardStore.publish_provider_snapshot` 自动调用 `invalidate(prov)`，下次读取即使在同一时间戳精度内也会重新加载。
- `_HIST_CACHE` 使用 `OrderedDict` 实现 LRU，上限 `_HIST_CACHE_MAX = 8`。
- `rps_rotation._load_concept_map_df` 维护 600 秒缓存（`_map_cache` / `_map_ts` / `_map_bs_sig`），每次对 `kind="concept"` 校验 `BoardStore.get_snapshot_signature("ifind", None)`；`board_store` 发布新快照后立即刷新，不再等待 600s TTL 过期。`rps_rotation.invalidate_cache()` 清空 120 秒轮动矩阵结果缓存（`_cache` / `_cache_ts` / `_cache_days`）。

## 7. 只读查询 API（`/api/boards`）

路由注册于 `backend/app/main.py`（`app.include_router(boards.router)`），前缀 `/api/boards`，标签 `boards`。日期参数非法、`provider` 校验失败、`board_id` 格式错误或与路径 `provider` 不一致时均返回 HTTP `400`。

| 方法与路径 | 查询参数 | 返回字段摘要 |
| --- | --- | --- |
| `GET /api/boards/providers` | 无 | `default_provider`、`providers[]`（含 `provider`、`is_default`、`sync_state`、`dates`） |
| `GET /api/boards/aliases` | `board_id`、`mapping_scope`、`verify_status` | `total`、`rows[]` |
| `GET /api/boards/diff` | `board_id_a`（必填）、`board_id_b`（必填）、`date` | `board_id_a`、`board_id_b`、`count_a`、`count_b`、`common_count`、`only_a_count`、`only_b_count`、`jaccard`、`only_a`、`only_b`、`common` |
| `GET /api/boards/{provider}/catalog` | `category`（默认 `concept`，传 `all` 返回全部）、`date`、`level`（`1`/`2`/`3`，主要用于行业树）、`q`、`include_inactive`（默认 `false`） | `provider`、`category`、`date`、`total`、`rows[]` |
| `GET /api/boards/{provider}/membership` | `category`（默认 `concept`，传 `all` 返回全部）、`date`、`level`（`1`/`2`/`3`） | `provider`、`category`、`date`、`total_boards`、`total_edges`、`boards[]`（含 `board_id`、`raw_code`、`name`、`source_block_id`、`level`、`parent_id`、`member_count`、`symbols[]`） |
| `GET /api/boards/{provider}/members` | `board_id` 或 `raw_code`（二选一必填）、`category`（默认 `concept`）、`date` | `provider`、`board_id`、`date`、`total`、`symbols[]` |
| `GET /api/boards/{provider}/stocks/{symbol}` | `category`（默认 `concept`，传 `all` 返回全部）、`date` | `provider`、`symbol`、`category`、`date`、`total`、`boards[]` |

## 8. 人类与 AI 智能体规范清单（必读）

任何新功能、修复、采集脚本或分析模块涉及概念板块与成分股时，须遵循以下硬规则：

| 规则类别 | 必须做（DO） | 禁止做（DON'T） |
| --- | --- | --- |
| **真源与存储** | 使用 `data/board_store/` 三表规范化 Parquet，通过 `BoardStore` 读写；需要宽表展示时在查询出口临时聚合。 | 不再新增以分号拼接字符串存储概念关系的 `ext_data` 宽表作为真源；不绕过 `BoardStore.publish_provider_snapshot` 直接写 `part.parquet`。 |
| **数据源与隔离** | `board_id` 严格使用 `provider:category:raw_code`；查询显式传 `provider`（默认 `ifind`，辅源 `gxquotes`）。 | 不在查询/聚合链路中静默混源；不新增对 `fuyao` / `ext_gn_ths` 的依赖。 |
| **iFinD 采集口径** | 目录走 `data_pool(p03291, 081001109008)`，成分走 `THS_BD` 的 `ths_the_ths_concept_index_code_stock` + `ths_the_ths_concept_index_stock`；目录外代码按 `081001109*` 官方辅助节点分类，`INDEX_SAMPLE_WHITELIST` 标为 `index_sample`。 | 不按代码前缀猜分类；不采集 `ths_the_concept_stock` 纯文本泛概念标签；禁用 `data_pool(001042_XXXXXX, 历史日期)` 回补历史成分（存在未来信息泄露）。 |
| **跨源对齐** | 通过 `build_alias_candidates` 生成候选并保留 `manual_verified` / `rejected` 记录；需要对比时调用 `/api/boards/diff`。 | 严禁按同名自动合并不同源的成分股（实测反例：同为 `腾讯概念`，iFinD 含 298 只、中焯仅 35 只，Jaccard 仅 `0.0954`）。 |
| **并发与缓存** | 写入带 `_WRITE_LOCK` 与回归门禁；下游缓存校验 `BoardStore.get_snapshot_signature`（参照 `rps_rotation._map_bs_sig`）。 | 不在锁内做磁盘 Parquet 读取；不新增忽略文件签名变更的长 TTL 成分缓存。 |
| **凭证与安全** | 统一走设置页 `ifind_api_key` 或环境变量 `IFIND_API_KEY`（`app.plugins.ifind.credentials.get_refresh_token`）与 `IFindClient`；中焯走 `KLINE_API_BASE_URL`。 | 不新增第二套 iFinD token 环境变量或客户端；严禁将任何 token、网关地址、`.env` 或 `data/board_store/` 提交进 Git 或写入文档/日志。 |
| **代码变更验证** | 改完后至少运行下方第 9.3 节的 4 个单测与相关回归测试。 | 不跳过测试或仅凭静态阅读宣称完成。 |

## 9. 实测基线与常用运维命令

### 9.1 已验证基线（2026-12-22）

| 数据源 / 表 | 分区数 / `latest` | 板块数 | 成分关系边 | 覆盖股票 | 备注 |
| --- | --- | --- | --- | --- | --- |
| `ifind` | 60 日概念（`2026-09-21` ~ `2026-12-21`）+ 30 日行业（`2026-11-10` ~ `2026-12-21`，`latest=2026-12-21`） | 777（`concept=390`、`industry=380` [L1:31/L2:90/L3:259]、`featured=2`、`index_sample=5`） | 88,863（单日截面） | 5,583 / 5,583 | 概念 60 日回补零失败（`2,102,802` cells）+ 官方节点重标（`3,591` cells）+ 一/二/三级行业树 30 交易日回补零失败 |
| `gxquotes` | 2 日分区（`latest=2026-12-22`） | 515（`concept=429`、`industry=86`） | 51,917 | 5,667 | `10007` + `10005` 概念 `109.16s` + 行业 `20.66s`，零失败、零空板块 |
| `alias_map` | 单文件 | 502 条候选 | — | — | `concept=324` + `industry=178`（仅候选，不自动合并成分） |

> 2026-12-23 Windows 实机 CUA 验收（Run `51116315668`，安装包 `TSP-Setup-x64-0.4.4-3.exe`，`359d36f5`）：覆盖安装、`GET /health`、空态/有数据态 API 与边界校验（11 + 6 + 12 项）、概念/行业板块 UI 切换器（`iFinD` L1/L2/L3 与 `GXQuotes` 扁平禁用 L1/L3）及重启持久化（响应体 SHA-256 字节级一致）全部通过。注：无行情快照（`等待行情`）时 `leaderScore` 缺省回退 `0` 会显示占位分 `6`/`17`/`9`，属非阻断 UI 优化项。

以上全部落盘占用约 `18.86 MB`（`data/board_store/`，已被 `.gitignore` 忽略）。

> 说明：iFinD 回补日志中出现的 `883436.TI`（周期）与 `883443.TI`（同花顺算力主题精选）已按官方节点 `081001109004` 归入 `featured`；历史已切出的 `886109.TI`（2026一季报预增）未命中当前官方节点，保留在 `concept` 且 `source_block_id=null` 以便审计。出厂旧预设 `ext_gn_ths` / `ext_hy_ths`（`ext_presets.py`、`ifind.boards`、`is_retired_concept`）已全部退场清理。

### 9.2 常用同步命令（环境变量占位）

**iFinD 单日增量更新**（本地已有 `instruments.parquet` 时建议 `universe_mode="local"`，单日约 1.2 万 cells；否则用 `"ifind"`，约 3.5 万 cells）：

```bash
IFIND_API_KEY='<IFIND_API_KEY>' PYTHONPATH=backend \
python -c "
from app.config import settings
from app.plugins.ifind.client import IFindClient
from app.services.ifind_board_collector import collect_ifind_concept_snapshot
with IFindClient() as c:
    print(collect_ifind_concept_snapshot(c, settings.data_dir, batch_size=500, universe_mode='ifind'))
"
```

**iFinD 60 交易日幂等回补**（自动跳过已存在的日分区）：

```bash
IFIND_API_KEY='<IFIND_API_KEY>' PYTHONPATH=backend \
python -c "
from app.config import settings
from app.plugins.ifind.client import IFindClient
from app.services.ifind_board_collector import backfill_ifind_concepts
with IFindClient() as c:
    print(backfill_ifind_concepts(c, settings.data_dir, trading_days=60, batch_size=500, universe_mode='ifind', skip_existing=True))
"
```

**中焯（GXQuotes）同步与跨源候选生成**：

```bash
KLINE_API_BASE_URL='<GXQUOTES_GATEWAY_URL>' PYTHONPATH=backend:extensions/gxquotes-concept \
python -c "
from app.config import settings
from app.services.board_store import BoardStore
from app.services.gxquotes_board_adapter import publish_gxquotes_from_items
from backend.service import fetch_concept_catalog, fetch_concept_members
items = fetch_concept_catalog()['items']
members_by_plate = {it['plate_code']: fetch_concept_members(it['plate_code'])['members'] for it in items}
print(publish_gxquotes_from_items(settings.data_dir, items, members_by_plate))
print(len(BoardStore(settings.data_dir).build_alias_candidates('ifind', 'gxquotes', min_jaccard=0.35)))
"
```

### 9.3 变更必跑测试

```bash
PYTHONPATH=backend pytest -q \
  backend/tests/test_board_store.py \
  backend/tests/test_ifind_board_collector.py \
  backend/tests/test_gxquotes_board_adapter.py \
  backend/tests/test_boards_api.py \
  backend/tests/test_rps_rotation_map_cache.py \
  backend/tests/test_gxquotes_concept.py \
  backend/tests/test_sector_rotation.py \
  backend/tests/test_market_mainline.py
```

## 10. 源码与测试入口

- [board_store.py](../../backend/app/services/board_store.py)：三表 Schema、门禁发布、不可变索引缓存、别名候选与跨源对比。
- [client.py](../../backend/app/plugins/ifind/client.py) & [credentials.py](../../backend/app/plugins/ifind/credentials.py)：全仓唯一 iFinD HTTP 客户端与 `refresh_token` 授权入口（`IFIND_API_KEY` / `secrets_store["ifind_api_key"]`）。
- [ifind_board_collector.py](../../backend/app/services/ifind_board_collector.py)：`.TI` 概念与 L1/L2/L3 行业树目录/成分采集及幂等回补（`collect_ifind_concept_snapshot`、`backfill_ifind_concepts`、`collect_ifind_industry_snapshot`、`backfill_ifind_industries`）。
- [gxquotes_board_adapter.py](../../backend/app/services/gxquotes_board_adapter.py)：中焯概念/行业数据适配器（`publish_gxquotes_from_items`、`publish_gxquotes_industry_from_items`）与 `ext_gn_gx` 导入。
- [boards.py](../../backend/app/api/boards.py)：`/api/boards` 只读路由（含 `/membership` 与 `level` 层级过滤）。
- 前端页面：[concept-analysis/Page.tsx](../../frontend/src/custom/concept-analysis/Page.tsx) · [industry-analysis/Page.tsx](../../frontend/src/custom/industry-analysis/Page.tsx)（接入 `iFinD` / `中焯 GXQuotes` 切换与行业层级控制）。
- [rps_rotation.py](../../backend/app/services/rps_rotation.py)：默认读 `board_store` 并在为空时回退 `ext_data`。
- 单元测试：[test_board_store.py](../../backend/tests/test_board_store.py) · [test_ifind_board_collector.py](../../backend/tests/test_ifind_board_collector.py) · [test_gxquotes_board_adapter.py](../../backend/tests/test_gxquotes_board_adapter.py) · [test_boards_api.py](../../backend/tests/test_boards_api.py)。
