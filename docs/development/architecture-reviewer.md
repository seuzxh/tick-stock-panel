# 架构参考与评审 agent

`tsp-architecture-reviewer` 为 TSP 技术方案提供源码依据，并评审架构、扩展边界、
数据契约和升级兼容性。它随 **seuzxh/tick-stock-panel 的源码**分发，
支持 Codex 与 Claude Code，无需复制到个人技能目录。

## 下载后使用

Git clone 或下载本仓库 main 的源码 ZIP，保留隐藏目录，在解压后的项目根目录启动
Codex 或 Claude Code。使用者仍需自行安装并登录相应 AI 工具；桌面安装包、Docker
运行镜像不等于完整源码包。遵循工具自身的项目信任提示和组织权限设置。

| 工具 | 技能入口 | 独立 sub agent |
| --- | --- | --- |
| Codex | `$tsp-architecture-reviewer` 后附问题 | 请求“调用 tsp-architecture-reviewer sub agent 评审这个方案” |
| Claude Code | `/tsp-architecture-reviewer` 后附问题 | 请求“使用 tsp-architecture-reviewer agent 评审这个方案” |

例如：

```text
使用 tsp-architecture-reviewer 评估第三方行情源接入方案。
请核实当前版本已有的 Provider 接口与能力路由，检查字段单位、缓存失效、
失败隔离和上游兼容性；给出源码位置、测试依据和最小接入建议。
暂不修改代码。
```

优先使用支持项目技能和自定义 agent 的当前版本。若会话尚未发现新增入口，重新打开
项目；Claude Code 也可在 `/agents` 检查定义。宿主未开放自定义 agent 或 sub agent
功能时，直接调用技能，或要求主 agent 读取共享 `SKILL.md` 执行同样的评审。
技能调用本身不承诺创建独立上下文；确认独立 agent 是否启动，应以宿主显示为准。

## 随仓库携带的文件

| 文件 | 用途 |
| --- | --- |
| [.agents/skills/tsp-architecture-reviewer/SKILL.md](../../.agents/skills/tsp-architecture-reviewer/SKILL.md) | 唯一的共享评审规则，也是 Codex 技能入口 |
| [.claude/skills/tsp-architecture-reviewer/SKILL.md](../../.claude/skills/tsp-architecture-reviewer/SKILL.md) | Claude Code 技能入口，读取共享规则 |
| [.codex/agents/tsp-architecture-reviewer.toml](../../.codex/agents/tsp-architecture-reviewer.toml) | Codex 项目 sub agent |
| [.claude/agents/tsp-architecture-reviewer.md](../../.claude/agents/tsp-architecture-reviewer.md) | Claude Code 项目 sub agent |

全部为普通文件，无软链接、个人绝对路径、预设密钥或固定模型。模型与 MCP 使用宿主
已有配置；无需全局安装本项目技能。维护时仅修改共享规则，入口只负责加载。

## find-docs 与 code graph

二者是可选检索增强，**本仓库不捆绑第三方 find-docs 技能或 code graph 服务**：

- 已安装时，agent 读取其真实用法；图谱需要核对仓库、版本与索引新鲜度。
- 未安装或索引过期时，明确说明，然后使用 `rg`、`git grep` 或宿主文件搜索。
  不要求安装 ripgrep 才能使用；无 Git 的源码 ZIP 使用普通文件读取和搜索。
- 如需接入增强工具，在各自客户端安装可信技能或配置相应 MCP/CLI，并按该工具说明
  建立索引。不同产品接口不同，不存在此仓库通用的一条安装命令。
- 不自动上传源码、安装服务或把未调用的工具列为已使用。

没有网络时仍可评审本地代码，但不能保证获得上游最新源码或依赖文档。

## 评审输出与边界

结果应包含评审版本、检索方式、源码/测试位置、问题等级、建议及验证缺口。
官方源码以 `shy3130/tick-stock-panel` 的已核实版本为依据，fork 改动单独标记；
不会仅凭 remote 名称或未刷新的本地引用声称“官方最新支持”。
源码 ZIP 无法确定 commit 时会明确记录该限制。

默认只提供参考与 review，不修改业务代码或替用户发布审查评论。这是行为约定，
不是独立安全沙箱：Codex agent 继承主会话权限；Claude Code 虽禁用常见编辑工具，
仍保留查询所需的 shell/MCP。需要强制只读时，由使用者在宿主设置相应权限。

配置格式依据：[Codex skills](https://developers.openai.com/codex/skills/)、
[Codex subagents](https://developers.openai.com/codex/subagents/)、
[Claude Code skills](https://code.claude.com/docs/en/skills)、
[Claude Code subagents](https://code.claude.com/docs/en/sub-agents)。
