# 打包、部署与存储

Tivelo 是可安装的 Python 组件集合。TSP 桌面版会把这些组件与前端、后端及运行依赖一起交付；Windows EXE 安装流程不使用 Docker。Docker 是另一种部署整个 TSP 服务的方式。

## 三种使用方式

| 方式 | 组件如何安装和运行 | 数据目录 |
| --- | --- | --- |
| TSP 桌面安装包 | 随包交付 Python 运行时、后端、Tivelo 和所需原生库，在本机运行 | 按桌面平台默认值或 `DATA_DIR` |
| TSP 源码或 Docker | 按后端依赖安装组件，由服务进程调用 | 源码配置目录或容器内明确挂载的数据目录 |
| 独立 Python/CLI | 分别安装需要的 wheel 及其依赖，调用库或 CLI | Data 的 `root/--root`、回测 `--output`、扩展 `--state` 等显式参数 |

独立包可以分别构建，不表示桌面安装后一定会在系统 PATH 中出现所有独立 CLI。桌面宿主有自己的 `TSP --engine` 管理入口；独立 CLI 来自对应 Python 包的正常安装。

## EXE 是如何构建的

```mermaid
flowchart TD
  F["frontend 源码"] --> FB["pnpm build"]
  P["五个 packages/tivelo-* 包"] --> W["分别构建 wheel"]
  B["backend 代码及依赖锁"] --> ENV["构建机 Python 环境"]
  W --> ENV
  ENV --> PY["PyInstaller：TSP.exe 与依赖目录"]
  FB --> PY
  PY --> I["Inno Setup：压缩并制作安装向导"]
  I --> R["Release：TSP-Setup-x64-版本号.exe"]
```

第三方依赖在 GitHub Actions 构建阶段准备。`packaging/tsp.spec` 收集 DuckDB、Polars、PyArrow 等 Python 模块及原生库，并加入五个 Tivelo 包、发行 wheel 和兼容性清单。它采用 **onedir** 模式：运行程序依赖旁边的资源目录，不能只复制安装后的 `TSP.exe` 就认为程序完整。

Inno Setup 将整个程序目录制作成单个安装器。用户运行安装器时，程序文件被解压到所选目录，同时创建快捷方式和卸载信息；用户不需要为了这些已打包的库另装 Python 或执行 `pip install`。系统 WebView 等平台条件仍按[部署指南](../../operations/deployment.md)核对。

## GitHub 中对应哪些资源

| 资源 | 作用 |
| --- | --- |
| [release.yml](../../../.github/workflows/release.yml) | 前后端构建、五个 wheel、安装器验证及 Release 上传 |
| [backend/pyproject.toml](../../../backend/pyproject.toml)、[uv.lock](../../../backend/uv.lock) | 后端直接依赖及锁定版本 |
| 各 `packages/tivelo-*/pyproject.toml` | 每个独立包的依赖、构建与 CLI 入口 |
| [tsp.spec](../../../packaging/tsp.spec)、[build_tivelo_bundle.py](../../../packaging/build_tivelo_bundle.py) | 桌面资源收集、引擎发行包与兼容性清单 |
| [tsp.iss](../../../packaging/tsp.iss) | 安装位置、程序复制、快捷方式和卸载行为 |
| [desktop.py](../../../backend/app/desktop.py) | 本地 Uvicorn 后端和 pywebview 窗口入口 |

安装器是构建结果，下载入口在 [Releases](https://github.com/shy3130/tick-stock-panel/releases)。`Source code.zip` 是源码，不是 Windows 安装器。核对某个 EXE 时，应查看对应版本的构建记录，不能用更新后的主分支替代其实际内容。

## 本地数据根目录

| 运行环境 | 默认位置 |
| --- | --- |
| Windows 桌面 | `TSP.exe` 同级的 `data/`；新装优先 `D:\TSP`，无 D 盘时安装位置回退到 `%LOCALAPPDATA%\Programs\TSP` |
| macOS 桌面 | `~/Library/Application Support/TSP` |
| Linux 打包程序 | 可执行文件同级的 `data/` |
| 源码 | 项目根目录下的 `data/` |
| 官方 Docker | `/app/data`，应挂载到宿主机持久化目录 |

`DATA_DIR` 可以覆盖默认路径。桌面引擎工作区迁移后，活动数据也可能位于原根目录的 `tivelo-desktop/workspaces/<编号>/data/`。位置依据：[config.py](../../../backend/app/config.py)、[安装器](../../../packaging/tsp.iss)、[工作区选择](../../../backend/app/desktop_engines/workspaces.py)。

Windows 上，研究归档读写、引擎任务存储和桌面引擎自检临时目录通过 `archive_io_path` 使用扩展长度路径，支持本地盘和 UNC 共享路径。配置 `DATA_DIR` 时仍填写普通路径。此处理不改变归档格式，也不要求迁移已有数据。

## DuckDB、缓存和研究数据分别在哪

以下路径通常相对于**当前活动的 `DATA_DIR`**，列出主要对象而非完整目录清单；桌面设备身份账本的例外见表后说明。

| 内容 | 路径或运行位置 | 用途 |
| --- | --- | --- |
| 工作台日线、分钟及加工数据 | `kline_daily/`、`kline_minute/`、`kline_daily_enriched/` 等 | 可更新的 Parquet 分区 |
| 工作台主 DuckDB 连接 | 后端进程内，使用 `:memory:` | 挂载 Parquet 视图查询，不以一个永久 `.duckdb` 文件保存全部行情 |
| 仓库热缓存 | 后端进程 RAM | 退出后释放，重启按需要加载或计算 |
| 因子磁盘缓存 | `cache/factor_columns/` | 可复用的因子列 |
| 回测矩阵缓存 | `.backtest_matrix_cache/` | 回测数据矩阵缓存 |
| 策略结果缓存 | `user_data/strategy_cache.json` | 已计算结果的持久化缓存 |
| Tivelo 研究数据 | `research/engine/data/` | 不可变 Parquet 事实、SQLite 版本索引与快照 |
| 研究任务及输入 | `research/engine/jobs.sqlite3`、`inputs/` 与 `jobs/` 子目录同在 `research/engine/` 下 | 任务状态、输入及执行制品 |
| 引擎扩展 | `research/engine/extensions/` | 候选和活动版本 |
| 安装身份 | 原安装数据根下的 `research/engine/installation/` | 安装账本；桌面迁移后仍共用原根 |
| 桌面浏览器存储 | `webview/` | 内嵌浏览器持久化状态 |

桌面切换到迁移后的工作区时，安装身份账本仍绑定原安装数据根目录，供不同工作区共用；不能只按活动数据目录寻找它。参见[扩展状态与身份](extensions.md)。

DuckDB、SQLite 都是本地嵌入式组件，不需要单独启动数据库服务器。个别处理流程会创建临时 DuckDB 文件或查询暂存目录；这不改变“主要行情持久化在 Parquet、版本索引在 SQLite”的分工。

存储依据：[工作台仓库](../../../backend/app/market_repository.py)、[因子缓存](../../../backend/app/factors/materialize_cache.py)、[回测缓存](../../../backend/app/backtest/engine.py)、[策略缓存](../../../backend/app/services/strategy_cache.py)、[研究任务](../../../backend/app/services/engine_jobs/storage.py)。

## 升级与保留数据

Windows 安装清单排除运行时 `data/`，覆盖安装只替换程序文件；卸载时询问是否删除用户数据。研究输入、策略定义、扩展状态和历史结果都可能有保留价值，不能把整个 `data/` 当成随时可丢弃的缓存。

备份或迁移前先确认实际 `DATA_DIR` 与活动工作区，再按[部署指南](../../operations/deployment.md)和[引擎回退说明](../../development/engine-platform/extensions-and-releases.md)操作。复制数据文件并不自动恢复原机器系统凭据或商业扩展的本机授权。
