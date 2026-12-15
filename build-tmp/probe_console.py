"""Compare the packaged engine check started with and without a console."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

exe = sys.argv[1]
base = Path(sys.argv[2])
creation = int(sys.argv[3])
report = base / "report.json"
report.parent.mkdir(parents=True, exist_ok=True)
env = dict(os.environ, DATA_DIR=str(base / "data"), PYINSTALLER_RESET_ENVIRONMENT="1")
started = time.time()
result = subprocess.run(
    [exe, "--engine", "--report", str(report), "check"],
    env=env,
    capture_output=True,
    text=True,
    timeout=400,
    creationflags=creation,
)
print("CREATIONFLAGS", creation, "EXIT", result.returncode, "SECONDS", round(time.time() - started, 1))
print("REPORT", report.read_text(encoding="utf-8")[:400] if report.is_file() else "MISSING")
for line in (result.stderr or "").splitlines()[-8:]:
    print("STDERR", line[:600])
