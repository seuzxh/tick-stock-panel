"""Contract, syntax-structure, and safety-guard checks for scripts/cua_tsp_env.ps1."""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "cua_tsp_env.ps1"
DOC_PATH = REPO_ROOT / "docs" / "validation" / "windows-cua-baseline.md"
VALIDATION_INDEX = REPO_ROOT / "docs" / "validation" / "README.md"
MKDOCS_PATH = REPO_ROOT / "mkdocs.yml"
ISS_PATH = REPO_ROOT / "packaging" / "tsp.iss"

EXPECTED_BASELINE_DIRS = (
    "board_store",
    "instruments",
    "instruments_index",
    "kline_daily",
    "kline_daily_enriched",
    "kline_index_daily",
    "kline_index_enriched",
)


def _strip_ps_comments_and_strings(text: str) -> str:
    """Strip PowerShell block/line comments and quoted literals for balanced-delimiter checks."""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        # Block comment <# ... #>
        if ch == "<" and nxt == "#":
            end = text.find("#>", i + 2)
            assert end != -1, "Unclosed PowerShell block comment <# ... #>"
            i = end + 2
            continue
        # Line comment # ...
        if ch == "#":
            nl = text.find("\n", i)
            i = n if nl == -1 else nl + 1
            out.append("\n")
            continue
        # Single-quoted string ('' is escaped single quote)
        if ch == "'":
            i += 1
            while i < n:
                if text[i] == "'":
                    if i + 1 < n and text[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            else:
                raise AssertionError("Unclosed single-quoted PowerShell string")
            out.append("''")
            continue
        # Double-quoted string (` is PowerShell escape char)
        if ch == '"':
            i += 1
            while i < n:
                if text[i] == "`":
                    i += 2
                    continue
                if text[i] == '"':
                    i += 1
                    break
                i += 1
            else:
                raise AssertionError("Unclosed double-quoted PowerShell string")
            out.append('""')
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def test_script_is_pure_ascii_and_balanced_powershell_syntax() -> None:
    raw = SCRIPT_PATH.read_bytes()
    # Pure ASCII avoids Windows PowerShell 5.1 UTF-8 BOM / GBK / CP936 mojibake traps.
    assert not raw.startswith(b"\xef\xbb\xbf"), "Pure ASCII script should not carry a BOM"
    text = raw.decode("ascii")

    stripped = _strip_ps_comments_and_strings(text)
    stack: list[str] = []
    pairs = {"}": "{", ")": "(", "]": "["}
    for ch in stripped:
        if ch in "{([":
            stack.append(ch)
        elif ch in "})]":
            assert stack and stack[-1] == pairs[ch], f"Unmatched delimiter {ch!r}"
            stack.pop()
    assert not stack, f"Unclosed PowerShell delimiters: {stack}"

    assert "Set-StrictMode -Version Latest" in text
    assert "$ErrorActionPreference = 'Stop'" in text
    assert "[ValidateSet('status', 'install', 'prepare-run', 'cleanup-run')]" in text
    # PowerShell forbids unary comma right after '=' inside hashtable literals (ParserError),
    # and combining 'return ,$arr' with caller '@(...)' double-nests arrays (e.g. '@(@())').
    assert not re.search(r"=\s*,\s*\$", stripped), "Invalid PowerShell '= ,$' assignment in hashtable"
    assert not re.search(r"\breturn\s+,", stripped), "Avoid 'return ,' when callers already wrap with @(...)"


def test_script_matches_inno_setup_appid_and_silent_install_contract() -> None:
    script = SCRIPT_PATH.read_text(encoding="ascii")
    iss = ISS_PATH.read_text(encoding="utf-8")

    match = re.search(r"AppId=\{\{([0-9A-F-]+)\}", iss)
    assert match is not None
    expected_uninstall_key = f"{{{match.group(1)}}}_is1"
    assert expected_uninstall_key in script

    for flag in ("'/VERYSILENT'", "'/SUPPRESSMSGBOXES'", "'/NORESTART'", '"/DIR={0}"', '"/LOG={0}"'):
        assert flag in script, f"Missing Inno Setup flag {flag}"

    assert "ExpectedSha256" in script
    assert "Get-FileHash" in script
    assert "Test-NonCanonicalInstallPath" in script
    assert "DriveType -eq [System.IO.DriveType]::Fixed" in script


def test_script_junction_cleanup_is_fail_closed_and_never_uses_recursive_delete() -> None:
    script = SCRIPT_PATH.read_text(encoding="ascii")

    # Junction creation + ReparsePoint verification
    assert "New-Item -ItemType Junction" in script
    assert "[System.IO.FileAttributes]::ReparsePoint" in script
    assert "[System.IO.Directory]::Delete($Path, $false)" in script
    assert "[System.IO.Directory]::Delete($TargetPath, $false)" in script
    assert "[AllowEmptyCollection()][System.Collections.Generic.List[string]]$RemovedJunctions" in script

    # Must NEVER use recursive delete primitives that can traverse junctions in PS 5.1.
    code_only = _strip_ps_comments_and_strings(script)
    assert "Remove-Item" not in code_only, "Do not use Remove-Item in junction-aware cleanup script"
    assert not re.search(
        r"\[System\.IO\.Directory\]::Delete\([^)]*,\s*\$true\s*\)", script
    ), "Recursive Directory.Delete(..., $true) is forbidden"

    # Baseline before/after + manifest verification
    assert "Compare-BaselineSnapshots" in script
    assert "Test-BaselineManifestIntegrity" in script
    assert "Test-PathIsStrictChild" in script


def test_script_baseline_dir_allowlist_denylist_and_utf8_no_bom_preferences() -> None:
    script = SCRIPT_PATH.read_text(encoding="ascii")

    default_block = re.search(
        r"\$script:DefaultBaselineLinkDirs\s*=\s*@\((.*?)\)", script, re.S
    )
    assert default_block is not None
    default_dirs = tuple(re.findall(r"'([^']+)'", default_block.group(1)))
    assert default_dirs == EXPECTED_BASELINE_DIRS

    forbidden_block = re.search(
        r"\$script:ForbiddenBaselineEntries\s*=\s*@\((.*?)\)", script, re.S
    )
    assert forbidden_block is not None
    forbidden = set(re.findall(r"'([^']+)'", forbidden_block.group(1)))
    for must_forbid in (
        "user_data",
        "logs",
        "job_store",
        "ext_data",
        ".staging",
        "capabilities.json",
        "secrets.json",
        "auth.json",
        "api_tokens.json",
        "preferences.json",
    ):
        assert must_forbid in forbidden
    assert forbidden.isdisjoint(default_dirs)

    # UTF-8 without BOM so Python json.loads(..., encoding='utf-8') parses preferences.json cleanly.
    assert "New-Object System.Text.UTF8Encoding($false)" in script
    assert '{"provider_routes_version": 3}' in script
    assert "Set-Content" not in _strip_ps_comments_and_strings(script)


def test_cua_baseline_doc_navigation_and_hygiene() -> None:
    doc = DOC_PATH.read_text(encoding="utf-8")
    index = VALIDATION_INDEX.read_text(encoding="utf-8")
    mkdocs = MKDOCS_PATH.read_text(encoding="utf-8")

    assert "windows-cua-baseline.md" in index
    assert "validation/windows-cua-baseline.md" in mkdocs
    assert "scripts/cua_tsp_env.ps1" in doc
    for subcmd in ("status", "install", "prepare-run", "cleanup-run"):
        assert subcmd in doc
    for dirname in EXPECTED_BASELINE_DIRS:
        assert dirname in doc
    assert "DATA_DIR" in doc
    assert "provider_routes_version" in doc
    assert "vm_state" in doc
    # No local macOS paths or secrets leaked into repo docs.
    assert "/Users/" not in doc


def test_tsp_windows_cua_skill_packaging_and_references() -> None:
    shared_skill = REPO_ROOT / ".agents" / "skills" / "tsp-windows-cua" / "SKILL.md"
    claude_skill = REPO_ROOT / ".claude" / "skills" / "tsp-windows-cua" / "SKILL.md"
    agents_md = REPO_ROOT / "AGENTS.md"
    docs_readme = REPO_ROOT / "docs" / "README.md"

    for path in (shared_skill, claude_skill):
        assert path.is_file(), f"missing skill file: {path}"
        assert not path.is_symlink(), f"skill file must be a regular file, not symlink: {path}"
        text = path.read_text(encoding="utf-8")
        assert text.startswith("---\nname: tsp-windows-cua\n")
        assert "/Users/" not in text
        assert "apigateway" not in text

    shared_text = shared_skill.read_text(encoding="utf-8")
    claude_text = claude_skill.read_text(encoding="utf-8")
    assert "../../../.agents/skills/tsp-windows-cua/SKILL.md" in claude_text
    for token in (
        "scripts/cua_tsp_env.ps1",
        "docs/validation/windows-cua-baseline.md",
        "baseline_data",
        "DATA_DIR",
        "provider_routes_version",
        "AllowEmptyCollection",
        "environment_release",
        'vm_state: "stopped"',
    ):
        assert token in shared_text, f"shared skill missing guidance for {token}"

    assert "tsp-windows-cua" in agents_md.read_text(encoding="utf-8")
    assert "windows-cua-baseline.md" in agents_md.read_text(encoding="utf-8")
    assert "validation/windows-cua-baseline.md" in docs_readme.read_text(encoding="utf-8")
    assert ".agents/skills/tsp-windows-cua/SKILL.md" in docs_readme.read_text(encoding="utf-8")
