# Windows CUA 云桌面测试环境与基线数据规范

本规范适用于所有在 Windows CUA 云桌面执行 Tick Stock Panel（TSP）桌面端实机验收的分支与项目。目标是在**严格隔离每轮测试写入、绝不混用旧安装包、绝不泄漏行情或凭据数据**的前提下，复用共享只读基线数据完成离线/半离线快速验证。

关联脚本：[scripts/cua_tsp_env.ps1](../../scripts/cua_tsp_env.ps1) · 团队技能：[`tsp-windows-cua`](../../.agents/skills/tsp-windows-cua/SKILL.md)（Claude Code 入口：[`.claude/skills/tsp-windows-cua/SKILL.md`](../../.claude/skills/tsp-windows-cua/SKILL.md)）· 安装包定义：[packaging/tsp.iss](../../packaging/tsp.iss) · 数据目录配置：[backend/app/config.py](../../backend/app/config.py)

---

## 1. 规范安装目录与安装包铁律

### 1.1 规范安装目录

- **固定规范目录**：存在可用固定 `D:` 盘时默认安装至 `D:\TSP`，否则安装至 `C:\TSP`（与 `packaging/tsp.iss` 优先非系统盘的策略对齐，并避免无 `D:` 盘时落入深层 `%LOCALAPPDATA%` 或临时目录）。
- **告别临时路径**：严禁再安装到 `C:\Users\Administrator\Desktop\workspace\t06-1223\TSP`、桌面、下载目录或 `%TEMP%` 等一次性临时目录。`scripts/cua_tsp_env.ps1 install` 会主动拒绝上述非规范路径，并在安装完成后复核注册表卸载项 `HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{B7F4C9E2-3A51-4D8E-9C60-5E8A2F1D7B43}_is1` 中的 `InstallLocation` 已更新至目标目录。

### 1.2 「一项目一包、先校验后覆盖」铁律

1. **严禁复用未校验的旧包**：每个项目/分支/PR 验收必须使用**本次目标构建产出的 `TSP-Setup-*.exe`**，禁止直接复测云桌面上遗留的旧版本或未经校验的历史 `.exe`。
2. **先验 SHA-256 再安装**：将安装包通过私有授权通道传入云桌面后，必须携带 `-ExpectedSha256` 执行 `install`；哈希不匹配时脚本会在启动安装程序前失败中止（退出码 `2`）。
3. **静默覆盖安装并留证**：脚本以 `/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /DIR=... /LOG=...` 覆盖安装，随后核验安装退出码、安装日志、注册表 `InstallLocation` 及安装后 `TSP.exe` 的版本号与 SHA-256。

---

## 2. 共享基线数据布局（`C:\TSP_QA\baseline_data\`）

云桌面固定目录规划：

```text
C:\TSP_QA\
├── cua_tsp_env.ps1          # 环境管理脚本副本（与仓库 scripts/cua_tsp_env.ps1 保持一致）
├── installers\              # 当次验收传入的待测安装包（用完可清理）
├── logs\                    # Inno Setup 静默安装日志（tsp-install-*.log）
├── baseline_data\           # 共享只读基线数据（仅由基线更新流程维护，禁止验收写入）
│   ├── baseline-manifest.json
│   ├── board_store\         # 多源板块统一存储（ifind 60 日 + gxquotes 2 日 + alias_map）
│   ├── instruments\         # 股票证券目录（instruments.parquet）
│   ├── instruments_index\   # 指数证券目录（含 4 只核心指数）
│   ├── kline_daily\         # 股票日线 K 线（243 交易日）
│   ├── kline_daily_enriched\# 股票日线复权指标（243 交易日）
│   ├── kline_index_daily\   # 指数日线 K 线（243 交易日）
│   └── kline_index_enriched\# 指数日线指标（243 交易日）
└── runs\                    # 每轮验收的独立隔离目录（结束后清理）
    └── <RunName>\
        ├── run-meta.json    # 本轮挂载元数据（位于 data\ 外）
        └── data\            # 传给 TSP.exe 的 DATA_DIR
            ├── user_data\   # 本轮独立可写目录（实目录，绝非 Junction）
            └── <7 个只读目录> # 指向 baseline_data\<dir> 的 NTFS Junction
```

### 2.1 严格排除清单（绝对不得进入 `baseline_data\`）

- **敏感与用户私有数据**：`user_data/`（含 `secrets.json`、`auth.json`、`api_tokens.json`、`assistant_sessions.json`、`preferences.json`、自选、私人交割单等）、`capabilities.json`。
- **运行态、锁与派生大缓存**：`logs/`、`job_store/`、`research/`、`plugins/`、`strategies/`、`.backtest_matrix_cache/`、`.matrix_generation_stock.*`、`.mining_process.lock`、`.desktop.lock`、`.staging/`、`webview/`、`upgrade_backups/`。
- **已下线扩展目录**：`ext_data/`（含已下线的 `ext_gn_ths` / `ext_hy_ths`）。
- **空数据表目录**：`adj_factor/`、`financials/`、`kline_minute/`、`kline_etf_*`、`pools/`、`depth5/` 等无需预置，TSP 启动时由 `DataStore` 在本轮隔离 `DATA_DIR` 中自动创建。

### 2.2 基线数据更新方式

1. 在受控本机工作区重新打包脱敏 `tsp-cua-baseline-data.zip` 与 `baseline-manifest.json`（含全量白名单审计、0 敏感命中、每目录文件数/字节数及抽样文件 SHA-256）。
2. **仅通过私有授权通道**（例如 `ark-cua` MCP 授权通道）将压缩包与 `baseline-manifest.json` 传至云桌面并核对 SHA-256。
3. 确认云桌面无运行中的 `TSP.exe` 且无残留 `runs\` 引用后，解压至新目录并替换 `C:\TSP_QA\baseline_data\`，将 `baseline-manifest.json` 放于 `C:\TSP_QA\baseline_data\baseline-manifest.json`。
4. 执行 `cua_tsp_env.ps1 status` 确认 `manifest_integrity.passed = true` 且 `forbidden_detected` 为空。

---

## 3. `scripts/cua_tsp_env.ps1` 使用指南

所有命令均兼容 PowerShell 7+（`pwsh`，当前 CUA 云桌面默认提供）与 Windows PowerShell 5.1+（`powershell`）；加 `-Json` 可输出结构化 JSON（便于自动化解析），退出码：`0` 成功、`1` 运行/校验失败、`2` 参数或安全守卫拒绝。

### 3.1 检查当前环境状态（`status`）

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File C:\TSP_QA\cua_tsp_env.ps1 status
# 机器可读 JSON 输出（Windows PowerShell 5.1 将 pwsh 替换为 powershell）：
pwsh -NoProfile -ExecutionPolicy Bypass -File C:\TSP_QA\cua_tsp_env.ps1 status -Json
```

检查项包括：固定盘符与剩余空间、推荐安装目录、TSP 注册表 `InstallLocation` 与版本号、`TSP.exe` 版本/SHA-256 与 `TSP.exe.config`、运行中的 `TSP.exe` 进程、`baseline_data\` 与 `baseline-manifest.json` 完整性及违禁项扫描、现有隔离 `runs\` 清单。

### 3.2 校验哈希并静默覆盖安装（`install`）

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File C:\TSP_QA\cua_tsp_env.ps1 install `
  -InstallerPath C:\TSP_QA\installers\TSP-Setup-x64-0.4.4-3.exe `
  -ExpectedSha256 <64位十六进制SHA-256> `
  -StopRunning
```

- 省略 `-InstallDir` 时自动选择 `D:\TSP`（若存在固定 `D:` 盘）或 `C:\TSP`（当前仅含 `C:` 盘的云桌面默认落入 `C:\TSP`）；也可显式传 `-InstallDir C:\TSP`。
- 若有运行中的 `TSP.exe` 且未传 `-StopRunning`，脚本会 fail-closed 退出（不强制杀进程）。
- 安装后自动核验退出码 `0`、安装日志存在、注册表 `InstallLocation` 与目标一致、`TSP.exe` 存在并输出更新前后 SHA-256。

### 3.3 准备本轮隔离 `DATA_DIR`（`prepare-run`）

**常规基线模式（挂载 7 个只读基线目录的 NTFS Junction + 独立可写 `user_data\`）：**

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File C:\TSP_QA\cua_tsp_env.ps1 prepare-run `
  -RunName pr123-smoke
```

- 默认优先读取 `C:\TSP_QA\baseline_data\baseline-manifest.json` 中的 `included_dirs`（缺省回退内置 7 目录清单），零拷贝毫秒级创建 Junction。
- 在本轮独立可写的 `<run>\data\user_data\preferences.json` 中以 **UTF-8 无 BOM** 写入最小内容 `{"provider_routes_version": 3}`（仅文件不存在时写入，绝不触碰 `baseline_data`），避免 `provider_routing.initialize_routes()` 因检测到基线 `kline_daily/*.parquet` 而误判为旧版 v1 工作区并弹出迁移提示。若要专门测试旧版迁移提示，可加 `-NoSeedPreferences`。
- 重复执行同名 `prepare-run` 具备幂等性（目标一致的 Junction 原样复用，已有 `user_data\` 保留）；如需重置本轮目录，加 `-Force`（内部先走安全清理再重建）。

**纯空态测试模式（`-Empty`，不挂载任何基线目录）：**

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File C:\TSP_QA\cua_tsp_env.ps1 prepare-run `
  -RunName pr123-empty -Empty
```

### 3.4 携带隔离 `DATA_DIR` 启动 `TSP.exe`

`prepare-run` 会在输出中直接给出 PowerShell 与 CMD 启动命令，例如：

```powershell
$env:DATA_DIR = 'C:\TSP_QA\runs\pr123-smoke\data'
Start-Process -FilePath 'C:\TSP\TSP.exe'
```

验收期间所有写入（偏好、日志 `data\logs\desktop.log`、单实例锁 `.desktop.lock`、WebView 缓存、策略与自选）均落在 `C:\TSP_QA\runs\pr123-smoke\data\`，不会污染 `baseline_data\`。

> 注意：请勿在基线挂载模式下向只读基线目录发起同步/覆写操作（例如手动触发全市场日线重拉或板块同步）；若需验证同步写入链路，请使用 `-Empty` 模式或单独拷贝样本。

### 3.5 安全清理本轮隔离目录（`cleanup-run`）

验收完毕、关闭 `TSP.exe` 后执行：

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File C:\TSP_QA\cua_tsp_env.ps1 cleanup-run `
  -RunName pr123-smoke -StopRunning
```

安全机制：

1. **禁止穿透删除**：脚本绝不使用 `Remove-Item -Recurse` 或递归 `Directory.Delete($p, $true)`；逐层遍历前先检测 `FileAttributes.ReparsePoint`，遇到 Junction 仅调用 `[System.IO.Directory]::Delete($path, $false)`（必要时回退 `cmd /c rmdir` 不带 `/S`）卸载重解析点本身，绝不进入源目录。
2. **清理前后双向校验**：清理前后分别扫描 `baseline_data\` 的目录数、文件数与总字节数并比对一致性，同时对照 `baseline-manifest.json` 复核各目录统计与抽样文件 SHA-256；任何偏差立即返回非零退出码。
3. **幂等性**：若指定 `-RunName` 目录已不存在，仍校验基线状态并返回退出码 `0`（`already_clean: true`）。

---

## 4. 安全红线与收尾清单

1. **严禁公网上传行情/板块数据或凭据**：不得将 `tsp-cua-baseline-data.zip`、任何 `.parquet` 行情/板块文件、`user_data/`、日志或含密钥文件上传至公开 GitHub Release、公开仓库、图床或未授权外部网盘。传输必须走私有授权通道。
2. **严禁输出敏感信息**：任何终端日志、截图、测试报告与 PR 描述中不得打印 API Key、Token、密码、网关密钥或本机敏感路径。
3. **严禁穿透删除基线**：禁止对 `C:\TSP_QA\runs\*` 直接执行 `Remove-Item -Recurse -Force`、`del /s` 或 `rd /s`（Windows PowerShell 5.1 下 `Remove-Item -Recurse` 存在跟随 NTFS Junction 删除源目录文件的风险）；必须统一使用 `cua_tsp_env.ps1 cleanup-run`。
4. **验收收尾三步必做**：
   - 优雅退出 `TSP.exe` 并运行 `cua_tsp_env.ps1 cleanup-run -RunName <RunName>` 与 `cua_tsp_env.ps1 status` 留存状态快照；
   - 释放 `ark-cua` MCP 会话（`environment_release`）；
   - 关闭 CUA 云桌面并二次确认 `vm_state: "stopped"`，避免闲置计费与状态残留。

---

## 5. 团队共享技能（`tsp-windows-cua`）与实操速查

本规范与实机踩坑技巧已同步封装为随仓库分发的项目级技能 **`tsp-windows-cua`**（纯普通文件，无软链接、无本机绝对路径或预设密钥），TSP 小组成员拉取仓库后即可直接调用：

| 文件 / 工具 | 位置 / 调用方式 |
| --- | --- |
| 共享规则（Codex / Antigravity 入口） | [`.agents/skills/tsp-windows-cua/SKILL.md`](../../.agents/skills/tsp-windows-cua/SKILL.md)（Codex 中输入 `$tsp-windows-cua`） |
| Claude Code 入口 | [`.claude/skills/tsp-windows-cua/SKILL.md`](../../.claude/skills/tsp-windows-cua/SKILL.md)（Claude Code 中输入 `/tsp-windows-cua`） |

常用实操技巧要点（详见技能正文）：

- **优先 `ark-cua` MCP 直连**：支持二进制/Base64 分片私有传输大文件（单次请求上限约 `1 MiB`，远端重组并验 SHA-256），避开云桌面未登录 GitHub 下载 Artifact 返回 `401` 的阻塞，且不依赖 CUA 内置模型。
- **单机串行排班**：同账号共享单台云桌面，切勿并发抢机；确认前序已关机后再开始下一项验收。
- **健康探活与验证口径**：后端健康路由为 `GET /health`（`/api/health` 会回退到 SPA HTML）；结合原生桌面截图、真实 API 业务返回及重启持久化交叉核验。
- **PowerShell 7.6 (`pwsh`) 避坑**：哈希表内禁用 `key = ,$arr`，统一 `@($arr)`；被 `@(...)` 调用的函数禁用 `return ,$arr`；必填集合参数传空 `List<T>` 需加 `[AllowEmptyCollection()]`；JSON 配置统一用 UTF-8 无 BOM 写入。
- **关机二次确认**：`environment_release` 仅释放会话不等于关机；执行 `desktop shutdown --confirm` 后须再用 `desktop list` 确认 `vm_state: "stopped"`（遇到瞬态 `unknown` 需复查或补发）。
