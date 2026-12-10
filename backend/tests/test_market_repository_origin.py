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


def test_streaming_daily_update_preserves_untouched_origin(tmp_path):
    from app.market_repository import KlineRepository
    from app.services.kline_sync import _persist_daily_chunks

    store = DataStore(tmp_path, defer_database=True)
    repo = KlineRepository(store)
    day = date(2025, 1, 6)
    values = dict(date=[day], open=[1.], high=[1.], low=[1.], close=[1.], volume=[10.], amount=[1000.])
    repo.append_daily(pl.DataFrame({**values, "symbol": ["600519.SH"], "source": ["desk"]}))
    _persist_daily_chunks([pl.DataFrame({**values, "symbol": ["000001.SZ"], "source": ["gxquotes"]})], repo)
    rows = pl.read_parquet(tmp_path / "kline_daily/date=2025-01-06/part.parquet")
    assert dict(rows.select("symbol", "source").iter_rows()) == {"600519.SH": "desk", "000001.SZ": "gxquotes"}


def test_first_sourced_row_after_legacy_view_created(tmp_path, monkeypatch):
    from app.market_repository import KlineRepository
    from app.data_providers import custom
    from app.services import kline_sync, preferences

    directory = tmp_path / "kline_daily"
    directory.mkdir()
    raw = pl.DataFrame(dict(symbol=["000001.SZ"], date=[date(2025, 1, 2)],
                            open=[1.], high=[1.], low=[1.], close=[1.], volume=[10.], amount=[1000.]))
    raw.write_parquet(directory / "old.parquet")
    store = DataStore(tmp_path)
    repo = KlineRepository(store)
    try:
        assert repo.execute_one("SELECT source FROM kline_daily_all") == ("unknown",)
        class Source:
            def iter_daily(self, *args, **kwargs):
                yield raw.with_columns(pl.lit(date(2025, 1, 3)).alias("date"))

        monkeypatch.setattr(preferences, "get_daily_data_provider", lambda: "desk")
        monkeypatch.setattr(custom, "provider_has_dataset", lambda *_: True)
        provider = Source()
        monkeypatch.setattr(custom, "get_provider", lambda *_: provider)
        assert kline_sync.sync_and_persist_daily_batch(["000001.SZ"], repo, None) == 1
        assert repo.execute_one("SELECT source FROM kline_daily_all ORDER BY date DESC LIMIT 1") == ("desk",)
    finally:
        store.db.close()
