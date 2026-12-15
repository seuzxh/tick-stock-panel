"""Run a store probe inside the frozen desktop executable's own interpreter."""
import os
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

exe, env_file, data_dir = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
env_file.parent.mkdir(parents=True, exist_ok=True)
env_file.touch()
env = dict(os.environ, DATA_DIR=str(data_dir), TSP_ENV_FILE=str(env_file))

source = r'''
import json, os, sqlite3, sys, tempfile, traceback
from pathlib import Path
out = {"frozen": bool(getattr(sys, "frozen", False)), "executable": sys.executable}
try:
    from app.services.engine_jobs.storage import JobStore
    out["import"] = "ok"
except Exception:
    out["import_error"] = traceback.format_exc()
try:
    root = Path(tempfile.mkdtemp(prefix="tsp-frozen-probe-"))
    out["root"] = str(root)
    out["writable"] = os.access(root, os.W_OK)
    out["store"] = str(JobStore(root / "store"))
except Exception:
    out["store_error"] = traceback.format_exc()
print("PROBE_JSON " + json.dumps(out, ensure_ascii=True, indent=1))
'''
bootstrap = Path(__file__).resolve().parent / "_frozen_probe_bootstrap.py"
bootstrap.write_text(source, encoding="utf-8")
env["PYTHONPATH"] = str(bootstrap.parent)
# The frozen app cannot take arbitrary -c code; run the probe via the engine check's own
# import of app.services, using the check-market-sources entry which imports the app package.
result = subprocess.run([exe, "--check-market-sources"], env=env, capture_output=True, text=True, timeout=180)
print("ENTRY_EXIT", result.returncode)
for name, stream in (("STDOUT", result.stdout), ("STDERR", result.stderr)):
    tail = [line for line in stream.splitlines() if line.strip()]
    print(name, "LINES", len(tail))
    for line in tail[-12:]:
        print(name, line[:600])
