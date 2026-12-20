#!/usr/bin/env python3
"""Fail CI on retired market clients, credentials, endpoints or build inputs."""

from __future__ import annotations

import argparse
import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TREES = (
    "backend/app",
    "backend/scripts",
    "frontend/src",
    "packages",
    "extensions",
    "scripts",
    "packaging",
    ".github",
)
FILES = (
    "backend/pyproject.toml",
    "backend/uv.lock",
    "frontend/package.json",
    "frontend/pnpm-lock.yaml",
    "Dockerfile",
    "docker-compose.yml",
    ".env.example",
    "dev.ps1",
    "dev.sh",
    "mkdocs.yml",
    "README.md",
    "CONTRIBUTING.md",
    "操作说明书.md",
    "docs/README.md",
    "docs/operations/configuration.md",
    "docs/development/plugin-development.md",
    "docs/development/market-data-interface-catalog.md",
    "docs/operations/gxquotes-routing.md",
    "assets/architecture.svg",
    "assets/readme/architecture-overview.svg",
)
SKIP_DIRS = {
    "tests",
    "__tests__",
    "__pycache__",
    "build",
    "dist",
    "node_modules",
    ".venv",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".git",
}
FORBIDDEN = re.compile(r"tick[-_ ]?flow|tiers[._-]yaml|fuyao_api_key|fuyao\.aicubes\.cn", re.I)
RUNTIME_FORBIDDEN = re.compile(FORBIDDEN.pattern + r"|\bfuyao\b|扶摇", re.I)
# Exact compatibility statements. Additional code even on these lines is rejected.
ALLOWED = {
    # Exact archived documentation references; runtime checks remain unchanged.
    'mkdocs.yml': {
        '- "工作台与发行版彻底移除 TickFlow Implementation Plan": design/superpowers/plans/2026-12-06-remove-tickflow.md',
        '- "完整移除 TickFlow 的设计与验收范围": design/superpowers/specs/2026-12-06-remove-tickflow-design.md',
        '- "TickFlow Pro Phase 1 probe": research/tickflow-pro-phase1-probe.md',
        '- "TickFlow Pro 限频安全预算（进程内 + 跨产品错峰）": research/tickflow-pro-shared-rate-limit.md',
        '- "TickFlow 默认源替换为 GXQuotes：逐项核对": research/gxquotes/pre-migration-audit-2026-12-06.md',
        '- "TickFlow 行情接口与能力迁移日志": research/gxquotes/source-migration-log.md',
    },
    'scripts/docs/redirects.json': {
        '"superpowers/plans/2026-12-06-remove-tickflow.md": "design/superpowers/plans/2026-12-06-remove-tickflow.md",',
        '"superpowers/specs/2026-12-06-remove-tickflow-design.md": "design/superpowers/specs/2026-12-06-remove-tickflow-design.md",',
        '"tickflow-pro-phase1-probe.md": "research/tickflow-pro-phase1-probe.md",',
        '"tickflow-pro-shared-rate-limit.md": "research/tickflow-pro-shared-rate-limit.md",',
    },
    "packaging/tsp.iss": {
        r'Type: files; Name: "{app}\_internal\tiers.yaml"',
        r'Type: filesandordirs; Name: "{app}\_internal\tickflow-*.dist-info"',
        r'Type: filesandordirs; Name: "{app}\_internal\tickflow"',
    },
    "backend/app/market_install_check.py": {'if (resources / "tiers.yaml").exists():'},
    "backend/app/services/ai_provider.py": {'patterns = ("tsp-codex-run-*", "tickflow-codex-run-*")'},
    "backend/app/plugins/gxquotes/client.py": {
        'return any(host == domain or host.endswith("." + domain) for domain in ("tickflow.org", "fuyao.aicubes.cn"))',
    },
    "backend/app/services/ext_presets.py": {
        '_LEGACY_FUYAO_HOST = "fuyao.aicubes.cn"',
        'auth={"type": "header", "header": "X-api-key", "key_ref": "fuyao_api_key"},',
    },
    "backend/app/services/legacy_market.py": {
        'RETIRED_ID = "tickflow"',
        'FUYAO_KEY = "fuyao_api_key"',
        'RETIRED_IDS = frozenset({RETIRED_ID, "fuyao"})',
        'if str(value or "").strip().casefold() != "fuyao":',
        'RETIRED_SECRETS = ("tickflow_api_key", "tickflow_base_url", FUYAO_KEY)',
    },
    "backend/app/services/data_dir_upgrade.py": {
        'candidates = [data_dir.parent / "TickFlowStockPanel_Data",',
        'executable_dir.parent / "TickFlowStockPanel_Data"]',
    },
    "backend/app/services/ext_pull.py": {
        '_HUB_SESSION_COOKIES = frozenset({"tickflow_hub_access"})'
    },
    "backend/app/services/webhook_adapter.py": {
        'headers["X-TickFlow-Timestamp"] = timestamp',
        'headers["X-TickFlow-Signature"] = f"sha256={digest}"',
    },
    "frontend/src/pages/settings/Monitoring.tsx": {
        "X-TickFlow-Timestamp 和 X-TickFlow-Signature 请求头。"
    },
    "packaging/tsp.spec": {'bundle_identifier="com.tickflow.stockpanel",'},
}


def candidates(root: Path):
    for name in FILES:
        path = root / name
        if path.is_file():
            yield path
    for name in TREES:
        tree = root / name
        if not tree.is_dir():
            continue
        for path in tree.rglob("*"):
            if (
                SKIP_DIRS.intersection(path.relative_to(tree).parts)
                or path.is_symlink()
                or not path.is_file()
                or path.name == "check_retired_market_source.py"
                or path.name.startswith("test_")
                or re.search(r"\.(test|spec)\.[jt]sx?$", path.name)
            ):
                continue
            yield path


def constant_text(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return constant_text(node.left) + constant_text(node.right)
    return ""


def scan(root: Path):
    for path in candidates(root):
        name = path.relative_to(root).as_posix()
        forbidden = FORBIDDEN if path.suffix == ".md" else RUNTIME_FORBIDDEN
        if forbidden.search(name):
            yield name, 0
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        allowed = ALLOWED.get(name, set())
        lines = text.splitlines()
        hits = {
            n
            for n, line in enumerate(lines, 1)
            if forbidden.search(line) and line.strip() not in allowed
        }
        if path.suffix in {".py", ".spec"}:
            try:
                tree = ast.parse(text)
            except SyntaxError as error:
                hits.add(error.lineno or 1)
            else:
                for node in ast.walk(tree):
                    if isinstance(node, ast.ImportFrom):
                        value = node.module or ""
                    elif isinstance(node, ast.alias):
                        value = node.name
                    elif isinstance(node, (ast.Constant, ast.BinOp)):
                        value = constant_text(node)
                    else:
                        continue
                    if (
                        forbidden.search(value)
                        and lines[node.lineno - 1].strip() not in allowed
                    ):
                        hits.add(node.lineno)
        for line in sorted(hits):
            yield name, line
    for name in ("tiers.yaml", "backend/app/tickflow"):
        if (root / name).exists():
            yield name, 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=ROOT)
    root = parser.parse_args().root.resolve()
    violations = sorted(set(scan(root)))
    for name, line in violations:
        print(f"{name}:{line}: retired market-source reference", file=sys.stderr)
    print(f"Market source checks: {len(violations)} violations")
    return int(bool(violations))


if __name__ == "__main__":
    raise SystemExit(main())
