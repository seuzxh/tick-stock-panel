# AI 开发入口

修改、调试或审查本仓库前，必须完整阅读并遵循根目录的 [`CONTRIBUTING.md`](CONTRIBUTING.md)。其中定义了项目架构、数据契约、数据源插件化、缓存与性能要求、测试矩阵以及 PR 复审和合并标准。

涉及代码二次开发、前端插槽、后端可替换策略、扩展注册或上游升级兼容时，还必须阅读 [`docs/development/secondary-development.md`](docs/development/secondary-development.md)。该文档区分当前已实现能力与目标扩展契约；不得根据设计示例虚构尚不存在的 API。

同时遵守以下规则：

- 先理解调用链和现有测试，再进行修改。
- 保持实现简单、改动范围最小，不处理无关问题。
- 不覆盖工作区已有修改，不虚构测试或审查结果。
- 以实际验证结果作为完成标准。

## 按任务找现行契约

- 对接已部署的 TSP、选择 MCP 或调用 Open API，先读 [AI 接入指南](docs/development/ai-integration.md)。
- 编写可导入的配置、指标、资源或插件，先查 [文档导航](docs/README.md) 和 [统一导入](docs/product/extension-packages.md)，再读对应契约。
- 涉及概念板块、板块成分、跨源对齐或 iFinD/中焯板块同步，先读 [多源板块-股票统一存储规范](docs/architecture/multi-source-board-store.md)（真源为 `data/board_store/`，默认主源 `ifind`，不接 `fuyao`，禁止静默混源与同名自动合并；禁止按代码前缀猜分类，必须用官方分类节点 `081001109*` / `subtype` 并记录 `source_block_id`，`883300..883304` 显式白名单归 `index_sample`，仅采 `.TI` 概念指数，禁用 `data_pool(001042_XXXXXX, hist_date)` 回补历史）。
- 运行策略回测或引擎研究，先核对 [回测证据](docs/validation/backtest-evidence.md) 与 [引擎研究](docs/development/engine-platform/workbench-research-jobs.md)。配置、包版本和验收结果按目标部署实际返回值记录。
- 执行 Windows 安装包或 CUA 云桌面实机验收，先读 [Windows CUA 云桌面测试环境与基线数据规范](docs/validation/windows-cua-baseline.md) 并使用仓库内的 [`tsp-windows-cua`](.agents/skills/tsp-windows-cua/SKILL.md) 技能（遵守「一项目一包校验 SHA-256」、规范安装至 `D:\TSP` / `C:\TSP`、`scripts/cua_tsp_env.ps1` 管理 `C:\TSP_QA\baseline_data` 与 Junction 隔离 `DATA_DIR`、严禁公网上传行情/板块数据或凭据、结束必做清理/释放/关机二次确认 `vm_state: "stopped"`）。

## TSP 研发小组

按小组流程或指定小组角色执行任务时，主控先读取当前工作区的
`.agents/tsp-team.toml` 和[研发小组说明](docs/development/rd-team.md)，
按角色 ID 加载 `.codex/agents/<角色 ID>.toml` 中的职责。
派发时显式选择清单中的 Agent 和模型。仅在主模型额度耗尽或服务不可用时，
允许同一 Agent 使用该角色唯一的 Trae CN 备用模型。主控不降级。
无法按清单执行时说明原因，不静默继承其他模型或修改全局配置。

## 架构参考与评审

用户要求技术方案依据、架构 review 或上游兼容性评估时，使用仓库内的
[`tsp-architecture-reviewer`](.agents/skills/tsp-architecture-reviewer/SKILL.md) 技能。
需要独立评审上下文时，可调用同名项目 sub agent；宿主未提供该能力时直接读取技能执行。
它优先使用实际可用的 find-docs/code graph，并支持普通源码搜索降级。
配置与下载后用法见 [架构评审说明](docs/development/architecture-reviewer.md)。
