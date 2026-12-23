# TSP 文档导航

[在线文档网站](https://seuzxh.github.io/tick-stock-panel/) · [网站维护与发布](operations/github-pages.md)

文档按用途分类存放。产品文档说明如何使用，架构文档说明系统如何组织，技术方案记录如何改造，需求文档记录要解决的问题。需求和方案不代表功能已发布；部署能力以实际版本及对应说明为准。

## 分类目录

| 分类 | 内容 |
| --- | --- |
| [产品文档](product/README.md) | 面向使用者的功能说明、策略操作、资源导入和版本说明。 |
| [需求文档](requirements/README.md) | 记录用户问题、已确认需求、业务场景和待确认事项；不表示功能已经实现。 |
| [架构文档](architecture/README.md) | 说明当前系统结构、模块职责、数据链路和 Tivelo 组件关系。 |
| [技术方案](design/README.md) | 保留设计取舍、技术方案、实施计划与阶段性设计记录；实现状态以各文档说明为准。 |
| [开发文档](development/README.md) | 开发接入、API 与插件契约、扩展 SDK、接口参考和可运行示例。 |
| [部署与运维](operations/README.md) | 安装部署、配置、访问控制、行情运行与故障处理、文档网站维护。 |
| [调研与历史资料](research/README.md) | 调研结论、迁移前基线、探测记录和历史证据；旧路径与能力描述需结合记录时的版本理解。 |
| [验证与验收](validation/README.md) | 验收清单、验证证据、功能交付状态和复核边界。 |

## 常用入口

- 设计与开发：[视觉规范](design/visual-guidelines.md) · [页面设计稿清单](design/page-designs.md)。

- 使用工作台：[操作说明书](../操作说明书.md) · [功能手册](product/features.md) · [截图索引](../screenshots/README.md)。
- 安装与配置：[部署指南](operations/deployment.md) · [环境和数据配置](operations/configuration.md) · [访问密码](operations/deploy-password.md)。
- 策略与研究：[策略指南](product/strategy.md) · [因子与策略挖掘](product/mining.md) · [回测证据](validation/backtest-evidence.md)。
- 个人策略匹配：[交易画像与独立影子账户需求](requirements/personal-strategy-shadow-account-requirements.md)（需求挖掘稿）。
- 理解源码：[源码目录](architecture/code-guide/README.md) · [Tivelo 引擎](architecture/tivelo/README.md) · [行情架构](architecture/market-data-architecture.md)。
- 行情接入：[接口清单](development/market-data-interface-catalog.md) · [GXQuotes 接口](development/gxquotes/README.md) · [多源板块存储](architecture/multi-source-board-store.md) · [默认路由与升级](operations/gxquotes-routing.md)。
- 开发扩展：[AI 接入](development/ai-integration.md) · [二次开发指南](development/secondary-development.md) · [贡献规范](../CONTRIBUTING.md)。
- 桌面验收：[Windows CUA 基线与验收规范](validation/windows-cua-baseline.md) · [CUA 实机验收技能](../.agents/skills/tsp-windows-cua/SKILL.md)。

## 文档归类规则

1. 新文档先按用途放入上述分类，根目录只保留本导航。跨领域文档选择主要用途，其余分类通过链接引用，避免复制多份。
2. 需求、技术方案、当前使用说明分别维护；方案落地后更新产品或开发文档，并保留方案的历史状态。
3. Tivelo、GXQuotes、源码导读等专题作为分类下的子目录；截图、数据样例与验证脚本随所属专题存放。`sponsors/` 仅保存赞助资源。
4. 新增或移动文档时同步更新分类索引、`mkdocs.yml` 和仓库引用。已发布页面迁移时维护 `scripts/docs/redirects.json`，保持旧网站地址可跳转。
5. `zhihu/` 是已有私人目录，继续保持忽略，不加入版本控制或网站导航。

策略运行时提示词见[策略模板与编写规范](../backend/app/strategy/prompts/strategy-guide.md)。
