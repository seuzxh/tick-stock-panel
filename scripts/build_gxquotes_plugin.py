#!/usr/bin/env python3
"""Build the source-only GXQuotes ZIP without gateway configuration or secrets."""

import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    source = root / "backend/app/plugins/gxquotes"
    metadata = root / "examples/gxquotes-data-source"
    names = (
        "plugin.yaml",
        "provider.py",
        "client.py",
        "normalize.py",
        "universe.py",
        "boards.py",
        "README.md",
    )
    # Keep extracted content stable across Windows and Unix checkouts.
    contents = {}
    for name in names:
        path = (source if name.endswith(".py") else metadata) / name
        contents[name] = path.read_bytes().replace(b"\r\n", b"\n")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(args.output, "w", ZIP_DEFLATED) as archive:
        for name, data in contents.items():
            archive.writestr(name, data)
    print(args.output)


if __name__ == "__main__":
    main()
