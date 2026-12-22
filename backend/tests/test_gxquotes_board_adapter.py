from __future__ import annotations

from datetime import date

import polars as pl
import pytest

from app.services.board_store import BoardStore, BoardStoreError, invalidate_board_store_cache
from app.services.gxquotes_board_adapter import (
    publish_gxquotes_from_items,
    publish_gxquotes_industry_from_items,
    sync_gxquotes_from_ext_parquet,
)


@pytest.fixture(autouse=True)
def _clean_cache():
    invalidate_board_store_cache()
    yield
    invalidate_board_store_cache()


def test_publish_gxquotes_from_items(tmp_path):
    state = publish_gxquotes_from_items(
        tmp_path,
        catalog_items=[{"plate_code": "993583", "name": "人工智能"}],
        members_by_plate={"993583": [{"symbol": "000032.SZ", "name": "深桑达A"}]},
        as_of_date=date(2026, 12, 18),
    )
    assert state["provider"] == "gxquotes"
    assert state["catalog_count"] == 1
    assert state["membership_rows"] == 1

    store = BoardStore(tmp_path)
    assert store.get_board_members("gxquotes:concept:993583") == ["000032.SZ"]


def test_sync_gxquotes_from_ext_parquet_and_mismatch_guard(tmp_path):
    ext_dir = tmp_path / "ext_data" / "ext_gn_gx"
    ext_dir.mkdir(parents=True, exist_ok=True)
    df = pl.DataFrame([
        {
            "symbol": "000001.SZ",
            "股票简称": "平安银行",
            "所属中焯概念": "互联金融;破净股",
            "概念代码": "993123;993456",
            "采集时间": "2026-12-20T15:30:00+08:00",
        }
    ])
    df.write_parquet(ext_dir / "part.parquet")

    state = sync_gxquotes_from_ext_parquet(tmp_path, as_of_date=date(2026, 12, 20))
    assert state["catalog_count"] == 2
    assert state["membership_rows"] == 2

    store = BoardStore(tmp_path)
    assert [b["raw_code"] for b in store.get_stock_boards("000001.SZ", "gxquotes")] == ["993123", "993456"]

    # 概念名与代码数量不一致时必须拒覆
    bad_df = pl.DataFrame([
        {
            "symbol": "000001.SZ",
            "股票简称": "平安银行",
            "所属中焯概念": "互联金融;破净股",
            "概念代码": "993123",
            "采集时间": "2026-12-20T15:30:00+08:00",
        }
    ])
    bad_df.write_parquet(ext_dir / "part.parquet")
    with pytest.raises(BoardStoreError, match="数量不一致"):
        sync_gxquotes_from_ext_parquet(tmp_path, as_of_date=date(2026, 12, 20))


def test_sync_gxquotes_ignores_nan_and_infers_date(tmp_path):
    ext_dir = tmp_path / "ext_data" / "ext_gn_gx"
    ext_dir.mkdir(parents=True, exist_ok=True)
    df = pl.DataFrame([
        {
            "symbol": "000001.SZ",
            "股票简称": "平安银行",
            "所属中焯概念": "互联金融",
            "概念代码": "993123",
            "采集时间": "2026-12-18T15:30:00+08:00",
        },
        {
            "symbol": "000002.SZ",
            "股票简称": "万科A",
            "所属中焯概念": float("nan"),
            "概念代码": float("nan"),
            "采集时间": "2026-12-18T15:30:00+08:00",
        },
    ], strict=False)
    df.write_parquet(ext_dir / "part.parquet")

    state = sync_gxquotes_from_ext_parquet(tmp_path)
    assert state["as_of_date"] == "2026-12-18"
    assert state["catalog_count"] == 1
    assert state["stocks_covered"] == 1


def test_publish_gxquotes_industry_coexists_with_concept(tmp_path):
    d = date(2026, 12, 18)
    publish_gxquotes_from_items(
        tmp_path,
        catalog_items=[{"plate_code": "993583", "name": "人工智能"}],
        members_by_plate={"993583": [{"symbol": "000032.SZ", "name": "深桑达A"}]},
        as_of_date=d,
    )
    st = publish_gxquotes_industry_from_items(
        tmp_path,
        catalog_items=[{"plate_code": "991003", "name": "电力"}],
        members_by_plate={"991003": [{"symbol": "600900.SH", "name": "长江电力"}]},
        as_of_date=d,
    )
    assert st["category_counts"] == {"concept": 1, "industry": 1}

    store = BoardStore(tmp_path)
    assert [b["board_id"] for b in store.list_boards("gxquotes", category="concept")] == ["gxquotes:concept:993583"]
    ind = store.list_boards("gxquotes", category="industry")
    assert len(ind) == 1
    assert ind[0]["board_id"] == "gxquotes:industry:991003"
    assert ind[0]["source_block_id"] == "subtype=0"
    assert ind[0]["level"] is None

    # 再次发布概念不得抹掉行业
    publish_gxquotes_from_items(
        tmp_path,
        catalog_items=[{"plate_code": "993583", "name": "人工智能"}],
        members_by_plate={"993583": [{"symbol": "000032.SZ", "name": "深桑达A"}]},
        as_of_date=d,
    )
    assert len(store.list_boards("gxquotes", category="industry")) == 1
