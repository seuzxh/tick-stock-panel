# 合成参考数据与复现说明

## 样例性质

全部为人为构造的最小样例，不是 gxquotes 返回值、实际交易数据或生产目录导出。使用真实项目函数做规范化、复权、分钟合并及视图注册；指数/ETF 复用价格形状仅为验证 Schema，不能当成真实市场行情。

文件：[storage-inspection.json](examples/storage-inspection.json)。其 source_revision 和 versions 记录实际执行基线。

| JSON 区域 | 用途 |
| --- | --- |
| inputs.daily | 历史原始字段：ts_code、trade_date、vol、amt |
| normalized_daily | 历史规范化后的 8 列结果 |
| inputs.realtime / realtime_daily | 标准快照记录转为当日日线，保留 quote_ts |
| inputs.factor | 单次除权比率输入，不是累计调整系数 |
| inputs.minute | UTC epoch 毫秒转北京墙钟，包含 amount=null |
| inputs.instruments | 嵌套 ext 维表输入 |
| enriched_storage | 经真实计算、裁剪后的历史存储记录 |
| read_contracts | 从 app/parquet.py 读取的实际 Schema 常量 |
| files | 每个合成文件的 Polars／Arrow Schema 与记录文本 |
| views | 27 个实例视图的 DESCRIBE 与最多 3 行查询结果 |
| checks | 单独边界场景的断言结果 |
| research_index | 独立 SQLite 索引的 DDL、PRAGMA、外键和空库 metadata |

所有 files/views 记录均在后续边界实验前截取；边界实验会修改临时文件，因此 checks 中的 10.25 等变化不应反向覆盖初始样例的 10.0。

## 一组可追踪数据

| 阶段 | 11 月 26 日 | 11 月 27 日 |
| --- | --- | --- |
| 原始日线 close | 10.0 | 5.5 |
| 当日事件 ex_factor | 无 | 2.0 |
| 前复权 close | 5.0 | 5.5 |
| raw_close | 10.0 | 5.5 |
| volume（手） | 100 | 200 |
| float_shares（股） | 1,000,000 | 1,000,000 |
| turnover_rate（百分数） | 1.0 | 2.0 |

历史路径不注入 quote_ts，因此该组 enriched 文件仅 14 列。另一个 realtime 样例 timestamp 为 `1795743000000`，映射到 quote_ts 并归属北京 2026-11-27；相同价格但旧日 timestamp 的记录被过滤。

分钟样例将 `1795743000000` 转换成 `2026-11-27 09:30:00`，物理 Datetime(us) 无时区；amount 保持 null。基础视图从日期分区另加入 date 列。

## 已执行的边界验证

- 创建 21 个基础、4 个统一、2 个动态扩展视图，检查输出 Schema 与行数。
- 15 个 enriched 候选字段与历史实际缺 quote_ts 的区别；验证 ma5 不在精简视图中。
- 同 Schema 文件替换即时可见；同 Schema 新日期分区在当前 DuckDB 版本重建前可见。
- 新分区增加 quote_ts，刷新后旧分区对应列为 null。
- 首次空目录跳过视图；失败刷新不删除旧视图定义。
- 普通分钟更新保留后写值；missing_only 不改已有键。
- 首次日线分区重复输入不会自动去重，实际保留 2 行。
- 单次因子前复权数值及手／股换手率换算。
- 财务同报告期新值覆盖、缺列沿用旧非空值。
- 实时快照旧日时间戳过滤。

## 复现方式

从仓库根目录，在已安装本项目依赖的后端 Python 环境中执行：

```bash
backend/.venv/bin/python docs/research/market-data-research/validation/inspect_storage.py

# 显式刷新文档样例 JSON 和 SQL：
backend/.venv/bin/python docs/research/market-data-research/validation/inspect_storage.py --write
```

Windows 可使用后端环境对应的 Python 路径。脚本只创建临时数据目录，结束后删除；`--write` 仅更新本资料目录中的 JSON 和 SQL。没有供应商请求、服务启动、用户数据读取或数据库迁移。

脚本禁止桌面旧目录迁移；直接导入实际仓库、规范化和计算函数。为隔离 API 模块初始化，动态扩展注册函数和实时 `_build_daily` 从对应源码 AST 原样提取执行；实时日期固定为样例日期。此方式验证函数本身，不覆盖 FastAPI 路由或后台服务生命周期联调。

运行会出现已有 Polars asof sortedness 提示；空路径刷新实验会故意打印一次找不到 Parquet 的警告。两者不代表断言失败；以退出码和 checks 为准。

## 尚未覆盖

没有验证用户真实文件、gxquotes 实际字段、供应商网络行为、跨进程并发、全市场性能，以及每个动态财务/扩展表的生产 Schema。结构可变的表需用实际数据再做 `DESCRIBE` / `read_schema` 核对，不能把此处的示例列声明成所有供应商通用契约。
