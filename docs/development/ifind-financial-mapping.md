# iFinD A 股财务字段核验

**T06 已核对 Fuyao 的 35 个规范字段。** 资产负债表 7 列、现金流量表 5 列已实现；利润表 11 列与最新指标 10 列有可用样本。`financial_expense` 已决定按报表格式选择一般企业或银行利息科目，`bps` 保留同一交易日价格/PB 推导。样本相符不等于全市场旧源对账通过。iFinD 仍不声明 `financial`，不自动更改存储、历史数据或路由。核验日期为 2026-12-11，TSP 基线为 `43c70892`；T07b 于 2026-12-12 补充分流实现与真实两股最新期验证。

## 请求、单位和样本

正式接口为 iFinD HTTP `POST /api/v1/basic_data_service`（THS_BD）。开发阶段以 A 股指标检索和基础函数参数字典确认英文代码与顺序。实现应固定已验收的映射，不调用检索工具。检查业务 `errorcode`，按 `tables[].thscode` 对齐证券，读 `table[指标代码]` 的单元素数组。金额和指标样本是 JSON number，缺值是 JSON null，实际披露日是 `YYYYMMDD` 字符串或 null。`period_end` 来自显式请求报告期，响应没有独立的报告期列。[iFinD HTTP 接口与超级命令说明](https://quantapi.51ifind.com/gwstatic/static/ds_web/quantapi-web/help-center/deploy.html)

以下参数标记以字典和实测为准：

| 标记 | 有序 `indiparams` |
| --- | --- |
| `D,C` | `[YYYYMMDD, "1"]`，依次为报告期和报表类型。`1` 普通合并、`2` 母公司、`3` 调整后合并、`4` 调整后母公司。生产候选固定 `1`，其余不得隐式回退。 |
| `D` | `[YYYYMMDD]`，仅报告期，无合并/调整参数。 |
| `TD` / `TD,T,RD` | 估值日 `["YYYY-MM-DD"]` / 原始收盘 `["YYYY-MM-DD", "0", "YYYY-MM-DD"]`，依次为交易日期、不复权、复权参考日期。 |

```json
{
  "codes": "600519.SH,601998.SH",
  "indipara": [
    {"indicator": "ths_np_stock", "indiparams": ["20241231", "1"]},
    {"indicator": "ths_regular_report_actual_dd_stock", "indiparams": ["20241231"]}
  ]
}
```

下表数值默认来自贵州茅台 2024 年合并年报样本。完整指标组另查了茅台和中信银行的 2026 中报、三季报，以及冰轮环境 2024 中报、贝特瑞 2024 年报。使用股票检索返回的 `835185.NQ` 可取到贝特瑞年报，`announce_date=2025-04-15`，并非 2025-02-27 业绩快报；未确认部署证券目录的北交所代码别名和旧代码迁移。金额均按人民币元，无万/百万倍数转换；EPS 为元/股，而非元。[贵州茅台 2024 年年报](https://static.cninfo.com.cn/finalpage/2025-04-03/1222993920.PDF) · [中信银行 2024 年年报](https://static.cninfo.com.cn/finalpage/2025-03-27/1222911392.PDF) · [冰轮环境 2024 年中报](https://static.cninfo.com.cn/finalpage/2024-08-21/1220922980.PDF) · [贝特瑞 2024 年年报](https://static.cninfo.com.cn/finalpage/2025-04-15/1223104318.PDF) · [贝特瑞业绩快报](https://static.cninfo.com.cn/finalpage/2025-02-27/1222663635.PDF)

### 利润表 `income`（12 列）

均为 `D,C`。利润与收入为从年初至该报告期的累计值，不是单季度差分。`revenue` 是营业收入，例中不包含财务子公司利息收入，不能用营业总收入替代。旧源的字段名和口径见 [Fuyao 官方三表](https://fuyao.aicubes.cn/docs/api-reference/financials/) 和 [TSP 旧映射](../../backend/app/plugins/fuyao/provider.py)。

| 规范列 ← Fuyao 字段 | iFinD 正式代码 | 样本值及状态 |
| --- | --- | --- |
| `revenue` ← `operating_income` | `ths_revenue_stock` | 170,899,152,276.34 元，已核。同年营业**总**收入为 174,144,069,958.25 元。 |
| `operating_cost` ← `operating_costs` | `ths_operating_cost_stock` | 13,789,482,367.98 元，已核。 |
| `selling_expense` ← `sales_fee` | `ths_sales_fee_stock` | 5,639,300,059.49 元，已核。 |
| `admin_expense` ← `manage_fee` | `ths_manage_fee_stock` | 9,315,650,060.38 元，已核。 |
| `rd_expense` ← `research_and_development_expenses` | `ths_rad_cost_sum_stock` | 218,375,472.87 元，已核。 |
| `operating_profit` ← `operating_profit` | `ths_op_stock` | 119,688,579,453.23 元，已核。 |
| `financial_expense` ← `interest_expenses` | `ths_interest_payout_stock`、`ths_finance_cost_interest_fee_stock`、`ths_financing_expenses_stock` | 已决定：按同报告期 `ths_statement_format_stock`，一般企业取财务费用子项利息费用，商业银行取利息支出；其他格式留空。不得混用或取全额财务费用。T07b 已实现并通过茅台、中信银行最新期实测。 |
| `total_profit` ← `profit_total` | `ths_total_profit_stock` | 119,638,578,194.46 元，已核。 |
| `income_tax` ← `income_tax_expense` | `ths_income_tax_cost_stock` | 30,303,850,168.56 元，已核。 |
| `net_income` ← `net_profit` | `ths_np_stock` | 89,334,728,025.90 元，已核，含少数股东损益。 |
| `net_income_attributable` ← `parent_holder_net_profit` | `ths_np_atoopc_stock` | 86,228,146,421.62 元，已核。 |
| `basic_eps` ← `basic_eps` | `ths_basic_eps_stock` | 68.64 元/股，已核。财务分析候选 `ths_basic_eps_new_stock` 同参数，在已查样本同值，利润表优先用报表指标。 |

中信银行 2026 中报的 `ths_interest_payout_stock=61,199,000,000` 元，与旧映射的稀疏列测试样本一致。另外两个费用指标对中信银行返回 null。茅台 2024 年三者分别为 105,127,802.03、14,474,584.09、−1,470,219,863.34 元，分别对应年报中的三条不同科目。正式替换前需用旧接口的同标的同期样本核对 `interest_expenses` 在非银行是否为空、金额与符号，或明确批准保留旧代理含义、让有歧义的格留空。不得用全额财务费用填原列，也不得将两类利息合并。该旧映射测试不是本次旧源在线抓取。[茅台 2024 年报合并利润表](https://static.cninfo.com.cn/finalpage/2025-04-03/1222993920.PDF#page=63) · [旧映射稀疏列测试](../../backend/tests/test_fuyao_financial.py)

### 资产负债表 `balance_sheet`（7 列）

均为 `D,C`、期末余额。中信银行样本没有流动/非流动拆分，货币资金和应收账款同样为空，保留 null。`cash_and_equivalents` 沿用旧字段定义取资产负债表的**货币资金**，不是现金流量表的期末现金及现金等价物余额。

| 规范列 ← Fuyao 字段 | iFinD 正式代码 | 样本值及状态 |
| --- | --- | --- |
| `total_assets` ← `assets_total` | `ths_total_assets_stock` | 298,944,579,918.70 元，已核。 |
| `total_current_assets` ← `total_current_assets` | `ths_total_current_assets_stock` | 251,726,674,636.66 元，已核。 |
| `total_non_current_assets` ← `non_current_nets_total` | `ths_total_noncurrent_assets_stock` | 47,217,905,282.04 元，已核。 |
| `cash_and_equivalents` ← `cash` | `ths_currency_fund_stock` | 59,295,822,956.89 元，已核。 |
| `accounts_receivable` ← `accounts_receivable` | `ths_account_receivable_stock` | 18,974,192.75 元，已核。不是应收票据及应收账款合计。 |
| `total_liabilities` ← `total_debt` | `ths_total_liab_stock` | 56,933,264,798.10 元，已核。不是有息债务。 |
| `total_equity` ← `holder_equity_total` | `ths_total_owner_equity_stock` | 242,011,315,120.60 元，已核。不是归母权益。 |

### 现金流量表 `cash_flow`（5 列）

均为 `D,C`、年初至报告期末累计。净额保留正负。`capex` 取报表支付的现金原值，不反转符号，不用投资活动净额代替。`net_cash_change` 使用已含汇率变动影响的披露项目，不能直接把前三项相加。

| 规范列 ← Fuyao 字段 | iFinD 正式代码 | 样本值及状态 |
| --- | --- | --- |
| `net_operating_cash_flow` ← `act_cash_flow_net` | `ths_ncf_from_oa_stock` | 92,463,692,168.43 元，已核。 |
| `net_investing_cash_flow` ← `invest_cash_flow_net` | `ths_ncf_from_ia_stock` | −1,785,202,630.71 元，已核。 |
| `net_financing_cash_flow` ← `financing_cash_flow_net` | `ths_ncf_from_fa_stock` | −71,067,506,484.81 元，已核。 |
| `capex` ← `pay_fixed_assets_etc_cash` | `ths_cash_paid_for_assets_stock` | 4,678,712,053.56 元，已核。含购建其他长期资产支付的现金。 |
| `net_cash_change` ← `cash_equivalents_net_addition` | `ths_net_increase_in_cce_stock` | 19,609,900,305.36 元，已核。 |

### 核心指标 `metrics`（11 列）

Fuyao 先找各股最新利润表，再用同报告期查询指标，`latest_only=False` 也不会补历史指标；`eps_basic` 跟随利润表，另从估值与价格快照推导 `bps`。iFinD 报告类指标应绑定同一个已披露利润表报告期。TSP Provider、API、前端和回测阈值都使用**百分点**（`89.5552` 表示 `89.5552%`），不是实时行情的 `0.895552`。财务发布层会将非 AKShare 百分比列转换为小数保存于最新视图，再转回百分点供读取。版本证据对非 AKShare 保留 Provider 百分点。`inventory_turnover` 是次，不随这八个百分比字段缩放。[Fuyao 指标说明](https://fuyao.aicubes.cn/docs/api-reference/financial-indicators/) · [TSP 财务契约](custom-data-source.md#financial-必填) · [发布/读取转换](../../backend/app/services/financial_versions.py) · [前端显示](../../frontend/src/components/financials/StockFinancialDetail.tsx) · [回测基本面因子](../../backend/app/backtest/fundamentals.py)

| 规范列 ← Fuyao 字段 | iFinD 正式代码与参数 | 样本值及状态 |
| --- | --- | --- |
| `roe` ← `index_weighted_avg_roe` | `ths_roe_wgt_stock` `D,C` | 36.02 个百分点，已核，加权而非摊薄。茅台 2026 中报 16.75，与旧测试一致。 |
| `roa` ← `total_assets_net_ratio` | `ths_net_interest_of_ta_stock` `D` | 31.2554 个百分点，已核。茅台 2024 样本等于净利润 / 平均总资产 × 100。 |
| `gross_margin` ← `sale_gross_margin` | `ths_gross_selling_rate_stock` `D` | 91.9312 个百分点，已核。茅台 2026 中报 89.5552，与旧测试一致。 |
| `net_margin` ← `sale_net_interest_ratio` | `ths_net_sales_rate_stock` `D` | 52.2734 个百分点，已核。茅台样本用净利润而非归母净利润作分子。 |
| `debt_to_asset_ratio` ← `assets_debt_ratio` | `ths_asset_liab_ratio_stock` `D` | 19.0448 个百分点，已核，与期末总负债 / 总资产相符。 |
| `revenue_yoy` ← `calculate_operating_income_yoy_growth_ratio` | `ths_or_yoy_stock` `D` | 15.712 个百分点，已核，累计营业收入同报告期同比，不是单季或营业总收入同比。 |
| `net_income_yoy` ← `calculate_parent_holder_net_profit_yoy_growth_ratio` | `ths_np_atsopc_yoy_stock` `D` | 15.38 个百分点，已核。旧源实际用归母净利润同比，不用净利润同比 `ths_np_yoy_stock`。 |
| `operating_cash_to_revenue` ← `operating_cash_flow_net_divide_income` | `ths_ncf_from_oa_to_revenue_stock` `D` | 54.1042 个百分点，已核。冰轮 2024 中报 −7.7197，中信银行 2026 中报 211.1253。保留负值和大于 100% 的值。 |
| `inventory_turnover` ← `inventory_turnover_ratio` | `ths_inventory_turnover_stock` `D` | 0.2737 次，已核，保留原次值、不乘 100、不默认为年化。中信银行样本为 null。 |
| `eps_basic` ← 最新利润表 `basic_eps` | 复用 `ths_basic_eps_stock` `D,C` | 68.64 元/股，已核。与 `income.basic_eps` 用同一值、同一报告期。 |
| `bps` ← 快照 `last_price / pb_mrq` | `ths_bps_stock` `D,C`，另实测 `ths_pb_mrq_stock` `TD` 与 `ths_close_price_stock` `TD,T,RD` | 已决定保留价格/PB 推导；T08 使用同一已结束交易日并记录 `bps_valuation_date`。直接报表 BPS 与该契约不等价，不用于兜底。 |

按同一交易日算 `原始收盘 / PB(MRQ)`，2025-06-27 茅台得 205.666530，对应已披露 2025Q1 的 205.6665 元/股；中信银行是 12.642321 对 12.64。2026-12-10 用已披露 2026Q3 对比，是茅台 216.949630 对 216.9496、中信银行 13.632021 对 13.63。现有茅台 2026 中报旧测试用 `1297.4 / 6.455055`，近似 iFinD 固定报告期的 200.9898。这些近似只支持样本，不证明除权、回购、增发、停牌或两快照异步时的分母相同。Fuyao 更没有保证所有估值项同时更新。最小兼容方案是另验同证券、同一时间基准的原始价/PB：检查两腿时间、报告期、零值/空值和股本变动，失败则只留空 BPS。若改用正式报告期 BPS，应先批准口径变化并回归 `pb_latest`，禁止悄悄替代。上述 iFinD 日收盘复核不等同于验证实时估值快照。[Fuyao 估值时间与 MRQ 说明](https://fuyao.aicubes.cn/docs/api-reference/valuations/) · [旧 BPS 测试](../../backend/tests/test_fuyao_financial.py)

## 报告期、披露日和修订

1. 显式 `D` 请求季度末（含年报），同证券同报告期另取 `ths_regular_report_actual_dd_stock` `D` 作为实际披露日。年报 2024-12-31 的实际披露分别为茅台 `20250403`、中信银行 `20250327`。两只股票在 2024Q4 至 2026Q3 八个连续报告期均返回披露日及各表一个核对字段；2026Q4 全部 null。字典 `D=8` 是最新一期 MRQ，样本 `D=8` 与显式 2026Q3 同值，但无期末列，不把它作为存储键。最新三表按各股最近一份实际披露有效表选取，历史每表最多八期有效报告，遇新上市、未披露、稀疏季度不补造空报告。指标仅使用最新有效利润表期。完整全市场覆盖及稀疏标的窗口是实施验收项。
2. 在一个请求把 `ths_regular_report_actual_dd_stock` 分别设为 `20250331` 与 `20250630`，虽然 `errorcode=0` 和 `dataVol=2`，茅台响应仅保留同名键的末值 `20250813`。应按报告期拆请求、批量证券，不在同一个请求塞入同一指标的多个报告期。适配器应核对回传证券、字段和单元素形状，区分明确为空与缺报、权限和传输失败。不能把整行异常变成虚构零值，或在一股一表仅部分报告期成功时把它当作历史完整。[财务同步和批次状态](../../backend/app/services/financial_sync.py)
3. 冰轮环境 2023 中报普通合并（`C=1`）营收 3,652,061,794.34 元、归母净利 371,452,611.27 元，`C=3` 分别为 3,653,142,776.83 元、374,108,300.33 元，均与发行人 2024-08-21 公告的调整前后值一致。**两次响应的实际披露日都是 `20230831`**，不能用这个日期标记重述版本的可知时点。不把 `D` 单参指标或任一 BD 模式宣称为完整 PIT；此前的 `ths_np_pit_stock` 映射尚无可用参数定义，未套用普通模板。[iFinD 官方 FAQ](https://quantapi.51ifind.com/gwstatic/static/ds_web/quantapi-web/help-center/faq.html) · [冰轮环境 2024 中报追溯重述表](https://static.cninfo.com.cn/finalpage/2024-08-21/1220922980.PDF#page=7)
4. 使用现有 `financial_sync` → `publish_versions`。按实际收到有效快照时刻记录 `observed_at`，不要用披露日回填。`financial_versions` 只让具备合法 `period_end`、`announce_date`、`observed_at` 的版本进入历史读取，按这些时间与可信 `revision_date` 的最大值选入。只有日期的边界从北京时间次日零点起算，日频面板再将非零点的可知时间推到下一零点；同内容重抓保留首次观察，迟到旧修订不覆盖新修订。无证据的旧数据可供展示，不进入历史因子。当前方案可以保守保留实地观测到的版本，但不能按初次披露日回填今日快照，也不自动获取历史各次重述。[版本规则及原子发布](../../backend/app/services/financial_versions.py) · [版本边界测试](../../backend/tests/test_financial_versions.py)

## 扩展列与落地范围

旧 Provider 对三表透传未映射的数字列，对指标透传未知的非空 `index_id`。典型列包括 `operating_expenses`、`pay_dividends_profits_interest_cash`、`fixed_asset_invest_expansion_ratio` 和银行 metrics 中同名的 `financial_expense`。在 `backend/app`、`frontend/src`、`packages` 中检索这些名字和财务调用点，未见业务代码按这些透传字段做固定读取（利润表规范列 `financial_expense` 另计）。但财务 HTTP API 序列化**整行**，助手、AI 财务/个股分析也会读入部分整行，旧字段可能已经出现在外部调用或报告里。未知部署的私有策略、插件和调用方是**切源或退役的确认项**，不阻断规范三表适配开发。[旧透传测试](../../backend/tests/test_fuyao_financial.py) · [财务 API](../../backend/app/api/financials.py) · [助手读取](../../backend/app/custom/assistant/tools.py) · [AI 财务分析](../../backend/app/services/financial_analyzer.py) · [个股分析](../../backend/app/services/stock_analyzer.py)

现有最新展示按证券、报告期逐列取最新非空，旧透传值在已有报告期可保留，新报告期不会自动获得它们。这不是跨源补查，历史研究读的是已提交的单源整版证据，不能拿展示合并行充当 PIT。T07/T08 保持现有 Parquet 路径、版本索引和 `financials` 查询键，不设新迁移；未经确认不改写或删除旧数据。手动同步沿用 `/api/financials/status` 轮询和 TanStack Query 失效，不另造财务 SSE。未来退役前仅在已授权的部署检查扩展列和回滚快照。部分批次失败时，失败证券保留旧数据，成功证券仍可发布，整体状态标为 `partial`。所选源不可用时不静默切源。[同步、合并及状态](../../backend/app/services/financial_sync.py) · [前端财务查询与失效](../../frontend/src/lib/useFinancials.ts)

## 后续验收与决策

| 范围 | 可以继续 | 尚需确认 |
| --- | --- | --- |
| T07 资产负债表、现金流量表 | 按上表独立实现，保持不对外宣告 `financial`。 | 验证最近 1/8 期、精度、稀疏列、重复键、漏组、无权限或分批失败，确保有数据不等于历史收齐。 |
| T07 利润表 | 其余 11 列可先落适配与测试。 | 决定 `financial_expense` 如何保留旧利息代理含义及行业空值，或以明确取舍保留空列；否则不能称 12 列完整。 |
| T08 最新指标 | EPS 和 9 个指标可按已核映射准备，不扩展指标历史。正式交付仍待 T07 验收。 | 决定 BPS 用同一估值基准反推还是批准改为报告值，必要时留空；核对负同比基数、周转率年化差异及各股最新报告期；否则不声明四类共同可替换。 |
| 部署和退役 | 继续使用既有 Provider、能力矩阵和版本发布路径，不实现 `shares`。 | 对账实际账号权限、标的覆盖、扩展列消费；如要求补历史修订，需正式可执行的 PIT/修订时间命令与样本。确认前不退休旧源。 |

本次为 L2 Provider 接入的证据准备，不改变任何核心行为。试用账户实测权限制为基础函数最近 5 年、单请求 200,000 单元格、与日期序列和专题报表共用 5,000,000 单元格/周，默认函数 10 请求/秒、账号 20 请求/秒；本次正式请求累计 `dataVol=396`。若以 5,600 只股票估算三表 8 期首轮上限，含每表单独拉披露日约 121 万单元格，未含重试、缺期补查与指标。须以目标部署的当前额度和授权为准，尚未测全市场耗时、最终订阅费用、许可及交付 SLA。[iFinD 接口权限说明](https://quantapi.51ifind.com/gwstatic/static/ds_web/quantapi-web/help-center/permission.html)
