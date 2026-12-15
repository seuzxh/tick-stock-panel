"""Run the release probe in the build environment to expose the real traceback."""
import json
import sys
import traceback
from pathlib import Path

repo = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(repo / "backend"))
bundle = repo / "backend" / "dist" / "TSP" / "_internal" / "tivelo-release"
out = {"bundle": str(bundle), "bundle_exists": bundle.is_dir()}
try:
    from tivelo_contracts.errors import TiveloError
    from app.desktop_engines import probe

    lock = json.loads((bundle / "compatibility-lock.json").read_text(encoding="utf-8"))
    out["lock_keys"] = sorted(lock)
    out["wheels"] = [wheel["filename"] for wheel in lock["wheels"]]
    result = probe.run(
        json.dumps({"fixture": None}),
        lock,
        {"tivelo-data": bundle, "tivelo-backtest": bundle},
        lock["dependencies"],
    )
    out["result"] = result
except Exception:
    out["traceback"] = traceback.format_exc()
print("RUN_JSON " + json.dumps(out, ensure_ascii=True, indent=1))
