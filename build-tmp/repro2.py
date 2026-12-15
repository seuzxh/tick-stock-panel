"""Locate which storage step fails inside the packaged app on this machine."""
import json
import os
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

probe = r'''
import json, os, sqlite3, sys, tempfile, traceback
from pathlib import Path
out = {}
try:
    from app.services.engine_jobs.storage import JobStore
    out["import"] = "ok"
except Exception:
    out["import"] = traceback.format_exc()
try:
    root = Path(tempfile.mkdtemp(prefix="tsp-store-"))
    out["temp_root"] = str(root)
    out["temp_writable"] = os.access(root, os.W_OK)
    out["store"] = str(JobStore(root))
except Exception:
    out["store_error"] = traceback.format_exc()
print("PROBE_JSON " + json.dumps(out, ensure_ascii=True))
'''
exe, env_file, data_dir = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
env_file.parent.mkdir(parents=True, exist_ok=True)
env_file.touch()
env = dict(os.environ, DATA_DIR=str(data_dir), TSP_ENV_FILE=str(env_file))
code = (
    "import runpy, sys; sys.argv = ['TSP']; "
    + probe
)
result = subprocess.run([exe, "--check-market-sources"], env=env, capture_output=True, text=True)
print("SANITY_EXIT", result.returncode)
for stream_name, stream in (("STDOUT", result.stdout), ("STDERR", result.stderr)):
    for line in stream.splitlines():
        if line.strip():
            print(stream_name, line[:300])
print("PROBE_JSON_LINE_COUNT", len(result.stdout.splitlines()))
