"""多源板块-股票统一存储与双向查询服务（board_store）。

目录布局（位于 ``data/board_store/``）:
  - catalog/provider=<p>/latest/part.parquet
  - catalog/provider=<p>/date=<YYYY-MM-DD>/part.parquet
  - membership/provider=<p>/latest/part.parquet
  - membership/provider=<p>/date=<YYYY-MM-DD>/part.parquet
  - alias_map/part.parquet
  - meta/<p>.sync_state.json

设计要点:
  - 三表规范化存储: ``board_catalog`` / ``board_membership`` / ``board_alias_map``。
  - 按 ``provider`` 物理隔离，写入互不干扰；查询显式指定 ``provider``，默认 ``ifind``，禁止静默混源。
  - 全部写入走 ``atomic_write_parquet`` / ``atomic_write_text``；发布前做目录数与覆盖率门禁。
  - 内存维护不可变 ``BoardIndex`` 快照，按 ``(mtime_ns, size)`` 签名自动失效，读写线程无锁撕裂。
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import polars as pl

from app.market_time import cn_now
from app.services.fs_utils import atomic_write_parquet, atomic_write_text

logger = logging.getLogger(__name__)

DEFAULT_BOARD_PROVIDER = "ifind"
BOARD_STORE_DIRNAME = "board_store"
ALLOWED_CATEGORIES = frozenset({
    "concept",
    "index_sample",
    "concept_tag",
    "industry",
    "region",
    "style",
    "theme",
    "featured",
})

_SAFE_SEGMENT_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
_DATE_DIR_RE = re.compile(r"^date=(\d{4}-\d{2}-\d{2})$")

CATALOG_SCHEMA: dict[str, pl.DataType] = {
    "board_id": pl.Utf8,
    "provider": pl.Utf8,
    "category": pl.Utf8,
    "raw_code": pl.Utf8,
    "name": pl.Utf8,
    "display_name": pl.Utf8,
    "parent_id": pl.Utf8,
    "level": pl.Int8,
    "source_block_id": pl.Utf8,
    "member_count": pl.Int32,
    "is_active": pl.Boolean,
    "as_of_date": pl.Date,
    "observed_at": pl.Utf8,
}

# 兼容旧快照或未填充官方节点标识/层级的调用方，缺省补 null
_OPTIONAL_CATALOG_COLS = frozenset({"source_block_id", "level"})

MEMBERSHIP_SCHEMA: dict[str, pl.DataType] = {
    "board_id": pl.Utf8,
    "provider": pl.Utf8,
    "category": pl.Utf8,
    "symbol": pl.Utf8,
    "stock_name": pl.Utf8,
    "board_name": pl.Utf8,
    "origin_api": pl.Utf8,
    "as_of_date": pl.Date,
    "observed_at": pl.Utf8,
    "is_pit": pl.Boolean,
}

ALIAS_MAP_SCHEMA: dict[str, pl.DataType] = {
    "src_board_id": pl.Utf8,
    "dst_board_id": pl.Utf8,
    "mapping_scope": pl.Utf8,
    "relation": pl.Utf8,
    "verify_status": pl.Utf8,
    "overlap_jaccard": pl.Float32,
    "note": pl.Utf8,
    "updated_at": pl.Utf8,
}


class BoardStoreError(ValueError):
    """板块存储校验、写入或参数错误。"""


def validate_provider(provider: str) -> str:
    clean = str(provider or "").strip().lower()
    if not _SAFE_SEGMENT_RE.match(clean):
        raise BoardStoreError(f"非法的 provider 标识: {provider!r}")
    return clean


def make_board_id(provider: str, category: str, raw_code: str) -> str:
    p = validate_provider(provider)
    c = str(category or "").strip().lower()
    if c not in ALLOWED_CATEGORIES:
        raise BoardStoreError(f"不支持的板块分类: {category!r}")
    code = str(raw_code or "").strip()
    if not code:
        raise BoardStoreError("raw_code 不能为空")
    return f"{p}:{c}:{code}"


def parse_board_id(board_id: str) -> tuple[str, str, str]:
    parts = str(board_id or "").strip().split(":", 2)
    if len(parts) != 3 or not all(parts):
        raise BoardStoreError(f"非法的 board_id 格式（期望 provider:category:raw_code）: {board_id!r}")
    prov = validate_provider(parts[0])
    cat = parts[1].lower()
    if cat not in ALLOWED_CATEGORIES:
        raise BoardStoreError(f"不支持的板块分类: {cat!r}")
    return prov, cat, parts[2]


def _normalize_frame(
    df: pl.DataFrame,
    schema: dict[str, pl.DataType],
    *,
    table_name: str,
    optional_cols: frozenset[str] = frozenset(),
) -> pl.DataFrame:
    missing = [col for col in schema if col not in df.columns and col not in optional_cols]
    if missing:
        raise BoardStoreError(f"{table_name} 缺少必填列: {missing}")
    exprs = [
        pl.col(col).cast(dtype, strict=False).alias(col)
        if col in df.columns
        else pl.lit(None, dtype=dtype).alias(col)
        for col, dtype in schema.items()
    ]
    return df.select(exprs)


def _empty_frame(schema: dict[str, pl.DataType]) -> pl.DataFrame:
    return pl.DataFrame(schema=schema)


def _write_parquet_ensured(df: pl.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_parquet(df, path)


def _write_text_ensured(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, text)


def _file_sig(path: Path) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _normalize_board_name_for_match(name: str) -> str:
    text = str(name or "").strip().lower()
    text = re.sub(r"[\s\-_（）()·、/]+", "", text)
    for suffix in ("概念", "板块", "指数"):
        if len(text) > len(suffix) and text.endswith(suffix):
            text = text[: -len(suffix)]
    return text


@dataclass(frozen=True)
class BoardIndex:
    """单 (provider, as_of_key) 的不可变双向内存索引快照。"""

    provider: str
    as_of_key: str
    signature: tuple[tuple[int, int] | None, tuple[int, int] | None]
    catalog_by_id: dict[str, dict[str, Any]]
    by_board: dict[str, tuple[str, ...]]
    by_symbol: dict[str, tuple[str, ...]]


_CACHE_LOCK = threading.Lock()
_WRITE_LOCK = threading.Lock()
_CACHE_GEN: dict[tuple[str, str], int] = {}
_LATEST_CACHE: dict[tuple[str, str], BoardIndex] = {}
_HIST_CACHE: OrderedDict[tuple[str, str, str], BoardIndex] = OrderedDict()
_HIST_CACHE_MAX = 8


def invalidate_board_store_cache(data_dir: Path | str | None = None, provider: str | None = None) -> None:
    """精确失效 ``BoardStore`` 内存双向索引缓存。"""
    root_key = str(Path(data_dir).resolve()) if data_dir is not None else None
    prov = validate_provider(provider) if provider else None
    with _CACHE_LOCK:
        if root_key is None and prov is None:
            _LATEST_CACHE.clear()
            _HIST_CACHE.clear()
            for key in list(_CACHE_GEN):
                _CACHE_GEN[key] = _CACHE_GEN.get(key, 0) + 1
            return
        for key in list(_LATEST_CACHE):
            if (root_key is None or key[0] == root_key) and (prov is None or key[1] == prov):
                _LATEST_CACHE.pop(key, None)
                _CACHE_GEN[key] = _CACHE_GEN.get(key, 0) + 1
        if root_key is not None and prov is not None:
            _CACHE_GEN[(root_key, prov)] = _CACHE_GEN.get((root_key, prov), 0) + 1
        for key in list(_HIST_CACHE):
            if (root_key is None or key[0] == root_key) and (prov is None or key[1] == prov):
                _HIST_CACHE.pop(key, None)


class BoardStore:
    """面向 ``data/board_store/`` 的多源板块-股票读写与双向查询门面。"""

    def __init__(self, data_dir: Path | str) -> None:
        self.data_dir = Path(data_dir)
        self.root = self.data_dir / BOARD_STORE_DIRNAME
        self._root_key = str(self.data_dir.resolve())

    # ── 路径定位 ──

    def _catalog_path(self, provider: str, as_of_date: date | None = None) -> Path:
        base = self.root / "catalog" / f"provider={provider}"
        return base / (f"date={as_of_date.isoformat()}" if as_of_date else "latest") / "part.parquet"

    def _membership_path(self, provider: str, as_of_date: date | None = None) -> Path:
        base = self.root / "membership" / f"provider={provider}"
        return base / (f"date={as_of_date.isoformat()}" if as_of_date else "latest") / "part.parquet"

    def _alias_path(self) -> Path:
        return self.root / "alias_map" / "part.parquet"

    def _sync_state_path(self, provider: str) -> Path:
        return self.root / "meta" / f"{provider}.sync_state.json"

    # ── 元信息与状态 ──

    def list_providers(self) -> list[str]:
        found: set[str] = set()
        for sub in ("catalog", "membership"):
            parent = self.root / sub
            if not parent.is_dir():
                continue
            for entry in parent.iterdir():
                if entry.is_dir() and entry.name.startswith("provider="):
                    p = entry.name[len("provider="):]
                    if _SAFE_SEGMENT_RE.match(p):
                        found.add(p)
        return sorted(found)

    def list_dates(self, provider: str = DEFAULT_BOARD_PROVIDER) -> list[str]:
        prov = validate_provider(provider)
        parent = self.root / "membership" / f"provider={prov}"
        if not parent.is_dir():
            return []
        dates: list[str] = []
        for entry in parent.iterdir():
            if not entry.is_dir():
                continue
            m = _DATE_DIR_RE.match(entry.name)
            if not m:
                continue
            d_str = m.group(1)
            cat_file = self.root / "catalog" / f"provider={prov}" / f"date={d_str}" / "part.parquet"
            if (entry / "part.parquet").is_file() and cat_file.is_file():
                dates.append(d_str)
        return sorted(dates)

    def get_snapshot_signature(
        self,
        provider: str = DEFAULT_BOARD_PROVIDER,
        as_of_date: date | None = None,
    ) -> tuple[tuple[int, int] | None, tuple[int, int] | None]:
        """返回 ``(catalog_sig, membership_sig)``，供下游缓存做轻量级新鲜度校验。"""
        prov = validate_provider(provider)
        return (
            _file_sig(self._catalog_path(prov, as_of_date)),
            _file_sig(self._membership_path(prov, as_of_date)),
        )

    def has_latest(self, provider: str = DEFAULT_BOARD_PROVIDER) -> bool:
        sig = self.get_snapshot_signature(provider, as_of_date=None)
        return sig[0] is not None and sig[1] is not None

    def get_sync_state(self, provider: str = DEFAULT_BOARD_PROVIDER) -> dict[str, Any] | None:
        prov = validate_provider(provider)
        path = self._sync_state_path(prov)
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except (OSError, json.JSONDecodeError):
            logger.warning("读取 board_store 同步状态失败: %s", path)
            return None

    def invalidate(self, provider: str | None = None) -> None:
        invalidate_board_store_cache(self.data_dir, provider)

    # ── 原子发布（带门禁） ──

    def publish_provider_snapshot(
        self,
        provider: str,
        catalog_df: pl.DataFrame,
        membership_df: pl.DataFrame,
        as_of_date: date,
        *,
        write_date_partition: bool = True,
        update_latest: bool = True,
        replace_categories: frozenset[str] | None = None,
        min_catalog_count: int = 1,
        min_catalog_ratio: float = 0.80,
        min_stock_ratio: float = 0.85,
        enforce_regression_guard: bool = True,
        extra_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """校验并原子发布单个 ``provider`` 的目录表与成分边表快照。

        当 ``replace_categories`` 为 ``None`` 时保持全量替换语义；
        传入分类集合时，对每个写入目标（日分区 / ``latest``）仅替换对应 ``category`` 的行，
        保留其余分类（例如概念与行业分别独立采集与覆盖）。
        """
        prov = validate_provider(provider)
        replace_cats: frozenset[str] | None = None
        if replace_categories is not None:
            cleaned = frozenset(str(c).strip().lower() for c in replace_categories if str(c).strip())
            if not cleaned:
                raise BoardStoreError("replace_categories 不能为空集合")
            invalid = cleaned - ALLOWED_CATEGORIES
            if invalid:
                raise BoardStoreError(f"replace_categories 包含不支持的分类: {sorted(invalid)}")
            replace_cats = cleaned

        cat = _normalize_frame(
            catalog_df,
            CATALOG_SCHEMA,
            table_name="board_catalog",
            optional_cols=_OPTIONAL_CATALOG_COLS,
        )
        mem = _normalize_frame(membership_df, MEMBERSHIP_SCHEMA, table_name="board_membership")

        if cat.is_empty():
            raise BoardStoreError(f"provider={prov} 目录表为空，拒绝覆盖")
        if mem.is_empty():
            raise BoardStoreError(f"provider={prov} 成分边表为空，拒绝覆盖")

        # 强制隔离与非空检查: Polars 中 null != prov 为 null，必须显式包含 is_null()
        bad_cat_prov = cat.filter(pl.col("provider").is_null() | (pl.col("provider") != prov))
        if not bad_cat_prov.is_empty():
            raise BoardStoreError(f"catalog 包含非 {prov} 或空 provider 记录")
        bad_mem_prov = mem.filter(pl.col("provider").is_null() | (pl.col("provider") != prov))
        if not bad_mem_prov.is_empty():
            raise BoardStoreError(f"membership 包含非 {prov} 或空 provider 记录")
        if not cat.filter(pl.col("board_id").is_null() | (pl.col("board_id").str.strip_chars() == "")).is_empty():
            raise BoardStoreError(f"provider={prov} catalog 包含空 board_id")
        if not mem.filter(
            pl.col("board_id").is_null()
            | (pl.col("board_id").str.strip_chars() == "")
            | pl.col("symbol").is_null()
            | (pl.col("symbol").str.strip_chars() == "")
        ).is_empty():
            raise BoardStoreError(f"provider={prov} membership 包含空 board_id 或空 symbol")

        if replace_cats is not None:
            cat_outside = cat.filter(pl.col("category").is_null() | ~pl.col("category").is_in(sorted(replace_cats)))
            if not cat_outside.is_empty():
                bad = sorted(set(str(x) for x in cat_outside["category"].to_list()))
                raise BoardStoreError(f"catalog 含 replace_categories 之外的分类: {bad}")
            mem_outside = mem.filter(pl.col("category").is_null() | ~pl.col("category").is_in(sorted(replace_cats)))
            if not mem_outside.is_empty():
                bad = sorted(set(str(x) for x in mem_outside["category"].to_list()))
                raise BoardStoreError(f"membership 含 replace_categories 之外的分类: {bad}")

        # 统一大小写并去重排序（与 _build_index 统计口径一致；按 category, board_id, symbol 加速行组裁剪）
        cat = (
            cat.with_columns(pl.col("board_id").str.strip_chars())
            .unique(subset=["board_id"], keep="last")
            .sort(["category", "raw_code"])
        )
        mem = (
            mem.with_columns([
                pl.col("board_id").str.strip_chars(),
                pl.col("symbol").str.strip_chars().str.to_uppercase(),
            ])
            .unique(subset=["board_id", "symbol"], keep="last")
            .sort(["category", "board_id", "symbol"])
        )

        # 回填真实 member_count
        counts = mem.group_by("board_id").len().rename({"len": "_actual_count"})
        cat = (
            cat.drop("member_count")
            .join(counts, on="board_id", how="left")
            .with_columns(pl.col("_actual_count").fill_null(0).cast(pl.Int32).alias("member_count"))
            .select(list(CATALOG_SCHEMA.keys()))
            .sort(["category", "raw_code"])
        )

        cat_count = len(cat)
        mem_rows = len(mem)
        stocks_covered = int(mem["symbol"].n_unique())

        if cat_count < min_catalog_count:
            raise BoardStoreError(f"provider={prov} 板块数 {cat_count} 低于最低阈值 {min_catalog_count}，拒绝覆盖")

        if enforce_regression_guard and update_latest:
            prev = self.get_sync_state(prov)
            if prev:
                if replace_cats is None:
                    prev_cat = int(prev.get("catalog_count") or 0)
                    prev_stocks = int(prev.get("stocks_covered") or 0)
                    if prev_cat > 0 and cat_count < prev_cat * min_catalog_ratio:
                        raise BoardStoreError(
                            f"provider={prov} 板块数骤降 ({cat_count} < {prev_cat} * {min_catalog_ratio:.2f})，保留旧快照"
                        )
                    if prev_stocks > 0 and stocks_covered < prev_stocks * min_stock_ratio:
                        raise BoardStoreError(
                            f"provider={prov} 覆盖股票数骤降 ({stocks_covered} < {prev_stocks} * {min_stock_ratio:.2f})，保留旧快照"
                        )
                else:
                    prev_cat_map = prev.get("category_counts") if isinstance(prev.get("category_counts"), dict) else {}
                    prev_scoped = sum(int(prev_cat_map.get(c) or 0) for c in replace_cats)
                    if prev_scoped > 0 and cat_count < prev_scoped * min_catalog_ratio:
                        raise BoardStoreError(
                            f"provider={prov} 分类 {sorted(replace_cats)} 板块数骤降 "
                            f"({cat_count} < {prev_scoped} * {min_catalog_ratio:.2f})，保留旧快照"
                        )

        def _merge_target(
            cat_path: Path,
            mem_path: Path,
        ) -> tuple[pl.DataFrame, pl.DataFrame]:
            if replace_cats is None:
                return cat, mem
            cat_list = sorted(replace_cats)
            merged_cat = cat
            merged_mem = mem
            if cat_path.is_file():
                existing_cat = _normalize_frame(
                    pl.read_parquet(cat_path, glob=False),
                    CATALOG_SCHEMA,
                    table_name="board_catalog",
                    optional_cols=_OPTIONAL_CATALOG_COLS,
                )
                kept_cat = existing_cat.filter(
                    pl.col("category").is_null() | ~pl.col("category").is_in(cat_list)
                )
                if not kept_cat.is_empty():
                    merged_cat = (
                        pl.concat([kept_cat, cat], how="vertical")
                        .unique(subset=["board_id"], keep="last")
                        .sort(["category", "raw_code"])
                    )
            if mem_path.is_file():
                existing_mem = _normalize_frame(
                    pl.read_parquet(mem_path, glob=False),
                    MEMBERSHIP_SCHEMA,
                    table_name="board_membership",
                )
                kept_mem = existing_mem.filter(
                    pl.col("category").is_null() | ~pl.col("category").is_in(cat_list)
                )
                if not kept_mem.is_empty():
                    merged_mem = (
                        pl.concat([kept_mem, mem], how="vertical")
                        .unique(subset=["board_id", "symbol"], keep="last")
                        .sort(["category", "board_id", "symbol"])
                    )
            if merged_cat is not cat or merged_mem is not mem:
                merged_counts = merged_mem.group_by("board_id").len().rename({"len": "_actual_count"})
                merged_cat = (
                    merged_cat.drop("member_count")
                    .join(merged_counts, on="board_id", how="left")
                    .with_columns(pl.col("_actual_count").fill_null(0).cast(pl.Int32).alias("member_count"))
                    .select(list(CATALOG_SCHEMA.keys()))
                    .sort(["category", "raw_code"])
                )
            return merged_cat, merged_mem

        with _WRITE_LOCK:
            state_cat = cat
            state_mem = mem
            if write_date_partition:
                d_cat_path = self._catalog_path(prov, as_of_date)
                d_mem_path = self._membership_path(prov, as_of_date)
                d_cat, d_mem = _merge_target(d_cat_path, d_mem_path)
                _write_parquet_ensured(d_cat, d_cat_path)
                _write_parquet_ensured(d_mem, d_mem_path)
                state_cat, state_mem = d_cat, d_mem
            if update_latest:
                l_cat_path = self._catalog_path(prov, None)
                l_mem_path = self._membership_path(prov, None)
                l_cat, l_mem = _merge_target(l_cat_path, l_mem_path)
                _write_parquet_ensured(l_cat, l_cat_path)
                _write_parquet_ensured(l_mem, l_mem_path)
                state_cat, state_mem = l_cat, l_mem

            observed_at = cn_now().replace(microsecond=0).isoformat()
            state: dict[str, Any] = {
                "provider": prov,
                "as_of_date": as_of_date.isoformat(),
                "catalog_count": len(state_cat),
                "membership_rows": len(state_mem),
                "stocks_covered": int(state_mem["symbol"].n_unique()),
                "category_counts": {
                    str(row["category"]): int(row["len"])
                    for row in state_cat.group_by("category").len().to_dicts()
                },
                "updated_latest": update_latest,
                "wrote_date_partition": write_date_partition,
                "observed_at": observed_at,
            }
            if replace_cats is not None:
                state["replaced_categories"] = sorted(replace_cats)
                state["batch_catalog_count"] = cat_count
                state["batch_membership_rows"] = mem_rows
                state["batch_stocks_covered"] = stocks_covered
            if extra_meta:
                for key, value in extra_meta.items():
                    if key not in state:
                        state[key] = value

            # 仅在确实更新了 latest 时写入 sync_state.json，防止历史回补在无 latest 时写入误导状态
            if update_latest:
                _write_text_ensured(
                    self._sync_state_path(prov),
                    json.dumps(state, ensure_ascii=False, indent=2),
                )

        self.invalidate(prov)
        return state

    # ── 索引加载（mtime 签名失效 + 不可变快照） ──

    def _build_index(self, provider: str, as_of_date: date | None) -> BoardIndex:
        cat_path = self._catalog_path(provider, as_of_date)
        mem_path = self._membership_path(provider, as_of_date)
        as_of_key = as_of_date.isoformat() if as_of_date else "latest"

        # 读前后复核签名，若期间发生双文件原子替换则重读一次，避免缓存撕裂快照
        for _attempt in range(2):
            sig = (_file_sig(cat_path), _file_sig(mem_path))
            if sig[0] is None and sig[1] is None:
                return BoardIndex(
                    provider=provider,
                    as_of_key=as_of_key,
                    signature=sig,
                    catalog_by_id={},
                    by_board={},
                    by_symbol={},
                )

            catalog_by_id: dict[str, dict[str, Any]] = {}
            if sig[0] is not None:
                cat_df = pl.read_parquet(cat_path, glob=False)
                for row in cat_df.to_dicts():
                    bid = str(row["board_id"])
                    as_of_val = row.get("as_of_date")
                    catalog_by_id[bid] = {
                        **row,
                        "as_of_date": as_of_val.isoformat() if isinstance(as_of_val, date) else as_of_val,
                    }

            by_board_mut: dict[str, list[str]] = {}
            by_symbol_mut: dict[str, list[str]] = {}
            if sig[1] is not None:
                mem_df = pl.read_parquet(mem_path, glob=False, columns=["board_id", "symbol"])
                for bid, sym in zip(mem_df["board_id"].to_list(), mem_df["symbol"].to_list(), strict=True):
                    b = str(bid)
                    s = str(sym).upper()
                    by_board_mut.setdefault(b, []).append(s)
                    by_symbol_mut.setdefault(s, []).append(b)

            after_sig = (_file_sig(cat_path), _file_sig(mem_path))
            if after_sig == sig:
                break
        else:
            sig = after_sig

        by_board = {b: tuple(sorted(set(syms))) for b, syms in by_board_mut.items()}
        by_symbol = {s: tuple(sorted(set(bids))) for s, bids in by_symbol_mut.items()}
        return BoardIndex(
            provider=provider,
            as_of_key=as_of_key,
            signature=sig,
            catalog_by_id=catalog_by_id,
            by_board=by_board,
            by_symbol=by_symbol,
        )

    def _get_index(self, provider: str, as_of_date: date | None = None) -> BoardIndex:
        prov = validate_provider(provider)
        cat_path = self._catalog_path(prov, as_of_date)
        mem_path = self._membership_path(prov, as_of_date)
        cur_sig = (_file_sig(cat_path), _file_sig(mem_path))
        key2 = (self._root_key, prov)

        with _CACHE_LOCK:
            gen_before = _CACHE_GEN.get(key2, 0)
            if as_of_date is None:
                cached = _LATEST_CACHE.get(key2)
                if cached is not None and cached.signature == cur_sig:
                    return cached
            else:
                key3 = (self._root_key, prov, as_of_date.isoformat())
                cached = _HIST_CACHE.get(key3)
                if cached is not None and cached.signature == cur_sig:
                    _HIST_CACHE.move_to_end(key3)
                    return cached

        # 磁盘读取放在锁外，避免阻塞并发读线程；回填缓存前校验代数未被并发失效
        built = self._build_index(prov, as_of_date)
        with _CACHE_LOCK:
            if _CACHE_GEN.get(key2, 0) == gen_before:
                if as_of_date is None:
                    _LATEST_CACHE[key2] = built
                else:
                    key3 = (self._root_key, prov, as_of_date.isoformat())
                    _HIST_CACHE[key3] = built
                    _HIST_CACHE.move_to_end(key3)
                    while len(_HIST_CACHE) > _HIST_CACHE_MAX:
                        _HIST_CACHE.popitem(last=False)
        return built

    # ── 双向查询 API ──

    def list_boards(
        self,
        provider: str = DEFAULT_BOARD_PROVIDER,
        category: str | None = "concept",
        as_of_date: date | None = None,
        *,
        level: int | None = None,
        include_inactive: bool = False,
    ) -> list[dict[str, Any]]:
        idx = self._get_index(provider, as_of_date)
        out: list[dict[str, Any]] = []
        for item in idx.catalog_by_id.values():
            if category is not None and item.get("category") != category:
                continue
            if level is not None and item.get("level") != level:
                continue
            if not include_inactive and not item.get("is_active", True):
                continue
            out.append(item)
        out.sort(key=lambda r: (str(r.get("category") or ""), str(r.get("raw_code") or "")))
        return out

    def get_board_members(self, board_id: str, as_of_date: date | None = None) -> list[str]:
        """概念 → 股票（零正则，O(1) 哈希查）。"""
        prov, _cat, _raw = parse_board_id(board_id)
        idx = self._get_index(prov, as_of_date)
        return list(idx.by_board.get(board_id, ()))

    def get_stock_boards(
        self,
        symbol: str,
        provider: str = DEFAULT_BOARD_PROVIDER,
        category: str | None = "concept",
        as_of_date: date | None = None,
    ) -> list[dict[str, Any]]:
        """个股 → 概念（零正则，O(1) 哈希查）。"""
        sym = str(symbol or "").strip().upper()
        if not sym:
            return []
        idx = self._get_index(provider, as_of_date)
        out: list[dict[str, Any]] = []
        for bid in idx.by_symbol.get(sym, ()):
            meta = idx.catalog_by_id.get(bid)
            if meta is None:
                prov, cat, raw = parse_board_id(bid)
                if category is not None and cat != category:
                    continue
                out.append({"board_id": bid, "provider": prov, "category": cat, "raw_code": raw, "name": raw})
                continue
            if category is not None and meta.get("category") != category:
                continue
            out.append(meta)
        out.sort(key=lambda r: (str(r.get("category") or ""), str(r.get("raw_code") or "")))
        return out

    def get_membership_df(
        self,
        provider: str = DEFAULT_BOARD_PROVIDER,
        category: str | None = "concept",
        as_of_date: date | None = None,
        *,
        level: int | None = None,
    ) -> pl.DataFrame:
        """返回边表 DataFrame，供 RPS 轮动/主线/盘中切换批量 join。"""
        prov = validate_provider(provider)
        path = self._membership_path(prov, as_of_date)
        if not path.is_file():
            return _empty_frame(MEMBERSHIP_SCHEMA)
        df = pl.read_parquet(path, glob=False)
        if category is not None:
            df = df.filter(pl.col("category") == category)
        if level is not None and not df.is_empty():
            cat_path = self._catalog_path(prov, as_of_date)
            if not cat_path.is_file():
                return _empty_frame(MEMBERSHIP_SCHEMA)
            cat_df = pl.read_parquet(cat_path, glob=False)
            if "level" not in cat_df.columns:
                return _empty_frame(MEMBERSHIP_SCHEMA)
            allowed = cat_df.filter(pl.col("level") == level).select("board_id").unique()
            if allowed.is_empty():
                return _empty_frame(MEMBERSHIP_SCHEMA)
            df = df.join(allowed, on="board_id", how="semi")
        return df

    # ── alias_map 与跨源对比 ──

    def get_aliases_df(self) -> pl.DataFrame:
        path = self._alias_path()
        if not path.is_file():
            return _empty_frame(ALIAS_MAP_SCHEMA)
        return _normalize_frame(pl.read_parquet(path, glob=False), ALIAS_MAP_SCHEMA, table_name="board_alias_map")

    def get_aliases(
        self,
        board_id: str | None = None,
        *,
        mapping_scope: str | None = None,
        verify_status: str | None = None,
    ) -> list[dict[str, Any]]:
        df = self.get_aliases_df()
        if df.is_empty():
            return []
        if board_id:
            df = df.filter((pl.col("src_board_id") == board_id) | (pl.col("dst_board_id") == board_id))
        if mapping_scope:
            df = df.filter(pl.col("mapping_scope") == mapping_scope)
        if verify_status:
            df = df.filter(pl.col("verify_status") == verify_status)
        return df.sort(["src_board_id", "dst_board_id"]).to_dicts()

    def save_aliases(self, df: pl.DataFrame) -> int:
        norm = _normalize_frame(df, ALIAS_MAP_SCHEMA, table_name="board_alias_map")
        norm = norm.unique(subset=["src_board_id", "dst_board_id", "mapping_scope"], keep="last").sort(
            ["mapping_scope", "src_board_id", "dst_board_id"]
        )
        _write_parquet_ensured(norm, self._alias_path())
        return len(norm)

    def build_alias_candidates(
        self,
        provider_a: str = "ifind",
        provider_b: str = "gxquotes",
        *,
        category: str = "concept",
        min_jaccard: float = 0.35,
        as_of_date: date | None = None,
        persist: bool = True,
    ) -> list[dict[str, Any]]:
        """生成两源之间的「同名 + Jaccard 重合度」候选映射，供人工复核。

        - 绝不自动合并两边成分。
        - 持久化时保留已有的 ``manual_verified`` / ``rejected`` 及非 ``cross_provider`` 记录。
        """
        prov_a = validate_provider(provider_a)
        prov_b = validate_provider(provider_b)
        idx_a = self._get_index(prov_a, as_of_date)
        idx_b = self._get_index(prov_b, as_of_date)

        boards_a = [b for b in idx_a.catalog_by_id.values() if b.get("category") == category]
        boards_b = [b for b in idx_b.catalog_by_id.values() if b.get("category") == category]
        sets_a = {b["board_id"]: set(idx_a.by_board.get(b["board_id"], ())) for b in boards_a}
        sets_b = {b["board_id"]: set(idx_b.by_board.get(b["board_id"], ())) for b in boards_b}

        existing_df = self.get_aliases_df()
        locked_keys: set[tuple[str, str, str]] = set()
        preserved_rows: list[dict[str, Any]] = []
        for row in existing_df.to_dicts():
            key = (row["src_board_id"], row["dst_board_id"], row["mapping_scope"])
            is_this_pair = (
                row["mapping_scope"] == "cross_provider"
                and row["src_board_id"].startswith(f"{prov_a}:{category}:")
                and row["dst_board_id"].startswith(f"{prov_b}:{category}:")
            )
            if not is_this_pair or row["verify_status"] in {"manual_verified", "rejected"}:
                preserved_rows.append(row)
                locked_keys.add(key)

        norm_b_index: dict[str, list[dict[str, Any]]] = {}
        for bb in boards_b:
            norm_b = _normalize_board_name_for_match(bb["name"])
            if norm_name_ok := norm_b:
                norm_b_index.setdefault(norm_name_ok, []).append(bb)

        now_iso = cn_now().replace(microsecond=0).isoformat()
        candidates: list[dict[str, Any]] = []
        seen_pairs: set[tuple[str, str]] = set()

        def _is_locked(a: str, b: str) -> bool:
            return (a, b, "cross_provider") in locked_keys or (b, a, "cross_provider") in locked_keys

        for ba in boards_a:
            bid_a = ba["board_id"]
            sa = sets_a[bid_a]
            norm_name_a = _normalize_board_name_for_match(ba["name"])

            # 1) 规范化同名候选（无论 Jaccard 是否达标都保留，便于发现同名不同口径）
            for bb in (norm_b_index.get(norm_name_a, ()) if norm_name_a else ()):
                bid_b = bb["board_id"]
                if _is_locked(bid_a, bid_b):
                    continue
                sb = sets_b[bid_b]
                inter = len(sa & sb)
                union = len(sa | sb)
                jac = float(inter / union) if union else 0.0
                seen_pairs.add((bid_a, bid_b))
                if inter == 0:
                    rel = "disjoint"
                elif sa == sb:
                    rel = "exact"
                elif sa < sb:
                    rel = "subset"
                elif sb < sa:
                    rel = "superset"
                else:
                    rel = "equivalent"
                candidates.append({
                    "src_board_id": bid_a,
                    "dst_board_id": bid_b,
                    "mapping_scope": "cross_provider",
                    "relation": rel,
                    "verify_status": "auto_name_match",
                    "overlap_jaccard": round(jac, 4),
                    "note": f"同名候选: {ba['name']} ↔ {bb['name']} (Jaccard={jac:.2f})",
                    "updated_at": now_iso,
                })

            # 2) 非同名但高重合度候选
            if not sa:
                continue
            for bb in boards_b:
                bid_b = bb["board_id"]
                if (bid_a, bid_b) in seen_pairs or _is_locked(bid_a, bid_b):
                    continue
                sb = sets_b[bid_b]
                if not sb:
                    continue
                inter = len(sa & sb)
                if inter == 0:
                    continue
                jac = inter / (len(sa) + len(sb) - inter)
                if jac >= min_jaccard:
                    seen_pairs.add((bid_a, bid_b))
                    rel = "subset" if sa < sb else ("superset" if sb < sa else "equivalent")
                    candidates.append({
                        "src_board_id": bid_a,
                        "dst_board_id": bid_b,
                        "mapping_scope": "cross_provider",
                        "relation": rel,
                        "verify_status": "auto_overlap",
                        "overlap_jaccard": round(jac, 4),
                        "note": f"高重合候选: {ba['name']} ↔ {bb['name']} (Jaccard={jac:.2f})",
                        "updated_at": now_iso,
                    })

        if persist:
            merged = preserved_rows + candidates
            out_df = pl.DataFrame(merged, schema=ALIAS_MAP_SCHEMA) if merged else _empty_frame(ALIAS_MAP_SCHEMA)
            self.save_aliases(out_df)

        candidates.sort(key=lambda r: (-(r["overlap_jaccard"] or 0.0), r["src_board_id"], r["dst_board_id"]))
        return candidates

    def diff_providers(
        self,
        board_id_a: str,
        board_id_b: str,
        as_of_date: date | None = None,
    ) -> dict[str, Any]:
        """对比两个板块（通常跨源）的成分股差异。"""
        set_a = set(self.get_board_members(board_id_a, as_of_date))
        set_b = set(self.get_board_members(board_id_b, as_of_date))
        common = sorted(set_a & set_b)
        only_a = sorted(set_a - set_b)
        only_b = sorted(set_b - set_a)
        union = len(set_a | set_b)
        return {
            "board_id_a": board_id_a,
            "board_id_b": board_id_b,
            "count_a": len(set_a),
            "count_b": len(set_b),
            "common_count": len(common),
            "only_a_count": len(only_a),
            "only_b_count": len(only_b),
            "jaccard": round(len(common) / union, 4) if union else 0.0,
            "only_a": only_a,
            "only_b": only_b,
            "common": common,
        }
