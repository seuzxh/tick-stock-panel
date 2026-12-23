---
name: tsp-windows-cua
description: Use when running Windows EXE installer verification or desktop UI/API acceptance tests for Tick Stock Panel (TSP) on an ark-cua Windows cloud desktop, managing C:\TSP_QA\baseline_data and isolated DATA_DIR runs via scripts/cua_tsp_env.ps1, transferring installers or baseline archives privately, or troubleshooting Windows PowerShell 7.6 and CUA shutdown hygiene.
---

# TSP Windows CUA 实机验收技能

供 TSP 研发小组所有成员（Codex、Claude Code、Antigravity 及 QA 执行者）查阅与复用的
Windows CUA 云桌面实机验收规范和实战技巧。

关联文档与脚本（均相对仓库根目录）：

- 完整环境与基线数据规范：[docs/validation/windows-cua-baseline.md](../../../docs/validation/windows-cua-baseline.md)
- 云桌面环境管理脚本：[scripts/cua_tsp_env.ps1](../../../scripts/cua_tsp_env.ps1)
- Windows 安装包脚本：[packaging/tsp.iss](../../../packaging/tsp.iss)
- 数据目录解析规则：[backend/app/config.py](../../../backend/app/config.py)

## 1. 适用范围与串行排班

- **仅用于真实 Windows 实机验收**：纯后端单测、前端构建或静态审查不占用云桌面。
- **单机串行，禁止并发抢机**：同一账号通常共用一台 Windows CUA 云桌面。开机前先检查
  桌面状态与前序任务是否已结束；切勿在上一项目未退出 TSP 或未释放 MCP 会话时并行接入。
- **不以单机状态代替构建验证**：必须基于本次目标分支/PR 的真实 Windows `.exe` 产物实测。

## 2. 连接方式与私有文件传输技巧

### 2.1 优先使用 `ark-cua` MCP 直连

- 当宿主已配置用户级 `ark-cua` MCP（例如 Claude Code 的 `mcp__ark-cua__*`：`environment_describe`、
  `terminal`、`write_file`、`read_file`、`computer_screenshot`、`computer_ui_*`、`environment_release`）时，
  **优先直连 MCP 执行验收**：
  - 不依赖 CUA 内置模型授权，交互与命令更稳定；
  - 可直接执行 PowerShell、截屏、读取 UIA 树并私有传输文件；
  - 避开 `ark-cua` CLI 缺少本地→云端上传命令、以及云桌面内未登录 GitHub 导致下载
    GitHub Actions Artifact 返回 `401` 的阻塞。
- 若当前会话无 `ark-cua` MCP（仅具备 `cua.py` CLI），用 `cua.py` 管理云桌面生命周期
  （`desktop list` / `desktop boot` / `desktop shutdown --confirm`）；需要私有传大文件或直连操作时，
  优先切到具备已授权 `ark-cua` MCP 的会话执行。

### 2.2 大文件私有传输（严禁公网上传数据）

- **单次请求上限技巧**：`ark-cua` MCP 单次请求体通常有约 `1 MiB` 限制。传输 `.exe`
  安装包（约 150 MB）或基线数据包 `.zip`（约 110 MB）时，采用**二进制/Base64 分片写入 →
  云端按序重组 → 两端 SHA-256 精确核验**。
- **下载目标构建安装包**：从本机用 `gh run download <run_id> -n TSP-Setup-x64-<ver>.exe`
  获取目标分支 Artifact，并记录本机 SHA-256，切勿盲信远端同名 Release 资产未被其他分支覆盖。
- **绝对安全红线**：
  - **严禁**将 `tsp-cua-baseline-data.zip`、任何 `.parquet` 行情/板块数据、`user_data/`、
    日志或含凭据文件上传到公开 GitHub Release、公开仓库、图床或未授权网盘。
  - **严禁**在命令参数、终端日志、截图、测试报告或 PR 中打印 API Key、Token、密码、网关密钥或本机绝对路径。

## 3. 规范安装目录与「一项目一包」铁律

### 3.1 规范安装目录

- TSP 的 Inno Setup 配置（`packaging/tsp.iss`）固定 `AppId={{B7F4C9E2-3A51-4D8E-9C60-5E8A2F1D7B43}`
  且启用 `UsePreviousAppDir=yes`：一旦在某目录装过，后续静默/默认安装会沿用上次注册表路径。
- 团队规范路径：**存在可用固定 `D:` 盘时用 `D:\TSP`，否则用 `C:\TSP`**（当前仅含 `C:` 盘的
  CUA 云桌面固定为 `C:\TSP`）。
- 禁止再安装到 `workspace\...`、桌面、下载目录或 `%TEMP%` 等临时路径。

### 3.2 一项目一包、先验哈希后覆盖

- 不同项目分支产出的安装包**文件名经常完全相同**（如都叫 `TSP-Setup-x64-0.4.4-3.exe`），但内容不同。
- **严禁复用云桌面残留的旧安装包或已安装的上一项目版本**。
- 每次验收必须执行（兼容 `pwsh` 7.6 与 Windows PowerShell 5.1）：

```powershell
# 1) 查看当前云桌面状态、注册表安装路径与基线完整性
pwsh -NoProfile -ExecutionPolicy Bypass -File C:\TSP_QA\cua_tsp_env.ps1 status -Json

# 2) 校验 SHA-256 并静默覆盖安装到规范目录（自动校验日志、注册表与 TSP.exe 哈希）
pwsh -NoProfile -ExecutionPolicy Bypass -File C:\TSP_QA\cua_tsp_env.ps1 install `
  -InstallerPath C:\TSP_QA\installers\<本项目安装包.exe> `
  -ExpectedSha256 <64位SHA-256> `
  -StopRunning
```

- 留证核对覆盖前后的 `TSP.exe` SHA-256 与版本号，证明运行的是本次待测构建产物。

## 4. 共享基线数据与 `DATA_DIR` 零拷贝隔离

云桌面 `C:\TSP_QA\baseline_data\` 持久保存一份**脱敏只读基线数据**（7 个目录：`board_store`、
`instruments`、`instruments_index`、`kline_daily`、`kline_daily_enriched`、`kline_index_daily`、
`kline_index_enriched` + `baseline-manifest.json`，不含任何 `user_data/`、凭据、日志或已下线 `ext_data/`）。

```powershell
# 1) 零拷贝挂载 7 个只读基线目录（NTFS Junction）+ 创建独立可写 user_data\
pwsh -NoProfile -ExecutionPolicy Bypass -File C:\TSP_QA\cua_tsp_env.ps1 prepare-run -RunName <项目或PR标识>

#    若需测纯空态/全新首装：加 -Empty（不挂载基线）
#    若需专门测旧工作区 v1 迁移弹窗：加 -NoSeedPreferences

# 2) 携带隔离 DATA_DIR 启动规范目录下的 TSP.exe
$env:DATA_DIR = "C:\TSP_QA\runs\<项目或PR标识>\data"
Start-Process -FilePath "C:\TSP\TSP.exe"
```

使用要点：

1. **免重下行情与板块数据**：启动后立即可读 243 交易日个股/指数 K 线与双源 `board_store`，
   无需在云桌面配置真实行情凭据即可完成大多数离线/半离线功能验收。
2. **避免旧工作区误判**：`prepare-run` 会自动在隔离的 `user_data\preferences.json` 以
   **UTF-8 无 BOM** 写入 `{"provider_routes_version": 3}`，避免 `provider_routing.initialize_routes()`
   看到基线 `kline_daily/*.parquet` 却缺少 `preferences.json` 时误触发旧版迁移提示。
3. **读写隔离**：所有运行期写入（偏好、日志、SQLite、策略、自选、交割单）都落在
   `C:\TSP_QA\runs\<name>\data\user_data\`，不会污染 `baseline_data\`。
   注意：**不要在基线挂载模式下触发会覆写只读目录的全量同步**；测试同步写盘请用 `-Empty` 或独立样本拷贝。
4. **必须用脚本安全清理**：

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File C:\TSP_QA\cua_tsp_env.ps1 cleanup-run `
  -RunName <项目或PR标识> -StopRunning
```

- 脚本仅解挂 NTFS Junction 重解析点本身（`[System.IO.Directory]::Delete($path, $false)`），
  **严禁对 `C:\TSP_QA\runs\*` 直接执行 `Remove-Item -Recurse`、`rd /s` 或 `del /s`**
  （存在跟随 Junction 穿透删除基线源文件的风险），清理前后自动双向校验 `baseline_data` 完好。

## 5. 实机验证与 PowerShell / Windows 避坑清单

1. **健康检查路由是 `/health`，不是 `/api/health`**：
   - `GET http://127.0.0.1:3018/health` 返回 `200` 及 `{"status":"ok","version":"..."}`。
   - `/api/health` 不存在，会回退到 SPA `index.html`（`text/html`），不能用它做健康探活。
2. **原生窗口 + 真实 API/持久化交叉取证**：
   - 不能只看安装退出码或 `/health` 判通过；应结合桌面截图 / UIA 控件验证核心页面渲染与交互，
     并用真实 API / SQLite 状态与**优雅退出后重启持久化**交叉核验。
3. **PowerShell 7.6 (`pwsh`) 与 5.1 编写/排障避坑**：
   - 哈希表字面量内**禁用** `key = ,$list.ToArray()`（会触发 `ParserError`），改用 `@($list.ToArray())`。
   - 函数返回数组且调用方写成 `@(My-Func)` 时，**禁用** `return ,$list.ToArray()`（会把空数组
     嵌套为 `@(@())` 导致 `.Count == 1`，严格模式下访问属性报错），直接 `return $list.ToArray()`。
   - 必填集合参数需接收空 `List<T>` 时必须标注 `[AllowEmptyCollection()]`。
   - 写入 JSON 文件必须用 `New-Object System.Text.UTF8Encoding($false)`（**UTF-8 无 BOM**），
     避免 PowerShell 5.1 `Set-Content -Encoding UTF8` 写入 BOM 导致 Python JSON 解析失败。
4. **已有环境升级脚本**：若仓库里的 `scripts/cua_tsp_env.ps1` 有更新，验收前先比对本地与
   `C:\TSP_QA\cua_tsp_env.ps1` 的 SHA-256，按需同步最新副本。

## 6. 收尾与关机双检（必做）

无论测试通过、失败还是中途阻塞，收尾必须按顺序完成：

1. **退出被测进程**：优雅关闭 `TSP.exe`（及验收临时启动的浏览器），确认 `TSP` 进程数为 `0`、
   端口 `3018` 不再监听。
2. **清理隔离目录与临时文件**：运行 `cua_tsp_env.ps1 cleanup-run -RunName <name>` 与
   `cua_tsp_env.ps1 status`，确认 `manifest_integrity.passed = true`、`runs.count = 0`。
3. **释放 MCP 会话**：调用 `environment_release`（确认 `released: true`）；注意释放会话**不等于**关机。
4. **关闭云桌面并二次确认**：执行 `desktop shutdown --confirm`，再通过 `desktop list` 二次核验
   `vm_state: "stopped"`、`ready: false`。若刚关机时遇到瞬态 `vm_state: "unknown"` 或
   `access_generation` 跳变，等待数秒复查或补发 shutdown 直至确认 `stopped`。

## 7. 标准验收汇报结构

每次验收结束向用户或上游编排者汇报以下信息（缺项明确标注「未验证」及原因）：

- **总体结论**：通过 / 部分通过 / 阻断（附是否建议合并或发布）。
- **安装包与覆盖核验**：分支、Commit、Run ID、安装包 SHA-256、安装目录、覆盖前后 `TSP.exe` SHA-256。
- **功能验证明细**：覆盖场景、预期、实测结果（含重启持久化与读写隔离确认）。
- **发现的问题**：按 P0–P3 分级，区分阻断项与非阻断观察，附复现条件。
- **证据与收尾确认**：截图/报告路径、`cleanup-run` 基线完好结果、`environment_release` 与 `vm_state: "stopped"` 确认。
