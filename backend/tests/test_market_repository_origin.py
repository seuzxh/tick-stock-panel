from datetime import date

import duckdb
import polars as pl
import pytest

from app.market_repository import DataStore, source_expr


def test_unknown_history_and_known_vendor():
    with duckdb.connect() as db:
        assert db.execute("select " + source_expr(set())).fetchone() == ("unknown",)
        sql = "select " + source_expr({"source"}) + " from (select 'gxquotes' as source)"
        assert db.execute(sql).fetchone() == ("gxquotes",)


@pytest.mark.parametrize("kind", ["daily", "minute", "enriched", "instruments"])
def test_unified_views_preserve_mixed_asset_origins(tmp_path, kind):
    store = DataStore(tmp_path, defer_database=True)
    with duckdb.connect() as db:
        store._register_unified_views(db)
        for asset, source in (("stock", None), ("etf", "local"), ("index", "gxquotes")):
            if asset == "index" and kind == "minute":
                continue
            prefix = "" if asset == "stock" else "_" + asset
            table = "instruments" + prefix if kind == "instruments" else f"kline{prefix}_{kind}"
            if table == "kline_enriched":
                table = "kline_daily_enriched"
            folder = tmp_path / table
            folder.mkdir(exist_ok=True)
            rows = dict(symbol=["000001.SH"], name=["demo"], code=["000001"], exchange=["SH"],
                        asset_type=[asset], date=[date(2024, 1, 2)], datetime=[date(2024, 1, 2)],
                        open=[10], high=[10], low=[10], close=[10], volume=[1], amount=[1000])
            if source:
                rows["source"] = [source]
            pl.DataFrame(rows).write_parquet(folder / "part.parquet")
        store._register_views(db)
        view = ("instruments" if kind == "instruments" else "kline_" + kind) + "_all"
        assert db.execute(f"select asset_type, source from {view} order by 1").fetchall() == (
            [("etf", "local")] + ([] if kind == "minute" else [("index", "gxquotes")])
            + [("stock", "unknown")]
        )
        assert [r[0] for r in db.execute(f"describe {view}").fetchall()].count("source") == 1
