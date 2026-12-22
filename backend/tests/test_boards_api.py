from __future__ import annotations

import types
from datetime import date

import polars as pl
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import boards as boards_api
from app.services.board_store import (
    CATALOG_SCHEMA,
    MEMBERSHIP_SCHEMA,
    BoardStore,
    invalidate_board_store_cache,
    make_board_id,
)


@pytest.fixture(autouse=True)
def _clean_cache():
    invalidate_board_store_cache()
    yield
    invalidate_board_store_cache()


def _build_client(tmp_path) -> TestClient:
    app = FastAPI()
    app.state.repo = types.SimpleNamespace(store=types.SimpleNamespace(data_dir=tmp_path))
    app.include_router(boards_api.router)
    return TestClient(app)


def test_boards_api_endpoints(tmp_path):
    store = BoardStore(tmp_path)
    d = date(2026, 12, 18)
    store.publish_provider_snapshot(
        "ifind",
        pl.DataFrame(
            [{
                "board_id": make_board_id("ifind", "concept", "885728.TI"),
                "provider": "ifind",
                "category": "concept",
                "raw_code": "885728.TI",
                "name": "人工智能",
                "display_name": "人工智能",
                "parent_id": None,
                "member_count": 0,
                "is_active": True,
                "as_of_date": d,
                "observed_at": "2026-12-18T18:00:00+08:00",
            }],
            schema=CATALOG_SCHEMA,
        ),
        pl.DataFrame(
            [{
                "board_id": make_board_id("ifind", "concept", "885728.TI"),
                "provider": "ifind",
                "category": "concept",
                "symbol": "000032.SZ",
                "stock_name": "深桑达A",
                "board_name": "人工智能",
                "origin_api": "ths_bd_concept_index",
                "as_of_date": d,
                "observed_at": "2026-12-18T18:00:00+08:00",
                "is_pit": True,
            }],
            schema=MEMBERSHIP_SCHEMA,
        ),
        d,
    )

    client = _build_client(tmp_path)

    r_prov = client.get("/api/boards/providers")
    assert r_prov.status_code == 200
    assert r_prov.json()["default_provider"] == "ifind"
    assert [p["provider"] for p in r_prov.json()["providers"]] == ["ifind"]

    r_cat = client.get("/api/boards/ifind/catalog", params={"q": "人工"})
    assert r_cat.status_code == 200
    assert r_cat.json()["total"] == 1
    assert r_cat.json()["rows"][0]["raw_code"] == "885728.TI"

    r_mem = client.get("/api/boards/ifind/members", params={"raw_code": "885728.TI"})
    assert r_mem.status_code == 200
    assert r_mem.json()["symbols"] == ["000032.SZ"]

    r_stock = client.get("/api/boards/ifind/stocks/000032.sz")
    assert r_stock.status_code == 200
    assert r_stock.json()["total"] == 1
    assert r_stock.json()["boards"][0]["board_id"] == "ifind:concept:885728.TI"

    # provider 与 board_id 不匹配应返回 400
    r_bad = client.get("/api/boards/gxquotes/members", params={"board_id": "ifind:concept:885728.TI"})
    assert r_bad.status_code == 400

    r_bad_date = client.get("/api/boards/ifind/catalog", params={"date": "bad-date"})
    assert r_bad_date.status_code == 400


def test_boards_membership_endpoint(tmp_path):
    store = BoardStore(tmp_path)
    d = date(2026, 12, 18)
    store.publish_provider_snapshot(
        "ifind",
        pl.DataFrame(
            [
                {
                    "board_id": make_board_id("ifind", "concept", "885728.TI"),
                    "provider": "ifind",
                    "category": "concept",
                    "raw_code": "885728.TI",
                    "name": "人工智能",
                    "display_name": "人工智能",
                    "parent_id": None,
                    "source_block_id": "081001109008",
                    "member_count": 0,
                    "is_active": True,
                    "as_of_date": d,
                    "observed_at": "2026-12-18T18:00:00+08:00",
                },
                {
                    "board_id": make_board_id("ifind", "concept", "885999.TI"),
                    "provider": "ifind",
                    "category": "concept",
                    "raw_code": "885999.TI",
                    "name": "空概念",
                    "display_name": "空概念",
                    "parent_id": None,
                    "source_block_id": "081001109008",
                    "member_count": 0,
                    "is_active": True,
                    "as_of_date": d,
                    "observed_at": "2026-12-18T18:00:00+08:00",
                },
                {
                    "board_id": make_board_id("ifind", "index_sample", "883300.TI"),
                    "provider": "ifind",
                    "category": "index_sample",
                    "raw_code": "883300.TI",
                    "name": "沪深300样本股",
                    "display_name": "沪深300样本股",
                    "parent_id": None,
                    "source_block_id": "081001109008",
                    "member_count": 0,
                    "is_active": True,
                    "as_of_date": d,
                    "observed_at": "2026-12-18T18:00:00+08:00",
                },
            ],
            schema=CATALOG_SCHEMA,
        ),
        pl.DataFrame(
            [
                {
                    "board_id": make_board_id("ifind", "concept", "885728.TI"),
                    "provider": "ifind",
                    "category": "concept",
                    "symbol": "000032.SZ",
                    "stock_name": "深桑达A",
                    "board_name": "人工智能",
                    "origin_api": "ths_bd_concept_index",
                    "as_of_date": d,
                    "observed_at": "2026-12-18T18:00:00+08:00",
                    "is_pit": True,
                },
                {
                    "board_id": make_board_id("ifind", "concept", "885728.TI"),
                    "provider": "ifind",
                    "category": "concept",
                    "symbol": "600519.SH",
                    "stock_name": "贵州茅台",
                    "board_name": "人工智能",
                    "origin_api": "ths_bd_concept_index",
                    "as_of_date": d,
                    "observed_at": "2026-12-18T18:00:00+08:00",
                    "is_pit": True,
                },
                {
                    "board_id": make_board_id("ifind", "index_sample", "883300.TI"),
                    "provider": "ifind",
                    "category": "index_sample",
                    "symbol": "600519.SH",
                    "stock_name": "贵州茅台",
                    "board_name": "沪深300样本股",
                    "origin_api": "ths_bd_concept_index",
                    "as_of_date": d,
                    "observed_at": "2026-12-18T18:00:00+08:00",
                    "is_pit": True,
                },
            ],
            schema=MEMBERSHIP_SCHEMA,
        ),
        d,
    )

    client = _build_client(tmp_path)

    # 默认 category=concept：跳过空概念和 index_sample
    r = client.get("/api/boards/ifind/membership")
    assert r.status_code == 200
    body = r.json()
    assert body["provider"] == "ifind"
    assert body["category"] == "concept"
    assert body["date"] == "latest"
    assert body["total_boards"] == 1
    assert body["total_edges"] == 2
    assert body["boards"] == [{
        "board_id": "ifind:concept:885728.TI",
        "raw_code": "885728.TI",
        "name": "人工智能",
        "source_block_id": "081001109008",
        "level": None,
        "parent_id": None,
        "member_count": 2,
        "symbols": ["000032.SZ", "600519.SH"],
    }]

    # category=all 返回全部非空板块（含 date 参数）
    r_all = client.get("/api/boards/ifind/membership", params={"category": "all", "date": "2026-12-18"})
    assert r_all.status_code == 200
    all_body = r_all.json()
    assert all_body["category"] == "all"
    assert all_body["date"] == "2026-12-18"
    assert all_body["total_boards"] == 2
    assert all_body["total_edges"] == 3
    assert {b["board_id"] for b in all_body["boards"]} == {
        "ifind:concept:885728.TI",
        "ifind:index_sample:883300.TI",
    }

    # 非法 provider / date 返回 400
    assert client.get("/api/boards/bad..provider/membership").status_code == 400
    assert client.get("/api/boards/ifind/membership", params={"date": "not-a-date"}).status_code == 400


def test_boards_api_industry_level_filters(tmp_path):
    store = BoardStore(tmp_path)
    d = date(2026, 12, 18)
    l1_bid = make_board_id("ifind", "industry", "L1:食品饮料")
    l2_bid = make_board_id("ifind", "industry", "881273.TI")
    l3_bid = make_board_id("ifind", "industry", "884188.TI")

    store.publish_provider_snapshot(
        "ifind",
        pl.DataFrame(
            [
                {
                    "board_id": l1_bid,
                    "provider": "ifind",
                    "category": "industry",
                    "raw_code": "L1:食品饮料",
                    "name": "食品饮料",
                    "display_name": "食品饮料",
                    "parent_id": None,
                    "level": 1,
                    "source_block_id": "ths_industry_lt1",
                    "member_count": 0,
                    "is_active": True,
                    "as_of_date": d,
                    "observed_at": "2026-12-18T18:00:00+08:00",
                },
                {
                    "board_id": l2_bid,
                    "provider": "ifind",
                    "category": "industry",
                    "raw_code": "881273.TI",
                    "name": "白酒",
                    "display_name": "白酒",
                    "parent_id": l1_bid,
                    "level": 2,
                    "source_block_id": "081001109001001",
                    "member_count": 0,
                    "is_active": True,
                    "as_of_date": d,
                    "observed_at": "2026-12-18T18:00:00+08:00",
                },
                {
                    "board_id": l3_bid,
                    "provider": "ifind",
                    "category": "industry",
                    "raw_code": "884188.TI",
                    "name": "白酒Ⅲ",
                    "display_name": "白酒Ⅲ",
                    "parent_id": l2_bid,
                    "level": 3,
                    "source_block_id": "081001109001002",
                    "member_count": 0,
                    "is_active": True,
                    "as_of_date": d,
                    "observed_at": "2026-12-18T18:00:00+08:00",
                },
            ],
            schema=CATALOG_SCHEMA,
        ),
        pl.DataFrame(
            [
                {
                    "board_id": l1_bid,
                    "provider": "ifind",
                    "category": "industry",
                    "symbol": "600519.SH",
                    "stock_name": "贵州茅台",
                    "board_name": "食品饮料",
                    "origin_api": "ths_bd_industry_tree",
                    "as_of_date": d,
                    "observed_at": "2026-12-18T18:00:00+08:00",
                    "is_pit": True,
                },
                {
                    "board_id": l2_bid,
                    "provider": "ifind",
                    "category": "industry",
                    "symbol": "600519.SH",
                    "stock_name": "贵州茅台",
                    "board_name": "白酒",
                    "origin_api": "ths_bd_industry_tree",
                    "as_of_date": d,
                    "observed_at": "2026-12-18T18:00:00+08:00",
                    "is_pit": True,
                },
                {
                    "board_id": l3_bid,
                    "provider": "ifind",
                    "category": "industry",
                    "symbol": "600519.SH",
                    "stock_name": "贵州茅台",
                    "board_name": "白酒Ⅲ",
                    "origin_api": "ths_bd_industry_tree",
                    "as_of_date": d,
                    "observed_at": "2026-12-18T18:00:00+08:00",
                    "is_pit": True,
                },
            ],
            schema=MEMBERSHIP_SCHEMA,
        ),
        d,
        replace_categories=frozenset({"industry"}),
    )

    client = _build_client(tmp_path)
    r_cat = client.get("/api/boards/ifind/catalog", params={"category": "industry", "level": 2})
    assert r_cat.status_code == 200
    assert r_cat.json()["total"] == 1
    assert r_cat.json()["rows"][0]["raw_code"] == "881273.TI"
    assert r_cat.json()["rows"][0]["parent_id"] == l1_bid
    assert r_cat.json()["rows"][0]["level"] == 2

    r_mem = client.get("/api/boards/ifind/membership", params={"category": "industry", "level": 3})
    assert r_mem.status_code == 200
    assert r_mem.json()["boards"] == [{
        "board_id": l3_bid,
        "raw_code": "884188.TI",
        "name": "白酒Ⅲ",
        "source_block_id": "081001109001002",
        "level": 3,
        "parent_id": l2_bid,
        "member_count": 1,
        "symbols": ["600519.SH"],
    }]

    assert client.get("/api/boards/ifind/catalog", params={"category": "industry", "level": 4}).status_code == 422
    assert client.get("/api/boards/ifind/membership", params={"category": "industry", "level": 0}).status_code == 422
