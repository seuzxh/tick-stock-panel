#!/usr/bin/env python3
"""Build the source-only GXQuotes ZIP without gateway configuration or secrets."""

import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1] / "examples" / "gxquotes-data-source"
    names = (
        "plugin.yaml",
        "provider.py",
        "client.py",
        "normalize.py",
        "universe.py",
        "boards.py",
        "README.md",
    )
    contents = {name: (root / name).read_bytes() for name in names}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(args.output, "w", ZIP_DEFLATED) as archive:
        for name, data in contents.items():
            archive.writestr(name, data)
    print(args.output)


if __name__ == "__main__":
    main()
