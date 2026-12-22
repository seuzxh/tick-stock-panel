from __future__ import annotations

import json
from datetime import date

import httpx
import polars as pl
import pytest

from app.services.board_store import BoardStore, invalidate_board_store_cache
from app.services.ifind_board_collector import (
    CONCEPT_CATALOG_BLOCK,
    IND_CONCEPT_CODES,
    IND_CONCEPT_NAMES,
    IfindCollectorError,
    backfill_ifind_concepts,
    classify_ifind_code,
    collect_ifind_concept_snapshot,
)
from app.services.ifind_client import IfindAuthError, IfindClient


@pytest.fixture(autouse=True)
def _clean_cache():
    invalidate_board_store_cache()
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


def _make_mock_client(handler, *, access_token="tok-1", refresh_token_provider=None) -> IfindClient:
    http = httpx.Client(transport=httpx.MockTransport(handler))
    return IfindClient(
        access_token=access_token,
        refresh_token_provider=refresh_token_provider,
        min_interval_s=0.0,
        http_client=http,
        sleep_fn=lambda _s: None,
    )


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

    client = _make_mock_client(handler)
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


def test_ifind_client_refreshes_once_on_401():
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/get_access_token"):
            calls.append(("refresh", request.headers.get("refresh_token", "")))
            return httpx.Response(200, json={"errorcode": 0, "data": {"access_token": "tok-new"}})
        tok = request.headers.get("access_token", "")
        calls.append(("data", tok))
        if tok == "tok-old":
            return httpx.Response(401, json={"errorcode": -1302, "errmsg": "token expired"})
        return httpx.Response(200, json={"errorcode": 0, "tables": []})

    client = _make_mock_client(
        handler,
        access_token="tok-old",
        refresh_token_provider=lambda: "ref-secret",
    )
    res = client.post_json("data_pool", {"reportname": "p03291"})
    assert res["errorcode"] == 0
    assert calls == [("data", "tok-old"), ("refresh", "ref-secret"), ("data", "tok-new")]


def test_ifind_client_missing_token_raises():
    client = _make_mock_client(lambda req: httpx.Response(200), access_token="")
    with pytest.raises(IfindAuthError, match="缺少 iFinD"):
        client.post_json("data_pool", {})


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

    client = _make_mock_client(handler)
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

    client = _make_mock_client(handler)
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

    client = _make_mock_client(handler)
    target_dates = [date(2026, 12, 16), date(2026, 12, 17), date(2026, 12, 18)]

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


def test_ifind_client_refresh_works_with_zero_max_retries_and_string_code():
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/get_access_token"):
            calls.append("refresh")
            return httpx.Response(200, json={"errorcode": 0, "data": {"access_token": "tok-new"}})
        tok = request.headers.get("access_token", "")
        calls.append(f"data:{tok}")
        if tok == "tok-old":
            return httpx.Response(200, json={"errorcode": "-1302", "errmsg": "token expired"})
        return httpx.Response(200, json={"errorcode": 0, "tables": []})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = IfindClient(
        access_token="tok-old",
        refresh_token_provider=lambda: "ref-secret",
        max_retries=0,
        min_interval_s=0.0,
        http_client=http,
        sleep_fn=lambda _s: None,
    )
    res = client.post_json("data_pool", {})
    assert res["errorcode"] == 0
    assert calls == ["data:tok-old", "refresh", "data:tok-new"]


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

    client = _make_mock_client(handler)
    res = backfill_ifind_concepts(
        client, tmp_path, dates=[date(2026, 12, 17), date(2026, 12, 18)], universe_mode="local"
    )
    assert res["completed_dates"] == ["2026-12-17"]
    assert len(res["failed_dates"]) == 1 and res["failed_dates"][0]["date"] == "2026-12-18"
    store = BoardStore(tmp_path)
    assert store.get_sync_state("ifind") is None
    assert not store.has_latest("ifind")


def test_ifind_client_falls_back_to_plugin_credentials(monkeypatch):
    import app.plugins.ifind.credentials as ifind_creds

    monkeypatch.delenv("IFIND_API_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("ifind_api_access_token", raising=False)
    monkeypatch.delenv("IFIND_API_REFRESH_TOKEN", raising=False)
    monkeypatch.delenv("ifind_api_refresh_token", raising=False)
    monkeypatch.setattr(ifind_creds, "get_refresh_token", lambda: "plugin-ref-tok")

    seen_refresh: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/get_access_token"):
            seen_refresh.append(request.headers.get("refresh_token", ""))
            return httpx.Response(200, json={"errorcode": 0, "data": {"access_token": "tok-from-plugin"}})
        return httpx.Response(200, json={"errorcode": 0, "tables": []})

    client = _make_mock_client(handler, access_token="")
    assert client._resolve_refresh_token() == "plugin-ref-tok"
    assert client.post_json("data_pool", {})["errorcode"] == 0
    assert seen_refresh == ["plugin-ref-tok"]

    # 环境变量优先于插件凭证回退
    monkeypatch.setenv("IFIND_API_REFRESH_TOKEN", "env-ref-tok")
    assert client._resolve_refresh_token() == "env-ref-tok"

    # 插件凭证读取异常时静默返回 None
    monkeypatch.delenv("IFIND_API_REFRESH_TOKEN", raising=False)

    def _boom() -> str:
        raise RuntimeError("store unavailable")

    monkeypatch.setattr(ifind_creds, "get_refresh_token", _boom)
    assert client._resolve_refresh_token() is None
    with pytest.raises(IfindAuthError, match="缺少 iFinD"):
        _make_mock_client(handler, access_token="").post_json("data_pool", {})
