"""GXQuotes distributable must include every imported provider module."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile


def test_build_includes_board_catalog_module(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    output = tmp_path / "gxquotes.zip"

    subprocess.run(
        [sys.executable, str(root / "scripts/build_gxquotes_plugin.py"), "--output", str(output)],
        check=True,
        cwd=root,
    )

    with ZipFile(output) as archive:
        assert "boards.py" in archive.namelist()
