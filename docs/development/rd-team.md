# TSP AI 研发小组

小组由主控、五个研发角色和独立架构评审组成。主控从当前工作区的
`.agents/tsp-team.toml` 读取 Agent 和模型，按 `roles` 下的角色 ID 查找
`.codex/agents/<角色 ID>.toml` 的 `developer_instructions`。权限与工具由宿主提供。

`.agents/tsp-team.toml` 和 `scripts/agy-trae` 由本地工作区提供。新检出仓库时先检查这些文件是否存在。缺少清单时报告无法按清单派发，缺少脚本时无法使用下述 agy 备用启动命令。

## 模型与备用渠道

| 角色 | Agent | 主模型 | 备用模型 |
| --- | --- | --- | --- |
| 主控 | `codex` | `codex/gpt-6.1-terra` | 无 |
| 产品经理 | `antigravity` | `gemini-4-neon-high` | `trae-cn/kimi-k3.1-pro-max` |
| 设计师 | `antigravity` | `gemini-4-neon-xhigh` | `trae-cn/Doubao-Seed-Evolving-max` |
| 前端工程师 | `claude` | `trae-cn/kimi-k3.1-pro-max` | `trae-cn/kimi-k3.1-pro-highspeed-max` |
| 后端开发兼架构师 | `codex` | `codex/gpt-6.1-sol` | `trae-cn/deepseek-V4-Pro` |
| 测试工程师 | `claude` | `trae-cn/deepseek-v4.1-flash` | `trae-cn/glm-5.3-flash-max` |
| 独立架构评审 | `antigravity` | `claude-opus-5-5-high` | `trae-cn/glm-5.4-max` |

配置以 TOML 为准。`coordinator` 指定主控，`effort` 只用于主模型，主控为 `xhigh`，后端为 `high`。
`codex/` 和 `trae-cn/` 是 Magpie 模型前缀。`antigravity` 是 Orca 中的 agy，`claude` 是 Claude Code。
仅主控和后端可使用 GPT。前端和测试的主备模型同属 Trae CN，若共享订阅总额度耗尽，切换模型也无法恢复服务。

### 主控派发流程

1. 开始任务前核对主控会话。清单由主控读取，Orca 和各 CLI 不会自动加载它或切换已启动的会话。若实际模型不符，报告差异。
2. 用 `agy models` 和 `agy usage` 核对原生模型和额度。对 Magpie 路由用 `magpie models codex`、`magpie models claude` 或 `magpie models agy` 检查完整 ID。模型出现在目录中只说明可选。
3. 按角色指定 `agent` 和 `primary_model`。主模型额度耗尽或服务持续不可用时，保留 Agent，只尝试一次 `fallback_model`。代码错误、测试失败不触发降级。主控不可用、备用也不可用或宿主无法指定目标渠道时，暂停对应任务并报告。
4. 中断时先保留进度与文件变更，确认原任务已停止，再按宿主的恢复规则续接。记录实际 Agent、模型、渠道和切换原因。下次新任务重新检查主模型。

agy 使用 Trae CN 时，需由本机 Magpie 网关提供模型。工作区脚本 `scripts/agy-trae` 通过会话参数注入配置。
例如，产品经理从原生 agy 切换到备用模型时，在仓库根目录执行以下命令，将 `CONVERSATION_ID` 替换为原会话 ID。

```bash
./scripts/agy-trae --list
./scripts/agy-trae --model trae-cn/kimi-k3.1-pro-max --resume CONVERSATION_ID
```

仅向原生 agy 传入 Trae CN 模型名无法完成网关配置。Orca Worker 需要能够使用该启动方式才能续接。
上述步骤由主控协调，仓库未安装自动检测额度或重试的后台服务。无需更改全局模型配置。

## 分工与交付

| 角色 | 标识 | 主要交付 |
| --- | --- | --- |
| 产品经理 | tsp-product-manager | 需求调研、产品形态、范围、优先级、用户流程、验收标准 |
| 设计师 | tsp-designer | UI/UX 设计、原型、组件状态、响应式与可访问性说明、设计验收 |
| 测试工程师 | tsp-qa-engineer | 接口与交互测试、Windows/Web/macOS 矩阵、缺陷与复测证据 |
| 前端工程师 | tsp-frontend-engineer | 现有技术栈梳理、前端实现、测试、构建与界面证据 |
| 后端开发兼架构师 | tsp-backend-engineer | 架构与接口、上游选型替换、存储、性能、兼容性与测试 |

主会话负责协调、拆分任务、文件所有权、依赖与整合；用户决定产品方向和重大业务取舍。
已有 `tsp-architecture-reviewer` 可作为独立技术复审角色，开发者自审不代替独立复审。

## 工作方式

1. 产品经理把想法整理成带编号的需求、待确认问题和验收标准，逐步明确最终形态。
2. 设计师给出流程和界面；后端评估数据与接口可行性；前端核对组件复用；测试提前补齐边界。
3. 协调者按当前授权确定实现范围及每个任务的文件所有权。接口字段、单位、空值、错误、分页、缓存和 SSE 先对齐。
4. 无依赖且文件不冲突的任务可并行。共享文件由明确的一名成员编辑，其他成员提交修改建议。
5. 前后端各自验证后联调，测试执行矩阵，设计师验收 UI/UX，产品经理对照需求验收。
6. 缺陷交回对应开发修复，测试复测。按 CONTRIBUTING.md 给出交付结论、证据和剩余风险。

不得把设计草案当作现有 API，不绕过 provider、仓库、统一 API 或缓存契约。
提交、推送、合并、数据库迁移及批量覆盖按当前会话授权执行。
每次交接包含：需求编号、输入材料与版本、负责文件、完成条件、实际验证、待办和阻塞。
没有产品开发任务时无需启动所有成员或长期占用运行资源。

## 测试与验收底线

接口覆盖成功、空数据、错误、字段单位、能力缺失及适用的权限边界。
交互覆盖加载、空、错、禁用、无权限、切换、弹窗重置和实时刷新。
Windows、macOS 与 Web 分别列出环境、版本、应用形态、测试结果及证据。
未获得目标系统或安装包时写“未验证”并列出补测步骤，不能声称跨平台已通过。
性能主张需同环境同数据规模的前后测量；金融计算须验证复权、单位、交易日和未来数据边界。
测试失败或关键平台未验证必须体现在交付结论中，不能用开发完成代替验收通过。

## 调用方式

可以向主会话说：“让 TSP 产品经理先帮我完善这个需求：……”
或者：“按 TSP 研发小组流程推进这个需求，先输出需求和设计，再开发验收。”

支持项目自定义代理的宿主可加载对应 TOML；本次配置不保证当前会话动态发现新角色。
若宿主没有发现角色，协调者读取对应 TOML 的职责与本文件，再按可用代理机制分派；
使用 Orca workers 时读取 orchestration 技能，将角色职责、任务范围、所有权和验收标准放入任务说明。
不把角色标识当成 Orca 的模型/agent 可执行程序标识。
若没有独立代理能力，说明未启动的角色及原因。主控自身完成的工作须单独标明，不计作独立复审。
