"""Check JobStore creation with the build environment's Python."""
import json
import os
import sqlite3
import sys
import tempfile
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
result = {"temp_dir": tempfile.gettempdir()}
root = Path(tempfile.mkdtemp(prefix="tsp-store-probe-"))
result["probe_root"] = str(root)
result["probe_root_writable"] = os.access(root, os.W_OK)
target = root / "research" / "engine"
try:
    target.mkdir(parents=True, exist_ok=True)
    result["mkdir"] = "ok"
except Exception:
    result["mkdir_error"] = traceback.format_exc()
try:
    connection = sqlite3.connect(target / "jobs.sqlite3", timeout=10, isolation_level=None)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA synchronous=FULL")
    connection.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY)")
    connection.execute("BEGIN IMMEDIATE")
    connection.commit()
    connection.close()
    result["sqlite"] = "ok"
except Exception:
    result["sqlite_error"] = traceback.format_exc()
try:
    from app.services.engine_jobs.storage import JobStore

    result["store"] = str(JobStore(root / "store"))
except Exception:
    result["store_error"] = traceback.format_exc()
print("PROBE_JSON " + json.dumps(result, ensure_ascii=True, indent=1))
