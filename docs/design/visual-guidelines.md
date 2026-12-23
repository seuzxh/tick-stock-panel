# TSP 前端视觉规范 v1

本规范用于新增页面、组件设计、前端实现及 AI 开发交付，延续项目深色优先、高信息密度、等宽数字的视觉风格。

- 版本：1.0；核对日期：2026-12-05；源码基线：`8fca1ae3`。
- [打开 Figma 视觉规范](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE)。
- [完整页面设计稿清单](page-designs.md)：2026-12-11 补充 68 个主视图与 13 个状态、主题及报表画板，含逐页 Figma 链接。
- [基础样式](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=3-4) · [组件与状态](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=4-173) · [行情规范](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=5-335) · [页面状态与交付](https://www.figma.com/design/cEJ04yIYgugSqAaDhvASSE?node-id=5-636)。
- [可核对的颜色与图表数值快照](visual-guidelines.tokens.json)。快照用于对照，不是应用运行时配置，不会自动同步。

## 1. 如何使用

本规范区分两种状态：

| 标记 | 含义 | 开发时如何处理 |
| --- | --- | --- |
| **现行实现** | 已在源码中核对的数值、组件和行为 | 优先复用真实代码；源码变更后同步本规范 |
| **建议规范** | 为后续设计统一的尺寸、角色或组合样例 | 在对应功能改动中逐步采用，不代表旧页面已经迁移 |

Figma 负责展示可编辑的样式与组件；本文负责记录用途、真实代码入口、使用边界和待统一项。两者冲突时先检查源码及本节标记，不能把截图观感或旧注释直接当作实现契约。

Figma 中主组件位于展示画板右侧；展示内容使用实例。通过组件的 `Theme` 属性选择 `Dark` / `Light`。修改标签、输入值和价格时，同时显式设置 `Label` / `Value` 等文字属性，避免切换变体后沿用旧文案或正负号。这些是 **Figma 属性，不是现有 React API**。

当前文件所在 Starter 套餐每个变量集合仅支持一个模式，因此使用独立的 `TSP / Dark`、`TSP / Light` 集合，而非一个集合中的双模式。所有相关组件绑定对应主题变量。升级套餐后可合并集合，但应先验证全部别名和实例；本版未发布为团队公共组件库。

## 2. 颜色与主题

### 2.1 现行 UI 语义色

来源：[index.css](../../frontend/src/index.css)、[tailwind.config.ts](../../frontend/tailwind.config.ts)。HSL 是准确值，HEX 为四舍五入到 8-bit 通道的核对值；不要复制源码中可能过时的 HEX 注释。

| CSS 变量 | 用途 | 深色 HSL / HEX | 浅色 HSL / HEX | Tailwind |
| --- | --- | --- | --- | --- |
| `--base` | 页面底色 | `240 5% 5%` / `#0C0C0D` | `0 0% 98%` / `#FAFAFA` | `bg-base` |
| `--surface` | 卡片、表单表面 | `240 7% 10%` / `#18181B` | `0 0% 100%` / `#FFFFFF` | `bg-surface` |
| `--elevated` | 浮层、悬停层 | `240 9% 14%` / `#202027` | `240 5% 96%` / `#F4F4F5` | `bg-elevated` |
| `--border` | 边框、分隔 | `240 5% 22%` / `#35353B` | `240 6% 90%` / `#E4E4E7` | `border-border` |
| `--fg-primary` | 主要文字 | `0 0% 98%` / `#FAFAFA` | `240 6% 10%` / `#18181B` | `text-foreground` |
| `--fg-secondary` | 次要文字 | `240 5% 78%` / `#C4C4CA` | `240 4% 35%` / `#56565D` | `text-secondary` |
| `--fg-muted` | 辅助信息 | `240 5% 58%` / `#8F8F99` | `240 5% 65%` / `#A1A1AA` | `text-muted` |
| `--accent` | 操作强调 | `217 91% 60%` / `#3C83F6` | `217 91% 60%` / `#3C83F6` | `text-accent / bg-accent` |
| `--bull` | 行情上涨 | `4 87% 60%` / `#F24C40` | `4 87% 60%` / `#F24C40` | `text-bull` |
| `--bear` | 行情下跌 | `152 67% 45%` / `#26C078` | `152 67% 45%` / `#26C078` | `text-bear` |
| `--warning` | 风险、行情时效警示 | `32 95% 50%` / `#F98806` | `32 95% 50%` / `#F98806` | `text-warning` |
| `--danger` | 危险操作、错误 | `4 87% 60%` / `#F24C40` | `4 87% 60%` / `#F24C40` | `text-danger` |

使用 CSS 时写 `hsl(var(--surface))`，透明度写 `hsl(var(--accent) / 0.1)`；变量中存储的是 HSL 三个通道，不能直接写 `color: var(--accent)`。Tailwind 可直接使用 `bg-accent/10`。

- 页面、卡片、浮层依次使用 `base → surface → elevated`，以细边框分层。
- 紫色用于现有 [品牌资产](../../brand/README.md)，蓝色 `accent` 用于操作强调；不把 Logo 渐变直接变成所有按钮颜色。
- `bull` / `bear` 用于行情上涨和下跌。错误和危险操作用 `danger`，风险提示用 `warning`。即使值相同，也保留不同语义。
- 正负号、文字、图形应与颜色配合；不能只靠红绿表达涨跌或风险。

主题切换复用 [theme.ts](../../frontend/src/lib/theme.ts) 的 `useTheme()`、`setTheme()` / `toggleTheme()`。暗色为默认，通过 `html.dark` 生效；不要在单个组件另建主题状态。

### 2.2 对比度与使用限制

以下为本次按实际 HSL 转 sRGB 计算的静态对比度，背景为 `surface`，不包括透明度叠加、实际字体渲染或整站无障碍审计：

| 前景 / 背景 | 深色 | 浅色 |
| --- | ---: | ---: |
| 主要文字 / surface | 17.00:1 | 17.72:1 |
| 次要文字 / surface | 10.24:1 | 7.31:1 |
| muted / surface | 5.52:1 | 2.55:1 |
| accent / surface | 4.89:1 | 3.63:1 |
| bull / surface | 4.97:1 | 3.57:1 |
| bear / surface | 7.49:1 | 2.37:1 |
| warning / surface | 7.20:1 | 2.47:1 |

白字 / accent 为 **3.63:1**。按普通文字 4.5:1 的验收目标，浅色 muted、部分行情色和蓝底白字不达标。本版如实展示现状，未静默调整生产色值。

**建议规范：**关键说明使用 `text-secondary` 或 `text-foreground`；重要操作、行情数字等需要单独制定符合对比度目标的颜色后再迁移。当前色板不可作为“所有字号、背景均适用”的无障碍推荐色板。

## 3. 字体、数字与几何

### 3.1 字体

**现行实现：**

- 正文：`Inter → HarmonyOS Sans SC → PingFang SC → system-ui → sans-serif`。
- 数字：`JetBrains Mono → IBM Plex Mono → ui-monospace → monospace`。
- `.num` 同时启用等宽字体及 `tabular-nums`；`.tabular` 只启用等宽数字特性。
- Figma 提供 Inter / JetBrains Mono。中文示例使用可用的 **Noto Sans SC** 替代；这不是对应用字体栈的修改，也不保证与 macOS / Windows 的中文渲染逐像素一致。

**建议文字层级：**

| 角色 / Figma 样式 | 字号 / 行高 | 字重 | 前端参考 |
| --- | --- | --- | --- |
| 页面标题 / CN/Title | 24 / 32px | 700 | `text-2xl font-bold` |
| 区域标题 / CN/Section | 16 / 24px | 500 | `text-[16px] leading-6 font-medium` |
| 正文 / CN/Body、Latin/Body | 14 / 20px | 400 | `text-sm` |
| 控件标签 / CN/Label | 14 / 20px | 500 | `text-sm font-medium` |
| 辅助文字 / CN/Small | 12 / 16px | 400 | `text-xs` |
| 行情时效 / CN/Caption | 11 / 20px | 400 | `text-[11px] leading-5` |
| 数值 / Number/Body | 14 / 20px | 400 | `num text-sm` |
| 次要数值 / Number/Small | 12 / 16px | 400 | `num text-xs` |
| 重点指标 / Number/Metric | 24 / 32px | 500 | `num text-2xl font-medium` |

**禁止使用 `text-base` 表示 16px 字号。** 项目自定义的 `base` 颜色与该类名冲突，16px 使用 `text-[16px] leading-6`。小号文字不承载唯一的错误原因或关键操作说明。

### 3.2 间距、圆角与边界

Figma 间距变量采用 px；应用仍使用 Tailwind 工具类，其 rem 取值以默认根字号 16px 换算。数字变量的 Code Syntax 是实际 CSS 长度，说明中映射 Tailwind，不虚构应用中不存在的 `--spacing-*` 变量。

| 项目 | 数值 | 对应实现 / 用途 |
| --- | --- | --- |
| 常用间距 | 4 / 8 / 12 / 16 / 24 / 32px | `gap-1/2/3/4/6/8`，相应 padding 类 |
| 输入框圆角 | 4px | `rounded-input` |
| 按钮圆角 | 6px | `rounded-btn` |
| 卡片圆角 | 8px | `rounded-card` |
| 设置弹窗圆角 | 12px | `rounded-dialog` |
| 分隔线 | 1px | `border border-border` |
| 控件聚焦指示（建议） | 2px | 可见描边 / ring；不能只去掉 outline |

建议页面内容区间距 16–24px，卡片内边距 12–16px，相关标签与控件间距 8px。大屏可以增加列数，不能通过持续缩小正文来容纳更多内容。

暗色常规卡片依靠边框分层；弹窗允许阴影。现有 `Modal` 使用 `shadow-xl`，`SettingsModal` 使用 `shadow-2xl`，不要把“暗色不用阴影”理解为所有场景的硬性禁令。

## 4. 基础组件

### 4.1 建议统一的组件样式

| Figma 组件 | 规格与状态 | 前端接入边界 |
| --- | --- | --- |
| TSP/Button | 高36px、左右12px、字14px、圆角6px；Primary / Secondary / Danger；Default / Hover / Focus / Disabled / Loading | 尚无统一 Button 公共 API；是建议样式 |
| TSP/Input | 高36px、左右12px、字14px、圆角4px；Default / Focus / Error / Disabled | 使用真实 input，提供外部 label；示例宽264px可调整 |
| TSP/Badge | 高24px、字12px、圆角4px；Neutral / Warning / Danger | 建议通用容器；不代替实际行情时效组件 |
| TSP/MetricCard | 边框1px、圆角8px、padding16px；标题 / 指标 / 标签 / 说明 | 示例指标卡，不是 data/StatCard 的完整业务契约 |
| TSP/Dialog | 标题 / 表单 / 提示 / 操作；示例宽540px、圆角12px | 参考 SettingsModal 视觉，行为复用 Modal |

按钮样例悬停：Primary / Danger 背景透明度 85%，Secondary 使用 elevated；聚焦使用2px accent 外描边；禁用为整体40%透明度；加载用“处理中…”标识，前端同时防止重复提交。这是完整建议矩阵，不能据此声称旧页面全部一致。

[ResourceTransferDialog](../../frontend/src/components/ResourceTransferDialog.tsx) 已有 **32px高、12px字** 的紧凑工具栏按钮，及 **36px高、12px字** 的搜索框。保留这些高密度场景，新增普通表单优先使用上表规格；不要在一次文档更新中批量改写旧页面。

错误输入框必须同时给出错误文字，并将其与输入框关联；占位符不能代替 label。长按钮文案应增宽或调整布局，不以“保存…”等无意义截断隐藏操作。

### 4.2 可直接复用的现有代码

| 真实入口 | 已核对能力 | 使用说明 |
| --- | --- | --- |
| [Modal.tsx](../../frontend/src/components/Modal.tsx) | 居中遮罩、可访问标题、ESC、Tab焦点陷阱、关闭后恢复焦点；支持 `panelClassName` / `overlayClassName` | 默认面板 `w-[92vw] max-w-lg bg-surface border border-border rounded-card shadow-xl`；默认8px圆角 |
| [SettingsModal.tsx](../../frontend/src/components/data/SettingsModal.tsx) | 设置表单容器，`title`、`width`、`contentClassName` | 12px圆角、60%黑遮罩、最大高度92%，内部滚动 |
| [EmptyState.tsx](../../frontend/src/components/EmptyState.tsx) | 可替换 Lucide 图标、`title`、可选 `hint` | 40px图标；标题16/24px；不内置 CTA 按钮，Figma带按钮的是建议组合 |
| [Skeleton.tsx](../../frontend/src/components/data/Skeleton.tsx) | 宽高、圆角与额外 className | 默认 `bg-elevated/60 animate-pulse`；Figma为静态组合示意 |
| [StockDataTable.tsx](../../frontend/src/components/stock-table/StockDataTable.tsx) | 列配置、受控排序、表头、虚拟化和单元格插槽 | 使用真实 `columns`、`rows`、`renderCell`，不发明新表格 API |
| [QuoteFreshnessBadge.tsx](../../frontend/src/components/QuoteFreshnessBadge.tsx) | 时效推进、标签、说明与 compact 模式 | 接收 `freshness` 与 `compact`；优先复用，避免手写状态判断 |

弹窗必须有可访问名称、清楚的关闭入口、内部滚动区和可见焦点。Figma 静态组件不实现焦点陷阱、键盘行为或网络交互，前端验收仍需覆盖这些行为。

## 5. 行情表格与数字

### 5.1 列表规则

**现行实现：**共享 `StockDataTable` 使用 `text-sm`，表头单元格 `px-3 py-2.5 font-medium whitespace-nowrap`；行默认 `border-t border-border hover:bg-elevated/50`，150ms平滑颜色过渡。对齐由列配置决定。

**建议规范：**名称、代码左对齐；价格、涨跌幅和数量右对齐，表头跟随其数据列；固定同列小数位。名称过长时保留证券代码，并提供完整名称的可访问入口。选中状态不得仅由悬停色代替。

Figma 的 `TSP/StockTableRow` 是56px演示行，包含可复用 Price 实例；整行边框、行间距和示例列宽用于规范展示，不是现行表格DOM的逐像素复刻。代码里的 `estimateSize: () => 56` 是虚拟化初始估算，实际会测量行高，**不是所有列表的强制行高**。

窄屏保持表格局部横向滚动，不裁掉关键列或强迫所有数字换行。当前默认最小表宽为 `max(900, visibleColumns.length * 110)`，可通过 `minWidth` 调整；具体页面需按列信息量验收。

### 5.2 数字格式与数据单位

来源：[format.ts](../../frontend/src/lib/format.ts)。

| 输入 / 场景 | 显示或规则 |
| --- | --- |
| `fmtPct(0.0366)` | `+3.66%` |
| `fmtPct(-0.012)` | `-1.20%` |
| `fmtPct(0)` | `0.00%`；中性色 |
| `fmtPct(null)` | `—`，不能显示成0 |
| 股票价格 | `fmtAssetPrice(value, assetType)`；当前非ETF精度2位 |
| ETF价格 | 接口明确 `assetType === 'etf'` 时为3位 |
| 成交量 / 大数 | 复用对应 `fmtVolume`、`fmtBigNum`、`formatNumber` 或扩展列格式化规则；它们精度策略不同 |
| 涨跌颜色 | `priceColorClass(v)`：正值bull、负值bear、零/null/NaN为muted |

`fmtPct` 只接收小数制比例。已是百分数的字段应按其契约格式化，不能再乘100；禁止按数值大小猜测口径。数量的“股 / 手”、金额的“元 / 万 / 亿”来自业务契约，不能从视觉样例反推。

可复用的现有接口示例：

```tsx
import { fmtAssetPrice, fmtPct, priceColorClass } from '@/lib/format'

// changeRatio 已在数据边界确认是小数制；assetType 来自接口。
<>
<span className="num text-sm">{fmtAssetPrice(price, assetType)}</span>
<span className={`num text-sm ${priceColorClass(changeRatio)}`}>
  {fmtPct(changeRatio)}
</span>
</>
```

### 5.3 行情时效

来源：[quote-freshness.ts](../../frontend/src/lib/quote-freshness.ts)。Figma中的时间和日期是固定演示值。

| 状态 | 标签示例 | 颜色 |
| --- | --- | --- |
| live | 更新 15:00:03 / 实时行情 | muted；compact时隐藏 |
| delayed | 更新延迟 · 14:59:30 | warning |
| stale | 数据过期 · 12-04 | warning |
| historical | 历史行情 · 12-04 | muted |
| paused | 行情已暂停 | muted |
| disabled | 实时未开启 | muted |
| missing | 待行情 | warning |
| unknown / 默认 | 时间未确认 | warning |

现行组件使用12px Clock图标、4px间距、11px字号、20px行高。可见日期标签只显示月日；悬浮说明及可访问名称包含数据来源提供的 message 和完整 data_date（如2026-12-04）。无 freshness 时不显示，不能据此标记为“实时”。

实时刷新保留上次有效数据，过期时标明实际数据日期；不要短暂清空为0，也不要把历史行情重新包装成实时行情。

## 6. 图表配色

[theme.ts](../../frontend/src/lib/theme.ts) 提供 `useChartTheme()` 和 `chartTheme(theme)`。Canvas 图表使用该调色板；UI CSS 主题与图表颜色不是同一份值，不能认为切换CSS变量会自动更新所有图表。

| ChartTheme 字段 | 深色 | 浅色 |
| --- | --- | --- |
| `text` | `#A1A1AA` | `#71717A` |
| `textStrong` | `#E4E4E7` | `#27272A` |
| `grid` | `rgba(255,255,255,0.06)` | `rgba(0,0,0,0.06)` |
| `border` | `#27272A` | `#E4E4E7` |
| `crosshair` | `rgba(255,255,255,0.25)` | `rgba(0,0,0,0.3)` |
| `crosshairLabelBg` | `#333` | `#52525B` |
| `tooltipBg` | `rgba(24,24,27,0.95)` | `rgba(255,255,255,0.97)` |
| `tooltipBorder` | `rgba(255,255,255,0.1)` | `rgba(0,0,0,0.1)` |
| `tooltipText` | `#E4E4E7` | `#27272A` |
| `infoBarBg` | `rgba(39,39,42,0.6)` | `rgba(244,244,245,0.85)` |
| `zoomFill` | `rgba(255,255,255,0.06)` | `rgba(0,0,0,0.06)` |
| `fillSubtle` | `rgba(255,255,255,0.04)` | `rgba(0,0,0,0.04)` |

Figma变量保留了透明度及原始字段名，Code Syntax 使用 `chartTheme(theme).字段`，不伪造CSS变量。现行图表中还存在独立系列颜色，如 EChartsCandlestick 的 `#3B82F6`；本表只覆盖 ChartTheme，未宣称所有系列颜色已统一。

**建议规范：**网格与轴线保持弱层级，十字光标可辨认，tooltip同时标识日期、指标名、数值和单位。多个指标除颜色外用图例名称、线型区分；主题切换时重建依赖主题的 option，并检查价格轴、信息条和tooltip。

## 7. 页面状态与布局

以下为建议组合，底层仍使用现有组件和业务状态：

| 场景 | 内容 | 操作与行为 |
| --- | --- | --- |
| 初次加载 | 骨架 + “正在加载行情” | 不显示虚构0值；后续刷新保留有效内容 |
| 空数据 | 清晰标题 + 出现数据的条件 | 可提供“添加股票”等下一步 |
| 错误 | 错误说明 + 保留的可用数据 | 可重试；不能让toast成为唯一错误入口 |
| 禁用 | 不可用操作 + 原因 | 阻止提交；不能只降低透明度而不解释 |
| 缺少数据能力 | 缺少哪种能力 + 配置入口 | 引导数据源设置，不混入无关供应商套餐话术 |
| 数据过期 | 最近有效数值 + 时效与日期 | 允许刷新；不把旧值标为实时 |

建议页面结构：

| 页面 | 结构 |
| --- | --- |
| 看板 | 标题、日期、工具栏 → 概览卡片 → 图表与排行 |
| 列表 | 标题与筛选 → 数据表格 → 分页或结果说明 |
| 个股详情 | 证券身份、价格、时效 → 图表 → 分析内容 |
| 设置 | 分类导航 → 分组表单 → 保存与错误反馈 |

桌面按信息量分栏；窄屏优先单列、工具栏换行，弹窗在可用高度内滚动。页面缩放沿用现有根节点高度链，主布局用 `h-full/min-h-full`，不要自行引入 `h-screen` 破坏缩放。

图标沿用 `lucide-react` 与项目品牌图标；Figma使用了现有Lucide的 Close、Clock、Construction 矢量，并作为组件嵌套复用。一般操作图标建议16px，时效12px，空态40px；不得用emoji代替界面图标。

## 8. 待统一事项

| 差异 | 当前处理 | 后续实施要求 |
| --- | --- | --- |
| HSL与HEX注释不一致 | 规范按HSL精确换算 | 单独修正过时注释，避免改变实际色值 |
| Modal默认8px、SettingsModal为12px | 明确保留两种现行实现 | 视觉收敛应逐个调用场景验证 |
| 图表与UI主题值不同、系列色有硬编码 | 分别记录真实来源 | 统一前核对全部图表消费者 |
| 按钮 / 输入框尺寸分散 | 36px普通控件是建议；保留32px紧凑按钮 | 抽公共组件前先盘点调用方与交互 |
| 浅色对比度不足 | 展示现状与实测值 | 为关键文字和操作制定可访问颜色，再迁移 |
| Figma中文字体与客户端不同 | 标注Noto Sans SC替代 | 前端实页验证字宽、折行、缩放 |
| Figma Starter单模式限制 | 独立深浅集合 + Theme变体 | 合并集合时保留引用，不能直接删除旧集合 |

## 9. 开发验收与维护

每次涉及视觉的功能交付至少检查：

- 深色、浅色；常用桌面尺寸及窄屏；项目界面缩放。
- 中文长标题、长证券名、超长错误提示、数字位数增长；无重叠、误截断或不可达操作。
- 默认、悬停、键盘聚焦、禁用、加载；错误和提示不只依靠颜色。
- 空值、零值、正值、负值；股票/ETF精度；百分比口径与单位。
- 实时、延迟、历史、过期；切换证券/日期后不显示上个上下文的数据。
- 弹窗打开/关闭、焦点循环/恢复、内部滚动；表格横向滚动。
- 与任务相关的实际组件测试及构建，遵守[贡献指南](../../CONTRIBUTING.md)。

更新顺序：核对源码 → 更新本文及数值快照 → 更新Figma变量/组件/样例 → 检查实例与截图 → 在改动说明中记录仍未迁移的差异。生产值变更应注明原因和受影响页面。不要只更新其中一份，也不要把生成的网站HTML作为文档源。

本版只新增规范和文档入口，未改动业务页面、主题实现或React组件；未安装Storybook，未创建Code Connect映射。前端应通过本页的真实入口表接入现有代码。

## 10. 本版交付与验证记录

2026-12-05 完成的交付：

- Figma：3个页面、4个阅读画板；120个变量（含基础值、语义值和尺寸），52条语义别名，11个文字样式。
- 9个组件集、94个变体，另有2个关闭按钮与8个图标主组件；展示及组合内容使用实例。
- 已检查变量作用域、代码映射、别名目标、组件颜色与圆角绑定、嵌套实例、文字样式及阅读画板边界；4个画板均完成截图核对。
- 修复了变体实例沿用默认文案、长中文说明换行、行情图标主题绑定、月日显示格式和文档TSX片段问题。
- 文档本地链接、24个UI主题色值与24个图表主题字段已与源码核对，Figma深链接已写入文档网站。
- `pnpm exec vitest run src/lib/format.test.ts src/lib/quote-freshness.test.ts`：2个文件、13项测试通过。
- 文档TSX示例通过 TypeScript 语法转换检查；`uv run --with-requirements requirements-docs.txt mkdocs build --clean` 构建通过；`git diff --check` 通过。

验证限于规范资产、文档及引用的格式化/时效契约。未执行业务页面的跨浏览器回归或整站无障碍审计；本版没有运行时代码改动，未要求前端全量构建。
