from __future__ import annotations

import json
from datetime import date

import httpx
import polars as pl
import pytest

from app.plugins.ifind.client import IFindClient, IFindError
from app.services import ifind_board_collector
from app.services.board_store import BoardStore, invalidate_board_store_cache
from app.services.ifind_board_collector import (
    CONCEPT_CATALOG_BLOCK,
    IND_CONCEPT_CODES,
    IND_CONCEPT_NAMES,
    IND_INDUSTRY_CODES,
    IND_INDUSTRY_NAMES,
    INDUSTRY_L2_CATALOG_BLOCK,
    INDUSTRY_L3_CATALOG_BLOCK,
    IfindCollectorError,
    backfill_ifind_concepts,
    backfill_ifind_industries,
    classify_ifind_code,
    collect_ifind_concept_snapshot,
    collect_ifind_industry_snapshot,
)


@pytest.fixture(autouse=True)
def _clean_cache(monkeypatch):
    invalidate_board_store_cache()
    monkeypatch.setattr(ifind_board_collector, "_MIN_INTERVAL_S", 0.0)
    monkeypatch.setattr(ifind_board_collector.time, "sleep", lambda _s: None)
    yield
    invalidate_board_store_cache()


def _write_instruments(tmp_path, symbols: list[tuple[str, str]]) -> None:
    inst_dir = tmp_path / "instruments"
    inst_dir.mkdir(parents=True, exist_ok=True)
    df = pl.DataFrame(
        {
            "symbol": [s for s, _ in symbols],
            "name": [n for _, n in symbols],
            "asset_type": ["stock"] * len(symbols),
        }
    )
    df.write_parquet(inst_dir / "instruments.parquet")


def _make_mock_client(handler, *, refresh_token: str = "ref-test") -> IFindClient:
    def wrapped(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/get_access_token"):
            return httpx.Response(200, json={"errorcode": 0, "data": {"access_token": "tok-1"}})
        return handler(request)

    return IFindClient(transport=httpx.MockTransport(wrapped), refresh_token=refresh_token)


def test_classify_ifind_code_uses_official_nodes_not_prefix():
    # 081001109008 内白名单宽基样本股 → index_sample
    assert classify_ifind_code("883300.TI", in_concept_catalog=True) == ("index_sample", CONCEPT_CATALOG_BLOCK)
    assert classify_ifind_code("885728.TI", in_concept_catalog=True) == ("concept", CONCEPT_CATALOG_BLOCK)
    assert classify_ifind_code("886072.TI", in_concept_catalog=True) == ("concept", CONCEPT_CATALOG_BLOCK)

    # 883436.TI / 883443.TI 虽以 883 开头，但官方节点为 081001109004 (featured) → 不再误标 index_sample
    tax = {"883436.TI": ("featured", "081001109004"), "883443.TI": ("featured", "081001109004")}
    assert classify_ifind_code("883436.TI", taxonomy_index=tax) == ("featured", "081001109004")
    assert classify_ifind_code("883443.TI", taxonomy_index=tax) == ("featured", "081001109004")

    # 均未命中官方节点时 source_block_id 为 None，保留可审计痕迹
    assert classify_ifind_code("886109.TI", taxonomy_index=tax) == ("concept", None)


def test_collect_snapshot_resolves_out_of_catalog_featured_via_official_node(tmp_path):
    _write_instruments(tmp_path, [("000001.SZ", "平安银行")])
    aux_blocks_called: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if request.url.path.endswith("/data_pool"):
            bid = body["functionpara"]["blockname"]
            if bid == CONCEPT_CATALOG_BLOCK:
                return httpx.Response(200, json={
                    "errorcode": 0,
                    "dataVol": 4,
                    "tables": [{"table": {"p03291_f002": ["885728.TI"], "p03291_f003": ["人工智能"]}}],
                })
            aux_blocks_called.append(bid)
            if bid == "081001109004":
                return httpx.Response(200, json={
                    "errorcode": 0,
                    "dataVol": 2,
                    "tables": [{"table": {"p03291_f002": ["883436.TI", "883443.TI"]}}],
                })
            return httpx.Response(200, json={"errorcode": 0, "dataVol": 0, "tables": [{"table": {"p03291_f002": []}}]})
        return httpx.Response(200, json={
            "errorcode": 0,
            "dataVol": 2,
            "tables": [{
                "thscode": "000001.SZ",
                "table": {
                    IND_CONCEPT_CODES: ["885728.TI,883436.TI,886109.TI"],
                    IND_CONCEPT_NAMES: ["人工智能,周期,2026一季报预增"],
                },
            }],
        })

    with _make_mock_client(handler) as client:
        state = collect_ifind_concept_snapshot(client, tmp_path, date(2026, 12, 21))
    assert "081001109004" in aux_blocks_called
    assert state["category_counts"] == {"concept": 2, "featured": 1}

    store = BoardStore(tmp_path)
    featured = store.list_boards("ifind", category="featured")
    assert len(featured) == 1
    assert featured[0]["raw_code"] == "883436.TI"
    assert featured[0]["source_block_id"] == "081001109004"

    concepts = {b["raw_code"]: b["source_block_id"] for b in store.list_boards("ifind", category="concept")}
    assert concepts == {"885728.TI": "081001109008", "886109.TI": None}


def test_collect_snapshot_only_uses_ti_concept_index_and_separates_883(tmp_path):
    _write_instruments(tmp_path, [("000032.SZ", "深桑达A"), ("600519.SH", "贵州茅台")])
    requested_indicators: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if request.url.path.endswith("/data_pool"):
            assert body["functionpara"]["blockname"] == "081001109008"
            return httpx.Response(200, json={
                "errorcode": 0,
                "dataVol": 12,
                "tables": [{
                    "table": {
                        "p03291_f001": ["2026/12/18", "2026/12/18", "2026/12/18"],
                        "p03291_f002": ["883300.TI", "885728.TI", "885525.TI"],
                        "p03291_f003": ["沪深300样本股", "人工智能", "白酒概念"],
                        "p03291_f004": ["沪深300样本股", "人工智能", "白酒概念"],
                    }
                }],
            })
        if request.url.path.endswith("/basic_data_service"):
            requested_indicators.extend(p["indicator"] for p in body["indipara"])
            return httpx.Response(200, json={
                "errorcode": 0,
                "dataVol": 4,
                "tables": [
                    {
                        "thscode": "000032.SZ",
                        "table": {
                            IND_CONCEPT_CODES: ["885728.TI"],
                            IND_CONCEPT_NAMES: ["人工智能"],
                        },
                    },
                    {
                        "thscode": "600519.SH",
                        "table": {
                            IND_CONCEPT_CODES: ["883300.TI,885525.TI"],
                            IND_CONCEPT_NAMES: ["沪深300样本股,白酒概念"],
                        },
                    },
                ],
            })
        raise AssertionError(f"unexpected url: {request.url}")

    with _make_mock_client(handler) as client:
        state = collect_ifind_concept_snapshot(client, tmp_path, date(2026, 12, 18), batch_size=2)
    assert state["catalog_count"] == 3
    assert state["membership_rows"] == 3
    assert state["data_vol"] == 16
    assert set(requested_indicators) == {IND_CONCEPT_CODES, IND_CONCEPT_NAMES}
    assert "ths_the_concept_stock" not in requested_indicators

    store = BoardStore(tmp_path)
    assert store.get_board_members("ifind:concept:885728.TI") == ["000032.SZ"]
    assert [b["raw_code"] for b in store.get_stock_boards("600519.SH", "ifind", category="concept")] == ["885525.TI"]
    assert [b["raw_code"] for b in store.get_stock_boards("600519.SH", "ifind", category="index_sample")] == ["883300.TI"]


def test_collect_snapshot_rejects_code_name_length_mismatch(tmp_path):
    _write_instruments(tmp_path, [("000001.SZ", "平安银行")])

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/data_pool"):
            return httpx.Response(200, json={
                "errorcode": 0,
                "tables": [{"table": {"p03291_f002": ["885728.TI"], "p03291_f003": ["人工智能"]}}],
            })
        return httpx.Response(200, json={
            "errorcode": 0,
            "tables": [{
                "thscode": "000001.SZ",
                "table": {
                    IND_CONCEPT_CODES: ["885728.TI,885525.TI"],
                    IND_CONCEPT_NAMES: ["人工智能"],  # 数量不一致
                },
            }],
        })

    with _make_mock_client(handler) as client:
        with pytest.raises(IfindCollectorError, match="数量不一致"):
            collect_ifind_concept_snapshot(client, tmp_path, date(2026, 12, 18))
    assert BoardStore(tmp_path).list_dates("ifind") == []


def test_backfill_ifind_concepts_is_idempotent(tmp_path):
    _write_instruments(tmp_path, [("000001.SZ", "平安银行")])
    bd_calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if request.url.path.endswith("/data_pool"):
            return httpx.Response(200, json={
                "errorcode": 0,
                "dataVol": 2,
                "tables": [{"table": {"p03291_f002": ["885728.TI"], "p03291_f003": ["人工智能"]}}],
            })
        d_str = body["indipara"][0]["indiparams"][0]
        bd_calls.append(d_str)
        return httpx.Response(200, json={
            "errorcode": 0,
            "dataVol": 2,
            "tables": [{
                "thscode": "000001.SZ",
                "table": {IND_CONCEPT_CODES: ["885728.TI"], IND_CONCEPT_NAMES: ["人工智能"]},
            }],
        })

    target_dates = [date(2026, 12, 16), date(2026, 12, 17), date(2026, 12, 18)]
    with _make_mock_client(handler) as client:
        res1 = backfill_ifind_concepts(client, tmp_path, dates=target_dates, universe_mode="local")
        assert res1["completed_dates"] == ["2026-12-16", "2026-12-17", "2026-12-18"]
        assert res1["skipped_dates"] == []
        assert res1["failed_dates"] == []
        assert len(bd_calls) == 3

        # 二次运行全部跳过，不重复消耗配额
        res2 = backfill_ifind_concepts(client, tmp_path, dates=target_dates, universe_mode="local", skip_existing=True)
        assert res2["completed_dates"] == []
        assert res2["skipped_dates"] == ["2026-12-16", "2026-12-17", "2026-12-18"]
        assert len(bd_calls) == 3


def test_backfill_does_not_write_sync_state_when_latest_day_fails(tmp_path):
    _write_instruments(tmp_path, [("000001.SZ", "平安银行")])

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if request.url.path.endswith("/data_pool"):
            return httpx.Response(200, json={
                "errorcode": 0,
                "tables": [{"table": {"p03291_f002": ["885728.TI"], "p03291_f003": ["人工智能"]}}],
            })
        d_str = body["indipara"][0]["indiparams"][0]
        if d_str == "2026-12-18":
            return httpx.Response(200, json={"errorcode": 0, "tables": []})  # 空 tables 触发失败
        return httpx.Response(200, json={
            "errorcode": 0,
            "tables": [{
                "thscode": "000001.SZ",
                "table": {IND_CONCEPT_CODES: ["885728.TI"], IND_CONCEPT_NAMES: ["人工智能"]},
            }],
        })

    with _make_mock_client(handler) as client:
        res = backfill_ifind_concepts(
            client, tmp_path, dates=[date(2026, 12, 17), date(2026, 12, 18)], universe_mode="local"
        )
    assert res["completed_dates"] == ["2026-12-17"]
    assert len(res["failed_dates"]) == 1 and res["failed_dates"][0]["date"] == "2026-12-18"
    store = BoardStore(tmp_path)
    assert store.get_sync_state("ifind") is None
    assert not store.has_latest("ifind")


def test_request_with_retry_retries_429_and_500():
    attempts = {"n": 0}

    class FakeClient:
        def request(self, endpoint: str, body: dict) -> dict:
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise IFindError("http", status_code=429)
            if attempts["n"] == 2:
                raise IFindError("http", status_code=503)
            return {"errorcode": 0, "ok": True}

    res = ifind_board_collector._request_with_retry(FakeClient(), "data_pool", {}, min_interval_s=0.0)
    assert res == {"errorcode": 0, "ok": True}
    assert attempts["n"] == 3


def test_collect_ifind_industry_snapshot_normalizes_codes_and_preserves_concepts(tmp_path):
    _write_instruments(tmp_path, [
        ("600519.SH", "贵州茅台"),
        ("000713.SZ", "国投丰乐"),
        ("999999.SZ", "退市无码"),
    ])
    seen_indipara: list[list[dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if request.url.path.endswith("/data_pool"):
            bid = body["functionpara"]["blockname"]
            if bid == CONCEPT_CATALOG_BLOCK:
                return httpx.Response(200, json={
                    "errorcode": 0,
                    "dataVol": 2,
                    "tables": [{"table": {"p03291_f002": ["885525.TI"], "p03291_f003": ["白酒概念"]}}],
                })
            if bid == INDUSTRY_L2_CATALOG_BLOCK:
                return httpx.Response(200, json={
                    "errorcode": 0,
                    "dataVol": 4,
                    "tables": [{"table": {
                        "p03291_f002": ["881273.TI", "881101.TI"],
                        "p03291_f003": ["白酒", "种植业与林业"],
                    }}],
                })
            if bid == INDUSTRY_L3_CATALOG_BLOCK:
                return httpx.Response(200, json={
                    "errorcode": 0,
                    "dataVol": 4,
                    "tables": [{"table": {
                        "p03291_f002": ["884188.TI", "884001.TI"],
                        "p03291_f003": ["白酒Ⅲ", "种子生产"],
                    }}],
                })
            raise AssertionError(f"unexpected blockname: {bid}")

        indipara = body["indipara"]
        seen_indipara.append(indipara)
        first = indipara[0]
        if first["indicator"] == IND_CONCEPT_CODES:
            return httpx.Response(200, json={
                "errorcode": 0,
                "dataVol": 2,
                "tables": [{
                    "thscode": "600519.SH",
                    "table": {IND_CONCEPT_CODES: ["885525.TI"], IND_CONCEPT_NAMES: ["白酒概念"]},
                }],
            })

        # 行业参数顺序必须为 [LT, D]
        lt, d_param = first["indiparams"]
        assert d_param == "2026-12-18"
        if lt == "1":
            return httpx.Response(200, json={
                "errorcode": 0,
                "dataVol": 3,
                "tables": [
                    {"thscode": "600519.SH", "table": {IND_INDUSTRY_NAMES: ["食品饮料"]}},
                    {"thscode": "000713.SZ", "table": {IND_INDUSTRY_NAMES: ["农林牧渔"]}},
                    {"thscode": "999999.SZ", "table": {IND_INDUSTRY_NAMES: ["食品饮料"]}},
                ],
            })
        if lt == "2":
            return httpx.Response(200, json={
                "errorcode": 0,
                "dataVol": 6,
                "tables": [
                    {"thscode": "600519.SH", "table": {IND_INDUSTRY_NAMES: ["白酒"], IND_INDUSTRY_CODES: ["881273"]}},
                    {"thscode": "000713.SZ", "table": {IND_INDUSTRY_NAMES: ["种植业与林业"], IND_INDUSTRY_CODES: ["881101.TI"]}},
                    {"thscode": "999999.SZ", "table": {IND_INDUSTRY_NAMES: ["白酒"], IND_INDUSTRY_CODES: [""]}},
                ],
            })
        if lt == "3":
            return httpx.Response(200, json={
                "errorcode": 0,
                "dataVol": 6,
                "tables": [
                    {"thscode": "600519.SH", "table": {IND_INDUSTRY_NAMES: ["白酒Ⅲ"], IND_INDUSTRY_CODES: ["884188"]}},
                    {"thscode": "000713.SZ", "table": {IND_INDUSTRY_NAMES: ["种子生产"], IND_INDUSTRY_CODES: ["884001.TI"]}},
                    {"thscode": "999999.SZ", "table": {IND_INDUSTRY_NAMES: ["白酒Ⅲ"], IND_INDUSTRY_CODES: [""]}},
                ],
            })
        raise AssertionError(f"unexpected LT: {lt}")

    d = date(2026, 12, 18)
    with _make_mock_client(handler) as client:
        # 先采集概念
        collect_ifind_concept_snapshot(client, tmp_path, d)
        # 再采集行业（不得覆盖概念）
        st = collect_ifind_industry_snapshot(client, tmp_path, d)

    assert st["category_counts"] == {"concept": 1, "industry": 6}
    assert any(p[0]["indicator"] == IND_INDUSTRY_NAMES and p[0]["indiparams"] == ["1", "2026-12-18"] for p in seen_indipara)
    assert any(len(p) > 1 and p[1]["indicator"] == IND_INDUSTRY_CODES and p[1]["indiparams"] == ["2", "2026-12-18"] for p in seen_indipara)
    assert any(len(p) > 1 and p[1]["indicator"] == IND_INDUSTRY_CODES and p[1]["indiparams"] == ["3", "2026-12-18"] for p in seen_indipara)

    store = BoardStore(tmp_path)
    # 概念完好保留
    assert [b["board_id"] for b in store.list_boards("ifind", category="concept")] == ["ifind:concept:885525.TI"]
    # L1 / L2 / L3 树结构正确且裸 6 位数字已归一化为 .TI
    l1 = {b["board_id"]: b for b in store.list_boards("ifind", category="industry", level=1)}
    assert set(l1) == {"ifind:industry:L1:食品饮料", "ifind:industry:L1:农林牧渔"}
    assert l1["ifind:industry:L1:食品饮料"]["source_block_id"] == "ths_industry_lt1"
    assert l1["ifind:industry:L1:食品饮料"]["parent_id"] is None

    l2 = {b["board_id"]: b for b in store.list_boards("ifind", category="industry", level=2)}
    assert l2["ifind:industry:881273.TI"]["raw_code"] == "881273.TI"
    assert l2["ifind:industry:881273.TI"]["parent_id"] == "ifind:industry:L1:食品饮料"
    assert l2["ifind:industry:881273.TI"]["source_block_id"] == INDUSTRY_L2_CATALOG_BLOCK

    l3 = {b["board_id"]: b for b in store.list_boards("ifind", category="industry", level=3)}
    assert l3["ifind:industry:884188.TI"]["parent_id"] == "ifind:industry:881273.TI"
    assert l3["ifind:industry:884188.TI"]["source_block_id"] == INDUSTRY_L3_CATALOG_BLOCK

    # 空代码股票仅挂 L1，不报错也不产生伪造 .TI 边
    assert store.get_board_members("ifind:industry:881273.TI") == ["600519.SH"]
    assert store.get_board_members("ifind:industry:L1:食品饮料") == ["600519.SH", "999999.SZ"]

    # 再次采集概念不得抹掉行业
    with _make_mock_client(handler) as client:
        collect_ifind_concept_snapshot(client, tmp_path, d)
    assert len(store.list_boards("ifind", category="industry")) == 6


def test_backfill_ifind_industries_runs_over_concept_partitions_and_is_idempotent(tmp_path):
    _write_instruments(tmp_path, [("600519.SH", "贵州茅台")])
    industry_bd_calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if request.url.path.endswith("/data_pool"):
            bid = body["functionpara"]["blockname"]
            if bid == CONCEPT_CATALOG_BLOCK:
                return httpx.Response(200, json={
                    "errorcode": 0,
                    "tables": [{"table": {"p03291_f002": ["885525.TI"], "p03291_f003": ["白酒概念"]}}],
                })
            if bid == INDUSTRY_L2_CATALOG_BLOCK:
                return httpx.Response(200, json={
                    "errorcode": 0,
                    "tables": [{"table": {"p03291_f002": ["881273.TI"], "p03291_f003": ["白酒"]}}],
                })
            return httpx.Response(200, json={
                "errorcode": 0,
                "tables": [{"table": {"p03291_f002": ["884188.TI"], "p03291_f003": ["白酒Ⅲ"]}}],
            })

        first = body["indipara"][0]
        if first["indicator"] == IND_CONCEPT_CODES:
            return httpx.Response(200, json={
                "errorcode": 0,
                "tables": [{
                    "thscode": "600519.SH",
                    "table": {IND_CONCEPT_CODES: ["885525.TI"], IND_CONCEPT_NAMES: ["白酒概念"]},
                }],
            })
        lt, d_str = first["indiparams"]
        if lt == "1":
            industry_bd_calls.append(d_str)
            return httpx.Response(200, json={
                "errorcode": 0,
                "tables": [{"thscode": "600519.SH", "table": {IND_INDUSTRY_NAMES: ["食品饮料"]}}],
            })
        if lt == "2":
            return httpx.Response(200, json={
                "errorcode": 0,
                "tables": [{"thscode": "600519.SH", "table": {IND_INDUSTRY_NAMES: ["白酒"], IND_INDUSTRY_CODES: ["881273"]}}],
            })
        return httpx.Response(200, json={
            "errorcode": 0,
            "tables": [{"thscode": "600519.SH", "table": {IND_INDUSTRY_NAMES: ["白酒Ⅲ"], IND_INDUSTRY_CODES: ["884188"]}}],
        })

    target_dates = [date(2026, 12, 17), date(2026, 12, 18)]
    with _make_mock_client(handler) as client:
        # 先有概念分区
        backfill_ifind_concepts(client, tmp_path, dates=target_dates, universe_mode="local")
        # 行业回补不应被已存在的概念分区跳过
        r1 = backfill_ifind_industries(client, tmp_path, dates=target_dates, universe_mode="local")
        assert r1["completed_dates"] == ["2026-12-17", "2026-12-18"]
        assert r1["skipped_dates"] == []
        assert industry_bd_calls == ["2026-12-17", "2026-12-18"]

        # 二次运行全部跳过
        r2 = backfill_ifind_industries(client, tmp_path, dates=target_dates, universe_mode="local", skip_existing=True)
        assert r2["completed_dates"] == []
        assert r2["skipped_dates"] == ["2026-12-17", "2026-12-18"]
        assert len(industry_bd_calls) == 2

    store = BoardStore(tmp_path)
    assert len(store.list_boards("ifind", category="concept", as_of_date=date(2026, 12, 17))) == 1
    assert len(store.list_boards("ifind", category="industry", as_of_date=date(2026, 12, 17))) == 3
