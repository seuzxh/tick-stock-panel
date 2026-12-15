"""Run the packaged engine check and print the underlying job error before cleanup."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

exe, check = sys.argv[1], Path(sys.argv[2])
check.mkdir(parents=True, exist_ok=True)
report = check / "engine-check.json"
env = dict(os.environ, DATA_DIR=str(check / "data"), TSP_ENV_FILE=str(check / "empty.env"), NUMBA_NUM_THREADS="4")
Path(env["TSP_ENV_FILE"]).touch()
original = tempfile.mkdtemp

seen = []

def tracking_mkdtemp(*args, **kwargs):
    path = original(*args, **kwargs)
    seen.append(path)
    return path

tempfile.mkdtemp = tracking_mkdtemp
code = subprocess.run([exe, "--engine", "--report", str(report), "check"], env=env).returncode
print("EXIT", code)
print("REPORT", report.read_text(encoding="utf-8")[:1500])
for path in seen:
    for database in Path(path).rglob("jobs.sqlite3"):
        print("DB", database)
        connection = sqlite3.connect(database)
        for table in [row[0] for row in connection.execute("select name from sqlite_master where type='table'")]:
            print("TABLE", table)
            for row in connection.execute(f"select * from {table} limit 3"):
                print("ROW", str(row)[:5000])
