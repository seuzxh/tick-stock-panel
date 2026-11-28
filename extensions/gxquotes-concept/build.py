"""构建 GXQuotes 中焯概念板块前后端扩展包（tick-extension-package v1 ZIP）。"""
from __future__ import annotations

import argparse
import io
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import yaml

PACKAGE_ROOT = Path(__file__).resolve().parent
ARCHIVE_FILES: tuple[str, ...] = (
    "extension.yaml",
    "backend/__init__.py",
    "backend/client.py",
    "backend/service.py",
    "backend/extension.py",
    "frontend/extension.mjs",
)
FIXED_ZIP_TIME = (2026, 1, 1, 0, 0, 0)


def build_archive_bytes(root: Path = PACKAGE_ROOT) -> bytes:
    """将扩展包源码打包为确定性 ZIP 字节流（无时间戳抖动，便于摘要校验与测试）。"""
    buf = io.BytesIO()
    with ZipFile(buf, "w", compression=ZIP_DEFLATED) as zf:
        for rel_path in ARCHIVE_FILES:
            src = root / rel_path
            if not src.is_file():
                raise FileNotFoundError(f"缺少扩展包文件: {src}")
            info = ZipInfo(filename=rel_path, date_time=FIXED_ZIP_TIME)
            info.compress_type = ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, src.read_bytes())
    return buf.getvalue()


def build_archive(output_dir: Path, *, root: Path = PACKAGE_ROOT) -> Path:
    manifest = yaml.safe_load((root / "extension.yaml").read_text(encoding="utf-8"))
    version = manifest["version"]
    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = output_dir / f"gxquotes-concept-{version}.zip"
    out_path.write_bytes(build_archive_bytes(root))
    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="输出 ZIP 包的目标目录",
    )
    out = build_archive(parser.parse_args().output.resolve())
    print(out)


if __name__ == "__main__":
    main()
