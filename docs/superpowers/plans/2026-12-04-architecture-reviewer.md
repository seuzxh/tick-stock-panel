# 架构评审技能分发实施计划

> 执行方式：当前会话直接实施；独立 agent 验证检索行为和最终配置。

**目标：** 将 tsp-architecture-reviewer 随 seuzxh/tick-stock-panel 源码分发。

**已确认设计：** Codex 与 Claude Code 使用两个入口、同一份评审规则；
查询官方源码与最佳实践，为方案提供依据并评审架构。用户进一步要求下载项目即可获得。

**实现：** 普通 Markdown/YAML 技能文件、Codex TOML agent、Claude Code Markdown agent。
不依赖软链接、个人目录、固定模型或可选检索服务。无 Git 的源码 ZIP 也可读取规则。

## 任务与验收

- [x] 建立共享技能、两种宿主的入口，并在项目 AI 入口和文档导航提供用法。
- [x] 验证 YAML/TOML 格式、所有仓库内引用和共享规则加载路径。
- [x] 用真实方案检索验证：识别未实现的设计示例、区分 fork 与上游、记录工具降级。
- [x] 从 Git 源码归档重新检查完整性，确保无软链接、个人绝对路径和隐含全局依赖。
- [x] 独立审查最终配置与文档，无阻断问题。

交付时将本次变更快进同步到目标 fork 的 main，再比对远端提交；不携带其他开发分支。

## 已执行验证

- 两份技能通过 skill-creator 的 quick_validate；YAML/TOML 解析、共享链接检查通过。
- Codex 0.171.0 的 skills/list 识别到 repo scope 的启用技能。
- Claude Code 2.1.330 的初始化响应同时包含技能命令和同名 agent。
- Git 源码 ZIP 解压后，不含 .git，所有必需入口及共享规则链接仍然可读取。
- 独立 agent 完成 CandidateFilterPolicy 场景及交付 review；未执行应用测试，
  本次未改业务代码。可选 find-docs/code graph 的实际服务调用不在本次验证范围内。

## 重点边界

无 find-docs/code graph 时保持可用；过期索引不能充当当前代码证据；
无 Git 或离线时声明版本限制；宿主不支持自定义 agent 时仍能直接读取共享技能；
默认只读为行为约定，不把工具禁用描述成安全沙箱。
