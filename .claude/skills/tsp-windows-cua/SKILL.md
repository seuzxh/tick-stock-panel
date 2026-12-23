---
name: tsp-windows-cua
description: Use when running Windows EXE installer verification or desktop UI/API acceptance tests for Tick Stock Panel (TSP) on an ark-cua Windows cloud desktop, managing C:\TSP_QA\baseline_data and isolated DATA_DIR runs via scripts/cua_tsp_env.ps1, transferring installers or baseline archives privately, or troubleshooting Windows PowerShell 7.6 and CUA shutdown hygiene.
---

# TSP Windows CUA 实机验收技能

这是 Claude Code 入口。首先读取并遵循仓库内的
[共享 Windows CUA 验收技能](../../../.agents/skills/tsp-windows-cua/SKILL.md)，
再按其中规范与 [docs/validation/windows-cua-baseline.md](../../../docs/validation/windows-cua-baseline.md)
执行 Windows CUA 云桌面安装、隔离运行、验收取证与关机收尾。

共享文件位于仓库根目录的 `.agents/skills/tsp-windows-cua/SKILL.md`；
链接相对本文件解析，不能相对 shell 当前目录解析。源码 ZIP 也包含该文件。
若缺失，报告下载内容不完整，不以其他个人同名技能代替。
