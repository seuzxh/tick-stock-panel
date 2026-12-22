# 个人交易：Excel 导入验证与未完成项

2026-12-12 · 本地 `458f4762` 加未提交的交割单实现。**M0 部分实现，未通过验收。** 仅用合成工作簿和临时数据库，真实券商模板不在本次范围。

[主需求与阶段](../requirements/personal-strategy-shadow-account-requirements.md) · [EX 与 QA 场景定义](../requirements/excel-delivery-import-review.md)

## 界面如何接入 TSP

“个人交易”是 [TSP 二次开发指南](../development/secondary-development.md) 中的 L2 前端源码扩展，随前端构建发布。它注册独立页面和导航，不是运行时页面包，也没有在策略页或模拟盘内部挂载插槽。

| 环节 | 当前实现 |
| --- | --- |
| 发现 | `frontend/src/main.tsx:79` 在加载路由前初始化扩展；`frontend/src/extensions/bootstrap.ts:4` 扫描 `../custom/*/extension.tsx`。 |
| 注册 | `frontend/src/custom/delivery/extension.tsx:7` 声明 `official.delivery-import`、`routes` 和 `navigation`，按需加载 `Page.tsx`。`frontend/src/router.tsx:148` 和 `frontend/src/lib/navigation.ts:35` 分别接入路由和菜单。 |
| 交互 | 页面复用 `PageHeader`、主题和 TanStack Query，上传、核对表格、结果和批次列表由扩展自行实现。共享 `frontend/src/lib/api.ts:5939` 与 `frontend/src/lib/queryKeys.ts:189` 也有改动。 |
| 保存 | `backend/app/custom/delivery_import_extension.py` 注册 `/api/custom/delivery-import`，启动后使用数据目录下的 `user_data/extensions/delivery_import/delivery.sqlite`。当前写入链路不调用模拟撮合。 |

## 首轮阻断问题与修复复测

以下保留修复前的复现记录，行号对应修复前工作区。除第一项外，显式传入 `sheet=交割单`，每组使用独立账户。后端文件位置相对 `backend/app/custom/_delivery_import/`。

| 优先级 / 场景 | 修复前输入与实际结果 | 验收目标 |
| --- | --- | --- |
| P1 · QA-01、03 | 按页面默认请求不传 `sheet`，单表含表头及两条成交，返回 422，误列 `Sheet1` 至 `Sheet3`。`parser.py:102` 把单个数据帧的长度当成表数。 | 单表直接预览；多表展示真实名称并可选。增加不传 `sheet` 的接口及页面联调测试。 |
| P1 · QA-09、11 | 两条同值无编号买入，首次只写 1 条，另 1 条疑似重复被跳过；原文件重传又新增 1 条，现金变动从 −1055 变为 −2110。`routes.py:140` 仅阻断普通待核对行。 | 疑似项先核对，不静默丢弃合法分笔；同批内容再次上传不改变账本。 |
| P1 · QA-13 | 同账户同编号，将费用从 5 改为 8，预览判为重复，提交新增 0 条且无更正提示。见 `parser.py:321`。 | 区分相同内容和编号冲突，核对来源作用域；显示差异，确认后只计一次并可追溯。 |
| P1 · QA-15 | 在事件写入后模拟 `update_import` 抛出 `OSError`，批次仍为 `preview`，正式事件已可查到 2 条。见 `routes.py:151`。 | 账本和批次在同一事务生效，失败保持旧状态；并发、重启及响应丢失后可查结果、可安全重试。 |
| P1 · QA-20、34 | 2001 笔不同编号买入，每笔净现金 −1055，事件数 2001，汇总为 −2110000，正确值 −2111055。`routes.py:178` 只取 2000 条。 | 汇总覆盖全量有效事件，独立验证现金及数量，不受明细分页限制。 |

复测结果（合成样本，五项均已补回归）：

- 读取工作簿真实表名；单表直接预览，多表选定后预览。页面每页显示 100 行，可筛选待核对项，提交范围仍为整批。
- 无编号同值分笔要求明确选择。两笔均保留后，相同文件同账户同表重传新增 0 条；日期重叠的新文件可跳过已识别的疑似项。合同编号和泛称“编号”不作为可靠成交身份。
- 同账户同成交编号但原行内容不同，显示冲突与原数量、价格、金额、费用，拒绝整批提交。不会直接覆盖旧账；更正与冲销仍待开发。
- 使用 SQLite 触发器模拟批次更新失败，成交写入随事务回滚；移除故障后可重试。两份预览中一份先入账，另一份因版本过期被拒绝。旧版暂存预览需重新上传。
- 2001 笔买入汇总净现金 −2111055、数量变动 200100，明细分页不再限制汇总。

## 其他未完成项

以下来自源码检查，尚未全部执行故障或界面复现。按建议处理顺序排列。

| 阶段 | 缺口及完成条件 |
| --- | --- |
| M0 · 字段与账务 | 支持工作表、表头行及字段映射核对；保留实际来源行。区分发生与成交时间、市场与股东账号、成交额与净额。验证资产、单位、币种、费用方向及金额精度，缺费用不把成交额展示成完整净现金。 |
| M0 · 核对与恢复 | 补账户创建入口、已入账逐笔查询界面、冲正与期初补录、逐行决定审计及提交结果未知时的批次核实。验证大文件整批预览的资源开销、并发与重启恢复。 |
| M0 · 数据留存 | Excel 临时副本在解析后清理，但预览 JSON 含原始行，页面取消仅清空前端状态。补取消、过期及失败清理，核实权限、日志脱敏、解压规模与资源限制。 |
| M0 · 分析资格 | `store.py` 按已接受条数或期初事件粗略标记可用性。需分开核实期初现金、数量、成本、现金流、历史价格和覆盖区间；净变动不等于当前持仓，保存记录不等于可以计算画像或收益。 |
| M1 · QA-27–29 | 尚无个人画像证据、风格优先候选与历史验证衔接。验证信息可得时点、样本与反证，分离探索和验证区间。 |
| M2 · QA-30–33 | 尚无真实账户和独立影子实验关联、版本及共同区间对照。验证真实导入不触发跟单，明确起始资金、持仓和费用差异。 |

## 验证证据

- 后端：`uv run --no-sync pytest tests/test_delivery_import.py tests/test_extensions.py tests/test_import_center.py tests/test_paper_api.py tests/test_paper_trading.py tests/test_paper_execution_extension.py -q`，121 项通过，含交割单 26 项；相关 Ruff 检查通过。
- 前端：`pnpm vitest run`，135 个文件、1017 项通过（含交割单页面 6 项）；`pnpm build` 通过。
- Chrome 158.0.8127.108 无头联调：Vite 单独挂载交割单页面，浏览器请求转交 FastAPI TestClient 与临时 SQLite。单表新增 2 条、重传新增 0 条；390 像素宽度选择多表中的交割单，手工保留同值分笔新增 2 条，库内共 4 条。
- 未验证完整宿主登录与导航、Windows/macOS 安装包、性能基准或全部 34 项场景。真实券商模板暂不纳入。

## 安装包验证（2026-12-15，macOS arm64）

本地按发布流程构建可安装应用，未使用真实券商模板。

- 环境：macOS 15.7.7、arm64、Node 22.17.1、pnpm 10.13.1、uv 0.7.6、Python 3.12。
- 依赖同步：`uv sync --frozen --no-editable --no-dev --extra desktop --extra open-data --extra legacy-cpu`，再安装 `pyinstaller==6.22.3`。
- 构建：`pyinstaller packaging/tsp.spec --noconfirm` 产出 `backend/dist/TSP.app`；生成 `upgrade_manifest.json` 后 `codesign --verify --deep --strict` 通过。
- 安装包：用 `hdiutil` 生成 `TSP-macos-arm64-0.4.4-3.dmg`（约 272 MiB，UDZO 压缩），挂载后再次校验签名通过。
- 扩展核对：打包产物中的 `app/custom/delivery_import_extension.py` 可导入，`EXTENSION_ID=tsp.delivery-import`，`_delivery_import` 的 SQLite 存储可创建真实账户，确认交割单扩展未被 PyInstaller 遗漏。
- 冒烟：桌面后端可启动并监听本地端口。本机已有另一个 TSP 实例占用 3018，因此接口联调用临时库离线验证，未覆盖带访问密码的完整宿主导航。
- 未验证：Intel x86_64、Windows Inno Setup 安装包、Linux 包、真实拖拽安装后的首次向导与数据目录迁移。
