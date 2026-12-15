"""Diagnose the Windows engine failure by capturing the worker traceback.

Runs only in the build environment on the build machine. It mounts the same
materialized engine trees as the frozen application and does not change shipped code.
"""
import json
import sys
import tempfile
import traceback
from pathlib import Path

repo = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(repo / "backend"))

bundle = repo / "backend" / "dist" / "TSP" / "_internal" / "tivelo-release"
lock = json.loads((bundle / "compatibility-lock.json").read_text(encoding="utf-8"))
store_root = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None
versions = store_root / "tivelo-desktop" / "versions" if store_root else bundle / "versions"

from app.desktop_engines import probe
from app.desktop_engines.bundle import Wheel

wheels = [Wheel.model_validate(wheel) for wheel in lock["wheels"]]
engine_names = ("tivelo_data", "tivelo_backtest", "tivelo_contracts", "tivelo_market_cn", "tivelo_extensions")
for loaded in [name for name in sys.modules if name.split(".")[0] in engine_names]:
    del sys.modules[loaded]

paths = {}
for wheel in wheels:
    if wheel.name not in ("tivelo-data", "tivelo-backtest"):
        continue
    matches = list(versions.glob(wheel.sha256))
    if not matches:
        raise SystemExit(f"missing materialized tree for {wheel.name}")
    paths[wheel.name] = matches[0]
sys.path[:0] = [str(path) for path in paths.values()]

import app.services.engine_jobs.worker as engine_worker
import app.backtest.worker as backtest_worker

original_engine_entry = engine_worker.worker_entry
original_backtest_entry = backtest_worker._worker_entry
dump = Path(tempfile.gettempdir()) / "tsp-worker-traceback.txt"


def wrap(original):
    def wrapped(task, events, cancel):
        try:
            return original(task, events, cancel)
        except BaseException:
            dump.write_text(traceback.format_exc(), encoding="utf-8")
            raise

    return wrapped


engine_worker.worker_entry = wrap(original_engine_entry)
backtest_worker._worker_entry = wrap(original_backtest_entry)

try:
    result = probe.run(
        bundle / "tivelo-conformance.json",
        {wheel.name: wheel for wheel in wheels},
        paths,
        lock["dependencies"],
    )
    print("RESULT", json.dumps(result, ensure_ascii=True)[:900])
except BaseException:
    print("PROBE_FAILED")
    traceback.print_exc()
    if dump.is_file():
        print("WORKER_TRACEBACK")
        print(dump.read_text(encoding="utf-8")[-7000:])
