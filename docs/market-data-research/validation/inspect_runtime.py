"""Export source inventories and isolated runtime/contract examples for the research.

No network, application startup, or user data access. Parquet/SQLite stay in a
TemporaryDirectory. --write exports JSON text only into this documentation tree.
"""
from __future__ import annotations

import argparse
import ast
from datetime import UTC, date, datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
DOCS = Path(__file__).resolve().parents[1]


def source_inventory():
    routes, providers = [], []
    for path in sorted((ROOT / "backend/app/api").glob("*.py")):
        tree = ast.parse(path.read_text())
        prefix = ""
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and ast.unparse(node.func) == "APIRouter":
                prefix = next((ast.literal_eval(k.value) for k in node.keywords if k.arg == "prefix"), "")
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                if (isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute)
                        and decorator.func.attr in {"get", "post", "put", "delete", "patch"}
                        and decorator.args and isinstance(decorator.args[0], ast.Constant)):
                    routes.append(dict(method=decorator.func.attr.upper(), path=prefix + decorator.args[0].value,
                                       handler=node.name, parameters=ast.unparse(node.args),
                                       source=str(path.relative_to(ROOT)), line=node.lineno))
    paths = ["packages/tivelo-data/src/tivelo_data/legacy/base.py",
             "backend/app/data_providers/custom/provider.py", "backend/app/data_providers/tickflow_provider.py"]
    for relative in paths:
        tree = ast.parse((ROOT / relative).read_text())
        for cls in (n for n in tree.body if isinstance(n, ast.ClassDef)):
            for node in cls.body:
                if isinstance(node, ast.FunctionDef) and node.name.startswith(("get_", "iter_")):
                    providers.append(dict(owner=cls.name, method=node.name, parameters=ast.unparse(node.args),
                                          returns=ast.unparse(node.returns) if node.returns else None,
                                          source=relative, line=node.lineno))
    return {"routes": routes, "provider_methods": providers}


def run():
    with tempfile.TemporaryDirectory(prefix="tsp-runtime-docs-") as temp:
        root = Path(temp)
        os.environ["DATA_DIR"] = str(root)
        sys.path.insert(0, str(ROOT / "backend"))
        for package in (ROOT / "packages").iterdir():
            if (package / "src").is_dir():
                sys.path.insert(0, str(package / "src"))
        from app.services.shared_work import SharedWork, WorkBusyError
        from app.services.workload import workload
        from tivelo_data.legacy.repository_state import EnrichedGenerationSnapshot
        from tivelo_contracts.conformance import reader_fixture
        from tivelo_contracts.data import BarQuery, Coverage, DatasetVersion, SnapshotManifest
        from tivelo_contracts.facts import BUSINESS_KEYS, RECORD_MODELS, REVISION_KEYS
        from tivelo_data.engine import DataEngine
        from tivelo_data.providers import FetchPage, FixedSourceResolver, ProviderCapability, ProviderDescriptor, SyncRequest
        from tivelo_data.records import arrow_schema
        from inspect_storage import load_function
        import polars as pl
        from app.market_time import CN_TZ
        from app.services.quote_freshness import QuoteFreshness

        storage_sample = json.loads((DOCS / "examples/storage-inspection.json").read_text())
        today = date(2026, 11, 27)
        # Reuse the verified storage record; this is an API projection fixture,
        # not a claim that the full polling thread has run.
        cache_row = {**storage_sample["enriched_storage"][-1],
                     "quote_ts": storage_sample["realtime_daily"][0]["quote_ts"], "change_pct": 0.1}
        frame = pl.DataFrame([cache_row])
        request_fixture = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
            quote_service=SimpleNamespace(get_enriched_today=lambda: (frame, today)),
            repo=SimpleNamespace(resolve_asset_type=lambda symbol: "stock"))))
        namespace = {"Request": object, "cn_today": lambda: today}
        latest_row = load_function("backend/app/api/kline.py", "_latest_live_candle", namespace)
        namespace.update(_latest_live_candle=latest_row, Query=lambda *a, **kw: None)
        endpoint = load_function("backend/app/api/kline.py", "get_daily_latest", namespace)
        freshness = QuoteFreshness(now=datetime(2026, 11, 27, 9, 30, 1, tzinfo=CN_TZ), trading=True)
        with patch.object(QuoteFreshness, "for_request", return_value=freshness):
            api_response = endpoint(request_fixture, symbol="600000.SH")
        assert api_response["row"]["close"] == 5.5
        assert api_response["quote_freshness"]["state"] == "live"
        assert latest_row(request_fixture, "missing") is None

        work = SharedWork("daily.prepare", max_entries=2, size_of=lambda value: len(json.dumps(value)))
        calls = []
        def fetch():
            calls.append("fetch")
            return {"symbol": "600000.SH", "close": 5.5}
        key = ("<DATA_DIR>", "stock", "600000.SH", "2026-11-27", "g0")
        first = work.run(key, fetch, ttl_s=30)
        assert work.run(key, fetch, ttl_s=30) == first and len(calls) == 1
        hit = work.cache_info()
        work.clear()
        assert work.run(key, fetch, ttl_s=30) == first and len(calls) == 2
        def fail():
            raise RuntimeError("synthetic provider failure")
        try:
            work.run("failure", fail, ttl_s=30)
        except RuntimeError:
            pass
        else:
            raise AssertionError("failure swallowed")
        try:
            work.run("failure", fetch, ttl_s=30)
        except WorkBusyError:
            backoff = True
        else:
            raise AssertionError("failure backoff absent")

        base = EnrichedGenerationSnapshot("g0", "g0")
        today = base.changed("g1", date(2026, 11, 27))
        revised = today.changed("g2", date(2026, 11, 26))
        versions = []
        for label, snapshot in [("before", base), ("today_only", today), ("historical_revision", revised)]:
            payload = snapshot.payload()
            payload["updated_at_ns"] = 0  # Nondeterministic wall clock intentionally normalized.
            versions.append(dict(stage=label, payload=payload,
                                 through_26=snapshot.through(date(2026, 11, 26)),
                                 through_27=snapshot.through(date(2026, 11, 27))))
        assert versions[0]["through_26"] == versions[1]["through_26"] == "g0"
        assert versions[2]["through_26"] == "g2"

        records = tuple(reader_fixture()["bars"])
        class Provider:
            def describe(self):
                return ProviderDescriptor(provider_id="research-fixture", version="1",
                    source_ids=tuple(sorted({r.source_id for r in records})), capabilities=(ProviderCapability(
                        record_type="bar", market_id="cn.equity", asset_class="equity", timeframes=("1d",),
                        price_bases=("raw",), knowledge_basis="historical_versions",
                        normalization_version="research-v1", bar_convention_id="synthetic.day"),))
            def check_ready(self, context):
                context.check_cancelled()
            def fetch(self, request, cursor, context):
                return FetchPage(records, None, Coverage(status="complete", requested_units=1,
                    completed_units=1, row_count=len(records)))
            def close(self):
                pass
        engine = DataEngine(root / "native", FixedSourceResolver(Provider(), "a" * 64))
        request = SyncRequest(dataset_id="bar", record_type="bar", market_id="cn.equity", asset_class="equity",
            instrument_ids=tuple(sorted({r.instrument_id for r in records})),
            start=datetime(2000, 1, 1, tzinfo=UTC), end=datetime(2030, 1, 1, tzinfo=UTC),
            timeframe="1d", price_basis="raw")
        candidate = engine.sync(engine.plan_sync(request))
        version = engine.publish(candidate)
        snapshot = engine.create_snapshot((version.version_id,))
        DatasetVersion.model_validate_json(version.model_dump_json())
        SnapshotManifest.model_validate_json(snapshot.model_dump_json())
        with engine.open_reader(snapshot.snapshot_id) as reader:
            rows = reader.bars(BarQuery(instrument_ids=request.instrument_ids, timeframe="1d",
                start=request.start, end=request.end, as_of=datetime(2030, 1, 1, tzinfo=UTC)))
            assert rows
        schemas = {}
        for kind, model in RECORD_MODELS.items():
            schema = arrow_schema(kind)
            schemas[kind] = dict(fields=[dict(name=f.name, type=str(f.type), nullable=f.nullable) for f in schema],
                metadata={k.decode(): v.decode() for k, v in schema.metadata.items()},
                business_key=BUSINESS_KEYS[kind], revision_key=REVISION_KEYS[kind],
                json_schema=model.model_json_schema())
        stats = workload.snapshot()
        # Runtime durations are not performance benchmarks and are omitted.
        stats.pop("uptime_s", None)
        for counters in stats["groups"].values():
            counters.pop("total_ms", None)
            counters.pop("max_ms", None)
        return dict(baseline=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            evidence="isolated synthetic execution; no gateway or browser integration",
            inventory=source_inventory(), shared_work=dict(key=key, result=first, hit_cache=hit,
                calls_after_clear=len(calls), failure_backoff=backoff, workload=stats), generations=versions,
            realtime_projection=dict(evidence="actual API function with synthetic in-memory dependencies; not HTTP integration",
                provider=storage_sample["inputs"]["realtime"], raw=storage_sample["realtime_daily"],
                memory=cache_row, api=api_response),
            native=dict(schemas=schemas, dataset_version=version.model_dump(mode="json"),
                        snapshot=snapshot.model_dump(mode="json"), reader_rows=[r.model_dump(mode="json") for r in rows],
                        directory=sorted(str(p.relative_to(root / "native")) for p in (root / "native").rglob("*") if p.is_file())))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    result = run()
    if args.write:
        (DOCS / "examples/runtime-inspection.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"routes": len(result["inventory"]["routes"]),
                      "native_schemas": len(result["native"]["schemas"]), "checks": "passed"}))
