# TSP 前端视觉规范实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 从当前前端提炼 Figma 可复用视觉规范，同步仓库文档与导航。

**Architecture:** 以现行 CSS、Tailwind 配置、图表主题及公共组件为实现依据。Figma 展示基础样式、组件状态和行情模式；仓库文档保存规则、来源、差异和验收记录。

**Tech Stack:** Figma variables / components / text styles；Markdown / MkDocs。

**Spec:** 用户于 2026-12-05 确认的交付规格：保留现有视觉风格；覆盖基础样式、按钮、输入框、标签、卡片、弹窗、股票表格、行情时效、图表配色、加载/空/错/过期状态和开发说明；同步 docs。建议规范与已实现行为分开标识。本次不改业务代码、不接入 Storybook。

## Global Constraints

- 颜色以 CSS HSL 实值为准，不复制可能过时的 HEX 注释。
- 复用公共组件的真实接口，不把 Figma 变体名冒充现有 React API。
- 数字与单位以现有格式化函数和字段契约为准。
- 中文字体若无法在 Figma 使用，明确展示替代，不修改应用字体栈。
- 不提交、推送或发布公共组件库。

## Review Focus

- 深浅主题变量别名、作用域、组件绑定完整。
- 中文、长文本、表格数值不被裁切；构建用主组件位于展示框外。
- 默认/悬停/聚焦/禁用/加载状态可辨认，状态不只依赖颜色。
- 行情空值与零值有区别；百分数不重复乘 100。
- 文档本地链接、网站导航、Figma 链接与最终交付一致。

## Tasks

- [x] 核对 CSS、Tailwind、图表主题和现有组件，提炼来源及差异清单。
- [x] 创建 Figma 基础变量、文字样式、双主题样例，并核验别名和作用域。
- [x] 创建基础组件、行情组件和状态样例，检查变体、实例复用与截图。
- [x] 编写 `docs/design/visual-guidelines.md`，更新 `docs/README.md` 和 `mkdocs.yml` 入口。
- [x] 核对文档链接与 Token 数值，构建文档网站，执行 `git diff --check` 并记录结果。

## 实施记录

- 当前 Starter 套餐不支持同集合双模式，采用独立 Dark / Light 集合与组件 Theme 变体，保留双主题示例和变量绑定。
- Figma 中文字体使用 Noto Sans SC 展示替代，正文保留应用原始字体栈。
- 尺寸的 Code Syntax 使用真实 CSS 长度，图表使用真实 TS 字段；不虚构运行时 CSS 变量。
- 新增 `docs/design/visual-guidelines.tokens.json` 保存可核对快照，不作为运行时配置。
- 新鲜独立复核发现月日格式与TSX示例问题，均已修正。图标主题依赖与长中文换行已通过修正后截图检查。
- 本任务为设计资产与文档交付，在用户当前工作区执行；未修改业务代码，未提交、推送或发布公共库。
- 验证结果见[前端视觉规范](../../visual-guidelines.md#10-本版交付与验证记录)。
