# GXQuotes 切换后的交易日判定

QUANT-144 已移除交易日探针的 TickFlow 请求。
证据不足返回不确定状态。GXQuotes 日 K 不作权威日历。

## 输入与依据

- 代码基准：`2b1dfeedb56499ac1bf483f0802085df210ca8a1`。
- 方案版本：`2b9be6adb4c70c75667d8064c9d60033c9109e3e`。
  该版本的 `docs/gxquotes-integration-research.md` 第 4、6 节确认 I4：
  fuyao 日历不可用时返回不可用，不使用 TickFlow 快照。
- QUANT-119 的用户确认：2026-11-28 02:52 UTC。
  原评论 `01a22011-17ca-784d-927d-fd7dcf2d4438`。
- QUANT-120 清单附件：`01a21d78-4027-7862-a166-755e02d1e495`。
  第 2 节交易日历条目明确：空行情不能证明休市。
  此附件是早期核验版本，未声称取得最终复审版本。
- `backend/app/plugins/fuyao/client.py:181`：
  日历窗口为近一年，无日期参数。
- `backend/app/plugins/fuyao/provider.py:1071`：
  返回日期集合，不携带覆盖范围和完整性元数据。

## 实现与契约

采用直接修改核心源码的 L3 方案。
现有插件不能关闭宿主硬编码的快照探测。
保留函数签名和内存缓存，不新增依赖。

`is_trading_day(now)` 和 `cached_verdict(now)`：
时区值转换为北京时间；无时区值按北京墙钟解释。

| 输入证据 | 返回 | 说明 |
| --- | --- | --- |
| 北京时间周六、周日 | `False` | 沿用 A 股周末规则，不发请求 |
| 日历包含目标日 | `True` | 依据已配置的 fuyao 日历 |
| 日历首尾日期之间缺少目标日 | `False` | 依赖该日历区间完整的既有契约 |
| 日历为空、未配置、异常、含无效日期 | `None` | 不改用其他行情源 |
| 目标日早于首日或晚于末日 | `None` | 无覆盖元数据，不推断休市 |
| GXQuotes 日 K 缺失或存在 | 不参与 | 行情日期索引不升级为日历 |

当日节假日可能晚于返回集合末日，故返回不确定状态。
这是保守限制，不能宣称已识别全部节假日。
供应商若静默漏掉区间内某日，现有契约仍无法识别。
未来需带完整性与有效区间的日历契约才能消除该风险。

原快照探测在 09:40 后把旧时间戳当作休市。
它既可能误判数据中断，也绕过了行情源选择。
本次移除整条请求路径。

## 调用入口

所有调用方均显式判断 `is False`，无需改返回类型。

| 调用方 | 不确定状态的实际处理 |
| --- | --- |
| `quote_service._holiday_gate` | 允许后续时段门控与行情拉取 |
| `minute_refresh._gate_reason` | 不返回 `holiday`；能力及时段检查仍有效 |
| `abnormal_moves._is_closed_session` | 不标记休市 |
| `ext_pull.PullScheduler` 两个调度入口 | 不按非交易日跳过；原调度条件仍有效 |
| `api/kline.py` 两处分时入口 | 不因不确定状态触发休市回看 |
| `api/indices.py` 分时入口 | 不因不确定状态切换历史日期 |
| `quote_freshness.QuoteFreshness` | 保留缺失、过期、延迟检查 |

允许轮询不等于确认交易日。
这些入口仍按各自能力路由拉取行情。
本单只保证交易日探针不请求 TickFlow。
其他入口的跨源处置属于兄弟任务。

## 缓存、恢复与兼容性

仅影响交易日探针内存缓存。
交易日、休市、不确定状态的缓存期限分别为：
3600 秒、1800 秒、300 秒。
跨北京时间日期自然失效。
`cached_verdict` 只读，不启动请求。
并发探测仍由 `SharedWork` 合并。
等待超时返回不确定状态，不额外请求上游。
重置后，旧探测结果不得重新写入缓存。

不改数据库、配置、行情文件和前端接口。
重启即可清除旧探针结论，无数据迁移。
回滚本补丁会恢复 TickFlow 探测，不符合本项目禁回退要求。
如需回滚，应先停用相关轮询，再单独审批部署操作。

## 验证

2026-11-28，本地 Linux、Python 3.13.15。
均为隔离测试，不使用生产凭据。

原代码的 18 个既有测试通过。
新增回归在原代码得到：5 失败、1 通过。
失败覆盖隐式请求、过期或错误日历和时区边界。

修复后运行：

```bash
cd backend
uv run --frozen --extra dev pytest tests/test_trading_day.py tests/test_minute_refresh.py tests/test_quote_freshness.py tests/test_ext_pull_schedule_time.py tests/test_ext_pull_time_window.py tests/test_ext_pull_schedule_seconds.py tests/test_shared_work.py tests/test_abnormal_moves.py tests/test_custom_provider_indices.py -q
uv run --frozen --extra dev ruff check app/services/trading_day.py tests/test_trading_day.py
```

已验证：155 passed；交易日模块及测试的 Ruff 检查通过。
`git diff --check` 通过。
`quote_service.py` 仅更新过期说明，其 Ruff 有 8 项既有告警。
通过 `git show HEAD:backend/app/services/quote_service.py` 管道复查，
原版本的告警位置和规则完全相同，本次没有新增。
全文件静态检查因此未全绿，未扩展修改这些历史问题。
交易日专用测试共 27 个。
覆盖周末、合成节假日、日历首尾、空数据、异常、
短期缓存、跨日、并发等待、重置中断和恢复。
合成节假日不是对实际交易所休市日期的核验。

未验证：真实日历完整性、生产网关、浏览器、全链路部署。
无前端改动，未执行前端构建。
独立引擎日历不属于本函数调用链，本单不修改。

## 审核记录

开发自检已完成；任务审核待 Review Agent 执行。
未合并，未部署。全链路核验交给 QUANT-124。
