#!/usr/bin/env python3
"""Read-only GXQuotes probe. Output never includes the configured gateway URL."""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
import time
import types
from datetime import UTC, datetime
from pathlib import Path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", default="600519.SH,000001.SZ,000001.SH,510300.SH,920001.BJ")
    parser.add_argument(
        "--full-market",
        action="store_true",
        help="Enumerate all A shares and fetch one snapshot + latest-minute round",
    )
    parser.add_argument("--output", type=Path, help="Write sanitized JSON report")
    args = parser.parse_args(argv)
    report = {"checked_at": datetime.now(UTC).isoformat(), "full_market": args.full_market}
    if not os.environ.get("KLINE_API_BASE_URL"):
        report["error"] = "Configure KLINE_API_BASE_URL in the backend environment"
        print(json.dumps(report, ensure_ascii=False))
        return 2
    root = Path(__file__).resolve().parents[1]
    package = types.ModuleType("_gxquotes_probe")
    package.__path__ = [str(root / "examples" / "gxquotes-data-source")]
    sys.modules[package.__name__] = package
    provider = None
    try:
        module = importlib.import_module("_gxquotes_probe.provider")
        provider = module.Provider()
        symbols = args.symbols.split(",")
        if not 1 <= len(symbols) <= 10:
            raise ValueError("Sample symbol count must be 1..10")
        samples = {}
        for dataset in ("daily", "minute", "realtime", "full_minute"):
            start = time.monotonic()
            results = [
                provider.test_dataset(dataset, symbols[i : i + 3])
                for i in range(0, len(symbols), 3)
            ]
            samples[dataset] = {
                "rows": sum(result["rows"] for result in results),
                "columns": results[0]["columns"],
                "requested_symbols": symbols,
            }
            errors = [result["error"] for result in results if "error" in result]
            if errors:
                samples[dataset]["error"] = "; ".join(errors)
            samples[dataset]["seconds"] = round(time.monotonic() - start, 3)
        report["samples"] = samples
        if args.full_market:
            start = time.monotonic()
            pool = provider._universe.symbols()
            report["universe"] = {
                "symbols": len(pool),
                "seconds": round(time.monotonic() - start, 3),
            }
            start = time.monotonic()
            quotes = provider.get_realtime()
            stamps = [r["timestamp"] for r in quotes if r.get("timestamp") is not None]
            report["snapshot"] = {
                "rows": len(quotes),
                "seconds": round(time.monotonic() - start, 3),
                "unknown_quote_time": len(quotes) - len(stamps),
                "null_volume": sum(r["volume"] is None for r in quotes),
                "quote_time_min_ms": min(stamps) if stamps else None,
                "quote_time_max_ms": max(stamps) if stamps else None,
            }
            start = time.monotonic()
            frame = provider.get_intraday_latest(count=3)
            report["latest_minute"] = {
                "rows": frame.height,
                "symbols": frame["symbol"].n_unique(),
                "seconds": round(time.monotonic() - start, 3),
            }
        failed = any("error" in v for v in samples.values())
    except Exception as exc:  # noqa: BLE001 -- CLI redacts all external exception text
        # Do not expose repr/tracebacks: third-party exceptions can contain request URLs.
        report["error"] = "Probe failed; inspect adapter tests and gateway permissions"
        report["error_type"] = type(exc).__name__
        failed = True
    finally:
        if provider is not None:
            provider.close()
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 2 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
