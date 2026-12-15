"""Compare how the packaged exe behaves when started with and without a report."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

exe = sys.argv[1]
data_dir = Path(sys.argv[2])
report = Path(sys.argv[3])
report.parent.mkdir(parents=True, exist_ok=True)
env = dict(os.environ, DATA_DIR=str(data_dir), PYINSTALLER_RESET_ENVIRONMENT="1")
for arguments in (
    ["--engine", "--report", str(report), "status"],
    ["--engine", "--report", str(report), "check"],
):
    started = time.time()
    result = subprocess.run([exe, *arguments], env=env, capture_output=True, text=True, timeout=400)
    print("ARGS", arguments[-1], "EXIT", result.returncode, "SECONDS", round(time.time() - started, 1))
    print("STDOUT_BYTES", len(result.stdout), "STDERR_BYTES", len(result.stderr))
    for line in (result.stderr or "").splitlines()[-6:]:
        print("STDERR", line[:700])
    if report.is_file():
        print("REPORT", report.read_text(encoding="utf-8")[:1600])
    else:
        print("REPORT_MISSING")
