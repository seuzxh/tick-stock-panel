"""多源板块-股票统一查询 API（``board_store`` 只读端点）。

支持按 ``provider`` 隔离查询:
  - ``GET /api/boards/providers``                 列出已落盘数据源与同步状态
  - ``GET /api/boards/aliases``                   查询跨源对齐/映射表（alias_map）
  - ``GET /api/boards/diff``                      对比两个板块的成分股差异
  - ``GET /api/boards/{provider}/catalog``        查询板块目录（支持 category/date/keyword）
  - ``GET /api/boards/{provider}/membership``     全量板块 → 成分股列表（支持 category/date）
  - ``GET /api/boards/{provider}/members``        概念 → 股票（传 board_id 或 raw_code，零正则）
  - ``GET /api/boards/{provider}/stocks/{symbol}``个股 → 概念（零正则）
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request

from app.services.board_store import (
    DEFAULT_BOARD_PROVIDER,
    BoardStore,
    BoardStoreError,
    make_board_id,
    parse_board_id,
    validate_provider,
)

router = APIRouter(prefix="/api/boards", tags=["boards"])


def _store(request: Request) -> BoardStore:
    data_dir = Path(request.app.state.repo.store.data_dir)
    return BoardStore(data_dir)


def _parse_date(raw: str | None) -> date | None:
    if raw is None or not raw.strip():
        return None
    try:
        return date.fromisoformat(raw.strip())
    except ValueError as exc:
        raise HTTPException(400, f"日期格式非法（期望 YYYY-MM-DD）: {raw!r}") from exc


@router.get("/providers")
def list_providers(request: Request) -> dict:
    store = _store(request)
    providers = store.list_providers()
    items = []
    for p in providers:
        items.append({
            "provider": p,
            "is_default": p == DEFAULT_BOARD_PROVIDER,
            "sync_state": store.get_sync_state(p),
            "dates": store.list_dates(p),
        })
    return {
        "default_provider": DEFAULT_BOARD_PROVIDER,
        "providers": items,
    }


@router.get("/aliases")
def list_aliases(
    request: Request,
    board_id: str | None = Query(None, description="按任一端 board_id 过滤"),
    mapping_scope: str | None = Query(None, description="cross_provider / internal_id / tag_to_index"),
    verify_status: str | None = Query(None, description="manual_verified / auto_name_match / auto_overlap / rejected"),
) -> dict:
    store = _store(request)
    rows = store.get_aliases(board_id=board_id, mapping_scope=mapping_scope, verify_status=verify_status)
    return {"total": len(rows), "rows": rows}


@router.get("/diff")
def diff_boards(
    request: Request,
    board_id_a: str = Query(..., min_length=1),
    board_id_b: str = Query(..., min_length=1),
    as_of: str | None = Query(None, alias="date"),
) -> dict:
    store = _store(request)
    snap_date = _parse_date(as_of)
    try:
        parse_board_id(board_id_a)
        parse_board_id(board_id_b)
        return store.diff_providers(board_id_a, board_id_b, as_of_date=snap_date)
    except BoardStoreError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/{provider}/catalog")
def get_catalog(
    request: Request,
    provider: str,
    category: str | None = Query("concept", description="分类过滤；传 all 返回全部"),
    as_of: str | None = Query(None, alias="date"),
    level: int | None = Query(None, ge=1, le=3, description="层级过滤（1/2/3，主要用于行业树）"),
    q: str | None = Query(None, description="按代码或名称子串过滤"),
    include_inactive: bool = Query(False),
) -> dict:
    store = _store(request)
    snap_date = _parse_date(as_of)
    cat_clean = (category or "").strip()
    cat_filter = None if (not cat_clean or cat_clean.lower() == "all") else cat_clean
    try:
        prov = validate_provider(provider)
        rows = store.list_boards(
            provider=prov,
            category=cat_filter,
            as_of_date=snap_date,
            level=level,
            include_inactive=include_inactive,
        )
    except BoardStoreError as exc:
        raise HTTPException(400, str(exc)) from exc

    if q and q.strip():
        needle = q.strip().lower()
        rows = [
            r for r in rows
            if needle in str(r.get("name") or "").lower() or needle in str(r.get("raw_code") or "").lower()
        ]
    return {
        "provider": prov,
        "category": category or "all",
        "date": snap_date.isoformat() if snap_date else "latest",
        "total": len(rows),
        "rows": rows,
    }


@router.get("/{provider}/membership")
def get_membership(
    request: Request,
    provider: str,
    category: str = Query("concept", description="分类过滤；传 all 返回全部"),
    as_of: str | None = Query(None, alias="date"),
    level: int | None = Query(None, ge=1, le=3, description="层级过滤（1/2/3，主要用于行业树）"),
) -> dict:
    store = _store(request)
    snap_date = _parse_date(as_of)
    cat_clean = (category or "").strip()
    cat_filter = None if (not cat_clean or cat_clean.lower() == "all") else cat_clean
    try:
        prov = validate_provider(provider)
        rows = store.list_boards(
            provider=prov,
            category=cat_filter,
            as_of_date=snap_date,
            level=level,
        )
        boards: list[dict] = []
        total_edges = 0
        for row in rows:
            bid = row["board_id"]
            symbols = store.get_board_members(bid, as_of_date=snap_date)
            if not symbols:
                continue
            boards.append({
                "board_id": bid,
                "raw_code": row.get("raw_code") or "",
                "name": row.get("name") or "",
                "source_block_id": row.get("source_block_id"),
                "level": row.get("level"),
                "parent_id": row.get("parent_id"),
                "member_count": len(symbols),
                "symbols": symbols,
            })
            total_edges += len(symbols)
    except BoardStoreError as exc:
        raise HTTPException(400, str(exc)) from exc

    return {
        "provider": prov,
        "category": cat_clean or "all",
        "date": snap_date.isoformat() if snap_date else "latest",
        "total_boards": len(boards),
        "total_edges": total_edges,
        "boards": boards,
    }


@router.get("/{provider}/members")
def get_members(
    request: Request,
    provider: str,
    board_id: str | None = Query(None, description="完整 board_id"),
    raw_code: str | None = Query(None, description="源原始板块代码（如 885728.TI / 993583）"),
    category: str = Query("concept"),
    as_of: str | None = Query(None, alias="date"),
) -> dict:
    store = _store(request)
    snap_date = _parse_date(as_of)
    try:
        prov = validate_provider(provider)
        if board_id:
            bid_prov, _, _ = parse_board_id(board_id)
            if bid_prov != prov:
                raise HTTPException(400, f"board_id 所属数据源 ({bid_prov}) 与路径 provider ({prov}) 不一致")
            target_id = board_id
        elif raw_code:
            target_id = make_board_id(prov, category, raw_code)
        else:
            raise HTTPException(400, "必须提供 board_id 或 raw_code")
        members = store.get_board_members(target_id, as_of_date=snap_date)
    except BoardStoreError as exc:
        raise HTTPException(400, str(exc)) from exc

    return {
        "provider": prov,
        "board_id": target_id,
        "date": snap_date.isoformat() if snap_date else "latest",
        "total": len(members),
        "symbols": members,
    }


@router.get("/{provider}/stocks/{symbol}")
def get_stock_boards(
    request: Request,
    provider: str,
    symbol: str,
    category: str | None = Query("concept", description="分类过滤；传 all 返回全部"),
    as_of: str | None = Query(None, alias="date"),
) -> dict:
    store = _store(request)
    snap_date = _parse_date(as_of)
    cat_clean = (category or "").strip()
    cat_filter = None if (not cat_clean or cat_clean.lower() == "all") else cat_clean
    try:
        prov = validate_provider(provider)
        boards = store.get_stock_boards(symbol, provider=prov, category=cat_filter, as_of_date=snap_date)
    except BoardStoreError as exc:
        raise HTTPException(400, str(exc)) from exc

    return {
        "provider": prov,
        "symbol": symbol.strip().upper(),
        "category": category or "all",
        "date": snap_date.isoformat() if snap_date else "latest",
        "total": len(boards),
        "boards": boards,
    }
