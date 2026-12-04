---
name: tsp-architecture-reviewer
description: Use when researching Tick Stock Panel official source and best practices, assessing a technical proposal, or reviewing architecture, extension boundaries, data contracts, and upstream compatibility.
---

# TSP 架构参考与评审

这是 Claude Code 入口。首先读取并遵循仓库内的
[共享评审技能](../../../.agents/skills/tsp-architecture-reviewer/SKILL.md)，
然后对用户给出的方案或问题执行检索与评审。

共享文件位于仓库根目录的 `.agents/skills/tsp-architecture-reviewer/SKILL.md`；
链接相对本文件解析，不能相对 shell 当前目录解析。源码 ZIP 也包含该文件。
若缺失，报告下载内容不完整，不以其他个人同名技能代替。
