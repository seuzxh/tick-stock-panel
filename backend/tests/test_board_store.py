from __future__ import annotations

import types
from datetime import date

import polars as pl
import pytest

from app.services import rps_rotation
from app.services.board_store import (
    ALIAS_MAP_SCHEMA,
    CATALOG_SCHEMA,
    MEMBERSHIP_SCHEMA,
    BoardStore,
    BoardStoreError,
    invalidate_board_store_cache,
    make_board_id,
)


def _cat_row(provider: str, category: str, raw_code: str, name: str, d: date) -> dict:
    return {
        "board_id": make_board_id(provider, category, raw_code),
        "provider": provider,
        "category": category,
        "raw_code": raw_code,
        "name": name,
        "display_name": name,
        "parent_id": None,
        "member_count": 0,
        "is_active": True,
        "as_of_date": d,
        "observed_at": "2026-12-20T18:00:00+08:00",
    }


def _mem_row(provider: str, category: str, raw_code: str, board_name: str, sym: str, d: date, *, is_pit: bool = True) -> dict:
    return {
        "board_id": make_board_id(provider, category, raw_code),
        "provider": provider,
        "category": category,
        "symbol": sym,
        "stock_name": sym,
        "board_name": board_name,
        "origin_api": "test",
        "as_of_date": d,
        "observed_at": "2026-12-20T18:00:00+08:00",
        "is_pit": is_pit,
    }


@pytest.fixture(autouse=True)
def _clean_caches():
    invalidate_board_store_cache()
    rps_rotation._map_cache.clear()
    rps_rotation._map_ts.clear()
    yield
    invalidate_board_store_cache()
    rps_rotation._map_cache.clear()
    rps_rotation._map_ts.clear()


def test_publish_and_bidirectional_queries(tmp_path):
    store = BoardStore(tmp_path)
    d = date(2026, 12, 18)
    cat_df = pl.DataFrame(
        [
            _cat_row("ifind", "concept", "885728.TI", "人工智能", d),
            _cat_row("ifind", "concept", "885525.TI", "白酒概念", d),
            _cat_row("ifind", "index_sample", "883300.TI", "沪深300样本股", d),
        ],
        schema=CATALOG_SCHEMA,
    )
    mem_df = pl.DataFrame(
        [
            _mem_row("ifind", "concept", "885728.TI", "人工智能", "000032.SZ", d),
            _mem_row("ifind", "concept", "885728.TI", "人工智能", "000034.SZ", d),
            _mem_row("ifind", "concept", "885728.TI", "人工智能", "000034.SZ", d),  # 重复应去重
            _mem_row("ifind", "concept", "885525.TI", "白酒概念", "600519.SH", d),
            _mem_row("ifind", "index_sample", "883300.TI", "沪深300样本股", "600519.SH", d),
        ],
        schema=MEMBERSHIP_SCHEMA,
    )

    state = store.publish_provider_snapshot("ifind", cat_df, mem_df, d)
    assert state["catalog_count"] == 3
    assert state["membership_rows"] == 4
    assert state["stocks_covered"] == 3
    assert store.list_dates("ifind") == ["2026-12-18"]

    # 默认只返回 concept，自动排除 index_sample
    boards = store.list_boards("ifind", category="concept")
    assert [b["raw_code"] for b in boards] == ["885525.TI", "885728.TI"]
    assert {b["raw_code"]: b["member_count"] for b in boards} == {"885525.TI": 1, "885728.TI": 2}

    # 概念 → 股票
    assert store.get_board_members("ifind:concept:885728.TI") == ["000032.SZ", "000034.SZ"]
    # 个股 → 概念（排除 883* index_sample）
    stock_concepts = store.get_stock_boards("600519.SH", provider="ifind", category="concept")
    assert [b["board_id"] for b in stock_concepts] == ["ifind:concept:885525.TI"]
    # 全部分类包含 index_sample
    stock_all = store.get_stock_boards("600519.SH", provider="ifind", category=None)
    assert len(stock_all) == 2


def test_regression_guard_and_provider_isolation(tmp_path):
    store = BoardStore(tmp_path)
    d = date(2026, 12, 18)
    cat_df = pl.DataFrame(
        [_cat_row("ifind", "concept", f"88500{i}.TI", f"C{i}", d) for i in range(5)],
        schema=CATALOG_SCHEMA,
    )
    mem_df = pl.DataFrame(
        [_mem_row("ifind", "concept", f"88500{i}.TI", f"C{i}", f"00000{i}.SZ", d) for i in range(5)],
        schema=MEMBERSHIP_SCHEMA,
    )
    store.publish_provider_snapshot("ifind", cat_df, mem_df, d)

    # 混入其他 provider 直接拒绝
    bad_mem = pl.DataFrame([_mem_row("gxquotes", "concept", "993001", "AI", "000001.SZ", d)], schema=MEMBERSHIP_SCHEMA)
    with pytest.raises(BoardStoreError, match="包含非 ifind"):
        store.publish_provider_snapshot("ifind", cat_df, bad_mem, d)

    # 板块数骤降触发回归门禁，保留旧快照
    small_cat = pl.DataFrame([_cat_row("ifind", "concept", "885000.TI", "C0", d)], schema=CATALOG_SCHEMA)
    small_mem = pl.DataFrame([_mem_row("ifind", "concept", "885000.TI", "C0", "000000.SZ", d)], schema=MEMBERSHIP_SCHEMA)
    with pytest.raises(BoardStoreError, match="板块数骤降"):
        store.publish_provider_snapshot("ifind", small_cat, small_mem, date(2026, 12, 19))

    assert len(store.list_boards("ifind", category="concept")) == 5


def test_alias_candidates_preserve_manual_verified_and_diff(tmp_path):
    store = BoardStore(tmp_path)
    d = date(2026, 12, 18)

    ifind_cat = pl.DataFrame(
        [
            _cat_row("ifind", "concept", "885728.TI", "人工智能", d),
            _cat_row("ifind", "concept", "885999.TI", "算力底座", d),
        ],
        schema=CATALOG_SCHEMA,
    )
    ifind_mem = pl.DataFrame(
        [
            _mem_row("ifind", "concept", "885728.TI", "人工智能", "000001.SZ", d),
            _mem_row("ifind", "concept", "885728.TI", "人工智能", "000002.SZ", d),
            _mem_row("ifind", "concept", "885999.TI", "算力底座", "000003.SZ", d),
            _mem_row("ifind", "concept", "885999.TI", "算力底座", "000004.SZ", d),
        ],
        schema=MEMBERSHIP_SCHEMA,
    )
    store.publish_provider_snapshot("ifind", ifind_cat, ifind_mem, d)

    gx_cat = pl.DataFrame(
        [
            _cat_row("gxquotes", "concept", "993583", "人工智能概念", d),
            _cat_row("gxquotes", "concept", "993777", "AI算力", d),
        ],
        schema=CATALOG_SCHEMA,
    )
    gx_mem = pl.DataFrame(
        [
            _mem_row("gxquotes", "concept", "993583", "人工智能概念", "000001.SZ", d),
            _mem_row("gxquotes", "concept", "993583", "人工智能概念", "000005.SZ", d),
            _mem_row("gxquotes", "concept", "993777", "AI算力", "000003.SZ", d),
            _mem_row("gxquotes", "concept", "993777", "AI算力", "000004.SZ", d),
        ],
        schema=MEMBERSHIP_SCHEMA,
    )
    store.publish_provider_snapshot("gxquotes", gx_cat, gx_mem, d)

    # 预先写入一条人工复核记录
    store.save_aliases(pl.DataFrame(
        [{
            "src_board_id": "ifind:concept:885999.TI",
            "dst_board_id": "gxquotes:concept:993777",
            "mapping_scope": "cross_provider",
            "relation": "exact",
            "verify_status": "manual_verified",
            "overlap_jaccard": 1.0,
            "note": "人工确认",
            "updated_at": "2026-12-18T10:00:00+08:00",
        }],
        schema=ALIAS_MAP_SCHEMA,
    ))

    candidates = store.build_alias_candidates("ifind", "gxquotes", min_jaccard=0.5)
    assert len(candidates) == 1
    assert candidates[0]["src_board_id"] == "ifind:concept:885728.TI"
    assert candidates[0]["dst_board_id"] == "gxquotes:concept:993583"
    assert candidates[0]["verify_status"] == "auto_name_match"
    assert candidates[0]["overlap_jaccard"] == pytest.approx(1 / 3, abs=1e-3)

    # 人工记录必须保留
    all_aliases = store.get_aliases()
    manual = [r for r in all_aliases if r["verify_status"] == "manual_verified"]
    assert len(manual) == 1 and manual[0]["note"] == "人工确认"

    # diff 对比
    diff = store.diff_providers("ifind:concept:885728.TI", "gxquotes:concept:993583")
    assert diff["common"] == ["000001.SZ"]
    assert diff["only_a"] == ["000002.SZ"]
    assert diff["only_b"] == ["000005.SZ"]


def test_rps_rotation_prefers_ifind_board_store(tmp_path):
    store = BoardStore(tmp_path)
    d = date(2026, 12, 18)
    cat_df = pl.DataFrame(
        [
            _cat_row("ifind", "concept", "885728.TI", "人工智能", d),
            _cat_row("ifind", "index_sample", "883300.TI", "沪深300样本股", d),
        ],
        schema=CATALOG_SCHEMA,
    )
    mem_df = pl.DataFrame(
        [
            _mem_row("ifind", "concept", "885728.TI", "人工智能", "000032.SZ", d),
            _mem_row("ifind", "index_sample", "883300.TI", "沪深300样本股", "600519.SH", d),
        ],
        schema=MEMBERSHIP_SCHEMA,
    )
    store.publish_provider_snapshot("ifind", cat_df, mem_df, d)

    repo = types.SimpleNamespace(store=types.SimpleNamespace(data_dir=tmp_path))
    map_df, count = rps_rotation._load_concept_map_df(repo, "concept")
    assert count == 1
    assert map_df.to_dicts() == [{"_sym_up": "000032.SZ", "concept": "人工智能"}]

    # 发布新快照后，_map_cache 应因签名变化立即刷新（不返回旧缓存）
    mem_df_v2 = pl.DataFrame(
        [
            _mem_row("ifind", "concept", "885728.TI", "人工智能", "000032.SZ", d),
            _mem_row("ifind", "concept", "885728.TI", "人工智能", "000034.SZ", d),
        ],
        schema=MEMBERSHIP_SCHEMA,
    )
    store.publish_provider_snapshot("ifind", cat_df, mem_df_v2, d)
    map_df2, count2 = rps_rotation._load_concept_map_df(repo, "concept")
    assert count2 == 1
    assert sorted(map_df2["_sym_up"].to_list()) == ["000032.SZ", "000034.SZ"]


def test_null_provider_and_mixed_case_symbols(tmp_path):
    store = BoardStore(tmp_path)
    d = date(2026, 12, 18)
    cat_df = pl.DataFrame([_cat_row("ifind", "concept", "885728.TI", "人工智能", d)], schema=CATALOG_SCHEMA)

    bad_row = _mem_row("ifind", "concept", "885728.TI", "人工智能", "000032.SZ", d)
    bad_row["provider"] = None
    with pytest.raises(BoardStoreError, match="空 provider"):
        store.publish_provider_snapshot("ifind", cat_df, pl.DataFrame([bad_row], schema=MEMBERSHIP_SCHEMA), d)

    # 大小写混合的重复 symbol 应在发布前归一并去重，与查询口径一致
    dup_mem = pl.DataFrame(
        [
            _mem_row("ifind", "concept", "885728.TI", "人工智能", "000032.sz", d),
            _mem_row("ifind", "concept", "885728.TI", "人工智能", "000032.SZ", d),
        ],
        schema=MEMBERSHIP_SCHEMA,
    )
    state = store.publish_provider_snapshot("ifind", cat_df, dup_mem, d)
    assert state["membership_rows"] == 1
    assert state["stocks_covered"] == 1
    assert store.list_boards("ifind")[0]["member_count"] == 1
    assert store.get_board_members("ifind:concept:885728.TI") == ["000032.SZ"]


def test_stage1_consumers_use_board_store(tmp_path):
    from app.services import market_mainline, market_overview_builder
    from app.services.sector_monitor import SectorMonitorService

    store = BoardStore(tmp_path)
    d1, d2 = date(2026, 12, 17), date(2026, 12, 18)

    # d1: 000032.SZ + 000035.SZ 属人工智能；d2: 000034.SZ + 000036.SZ 属人工智能（模拟成分股历史变动）
    cat_d1 = pl.DataFrame(
        [
            _cat_row("ifind", "concept", "885728.TI", "人工智能", d1),
            _cat_row("ifind", "index_sample", "883300.TI", "沪深300样本股", d1),
            _cat_row("ifind", "featured", "883436.TI", "周期", d1),
        ],
        schema=CATALOG_SCHEMA,
    )
    mem_d1 = pl.DataFrame(
        [
            _mem_row("ifind", "concept", "885728.TI", "人工智能", "000032.SZ", d1),
            _mem_row("ifind", "concept", "885728.TI", "人工智能", "000035.SZ", d1),
            _mem_row("ifind", "concept", "885728.TI", "人工智能", "000037.SZ", d1),
            _mem_row("ifind", "index_sample", "883300.TI", "沪深300样本股", "600519.SH", d1),
            _mem_row("ifind", "featured", "883436.TI", "周期", "600519.SH", d1),
        ],
        schema=MEMBERSHIP_SCHEMA,
    )
    store.publish_provider_snapshot("ifind", cat_d1, mem_d1, d1, update_latest=False, enforce_regression_guard=False)

    cat_d2 = pl.DataFrame([_cat_row("ifind", "concept", "885728.TI", "人工智能", d2)], schema=CATALOG_SCHEMA)
    mem_d2 = pl.DataFrame(
        [
            _mem_row("ifind", "concept", "885728.TI", "人工智能", "000034.SZ", d2),
            _mem_row("ifind", "concept", "885728.TI", "人工智能", "000036.SZ", d2),
            _mem_row("ifind", "concept", "885728.TI", "人工智能", "000038.SZ", d2),
        ],
        schema=MEMBERSHIP_SCHEMA,
    )
    store.publish_provider_snapshot("ifind", cat_d2, mem_d2, d2, update_latest=True, enforce_regression_guard=False)

    # 中焯独立数据，确认按 provider 切换不混源
    gx_cat = pl.DataFrame([_cat_row("gxquotes", "concept", "993583", "AI题材", d2)], schema=CATALOG_SCHEMA)
    gx_mem = pl.DataFrame([_mem_row("gxquotes", "concept", "993583", "AI题材", "000001.SZ", d2)], schema=MEMBERSHIP_SCHEMA)
    store.publish_provider_snapshot("gxquotes", gx_cat, gx_mem, d2, enforce_regression_guard=False)

    repo = types.SimpleNamespace(store=types.SimpleNamespace(data_dir=tmp_path))

    # 1) rps_rotation 按 provider / as_of_date 隔离
    m_d1, _ = rps_rotation._load_concept_map_df(repo, "concept", as_of_date=d1)
    m_d2, _ = rps_rotation._load_concept_map_df(repo, "concept", as_of_date=d2)
    m_gx, _ = rps_rotation._load_concept_map_df(repo, "concept", provider="gxquotes")
    assert sorted(m_d1["_sym_up"].to_list()) == ["000032.SZ", "000035.SZ", "000037.SZ"]
    assert sorted(m_d2["_sym_up"].to_list()) == ["000034.SZ", "000036.SZ", "000038.SZ"]
    assert m_gx.to_dicts() == [{"_sym_up": "000001.SZ", "concept": "AI题材"}]

    # 2) market_overview_builder._dimension_rank 读取 board_store，排除 index_sample/featured
    rows = [
        {"symbol": "000032.SZ", "name": "深桑达A", "change_pct": 0.05, "amount": 100.0},
        {"symbol": "600519.SH", "name": "贵州茅台", "change_pct": 0.02, "amount": 500.0},
    ]
    rank_d1 = market_overview_builder._dimension_rank(rows, repo, "concept", as_of_date=d1)
    assert [it["name"] for it in rank_d1["leading"]] == ["人工智能"]
    assert rank_d1["leading"][0]["source_field"] == "board_store:ifind"

    # 3) sector_monitor 读取 board_store 概念目录
    mon = SectorMonitorService(repo)
    targets = mon.list_targets()["concept"]
    assert [t["name"] for t in targets] == ["人工智能"]
    assert targets[0]["source_id"] == "board_store:ifind"
    assert targets[0]["value"] == "ifind:concept:885728.TI"

    # 4) market_mainline 按日匹配历史分区（_MIN_LIMIT_UP = 3）
    e1 = tmp_path / "kline_daily_enriched" / f"date={d1.isoformat()}"
    e2 = tmp_path / "kline_daily_enriched" / f"date={d2.isoformat()}"
    e1.mkdir(parents=True, exist_ok=True)
    e2.mkdir(parents=True, exist_ok=True)
    pl.DataFrame({
        "date": [d1, d1, d1, d1],
        "symbol": ["000032.SZ", "000035.SZ", "000037.SZ", "000034.SZ"],
        "consecutive_limit_ups": [3, 1, 2, 5],  # d1 中 000034 不在概念内，龙头应为 000032
        "amount": [100.0, 100.0, 100.0, 200.0],
    }).write_parquet(e1 / "part.parquet")
    pl.DataFrame({
        "date": [d2, d2, d2, d2],
        "symbol": ["000032.SZ", "000034.SZ", "000036.SZ", "000038.SZ"],
        "consecutive_limit_ups": [5, 3, 1, 2],  # d2 中 000032 已不在概念内，龙头应为 000034
        "amount": [200.0, 100.0, 100.0, 100.0],
    }).write_parquet(e2 / "part.parquet")

    ml = market_mainline.compute_mainline_range(
        repo, tmp_path, d1, d2, kind="concept",
        filter_cfg={"min_members": 1, "max_members": 5000, "blacklist": []},
        exclude_st=False,
    )
    by_day = {str(r["date"]): r["leader_symbol"] for r in ml.to_dicts()}
    assert by_day == {"2026-12-17": "000032.SZ", "2026-12-18": "000034.SZ"}
