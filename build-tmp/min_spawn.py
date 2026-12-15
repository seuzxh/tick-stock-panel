"""Reproduce the worker startup path exactly as the product uses it."""
import multiprocessing
import os
import sys
import threading
import time
import traceback

import app.backtest.worker as backtest_worker


def child(queue, cancel):
    queue.put({"type": "result"})


def main():
    results = {}
    task = {"kind": "engine_node", "data_dir": os.environ.get("DATA_DIR", ".")}
    try:
        result = backtest_worker.run_worker_task(task, timeout_seconds=60)
        results["product"] = result
    except Exception:
        results["product"] = traceback.format_exc()
    print("MIN_RESULT", str(results)[:5000])
    print("PYTHON", sys.version.split()[0], "EXEC", sys.executable)


if __name__ == "__main__":
    sys.path.insert(0, r"E:\tsp-build\backend")
    multiprocessing.freeze_support()
    main()
