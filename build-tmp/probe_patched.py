"""Diagnose the Windows engine failure by capturing the worker traceback.

Runs only in the build environment on the build machine. It mirrors how the
frozen application mounts the engine release and never changes shipped code.
"""
import json
import sys
import tempfile
import traceback
from pathlib import Path

repo = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(repo / "backend"))
dump = Path(tempfile.gettempdir()) / "tsp-worker-traceback.txt"

bundle = repo / "backend" / "dist" / "TSP" / "_internal" / "tivelo-release"
lock = json.loads((bundle / "compatibility-lock.json").read_text(encoding="utf-8"))

from app.desktop_engines import probe
from app.desktop_engines.bundle import Wheel

wheels = [Wheel.model_validate(wheel) for wheel in lock["wheels"]]
paths = {wheel.name: bundle for wheel in wheels}
expected = {wheel.name: wheel for wheel in wheels}

import app.services.engine_jobs.worker as engine_worker
import app.backtest.worker as backtest_worker

original_engine_entry = engine_worker.worker_entry
original_backtest_entry = backtest_worker._worker_entry


def record(name):
    def wrapped(task, events, cancel):
        try:
            return {"engine": original_engine_entry, "backtest": original_backtest_entry}[name](
                task, events, cancel
            )
        except BaseException:
            dump.write_text(traceback.format_exc(), encoding="utf-8")
            raise

    return wrapped


engine_worker.worker_entry = record("engine")
backtest_worker._worker_entry = record("backtest")

try:
    result = probe.run(
        bundle / "tivelo-conformance.json",
        expected,
        paths,
        lock["dependencies"],
    )
    print("RESULT", json.dumps(result, ensure_ascii=True)[:900])
except BaseException:
    print("PROBE_FAILED")
    traceback.print_exc()
    if dump.is_file():
        print("WORKER_TRACEBACK")
        print(dump.read_text(encoding="utf-8")[-6000:])
