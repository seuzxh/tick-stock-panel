"""Diagnose the Windows engine failure by capturing the worker traceback locally.

This runs only in the build environment on the build machine and never modifies
the shipped product: the worker module is patched in memory before the probe runs.
"""
import json
import os
import sys
import tempfile
import traceback
from pathlib import Path

repo = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(repo / "backend"))
dump = Path(tempfile.gettempdir()) / "tsp-worker-traceback.txt"

from app.services.engine_jobs import worker as engine_worker

original_entry = engine_worker.worker_entry


def patched_entry(task, events, cancel):
    try:
        return original_entry(task, events, cancel)
    except BaseException:
        dump.write_text(traceback.format_exc(), encoding="utf-8")


# The spawned process re-imports the target function from the module, so patch the
# module attribute that multiprocessing resolves by name.
engine_worker.worker_entry = patched_entry

import app.backtest.worker as backtest_worker

original_worker_entry = backtest_worker._worker_entry


def patched_backtest_entry(task, events, cancel):
    try:
        return original_worker_entry(task, events, cancel)
    except BaseException:
        dump.write_text(traceback.format_exc(), encoding="utf-8")


backtest_worker._worker_entry = patched_backtest_entry

bundle = repo / "backend" / "dist" / "TSP" / "_internal" / "tivelo-release"
lock = json.loads((bundle / "compatibility-lock.json").read_text(encoding="utf-8"))
from app.desktop_engines import probe

result = probe.run(
    bundle / "tivelo-conformance.json",
    {wheel["name"]: bundle / wheel["filename"] for wheel in lock["wheels"]},
    {"tivelo-data": bundle, "tivelo-backtest": bundle},
    lock["dependencies"],
)
print("RESULT", json.dumps(result, ensure_ascii=True)[:800])
