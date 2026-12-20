"""同花顺 iFinD 概念指数采集器（写入 ``data/board_store/`` 三表）。

设计决策:
  - 仅采集 ``.TI`` 同花顺概念指数，**不采集** ``ths_the_concept_stock`` 纯文本泛概念标签。
  - ``883*`` 宽基样本股概念标记为 ``category="index_sample"``，默认排除出题材概念轮动/主线。
  - ``885*`` / ``886*`` 等概念指数标记为 ``category="concept"``。
  - 主链路使用 ``data_pool(081001109008)`` 拉目录 + ``THS_BD`` 拉「股票 → 概念指数」，
    避开 ``data_pool(001042_XXXXXX, hist_date)`` 的历史未来信息泄露，且单日仅耗 ~12k cells。
  - 严格断言 ``len(codes) == len(names)`` 与 ``^\\d{6}\\.TI$``，异常或批次失败直接拒覆旧快照。
  - 提供 ``backfill_ifind_concepts`` 支持按交易日历幂等回补最近 60 个交易日。
"""
from __future__ import annotations

import logging
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import polars as pl

from app.market_time import cn_now, cn_today
from app.services.board_store import (
    CATALOG_SCHEMA,
    MEMBERSHIP_SCHEMA,
    BoardStore,
    make_board_id,
)
from app.services.ext_data import build_code_lookup, normalize_symbol
from app.services.ifind_client import IfindApiError, IfindClient

logger = logging.getLogger(__name__)

IFIND_PROVIDER = "ifind"
CONCEPT_CATALOG_REPORT = "p03291"
CONCEPT_CATALOG_BLOCK = "081001109008"
ALL_A_UNIVERSE_BLOCK = "001005010"
CATALOG_OUTPUT_PARA = "p03291_f001,p03291_f002,p03291_f003,p03291_f004"

IND_CONCEPT_CODES = "ths_the_ths_concept_index_code_stock"
IND_CONCEPT_NAMES = "ths_the_ths_concept_index_stock"
ORIGIN_API_THS_BD = "ths_bd_concept_index"

DEFAULT_BATCH_SIZE = 200
DEFAULT_BACKFILL_DAYS = 60

_TI_CODE_RE = re.compile(r"^\d{6}\.TI$")
_INDEX_SAMPLE_PREFIXES = ("883",)


class IfindCollectorError(RuntimeError):
    """iFinD 概念采集或一致性校验失败。"""


def classify_ifind_concept_code(raw_code: str) -> str:
    """区分 ``883*`` 宽基样本股概念与常规题材概念指数。"""
    code = str(raw_code or "").strip().upper()
    if code.startswith(_INDEX_SAMPLE_PREFIXES):
        return "index_sample"
    return "concept"


def _extract_data_pool_table(payload: dict[str, Any]) -> dict[str, list[Any]]:
    tables = payload.get("tables")
    if not isinstance(tables, list) or not tables:
        return {}
    first = tables[0]
    if not isinstance(first, dict):
        return {}
    tbl = first.get("table")
    return tbl if isinstance(tbl, dict) else {}


def _extract_data_vol(payload: dict[str, Any]) -> int:
    val = payload.get("dataVol")
    return int(val) if isinstance(val, (int, float)) and not isinstance(val, bool) else 0


def fetch_ifind_concept_catalog(
    client: IfindClient,
    as_of_date: date,
    *,
    observed_at: str | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """拉取指定交易日的同花顺 A 股概念指数目录（``.TI``）。"""
    obs = observed_at or cn_now().replace(microsecond=0).isoformat()
    payload = client.data_pool(
        reportname=CONCEPT_CATALOG_REPORT,
        date_str=as_of_date.strftime("%Y%m%d"),
        blockname=CONCEPT_CATALOG_BLOCK,
        outputpara=CATALOG_OUTPUT_PARA,
    )
    tbl = _extract_data_pool_table(payload)
    codes = tbl.get("p03291_f002") or []
    names = tbl.get("p03291_f003") or []
    display_names = tbl.get("p03291_f004") or [None] * len(codes)

    if not codes:
        raise IfindCollectorError(f"iFinD 概念目录 ({as_of_date}) 返回为空")
    if len(codes) != len(names):
        raise IfindCollectorError(f"iFinD 概念目录字段长度不一致: codes={len(codes)}, names={len(names)}")

    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, (raw_code, raw_name) in enumerate(zip(codes, names, strict=True)):
        code = str(raw_code or "").strip().upper()
        name = str(raw_name or "").strip()
        if not _TI_CODE_RE.match(code):
            raise IfindCollectorError(f"iFinD 概念目录含非法代码: {raw_code!r}")
        if code in seen:
            continue
        seen.add(code)
        cat = classify_ifind_concept_code(code)
        if not code.startswith(("883", "885", "886")):
            logger.warning("iFinD 概念目录出现非常规前缀代码: %s (%s)，按 concept 归类", code, name)
        disp = display_names[idx] if idx < len(display_names) else None
        rows.append({
            "board_id": make_board_id(IFIND_PROVIDER, cat, code),
            "provider": IFIND_PROVIDER,
            "category": cat,
            "raw_code": code,
            "name": name or code,
            "display_name": str(disp).strip() if disp not in (None, "") else None,
            "parent_id": None,
            "member_count": 0,
            "is_active": True,
            "as_of_date": as_of_date,
            "observed_at": obs,
        })
    return rows, _extract_data_vol(payload)


def load_stock_universe(
    data_dir: Path,
    *,
    client: IfindClient | None = None,
    as_of_date: date | None = None,
    universe_mode: str = "local",
) -> tuple[dict[str, str], int]:
    """获取 A 股股票池 ``{standard_symbol: stock_name}`` 与消耗的 ``data_vol``。"""
    mode = str(universe_mode or "local").strip().lower()
    if mode == "local":
        path = data_dir / "instruments" / "instruments.parquet"
        if not path.is_file():
            raise IfindCollectorError(f"本地股票目录不存在: {path}")
        df = pl.read_parquet(path, glob=False)
        for kind in ("asset_type", "type"):
            if kind in df.columns:
                df = df.filter(pl.col(kind) == "stock")
        if df.is_empty() or "symbol" not in df.columns:
            raise IfindCollectorError(f"本地股票目录为空或缺少 symbol 列: {path}")
        lookup = build_code_lookup(data_dir)
        syms = normalize_symbol(df["symbol"].cast(pl.Utf8), lookup).to_list()
        name_col = "name" if "name" in df.columns else None
        names = df[name_col].cast(pl.Utf8).fill_null("").to_list() if name_col else [""] * len(syms)
        universe: dict[str, str] = {}
        for sym, nm in zip(syms, names, strict=True):
            s = str(sym or "").strip().upper()
            if s and s not in universe:
                universe[s] = str(nm or "").strip()
        if not universe:
            raise IfindCollectorError("本地股票池解析为空")
        return universe, 0

    if mode == "ifind":
        if client is None or as_of_date is None:
            raise IfindCollectorError("universe_mode='ifind' 必须提供 client 与 as_of_date")
        payload = client.data_pool(
            reportname=CONCEPT_CATALOG_REPORT,
            date_str=as_of_date.strftime("%Y%m%d"),
            blockname=ALL_A_UNIVERSE_BLOCK,
            outputpara=CATALOG_OUTPUT_PARA,
        )
        tbl = _extract_data_pool_table(payload)
        raw_codes = tbl.get("p03291_f002") or []
        raw_names = tbl.get("p03291_f003") or [""] * len(raw_codes)
        if not raw_codes:
            raise IfindCollectorError(f"iFinD 全部 A 股股票池 ({as_of_date}) 返回为空")
        if len(raw_codes) != len(raw_names):
            raise IfindCollectorError(
                f"iFinD 全部 A 股股票池字段长度不一致: codes={len(raw_codes)}, names={len(raw_names)}"
            )
        clean_pairs = [
            (str(c).strip(), "" if n is None else str(n).strip())
            for c, n in zip(raw_codes, raw_names, strict=True)
            if c is not None and str(c).strip()
        ]
        if not clean_pairs:
            raise IfindCollectorError(f"iFinD 全部 A 股股票池 ({as_of_date}) 过滤空值后为空")
        lookup = build_code_lookup(data_dir)
        syms = normalize_symbol(
            pl.Series("symbol", [c for c, _ in clean_pairs], dtype=pl.Utf8), lookup
        ).to_list()
        universe = {}
        for sym, (_, nm) in zip(syms, clean_pairs, strict=True):
            s = str(sym or "").strip().upper()
            if s and s not in universe:
                universe[s] = nm
        return universe, _extract_data_vol(payload)

    raise IfindCollectorError(f"不支持的 universe_mode: {universe_mode!r}")


def _split_csv_cell(value: Any) -> list[str]:
    if value is None:
        return []
    text = str(value).strip()
    if not text or text.lower() in {"none", "null", "nan"}:
        return []
    return [part.strip() for part in text.split(",") if part.strip()]


def _first_str_value(cell: Any) -> str:
    if isinstance(cell, list):
        return "" if not cell or cell[0] is None else str(cell[0])
    return "" if cell is None else str(cell)


def _parse_ths_bd_batch(
    payload: dict[str, Any],
    *,
    catalog_by_code: dict[str, dict[str, Any]],
    stock_names: dict[str, str],
    as_of_date: date,
    observed_at: str,
    is_pit: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """解析单批 ``THS_BD`` 响应，返回 ``(membership_rows, extra_catalog_rows, errors)``。"""
    tables = payload.get("tables")
    if not isinstance(tables, list):
        return [], [], ["THS_BD 响应缺少 tables 数组"]

    mem_rows: list[dict[str, Any]] = []
    extra_catalog: list[dict[str, Any]] = []
    errors: list[str] = []

    for entry in tables:
        if not isinstance(entry, dict):
            continue
        symbol = str(entry.get("thscode") or "").strip().upper()
        tbl = entry.get("table")
        if not symbol or not isinstance(tbl, dict):
            continue

        codes_raw = _first_str_value(tbl.get(IND_CONCEPT_CODES))
        names_raw = _first_str_value(tbl.get(IND_CONCEPT_NAMES))
        code_list = _split_csv_cell(codes_raw)
        name_list = _split_csv_cell(names_raw)

        if len(code_list) != len(name_list):
            errors.append(
                f"{symbol}: 概念代码与名称数量不一致 (codes={len(code_list)}, names={len(name_list)})"
            )
            continue

        for raw_code, raw_name in zip(code_list, name_list, strict=True):
            code = raw_code.upper()
            if not _TI_CODE_RE.match(code):
                errors.append(f"{symbol}: 非法概念指数代码 {raw_code!r}")
                continue
            meta = catalog_by_code.get(code)
            if meta is None:
                cat = classify_ifind_concept_code(code)
                meta = {
                    "board_id": make_board_id(IFIND_PROVIDER, cat, code),
                    "provider": IFIND_PROVIDER,
                    "category": cat,
                    "raw_code": code,
                    "name": raw_name or code,
                    "display_name": raw_name or None,
                    "parent_id": None,
                    "member_count": 0,
                    "is_active": True,
                    "as_of_date": as_of_date,
                    "observed_at": observed_at,
                }
                catalog_by_code[code] = meta
                extra_catalog.append(meta)
                logger.warning("THS_BD 返回目录外概念指数 %s (%s)，已补充目录占位", code, raw_name)

            mem_rows.append({
                "board_id": meta["board_id"],
                "provider": IFIND_PROVIDER,
                "category": meta["category"],
                "symbol": symbol,
                "stock_name": stock_names.get(symbol) or None,
                "board_name": meta["name"],
                "origin_api": ORIGIN_API_THS_BD,
                "as_of_date": as_of_date,
                "observed_at": observed_at,
                "is_pit": is_pit,
            })

    return mem_rows, extra_catalog, errors


def collect_ifind_concept_snapshot(
    client: IfindClient,
    data_dir: Path | str,
    as_of_date: date | None = None,
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
    universe_mode: str = "local",
    write_date_partition: bool = True,
    update_latest: bool = True,
    min_catalog_count: int = 1,
    enforce_regression_guard: bool = True,
    is_pit: bool = True,
) -> dict[str, Any]:
    """采集单个交易日的 iFinD 同花顺概念指数目录与成分并原子发布至 ``board_store``。"""
    if batch_size < 1 or batch_size > 1000:
        raise ValueError("batch_size 必须在 1..1000 之间")

    root_dir = Path(data_dir)
    target_date = as_of_date or cn_today()
    obs = cn_now().replace(microsecond=0).isoformat()
    date_iso = target_date.isoformat()

    total_data_vol = 0
    catalog_rows, cat_vol = fetch_ifind_concept_catalog(client, target_date, observed_at=obs)
    total_data_vol += cat_vol
    catalog_by_code = {r["raw_code"]: r for r in catalog_rows}

    stock_names, uni_vol = load_stock_universe(
        root_dir,
        client=client,
        as_of_date=target_date,
        universe_mode=universe_mode,
    )
    total_data_vol += uni_vol

    symbols = sorted(stock_names.keys())
    all_mem_rows: list[dict[str, Any]] = []
    all_errors: list[str] = []
    indipara = [
        {"indicator": IND_CONCEPT_CODES, "indiparams": [date_iso]},
        {"indicator": IND_CONCEPT_NAMES, "indiparams": [date_iso]},
    ]

    for start in range(0, len(symbols), batch_size):
        batch = symbols[start : start + batch_size]
        try:
            payload = client.basic_data_service(batch, indipara)
        except IfindApiError as exc:
            raise IfindCollectorError(
                f"iFinD THS_BD 批次 {start // batch_size + 1} ({len(batch)} 只) 失败，保留旧快照: {exc}"
            ) from exc
        total_data_vol += _extract_data_vol(payload)
        if not payload.get("tables"):
            raise IfindCollectorError(
                f"iFinD THS_BD 批次 {start // batch_size + 1} ({len(batch)} 只) 返回空 tables，保留旧快照"
            )
        mem_rows, extra_cat, errs = _parse_ths_bd_batch(
            payload,
            catalog_by_code=catalog_by_code,
            stock_names=stock_names,
            as_of_date=target_date,
            observed_at=obs,
            is_pit=is_pit,
        )
        if errs:
            all_errors.extend(errs)
        all_mem_rows.extend(mem_rows)
        if extra_cat:
            catalog_rows.extend(extra_cat)

    if all_errors:
        sample = "; ".join(all_errors[:3])
        raise IfindCollectorError(
            f"iFinD 概念映射校验失败 ({len(all_errors)} 处异常)，拒绝覆盖旧快照: {sample}"
        )

    if not all_mem_rows:
        raise IfindCollectorError(f"iFinD 概念成分 ({date_iso}) 解析为 0 行，拒绝覆盖旧快照")

    cat_df = pl.DataFrame(catalog_rows, schema=CATALOG_SCHEMA)
    mem_df = pl.DataFrame(all_mem_rows, schema=MEMBERSHIP_SCHEMA)

    store = BoardStore(root_dir)
    return store.publish_provider_snapshot(
        IFIND_PROVIDER,
        cat_df,
        mem_df,
        target_date,
        write_date_partition=write_date_partition,
        update_latest=update_latest,
        min_catalog_count=min_catalog_count,
        enforce_regression_guard=enforce_regression_guard,
        extra_meta={
            "origin_api": ORIGIN_API_THS_BD,
            "universe_mode": universe_mode,
            "universe_size": len(symbols),
            "data_vol": total_data_vol,
        },
    )


def resolve_backfill_trade_dates(
    client: IfindClient,
    *,
    trading_days: int = DEFAULT_BACKFILL_DAYS,
    end_date: date | None = None,
) -> list[date]:
    """通过 ``get_trade_dates`` 解析最近 ``trading_days`` 个 A 股交易日（升序）。"""
    if trading_days < 1:
        raise ValueError("trading_days 必须 >= 1")
    end = end_date or cn_today()
    lookback_cal = int(trading_days * 1.8) + 30
    start = end - timedelta(days=lookback_cal)
    dates = [d for d in client.get_trade_dates(start, end) if d <= end]
    if len(dates) < trading_days:
        start = end - timedelta(days=lookback_cal * 2)
        dates = [d for d in client.get_trade_dates(start, end) if d <= end]
    return dates[-trading_days:]


def backfill_ifind_concepts(
    client: IfindClient,
    data_dir: Path | str,
    *,
    trading_days: int = DEFAULT_BACKFILL_DAYS,
    end_date: date | None = None,
    dates: list[date] | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
    universe_mode: str = "ifind",
    skip_existing: bool = True,
    min_catalog_count: int = 1,
) -> dict[str, Any]:
    """用 ``THS_BD`` 按交易日历幂等回补 iFinD 同花顺概念指数快照（默认 60 个交易日）。"""
    root_dir = Path(data_dir)
    store = BoardStore(root_dir)
    target_dates = sorted(set(dates)) if dates is not None else resolve_backfill_trade_dates(
        client, trading_days=trading_days, end_date=end_date
    )
    if not target_dates:
        raise IfindCollectorError("未获取到任何可回补的交易日")

    existing = set(store.list_dates(IFIND_PROVIDER))
    latest_target = target_dates[-1]
    prev_state = store.get_sync_state(IFIND_PROVIDER)
    prev_latest_str = str(prev_state.get("as_of_date") or "") if prev_state else ""

    completed: list[str] = []
    skipped: list[str] = []
    failed: list[dict[str, str]] = []
    total_data_vol = 0

    for d in target_dates:
        d_iso = d.isoformat()
        # 仅当当前日期是目标窗口最新交易日且不早于已有 latest 时，才更新 latest 指针
        should_update_latest = (d == latest_target) and (not prev_latest_str or d_iso >= prev_latest_str)
        # 若 latest 缺失，允许目标窗口最新日重新执行以修复 latest 与 sync_state.json
        if skip_existing and d_iso in existing and not (should_update_latest and not store.has_latest(IFIND_PROVIDER)):
            skipped.append(d_iso)
            continue
        try:
            state = collect_ifind_concept_snapshot(
                client,
                root_dir,
                d,
                batch_size=batch_size,
                universe_mode=universe_mode,
                write_date_partition=True,
                update_latest=should_update_latest,
                min_catalog_count=min_catalog_count,
                # 历史回补早于当前快照时股票数天然更少，不应用 latest 回归门禁误拦
                enforce_regression_guard=should_update_latest,
                is_pit=True,
            )
            completed.append(d_iso)
            total_data_vol += int(state.get("data_vol") or 0)
        except Exception as exc:  # noqa: BLE001 — 单日失败记录并继续，不影响已完成分区
            logger.exception("iFinD 概念回补日期 %s 失败", d_iso)
            failed.append({"date": d_iso, "error": str(exc)})

    return {
        "provider": IFIND_PROVIDER,
        "requested_days": len(target_dates),
        "first_date": target_dates[0].isoformat(),
        "last_date": target_dates[-1].isoformat(),
        "completed_dates": completed,
        "skipped_dates": skipped,
        "failed_dates": failed,
        "total_data_vol": total_data_vol,
    }
