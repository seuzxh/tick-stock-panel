# 源码目录与行情模块导读

本组文档按 2026-12-04 的源码基线 `c5c493c1` 整理，面向行情源接入、运行维护和行情中台复用。路径均相对于含 `backend/`、`frontend/` 的仓库根目录；源码能力不等于当前部署已启用的能力。

## 阅读顺序

| 文档 | 解决的问题 |
| --- | --- |
| 本页 | 目录放什么，入口在哪里，模块如何连接 |
| [Data Providers](data-providers.md) | 行情契约、插件加载、逐能力选源、标准化边界 |
| [Services](services.md) | 实时、日线、分钟和聚合分析由谁调度，缓存如何更新 |
| [Tivelo Data](tivelo-data.md) | 独立引擎、兼容层、版本发布和研究快照如何工作 |
| [GXQuotes 使用与目录](../../operations/gxquotes-usage-and-layout.md) | 配置、迁移、选源、试拉、排障及插件内部职责 |

目录名需先对齐：用户所说的 `data_provider`、`service` 对应实际的 `backend/app/data_providers/`、`backend/app/services/`；`tivelo_data` 实现在 `packages/tivelo-data/src/tivelo_data/`，不在 `backend/app/` 下。`gxquoes` 在源码中拼写为 `gxquotes`。

## 根目录地图

这是职责地图，省略虚拟环境、缓存和生成文件；不是要求所有部署具有相同运行目录。

```text
仓库根目录/
├── backend/
│   ├── app/                  FastAPI 应用、业务编排与工作台仓库
│   ├── tests/                后端契约和功能测试
│   ├── scripts/              后端运维/开发脚本
│   └── pyproject.toml        Python 依赖与工具配置
├── frontend/
│   ├── src/pages/            页面级组合
│   ├── src/components/       共享交互组件
│   ├── src/lib/              API、查询键、共享查询等
│   ├── src/custom/           源码扩展入口
│   └── page-pack-template/   页面插件模板
├── packages/
│   ├── tivelo-contracts/     公共模型、请求、错误与制品契约
│   ├── tivelo-data/          数据引擎、快照、读器及工作台兼容实现
│   ├── tivelo-backtest/      独立回测实现
│   ├── tivelo-market-cn/     A 股市场规则
│   └── tivelo-extensions/    扩展运行与接口
├── examples/                 行情插件、Open API 等接入示例
│   └── gxquotes-data-source/ 旧宿主 ZIP 的清单与说明
├── extensions/
│   └── gxquotes-concept/     GXQuotes 概念数据相关扩展，区别于行情 Provider
├── mcp-server/               外部 AI 的 MCP 接入
├── docs/                     文档源文件及 Mermaid 图
├── scripts/                  构建、探测、数据检查和文档发布工具
├── packaging/                发行与打包资源
├── assets/、brand/            项目及品牌资源
├── screenshots/              文档截图
├── data/                     本地运行数据；实际位置由部署配置决定
├── mkdocs.yml                GitHub Pages 站点与导航配置
└── .github/workflows/        CI 与 Pages 部署工作流
```

`site/` 是 MkDocs 构建产物，应修改 `docs/` 而不是直接编辑生成 HTML。`gui-test-screenshots/` 等本地验证产物不属于核心行情调用链。运行数据、凭据和插件安装目录不要当源码提交。

## 后端分层与依赖

```mermaid
flowchart TB
  UI["frontend 页面与共享查询"] --> API["backend/app/api HTTP 与 SSE"]
  API --> S["services 业务编排"]
  J["jobs 后台调度"] --> S
  S --> P["data_providers 能力与标准契约"]
  P --> PL["内置 GXQuotes 或其他插件"]
  PL --> GW["供应商网关"]
  S --> R["market_repository 工作台数据仓库"]
  S --> I["indicators 指标计算"]
  R --> PQ["Parquet 历史分区"]
  R --> HOT["Polars 热数据帧"]
  R --> DB["DuckDB 查询视图"]
  S --> RE["engine_jobs 研究任务"]
  RE --> TD["packages/tivelo-data 独立数据引擎"]
```

图中的箭头表示调用或使用关系，不表示每次页面请求都访问供应商。大部分行情查询消费已同步的本地状态；按需补数由服务统一处理。

| 后端目录/文件 | 职责与定位 |
| --- | --- |
| `main.py` | 应用启动、共享对象与服务生命周期入口 |
| `api/` | 参数校验、HTTP/SSE 接口、结果映射 |
| `data_providers/`、`plugins/` | 标准行情契约、能力矩阵、源加载与插件实现 |
| `services/`、`jobs/` | 业务编排与后台任务；见专篇 |
| `market_repository.py` | 工作台数据仓库、DuckDB 视图和热缓存 |
| `indicators/`、`factors/` | 指标流水线、因子逻辑 |
| `strategy/`、`backtest/` | 策略运行、监控与工作台回测集成 |
| `custom/`、`extensions/` | 自定义能力与扩展机制 |
| `desktop_engines/` | 桌面引擎相关集成 |
| `config.py`、`market_time.py`、`enriched_generation.py` | 配置、统一市场时间及 enriched 发布代际 |

## 从需求找到代码

- 新增供应商字段：先读 [Provider 标准化边界](data-providers.md)，再改供应商适配器，不能从前端直接解析网关响应。
- 查实时值为何没更新：从 [Services 实时流程](services.md) 查路由、交易阶段、拉取结果、缓存发布及 SSE。
- 查 K 线缺口：查 `kline_sync.py`、`minute_refresh.py`、仓库分区与完整性状态。
- 复用历史数据做可复现研究：读 [Tivelo Data](tivelo-data.md)，明确快照、来源、复权和可知时间。
- 内置 GXQuotes 位于 `backend/app/plugins/gxquotes/`，按[使用说明](../../operations/gxquotes-usage-and-layout.md)配置网关，升级时预览迁移。

更细的字段、分区和视图见 [存储字典](../../research/market-data-research/storage.md)、[查询视图](../../research/market-data-research/views.md)。二次开发遵循 [贡献指南](../../../CONTRIBUTING.md) 与 [扩展开发指南](../../development/secondary-development.md)。
