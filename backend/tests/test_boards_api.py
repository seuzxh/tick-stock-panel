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
