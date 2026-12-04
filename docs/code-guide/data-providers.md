# Data Providers 行情入口与能力路由

`backend/app/data_providers/` 负责把供应商能力变成宿主可消费的标准数据接口。它回答“这个能力能否使用、应调用哪个源、返回的数据遵循什么契约”；轮询调度、指标计算和历史缓存更新由 [Services](services.md) 与仓库完成。源码基线：`c5c493c1`。

## 目录职责

| 源码 | 作用 |
| --- | --- |
| [`base.py`](../../backend/app/data_providers/base.py) | 兼容导入 `tivelo_data.legacy.base`，保持旧插件的类身份；定义实际位于独立包 |
| [`schemas.py`](../../backend/app/data_providers/schemas.py) | 宿主行情 schema 定义 |
| [`normalizer.py`](../../backend/app/data_providers/normalizer.py) | 标准化兼容入口；实际实现由 `tivelo_data.legacy` 提供 |
| [`minute_normalizer.py`](../../backend/app/data_providers/minute_normalizer.py) | 分钟列名、时间和类型收口；毫秒时间戳转换为北京墙钟 |
| [`minute_stream.py`](../../backend/app/data_providers/minute_stream.py) | 将分钟数据按帧消费，适配流式实现 |
| [`capabilities.py`](../../backend/app/data_providers/capabilities.py) | 能力注册表、候选源、当前源与 `usable` 门控 |
| [`registry.py`](../../backend/app/data_providers/registry.py) | 内置 Provider 注册，目前映射 TickFlow；不是所有外部插件的注册中心 |
| [`tickflow_provider.py`](../../backend/app/data_providers/tickflow_provider.py) | 内置 TickFlow 适配器 |
| [`custom/loader.py`](../../backend/app/data_providers/custom/loader.py) | YAML/插件发现、状态、Provider 获取及配置指纹 |
| `custom/config.py`、`mapper.py`、`provider.py` | HTTP 自定义源配置、字段映射与通用请求执行 |
| [`custom/managed.py`](../../backend/app/data_providers/custom/managed.py) | Provider 托管包装层 |
| [`custom/packages.py`](../../backend/app/data_providers/custom/packages.py) | 外部 ZIP 校验、安装及外部插件管理 |

## 三类入口如何汇合

```mermaid
flowchart LR
  BI["内置 TickFlow"] --> REG["registry / TickFlow 适配"]
  YAML["data_sources 下 YAML"] --> HTTP["GenericHTTPProvider 与 mapper"]
  ZIP["外部 ZIP 或内置插件清单"] --> LOAD["loader 与 packages"]
  HTTP --> CUSTOM["custom.get_provider"]
  LOAD --> CUSTOM
  PREF["每项能力的路由偏好"] --> MATRIX["capabilities 矩阵"]
  REG --> MATRIX
  CUSTOM --> MATRIX
  MATRIX --> S["业务服务检查 usable 并选源"]
  S --> GET["调用对应标准方法"]
  GET --> OUT["标准 DataFrame / 行情记录"]
  OUT --> REPO["宿主校验、计算与仓库存储"]
```

能力矩阵是路由和可用性的统一表达，并不替代各服务实际调用 Provider 的代码。`custom.get_provider(name)` 取得已加载的托管实例；不要误用只含内置源的 `registry.get_provider()` 来找 GXQuotes。

## 路由决策流程

```mermaid
flowchart TD
  A["服务需要某项能力"] --> B["读取该能力独立偏好"]
  B --> C["结合 datasets、就绪状态与内置源权限"]
  C --> D{"生效源 usable?"}
  D -->|否| E["报告不可用或按业务规则跳过"]
  D -->|是| F["取得对应 Provider"]
  F --> G["请求、分页和标准化"]
  G --> H{"结果满足能力契约?"}
  H -->|是| I["交给宿主同步或实时消费"]
  H -->|否| J["返回失败，避免发布错误结果"]
```

当前注册能力包括 `instruments`、`daily`、`adj_factor`、`realtime`、`minute`、`depth5`、`trade_detail`、`financial`、`full_minute`。它们独立选源，选了 GXQuotes 日 K 不会自动更换复权因子或财务来源。候选源表示可提供该能力；未就绪的源可列为 pending；`usable` 表示**当前选中的源**真的可用，不能仅凭插件已安装判断。

## 数据契约与边界

| 数据 | 交付与语义 |
| --- | --- |
| 标的目录 | 区分 stock、ETF、index 的代码名称与资产身份 |
| 日/分钟 K | 标准列式帧；原始价格与复权价格明确区分，分钟时间使用北京时间 naive datetime |
| 实时快照 | 标准记录集合；完整市场快照与按需补拉方法语义不同 |
| 五档 | 标准盘口；宿主五档数量用手，不能直接塞入股数 |
| L1 聚合明细 | `trade_detail` 独立能力；GXQuotes 明细量为股，不能套用五档数量单位 |
| 除权因子/财务 | 独立能力，来源和时间口径单独核对 |

供应商适配器负责字段、单位、代码和供应商分页；宿主还会执行标准契约校验。实时入口 `change_pct`、`turnover_rate` 为小数比率；enriched 的换手率存在百分数语义，不能跨层照搬。

GXQuotes `get_realtime()` 当前主动批量拉取全 A 股快照，不是网关向宿主持续推送增量 tick。若接入一个推送变化证券的源，应先维护完整状态再适配完整快照入口，或明确设计新的增量契约，不能直接将几只变化证券当作全市场。

## 接入与排障路径

1. 检查插件 manifest 的 datasets 和兼容版本。
2. 检查加载结果与 availability；失败时先解决环境和依赖。
3. 检查 `/api/settings/capability-matrix` 的当前 source 与 usable。
4. 对需要的能力试拉，核对资产、日期、价格基准、单位和覆盖。
5. 由宿主同步服务写仓库；不要让插件自行维护第二套行情缓存。

新增能力应同时更新注册表、偏好 getter、矩阵注入与契约测试。已有方法的插件实现参见 [插件开发](../plugin-development.md)，GXQuotes 操作参见 [安装与目录](../gxquotes/usage-and-layout.md)。
