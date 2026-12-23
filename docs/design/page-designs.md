# TSP 页面设计稿清单

基于源码提交 `458f4762`，整理与制作日期 2026-12-11。

[打开 Figma 页面设计索引](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=15-4247) · [视觉规范](visual-guidelines.md) · [机器可读清单](page-inventory.json)

## 交付范围

**68 个主视图 + 13 个补充画板，共 81 个可编辑画板。** 覆盖 13 个核心路由、13 个源码扩展路由，以及主要子视图、引导步骤、设置分类和共享交互。

现有 Figma 文件的第三页为 `03 页面设计与状态 Pages & Patterns`。原有行情规范和状态组件保留；新增页面按入口、行情、研究、监控交易、设置、辅助和共享交互分区排列，右侧为补充画板。编号固定，P66–P68 是清单核对时补充的视图。

| 分区 | 主视图数 |
| --- | ---: |
| 入口 | 7 |
| 行情 | 8 |
| 研究 | 16 |
| 监控交易 | 15 |
| 设置 | 14 |
| 辅助 | 4 |
| 共享交互 | 4 |

## 设计与开发约定

- 主稿宽 1440px，内容按需要纵向延展；补充稿 S08 为 1024px 窄屏参考。
- 使用已有 TSP 颜色变量、文字样式和 Button、Input、MetricCard、PageState 组件；新增 PageNavItem 供页面导航复用。相关布局使用 Auto Layout。
- 中文使用 Noto Sans SC，拉丁字符与数字使用 Inter / JetBrains Mono；主题、红涨绿跌和数值口径参见视觉规范。
- 文字、图表和图标保持可编辑。图表为示意矢量，数值、标的名称、配置值、任务与报表均为展示样例，不是实时行情、实际账户或运行参数默认值。
- 页面稿依据源码的信息架构与主要功能重新组织布局，属于设计参考，不是运行页面的逐像素截图，也不代表业务代码已经按设计稿改造。
- 先按页面编号确认布局，再复用真实 React 组件和 API。Figma 属性不等于 React API；字段校验、权限与交互逻辑以源码和对应产品文档为准。
- P62–P65 展示弹窗／抽屉及其背景上下文。当前交付为静态设计画板，未连线为可点击原型。

## 页面清单

### 入口

| 编号 | 页面 / 视图 | 路由或入口 | 主要内容 | 源码 | 设计稿 |
| --- | --- | --- | --- | --- | --- |
| P01 | 登录 | `/login` | 访问密码、登录错误提示 | [Auth.tsx](../../frontend/src/pages/Auth.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-378) |
| P02 | 首次引导 · 使用须知 | `/onboarding` | 接入数据、研究策略、跟踪市场、开始前，请了解 | [Onboarding.tsx](../../frontend/src/pages/Onboarding.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-379) |
| P03 | 首次引导 · 功能介绍 | `/onboarding` | 行情与自选、策略与回测、监控与提醒 | [Onboarding.tsx](../../frontend/src/pages/Onboarding.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-380) |
| P04 | 首次引导 · 配置数据源 | `/onboarding` | 数据源选择、授权与连接、试连结果 | [Onboarding.tsx](../../frontend/src/pages/Onboarding.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-381) |
| P05 | 首次引导 · 能力路由 | `/onboarding` | 能力路由检测、缺失能力提示 | [Onboarding.tsx](../../frontend/src/pages/Onboarding.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-382) |
| P06 | 首次引导 · 引导完成 | `/onboarding` | 已配置的数据源、下一步：获取行情数据 | [Onboarding.tsx](../../frontend/src/pages/Onboarding.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-383) |
| P66 | 首次设置访问密码 | `/login` | 访问密码、确认密码 | [Auth.tsx](../../frontend/src/pages/Auth.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=11-240) |

### 行情

| 编号 | 页面 / 视图 | 路由或入口 | 主要内容 | 源码 | 设计稿 |
| --- | --- | --- | --- | --- | --- |
| P07 | 市场看板 | `/` | 核心四指数、市场广度、涨跌分布、热门板块、数据状态 | [Dashboard.tsx](../../frontend/src/pages/Dashboard.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-385) |
| P08 | 自选 · 行情列表 | `/watchlist` | 分组与搜索、行情表格、批量操作 | [Watchlist.tsx](../../frontend/src/pages/Watchlist.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-386) |
| P09 | 自选 · 图表视图 | `/watchlist` | 分组与筛选、多标的分时图 | [Watchlist.tsx](../../frontend/src/pages/Watchlist.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-387) |
| P10 | 指数 | `/indices` | 核心四指数、日K与分时、成交量 | [Indices.tsx](../../frontend/src/pages/Indices.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-388) |
| P11 | 行业板块 | `/industry-analysis` | 最强主线、最大风险、资金活跃、行业板块矩阵、领涨与领跌 | [Page.tsx](../../frontend/src/custom/industry-analysis/Page.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-389) |
| P12 | 行业板块 · 成分详情 | `/industry-analysis` | 板块概览、成分股行情、龙头与资金 | [Page.tsx](../../frontend/src/custom/industry-analysis/Page.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-390) |
| P13 | 概念板块 | `/concept-analysis` | 最强主线、最大风险、资金活跃、概念板块矩阵、领涨与领跌 | [Page.tsx](../../frontend/src/custom/concept-analysis/Page.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-391) |
| P14 | 概念板块 · 成分详情 | `/concept-analysis` | 板块概览、成分股行情、龙头与资金 | [Page.tsx](../../frontend/src/custom/concept-analysis/Page.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-392) |

### 研究

| 编号 | 页面 / 视图 | 路由或入口 | 主要内容 | 源码 | 设计稿 |
| --- | --- | --- | --- | --- | --- |
| P15 | 策略筛选 | `/screener` | 策略分组、策略池卡片、筛选条件、选股结果 | [Screener.tsx](../../frontend/src/pages/Screener.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-394) |
| P16 | 因子 · 发现 · 批量检验 | `/factors?tab=discover&view=batch` | 因子选择、评估区间、IC 与分层收益、检验结果 | [Factors.tsx](../../frontend/src/pages/Factors.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-395) |
| P17 | 因子 · 发现 · 挖掘 | `/factors?tab=discover&view=mining` | 搜索空间、运行记录、候选因子、候选详情 | [Factors.tsx](../../frontend/src/pages/Factors.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-396) |
| P18 | 因子 · 创建 · 公式编辑器 | `/factors?tab=create&mode=editor` | 名称与说明、公式编辑器、字段目录、校验结果 | [Factors.tsx](../../frontend/src/pages/Factors.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-397) |
| P19 | 因子 · 创建 · 因子组合 | `/factors?tab=create&mode=composite` | 选择因子、组合权重、标准化与方向、组合预览 | [Factors.tsx](../../frontend/src/pages/Factors.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-398) |
| P20 | 因子 · 因子库 | `/factors?tab=library` | 因子目录、生命周期、依赖与检验入口 | [Factors.tsx](../../frontend/src/pages/Factors.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-399) |
| P21 | 回测 · 策略 | `/backtest?tab=strategy` | 策略与标的池、区间与成交规则、收益曲线、绩效指标、交易明细 | [Backtest.tsx](../../frontend/src/pages/Backtest.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-400) |
| P22 | 回测 · 验证 | `/backtest?tab=robustness` | 参数空间、优化与滚动检验、样本外曲线、验证结果 | [Backtest.tsx](../../frontend/src/pages/Backtest.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-401) |
| P23 | 回测 · 快照回测 | `/backtest?snapshotJob=<job>&snapshotNode=<node>` | 固定数据快照、回测参数、收益与回撤、交易明细 | [Backtest.tsx](../../frontend/src/pages/Backtest.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-402) |
| P24 | 信号库 | `/signals` | 信号卡片、条件表达式、启停与编辑 | [Page.tsx](../../frontend/src/custom/signals/Page.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-403) |
| P25 | 信号库 · 档案库 | `/signals` | 已归档信号、恢复与依赖提示 | [Page.tsx](../../frontend/src/custom/signals/Page.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-404) |
| P26 | 引擎研究 · 研究任务 | `/research/engines` | 研究任务列表、执行节点、数据快照、运行报告 | [Page.tsx](../../frontend/src/custom/tivelo/Page.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-405) |
| P27 | 引擎研究 · 新建任务 | `/research/engines` | 回测归档、匹配的数据快照、执行预算、导入研究计划、检查结果 | [Page.tsx](../../frontend/src/custom/tivelo/Page.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-406) |
| P28 | 引擎研究 · 触发计划 | `/research/engines?view=schedules` | 计划列表、计划详情、任务模板、最近派发 | [Page.tsx](../../frontend/src/custom/tivelo/Page.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-407) |
| P67 | 因子 · 发现 · 单因子检验 | `/factors?tab=discover&view=single` | 完整配置、IC 曲线、分层净值、分组表现 | [Factors.tsx](../../frontend/src/pages/Factors.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=11-241) |
| P68 | 引擎研究 · 生成日K快照 | `/research/engines` | 标的范围、日期区间、数据来源、快照生成 | [Page.tsx](../../frontend/src/custom/tivelo/Page.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=11-242) |

### 监控交易

| 编号 | 页面 / 视图 | 路由或入口 | 主要内容 | 源码 | 设计稿 |
| --- | --- | --- | --- | --- | --- |
| P29 | 异动监控 · 竞价异动 | `/abnormal` | 扫描范围、09:25 竞价快照、竞价信号与排名 | [Page.tsx](../../frontend/src/custom/abnormal/Page.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-409) |
| P30 | 异动监控 · 盘中异动 | `/abnormal` | 异动类型筛选、实时量价信号、异动列表 | [Page.tsx](../../frontend/src/custom/abnormal/Page.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-410) |
| P31 | 异动监控 · 偏移异动 | `/abnormal` | 交易所规则、3日 / 10日 / 30日偏离、接近度排名 | [Page.tsx](../../frontend/src/custom/abnormal/Page.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-411) |
| P32 | 监控中心 | `/monitor` | 触发记录、监控规则、推送渠道 | [Page.tsx](../../frontend/src/custom/monitor/Page.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-412) |
| P33 | 连板梯队 · 涨停梯队 | `/limit-ladder` | 市场高度、梯队分层、封单量与封单额、概念分布 | [Page.tsx](../../frontend/src/custom/limit-ladder/Page.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-413) |
| P34 | 连板梯队 · 跌停梯队 | `/limit-ladder` | 市场高度、梯队分层、封单量与封单额、概念分布 | [Page.tsx](../../frontend/src/custom/limit-ladder/Page.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-414) |
| P35 | 持仓提醒 | `/lots` | 买入批次、止盈与止损、到期提醒、关联监控规则 | [Page.tsx](../../frontend/src/custom/lots/Page.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-415) |
| P36 | 模拟盘 · 账户对比 | `/paper` | 多账户绩效、对比表格、净值走势 | [Page.tsx](../../frontend/src/custom/paper/Page.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-416) |
| P37 | 模拟盘 · 账户详情 | `/paper` | 账户概览、净值曲线、持仓、委托与成交、下单 | [Page.tsx](../../frontend/src/custom/paper/Page.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-417) |
| P38 | AI 复盘 | `/review` | 交易日与市场摘要、AI 复盘报告、历史报告、定时复盘 | [Page.tsx](../../frontend/src/custom/review/Page.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-418) |
| P39 | 市场环境 | `/regime` | 最新状态、综合分构成、环境综合分趋势、日历热力图 | [Page.tsx](../../frontend/src/custom/market-regime/Page.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-419) |
| P40 | 情绪周期 | `/regime` | 当前阶段、情绪周期时间轴、阶段 × 主线、主线排行 | [Page.tsx](../../frontend/src/custom/market-regime/Page.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-420) |
| P41 | 个股分析 | `/stock-analysis` | 股票搜索、日K与关键价位、AI 四维分析、历史分析 | [Page.tsx](../../frontend/src/custom/stock-analysis/Page.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-421) |
| P42 | 财务概况 | `/financials` | 同步状态、股票选择、核心指标、财务报表、AI 分析 | [Page.tsx](../../frontend/src/custom/financials/Page.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-422) |
| P43 | 扩展分析详情 | `/analysis/:menuId` | 动态菜单标题、筛选条件、扩展数据表、统计图表 | [AnalysisDetail.tsx](../../frontend/src/pages/AnalysisDetail.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-423) |

### 设置

| 编号 | 页面 / 视图 | 路由或入口 | 主要内容 | 源码 | 设计稿 |
| --- | --- | --- | --- | --- | --- |
| P44 | 数据中心 | `/data` | 同步状态、自动调度、数据画像、存储、历史记录 | [Data.tsx](../../frontend/src/pages/Data.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-425) |
| P45 | 设置 · 数据源 | `/settings?tab=data-sources` | 能力路由、交易日历、数据源卡片、连接状态 | [DataSources.tsx](../../frontend/src/pages/settings/DataSources.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-426) |
| P46 | 设置 · AI 设置 | `/settings?tab=ai` | 服务商、接口配置、模型与推理档、测试连接 | [AI.tsx](../../frontend/src/pages/settings/AI.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-427) |
| P47 | 设置 · 实时监控 | `/settings?tab=monitoring` | 行情轮询、页面实时刷新、分时图刷新、全量分钟、推送通知 | [Monitoring.tsx](../../frontend/src/pages/settings/Monitoring.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-428) |
| P48 | 设置 · 页面管理 · 菜单与页面 | `/settings?tab=pages` | 组织左侧菜单、显示与隐藏、分类与排序 | [PageAdmin.tsx](../../frontend/src/pages/settings/PageAdmin.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-429) |
| P49 | 设置 · 页面管理 · 扩展页面 | `/settings?tab=pages&section=ext-pages` | 扩展页面定义、数据源绑定、预览与编辑 | [PageAdmin.tsx](../../frontend/src/pages/settings/PageAdmin.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-430) |
| P50 | 设置 · 网络设置 | `/settings?tab=timeout` | 普通任务停滞超时、长任务停滞超时、数据传输压缩、分时 / 日K压缩 | [Timeout.tsx](../../frontend/src/pages/settings/Timeout.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-431) |
| P51 | 设置 · 开放接口 | `/settings?tab=api-tokens` | API Token 列表、权限范围、接入说明 | [ApiTokens.tsx](../../frontend/src/pages/settings/ApiTokens.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-432) |
| P52 | 设置 · 定义目录 | `/settings?tab=definitions` | 仓位规则、统一定义目录、依赖与冒烟检查 | [Definitions.tsx](../../frontend/src/pages/settings/Definitions.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-433) |
| P53 | 设置 · 导入与备份 · 导入文件 | `/settings?tab=import` | 拖入文件、识别包类型、兼容检查、确认导入 | [ImportCenter.tsx](../../frontend/src/pages/settings/ImportCenter.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-434) |
| P54 | 设置 · 导入与备份 · 已安装扩展 | `/settings?tab=import&view=installed` | 扩展列表、版本与来源、能力与状态、管理操作 | [ImportCenter.tsx](../../frontend/src/pages/settings/ImportCenter.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-435) |
| P55 | 设置 · 导入与备份 · 配置备份 | `/settings?tab=import&view=backup` | 备份类别、凭据包含选项、导出说明 | [ImportCenter.tsx](../../frontend/src/pages/settings/ImportCenter.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-436) |
| P56 | 设置 · 系统设置 | `/settings?tab=system` | 策略页自动运行、通知与声效、语音播报、个股外链、批量与内存上限、缓存刷新、界面缩放、升级保护 | [System.tsx](../../frontend/src/pages/settings/System.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-437) |
| P57 | 设置 · 关于 | `/settings?tab=about` | TSP 工作台许可、当前版本、更新、项目链接 | [About.tsx](../../frontend/src/pages/settings/About.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-438) |

### 辅助

| 编号 | 页面 / 视图 | 路由或入口 | 主要内容 | 源码 | 设计稿 |
| --- | --- | --- | --- | --- | --- |
| P58 | 视觉风格预览 | `/branding` | 品牌名称、四种风格预览、图标与色彩 | [Branding.tsx](../../frontend/src/pages/Branding.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-440) |
| P59 | 系统工具 · 演示数据 | `/dev` | 演示数据、监控规则、生成与清理 | [Dev.tsx](../../frontend/src/pages/Dev.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-441) |
| P60 | 系统工具 · 封单监控 | `/dev` | 封单参数、模拟触发、触发与未触发结果 | [Dev.tsx](../../frontend/src/pages/Dev.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-442) |
| P61 | 系统工具 · 分钟K探测 | `/dev` | 标的与周期、探测结果、数据诊断 | [Dev.tsx](../../frontend/src/pages/Dev.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-443) |

### 共享交互

| 编号 | 页面 / 视图 | 路由或入口 | 主要内容 | 源码 | 设计稿 |
| --- | --- | --- | --- | --- | --- |
| P62 | 个股详情 | `非独立路由` | 日K与分时、盘口、关联信息 | [StockPreviewDialogContent.tsx](../../frontend/src/components/StockPreviewDialogContent.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-445) |
| P63 | AI 助手 | `非独立路由` | 会话列表、消息与工具结果、输入与发送 | [AssistantLauncher.tsx](../../frontend/src/custom/assistant/AssistantLauncher.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-446) |
| P64 | 监控规则编辑 | `非独立路由` | 规则名称、标的范围、触发条件、冷却与推送 | [Page.tsx](../../frontend/src/custom/monitor/Page.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-447) |
| P65 | 导入确认 | `非独立路由` | 包信息、兼容检查、依赖与冲突、信任确认 | [ImportCenter.tsx](../../frontend/src/pages/settings/ImportCenter.tsx) | [已制作](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=10-448) |

## 补充画板

| 编号 | 内容 | 设计稿 |
| --- | --- | --- |
| S01 | 加载中 | [打开](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=14-3116) |
| S02 | 空数据 | [打开](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=14-3465) |
| S03 | 请求失败 | [打开](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=14-3775) |
| S04 | 功能未启用 | [打开](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=14-4082) |
| S05 | 缺少能力 | [打开](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=14-4389) |
| S06 | 过期数据 | [打开](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=14-4696) |
| S07 | 市场看板 · 浅色 | [打开](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=14-5066) |
| S08 | 自选 · 窄屏布局 1024 | [打开](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=14-5646) |
| S09 | 财务 · 利润表 | [打开](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=14-5732) |
| S10 | 财务 · 资产负债表 | [打开](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=14-6071) |
| S11 | 财务 · 现金流量表 | [打开](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=14-6410) |
| S12 | 财务 · 股本 | [打开](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=14-6749) |
| S13 | AI 财务分析弹窗 | [打开](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=14-7083) |

P42 为财务核心指标主视图；S09–S12 展示其余四类报表；S13 展示由按钮进入的 AI 财务分析弹窗。浅色与窄屏为代表性样例，未为每个页面重复制作两套主题和全部断点。浅色的已有对比度限制仍按视觉规范记录，本次不宣称完成全站无障碍认证。

## 入口与边界

- `/overview` → `/`；`/analysis` → 扩展页面设置；`/mining` → 因子发现；旧 settings 链接由现有兼容路由归一。重定向不重复出稿。
- 快照回测使用 `/backtest?snapshotJob=<job>&snapshotNode=<node>`；触发计划使用 `/research/engines?view=schedules`，可追加 `schedule=<id>`。
- 因子发现包含 batch / single / mining 三个完整视图；首次设密和已设密登录分别对应 P66 / P01。
- 登录引导步骤、弹窗、账户展开等状态并非独立路由。清单中的查询参数仅对源码明确支持的入口提供深链。
- P43 为动态分析菜单的统一模板；运行时安装的第三方页面和用户创建的每个菜单实例不在本次静态清单范围内。

## 如何分享与交付

1. 打开本页顶部的 Figma 索引链接；分享整份文件可让对方同时查看基础规范、组件和页面。
2. 在 Figma 的 Share 中邀请指定成员，或按你的团队权限设置链接访问；仅查看设计选择可查看权限，协作修改再授予编辑权限。
3. 分享单页时，使用清单中的节点链接，并注明对应编号，例如 P21「回测 · 策略」。对方仍需要文件访问权限。
4. 前端交付同时提供本清单与视觉规范；以后调整页面时保留编号，更新节点链接和源码入口。

本次没有更改文件的分享权限或发布团队组件库。

## 核验记录

清单与源码入口经过交叉核对；Figma 已检查画板结构、文字边界、组件实例与图片填充。逐页视觉检查、最终统计和文档构建结果记录于 [页面设计验收记录](../validation/page-designs-2026-12-11.md)。
