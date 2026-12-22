"""中焯（GXQuotes）概念快照 → ``data/board_store/`` 三表适配器。

不侵入修改 ``extensions/gxquotes-concept``，提供两种接入入口:
  1. ``publish_gxquotes_from_items``: 直接由 ``fetch_concept_catalog`` + 逐板块
     ``fetch_concept_members`` 结果构建并原子发布。
  2. ``sync_gxquotes_from_ext_parquet``: 读取既有 ``data/ext_data/ext_gn_gx/part.parquet``
     无痛同步到 ``board_store``（便于过渡期与 ``ext_gn_gx`` 双轨并存）。
"""
from __future__ import annotations

import logging
import math
from datetime import date
from pathlib import Path
from typing import Any

import polars as pl

from app.market_time import cn_now, cn_today
from app.services.board_store import (
    CATALOG_SCHEMA,
    MEMBERSHIP_SCHEMA,
    BoardStore,
    BoardStoreError,
    make_board_id,
)
from app.services.ext_data import build_code_lookup, normalize_symbol

logger = logging.getLogger(__name__)

GXQUOTES_PROVIDER = "gxquotes"
GXQUOTES_CATEGORY = "concept"
ORIGIN_API_10005 = "gxquotes_10005"
ORIGIN_API_EXT_IMPORT = "gxquotes_ext_gn_gx_import"


def _clean_text(value: Any) -> str:
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return ""
    text = str(value).strip()
    return "" if text.casefold() in {"nan", "none", "null"} else text


def _infer_observed_date(values: list[str]) -> date | None:
    parsed: list[date] = []
    for v in values:
        text = _clean_text(v)[:10]
        if not text:
            continue
        try:
            parsed.append(date.fromisoformat(text))
        except ValueError:
            continue
    return max(parsed) if parsed else None


def publish_gxquotes_from_items(
    data_dir: Path | str,
    catalog_items: list[dict[str, Any]],
    members_by_plate: dict[str, list[dict[str, Any]]],
    *,
    as_of_date: date | None = None,
    observed_at: str | None = None,
    write_date_partition: bool = True,
    min_catalog_count: int = 1,
    enforce_regression_guard: bool = True,
    origin_api: str = ORIGIN_API_10005,
    category: str = GXQUOTES_CATEGORY,
    source_block_id: str | None = None,
    replace_categories: frozenset[str] | None = None,
) -> dict[str, Any]:
    """将中焯目录与成分股字典原子发布至 ``board_store``。

    默认按 ``replace_categories=frozenset({category})`` 仅替换当前分类，
    确保中焯概念（``subtype=1``）与扁平行业（``subtype=0``）互不覆盖。
    """
    if not catalog_items:
        raise BoardStoreError("中焯板块目录为空，拒绝覆盖 board_store")

    cat = str(category or GXQUOTES_CATEGORY).strip().lower()
    if source_block_id is None:
        if cat == "industry":
            eff_source_block_id: str | None = "subtype=0"
        elif cat == "concept":
            eff_source_block_id = "subtype=1"
        else:
            eff_source_block_id = None
    else:
        eff_source_block_id = source_block_id
    eff_replace = replace_categories if replace_categories is not None else frozenset({cat})

    target_date = as_of_date or cn_today()
    obs = observed_at or cn_now().replace(microsecond=0).isoformat()
    is_pit = target_date == cn_today()

    catalog_rows: list[dict[str, Any]] = []
    plate_meta: dict[str, dict[str, Any]] = {}
    for item in catalog_items:
        plate_code = str(item.get("plate_code") or "").strip()
        plate_name = str(item.get("name") or "").strip()
        if not plate_code:
            continue
        bid = make_board_id(GXQUOTES_PROVIDER, cat, plate_code)
        meta = {
            "board_id": bid,
            "provider": GXQUOTES_PROVIDER,
            "category": cat,
            "raw_code": plate_code,
            "name": plate_name or plate_code,
            "display_name": plate_name or None,
            "parent_id": None,
            "level": None,
            "source_block_id": eff_source_block_id,
            "member_count": 0,
            "is_active": True,
            "as_of_date": target_date,
            "observed_at": str(item.get("observed_at") or obs),
        }
        catalog_rows.append(meta)
        plate_meta[plate_code] = meta

    if not catalog_rows:
        raise BoardStoreError("中焯板块目录无有效 plate_code，拒绝覆盖 board_store")

    mem_rows: list[dict[str, Any]] = []
    for plate_code, meta in plate_meta.items():
        members = members_by_plate.get(plate_code) or []
        for m in members:
            sym = str(m.get("symbol") or "").strip().upper()
            if not sym:
                continue
            mem_rows.append({
                "board_id": meta["board_id"],
                "provider": GXQUOTES_PROVIDER,
                "category": cat,
                "symbol": sym,
                "stock_name": str(m.get("name") or "").strip() or None,
                "board_name": meta["name"],
                "origin_api": origin_api,
                "as_of_date": target_date,
                "observed_at": obs,
                "is_pit": is_pit,
            })

    if not mem_rows:
        raise BoardStoreError("中焯板块成分股解析为 0 行，拒绝覆盖 board_store")

    cat_df = pl.DataFrame(catalog_rows, schema=CATALOG_SCHEMA)
    mem_df = pl.DataFrame(mem_rows, schema=MEMBERSHIP_SCHEMA)
    store = BoardStore(data_dir)
    return store.publish_provider_snapshot(
        GXQUOTES_PROVIDER,
        cat_df,
        mem_df,
        target_date,
        write_date_partition=write_date_partition,
        update_latest=True,
        replace_categories=eff_replace,
        min_catalog_count=min_catalog_count,
        enforce_regression_guard=enforce_regression_guard,
        extra_meta={"origin_api": origin_api},
    )


def publish_gxquotes_industry_from_items(
    data_dir: Path | str,
    catalog_items: list[dict[str, Any]],
    members_by_plate: dict[str, list[dict[str, Any]]],
    *,
    as_of_date: date | None = None,
    observed_at: str | None = None,
    write_date_partition: bool = True,
    min_catalog_count: int = 1,
    enforce_regression_guard: bool = True,
    origin_api: str = ORIGIN_API_10005,
) -> dict[str, Any]:
    """将中焯扁平行业目录与成分股（``subtype=0``）原子发布至 ``board_store``。"""
    return publish_gxquotes_from_items(
        data_dir,
        catalog_items,
        members_by_plate,
        as_of_date=as_of_date,
        observed_at=observed_at,
        write_date_partition=write_date_partition,
        min_catalog_count=min_catalog_count,
        enforce_regression_guard=enforce_regression_guard,
        origin_api=origin_api,
        category="industry",
        source_block_id="subtype=0",
        replace_categories=frozenset({"industry"}),
    )


def sync_gxquotes_from_ext_parquet(
    data_dir: Path | str,
    *,
    as_of_date: date | None = None,
    write_date_partition: bool = True,
    min_catalog_count: int = 1,
) -> dict[str, Any]:
    """从现有 ``data/ext_data/ext_gn_gx/part.parquet`` 转换写入 ``board_store``。

    要求快照包含 ``symbol``、``所属中焯概念``、``概念代码`` 列，且每行两列分号拆分后长度一致。
    """
    root_dir = Path(data_dir)
    parquet_path = root_dir / "ext_data" / "ext_gn_gx" / "part.parquet"
    if not parquet_path.is_file():
        raise BoardStoreError(f"未找到中焯扩展快照: {parquet_path}")

    df = pl.read_parquet(parquet_path, glob=False)
    required = {"symbol", "所属中焯概念", "概念代码"}
    missing = required - set(df.columns)
    if missing:
        raise BoardStoreError(f"ext_gn_gx 快照缺少列: {sorted(missing)}")

    lookup = build_code_lookup(root_dir)
    df = df.with_columns(normalize_symbol(df["symbol"].cast(pl.Utf8), lookup))

    target_date = as_of_date or cn_today()
    obs = cn_now().replace(microsecond=0).isoformat()

    catalog_by_code: dict[str, dict[str, Any]] = {}
    members_by_plate: dict[str, list[dict[str, Any]]] = {}
    mismatches = 0

    for row in df.to_dicts():
        sym = _clean_text(row.get("symbol")).upper()
        if not sym:
            continue
        stock_name = _clean_text(row.get("股票简称"))
        raw_names = _clean_text(row.get("所属中焯概念"))
        raw_codes = _clean_text(row.get("概念代码"))
        if not raw_names and not raw_codes:
            continue
        names = [x.strip() for x in raw_names.split(";") if _clean_text(x)]
        codes = [x.strip() for x in raw_codes.split(";") if _clean_text(x)]
        if len(names) != len(codes):
            mismatches += 1
            continue
        row_obs = _clean_text(row.get("采集时间")) or obs
        for code, name in zip(codes, names, strict=True):
            if code not in catalog_by_code:
                catalog_by_code[code] = {
                    "plate_code": code,
                    "name": name,
                    "observed_at": row_obs,
                }
            members_by_plate.setdefault(code, []).append({
                "symbol": sym,
                "name": stock_name,
            })

    if mismatches:
        raise BoardStoreError(f"ext_gn_gx 快照存在 {mismatches} 行概念代码与名称数量不一致，拒绝导入")

    if as_of_date is None and "采集时间" in df.columns:
        inferred = _infer_observed_date(df["采集时间"].cast(pl.Utf8).to_list())
        if inferred is not None:
            target_date = inferred

    return publish_gxquotes_from_items(
        root_dir,
        list(catalog_by_code.values()),
        members_by_plate,
        as_of_date=target_date,
        observed_at=obs,
        write_date_partition=write_date_partition,
        min_catalog_count=min_catalog_count,
        origin_api=ORIGIN_API_EXT_IMPORT,
    )
