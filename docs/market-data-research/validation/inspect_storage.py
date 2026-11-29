"""Reproduce documentation samples without starting services or reading user data.

Run from repository root with backend/.venv/bin/python. --write updates only
the documentation JSON/SQL next to this script; all Parquet stays temporary.
"""
from __future__ import annotations

import argparse
import ast
from datetime import date, datetime, time as dt_time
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


def load_function(path, name, namespace):
    """Execute an unchanged function AST without importing its API/router module."""
    tree = ast.parse((ROOT / path).read_text())
    node = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)
    node.decorator_list = []
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), "exec"), namespace)
    return namespace[name]


def run():
    with tempfile.TemporaryDirectory(prefix="tsp-schema-docs-") as temp:
        root = Path(temp)
        os.environ["DATA_DIR"] = str(root)
        sys.path.insert(0, str(ROOT / "backend"))
        for package in (ROOT / "packages").iterdir():
            if (package / "src").is_dir():
                sys.path.insert(0, str(package / "src"))

        import duckdb
        import polars as pl
        import pyarrow.parquet as pq
        from app.config import settings
        from app.data_providers.minute_normalizer import _normalize_minute
        from app.indicators.pipeline import ENRICHED_STORAGE_COLS, compute_enriched, _select_storage_cols
        from app.parquet import DAILY_STORAGE_SCHEMA, ENRICHED_STORAGE_SCHEMA
        from app.services.instrument_sync import _flatten_instruments
        from app.services.kline_sync import (
            _normalize_daily, _normalize_adj_factor, _align_adj_factor_frame,
            _write_minute_partition,
        )
        from app.services.financial_sync import _merge_report_history
        from app.market_time import CN_TZ
        from app.tickflow.repository import DataStore, KlineRepository

        settings.data_dir = root
        # The research does not exercise desktop legacy-data migration.
        with patch.object(DataStore, "_migrate_legacy_data_dir", return_value=None):
            store = DataStore(root, defer_database=True)
        repo = KlineRepository(store)
        d1, d2 = date(2026, 11, 26), date(2026, 11, 27)
        inputs = [
            dict(ts_code="600000.SH", trade_date="2026-11-26", open=9.8, high=10.2,
                 low=9.7, close=10.0, vol=100.0, amt=100000.0),
            dict(ts_code="600000.SH", trade_date="2026-11-27", open=5.0, high=5.6,
                 low=4.9, close=5.5, vol=200.0, amt=110000.0),
        ]
        raw = _normalize_daily(pl.DataFrame(inputs))
        factor_input = [{"symbol": "600000.SH", "date": "2026-11-27", "adj_factor": 2.0}]
        factors = _align_adj_factor_frame(_normalize_adj_factor(pl.DataFrame(factor_input)))
        inst_input = [{"symbol": "600000.SH", "name": "合成股票", "code": "600000",
                       "exchange": "SH", "region": "CN", "type": "stock",
                       "ext": {"listing_date": "2000-01-01", "total_shares": 2000000,
                               "float_shares": 1000000, "tick_size": 0.01,
                               "limit_up": 6.05, "limit_down": 4.95}}]
        instruments = pl.DataFrame(_flatten_instruments(inst_input)).with_columns(pl.lit(d2).alias("as_of"))
        enriched = compute_enriched(raw, factors=factors, instruments=instruments)
        enriched_storage = _select_storage_cols(enriched)
        assert enriched.filter(pl.col("date") == d1)["close"][0] == 5.0
        assert enriched.filter(pl.col("date") == d1)["raw_close"][0] == 10.0
        assert enriched.filter(pl.col("date") == d2)["turnover_rate"][0] == 2.0
        assert len(ENRICHED_STORAGE_COLS) == 15
        # Historical input has no quote_ts. Writer selects existing columns only.
        assert "quote_ts" not in enriched_storage.columns
        minute_input = [{"symbol": "600000.SH", "timestamp": 1795743000000,
                         "open": 9.8, "high": 10.0, "low": 9.8,
                         "close": 10.0, "volume": 20, "amount": None}]
        minute = _normalize_minute(pl.DataFrame(minute_input))
        assert minute["datetime"][0] == datetime(2026, 11, 27, 9, 30)
        realtime_input = [{"symbol": "600000.SH", "last_price": 5.5, "prev_close": 5.0,
                           "open": 5.0, "high": 5.6, "low": 4.9, "volume": 200.0,
                           "amount": 110000.0, "timestamp": 1795743000000}]
        build_daily = load_function("backend/app/services/quote_service.py", "_build_daily",
                                    {"pl": pl, "cn_today": lambda: d2, "datetime": datetime,
                                     "dt_time": dt_time, "CN_TZ": CN_TZ})
        realtime_daily = build_daily(realtime_input)
        assert realtime_daily["quote_ts"][0] == 1795743000000
        assert realtime_daily["date"][0] == d2
        assert build_daily([{**realtime_input[0], "timestamp": 1795656600000}]).is_empty()

        frames = {}

        def write(folder, frame, filename="part.parquet", partition=None):
            path = root / folder
            if partition:
                path /= f"date={partition}"
            path.mkdir(parents=True, exist_ok=True)
            path /= filename
            frame.write_parquet(path)
            frames[str(path.relative_to(root))] = frame

        for asset, symbol, daily_dir, enriched_dir in (
            ("stock", "600000.SH", "kline_daily", "kline_daily_enriched"),
            ("index", "000001.SH", "kline_index_daily", "kline_index_enriched"),
            ("etf", "510300.SH", "kline_etf_daily", "kline_etf_enriched"),
        ):
            for day in (d1, d2):
                write(daily_dir, raw.filter(pl.col("date") == day).with_columns(pl.lit(symbol).alias("symbol")), partition=day)
                # Index/ETF fixtures reuse field shapes, not market economics.
                write(enriched_dir, enriched_storage.filter(pl.col("date") == day).with_columns(pl.lit(symbol).alias("symbol")), partition=day)
            if asset != "stock":
                write(f"instruments_{asset}", pl.DataFrame({"symbol": [symbol], "name": [f"合成{asset}"],
                      "code": [symbol.split('.')[0]], "asset_type": [asset]}), f"instruments_{asset}.parquet")
        write("instruments", instruments, "instruments.parquet")
        write("adj_factor", factors, "all.parquet")
        write("adj_factor_etf", factors.with_columns(pl.lit("510300.SH").alias("symbol")), "all.parquet")
        write("kline_minute", minute, partition=d2)
        write("kline_etf_minute", minute.with_columns(pl.lit("510300.SH").alias("symbol")), partition=d2)
        for folder in ("instruments_ext", "kline_ext"):
            write(folder, pl.DataFrame({"symbol": ["600000.SH"], "example_tag": ["legacy"]}))
        for table, value in (("metrics", "roe"), ("income", "revenue"),
                             ("balance_sheet", "total_assets"), ("cash_flow", "operating_cash_flow"),
                             ("shares", "float_shares")):
            write(f"financials/{table}", pl.DataFrame({"symbol": ["600000.SH"],
                  "period_end": [date(2026, 9, 30)], "announce_date": [date(2026, 10, 30)], value: [100.0]}))
        write("depth5", pl.DataFrame({"symbol": ["600000.SH"], "sealed_up": [True], "sealed_down": [False],
              "ask1_vol": [0], "bid1_vol": [300], "status": ["limit_up"], "fetched_at": [1795743000.0]},
              schema={"symbol": pl.String, "sealed_up": pl.Boolean, "sealed_down": pl.Boolean,
                      "ask1_vol": pl.Int64, "bid1_vol": pl.Int64, "status": pl.String, "fetched_at": pl.Float64}), partition=d2)
        for name, mode in (("sample_snapshot", "snapshot"), ("sample_timeseries", "timeseries")):
            folder = f"ext_data/{name}"
            write(folder if mode == "snapshot" else folder + "/timeseries",
                  pl.DataFrame({"symbol": ["600000.SH"], "score": [1.5]}),
                  partition=d2 if mode == "timeseries" else None)
            (root / folder / "config.json").write_text(json.dumps({"id": name, "mode": mode}))

        statements = []
        recorder = SimpleNamespace(execute=lambda sql: statements.append(sql))
        store._register_views(recorder)
        db = store.db  # Executes the real registration functions against synthetic files.
        baseline_views = [row[0] for row in db.execute("SHOW TABLES").fetchall()]
        assert len(baseline_views) == 25, baseline_views
        assert db.execute("SELECT count(*) FROM kline_daily_all").fetchone()[0] == 6
        assert db.execute("SELECT DISTINCT source FROM kline_daily_all").fetchall() == [("tickflow",)]
        assert "ma5" not in [r[0] for r in db.execute("DESCRIBE kline_enriched").fetchall()]

        refresh_ext = load_function("backend/app/api/ext_data.py", "_refresh_views",
                                    {"Request": object, "Path": Path, "json": json})
        refresh_ext(SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(repo=repo))))
        views = [row[0] for row in db.execute("SHOW TABLES").fetchall()]
        assert len(views) == 27
        catalogs = {name: {"columns": [{"name": r[0], "type": r[1], "nullable": r[2]}
                                      for r in db.execute(f'DESCRIBE "{name}"').fetchall()],
                           "rows": db.execute(f'SELECT * FROM "{name}" LIMIT 3').fetchall()}
                    for name in views}
        files = {path: {"polars_schema": {k: str(v) for k, v in frame.schema.items()},
                        "arrow_schema": str(pq.read_schema(root / path)), "rows": frame.to_dicts()}
                 for path, frame in frames.items()}

        # Verify mutation visibility and explicitly rebind additive schemas.
        daily_path = root / "kline_daily" / f"date={d1}" / "part.parquet"
        changed = pl.read_parquet(daily_path).with_columns(pl.lit(10.25).alias("close"))
        changed.write_parquet(daily_path)
        assert db.execute("SELECT close FROM kline_daily WHERE date=?", [d1]).fetchone()[0] == 10.25
        new_day = date(2026, 11, 30)
        write("kline_daily", changed.with_columns(pl.lit(new_day).alias("date")), partition=new_day)
        count_before_refresh = db.execute("SELECT count(*) FROM kline_daily").fetchone()[0]
        write("kline_daily", changed.with_columns(pl.lit(new_day).alias("date"), pl.lit(123).alias("quote_ts")), partition=new_day)
        assert repo.refresh_view("kline_daily", str(root / "kline_daily/**/*.parquet"))
        assert db.execute("SELECT count(*) FROM kline_daily").fetchone()[0] == 3
        assert db.execute("SELECT quote_ts FROM kline_daily WHERE date=?", [d1]).fetchone()[0] is None

        minute_dir = root / "case_minutes"
        _write_minute_partition(minute, minute_dir)
        _write_minute_partition(minute.with_columns(pl.lit(10.1).alias("close")), minute_dir)
        result = pl.read_parquet(minute_dir / f"date={d2}/part.parquet")
        assert result.height == 1 and result["close"][0] == 10.1
        _write_minute_partition(minute, minute_dir, missing_only=True)
        assert pl.read_parquet(minute_dir / f"date={d2}/part.parquet")["close"][0] == 10.1
        duplicate = pl.concat([raw.head(1), raw.head(1)])
        repo.append_daily_asset("stock", duplicate.with_columns(pl.lit(date(2026, 11, 25)).alias("date")))
        duplicate_path = root / "kline_daily/date=2026-11-25/part.parquet"
        first_write_duplicates = pl.read_parquet(duplicate_path).height
        assert first_write_duplicates == 2

        financial = _merge_report_history(
            pl.DataFrame({"symbol": ["600000.SH"], "period_end": [d1], "announce_date": [d1], "roe": [1.0], "extra": [2.0]}),
            pl.DataFrame({"symbol": ["600000.SH"], "period_end": [d1], "announce_date": [d2], "roe": [3.0]}))
        assert financial["roe"][0] == 3.0 and financial["extra"][0] == 2.0
        # Empty first startup skips absent views. Failed refresh preserves an existing definition.
        with patch.object(DataStore, "_migrate_legacy_data_dir", return_value=None):
            empty = DataStore(root / "empty")
        assert empty.db.execute("SHOW TABLES").fetchall() == []
        empty.close()
        preserved = not repo.refresh_view("kline_daily", str(root / "absent/**/*.parquet"))
        assert preserved and "kline_daily" in [r[0] for r in db.execute("SHOW TABLES").fetchall()]

        from tivelo_data.storage import SnapshotStore
        research = SnapshotStore(root / "research")
        with research.connection() as connection:
            sqlite_objects = [{"type": row[0], "name": row[1], "sql": row[2]}
                              for row in connection.execute(
                                  "SELECT type,name,sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type,name")]
            sqlite_tables = {row["name"]: {"columns": connection.execute(
                                 f'PRAGMA table_info("{row["name"]}")').fetchall(),
                                 "foreign_keys": connection.execute(f'PRAGMA foreign_key_list("{row["name"]}")').fetchall()}
                             for row in sqlite_objects if row["type"] == "table"}
            metadata = dict(connection.execute("SELECT key,value FROM metadata"))
            metadata["publication_stream"] = "<generated 32-hex stream identity>"
            assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
            assert connection.execute("PRAGMA synchronous").fetchone()[0] == 2

        result = {"source_revision": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
                  "sample_kind": "synthetic; not gxquotes responses or production data",
                  "versions": {"polars": pl.__version__, "duckdb": duckdb.__version__},
                  "read_contracts": {"daily": {k: str(v) for k, v in DAILY_STORAGE_SCHEMA.items()},
                                     "enriched": {k: str(v) for k, v in ENRICHED_STORAGE_SCHEMA.items()}},
                  "inputs": {"daily": inputs, "factor": factor_input, "minute": minute_input,
                             "instruments": inst_input, "realtime": realtime_input},
                  "realtime_daily": realtime_daily.to_dicts(),
                  "normalized_daily": raw.to_dicts(), "enriched_storage": enriched_storage.to_dicts(),
                  "files": files, "views": catalogs,
                  "research_index": {"objects": sqlite_objects, "tables": sqlite_tables,
                                     "metadata_example": metadata, "foreign_keys": True, "synchronous": "FULL"},
                  "checks": {"base_views": 21, "unified_views": 4, "dynamic_extension_views": 2,
                             "enriched_storage_candidates": len(ENRICHED_STORAGE_COLS),
                             "same_schema_replacement_visible": True, "new_partition_count_before_refresh": count_before_refresh,
                             "new_partition_count_after_refresh": 3, "union_by_name_missing_quote_ts_null": True,
                             "empty_startup_view_count": 0, "failed_refresh_keeps_old_definition": True,
                             "minute_update_last_wins": True, "minute_missing_only_preserves_existing": True,
                             "daily_first_write_duplicate_rows": first_write_duplicates,
                             "realtime_stale_timestamp_filtered": True,
                             "qfq_10_to_5_raw_close_10": True, "turnover_200_lots_1m_shares_percent": 2.0,
                             "financial_latest_nonnull_merge": financial.to_dicts()}}
        store.close()
        sql = "\n\n".join(s.strip().replace(str(root), "<DATA_DIR>") + ";" for s in statements)
        return result, "\n".join(line.rstrip() for line in sql.splitlines())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    report, sql = run()
    if args.write:
        (DOCS / "examples").mkdir(exist_ok=True)
        (DOCS / "storage").mkdir(exist_ok=True)
        (DOCS / "examples/storage-inspection.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n")
        (DOCS / "storage/views.sql").write_text(
            "-- Generated from DataStore registration; all fixture assets exist.\n"
            "-- Replace <DATA_DIR> with a SQL-escaped POSIX path before use.\n" + sql + "\n")
        (DOCS / "storage/research-index.sql").write_text(
            "-- sqlite_master definitions from a fresh synthetic SnapshotStore.\n"
            "-- sqlite_sequence is managed by SQLite and intentionally omitted.\n"
            + "\n\n".join(item["sql"] + ";" for item in sorted(
                report["research_index"]["objects"], key=lambda item: ({"table": 0, "index": 1, "trigger": 2}[item["type"]], item["name"]))
                            if item["name"] != "sqlite_sequence") + "\n")
    print(json.dumps(report["checks"], ensure_ascii=False, default=str))
