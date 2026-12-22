"""同花顺 iFinD 概念指数采集器（写入 ``data/board_store/`` 三表）。

设计决策:
  - 仅采集 ``.TI`` 同花顺概念指数，**不采集** ``ths_the_concept_stock`` 纯文本泛概念标签。
  - **禁止单纯按代码前缀（如 ``883*`` / ``700*``）猜测分类**，统一依据官方 ``081001109*`` 目录节点
    并写入 ``board_catalog.source_block_id``。
  - 位于 ``081001109008``（A 股概念）但本质为宽基样本股的 5 个指数通过显式白名单
    ``INDEX_SAMPLE_WHITELIST`` 标为 ``category="index_sample"``，默认排除出题材轮动/主线。
  - ``THS_BD`` 返回的目录外 ``.TI`` 代码（例如 ``883436.TI 周期``、``883443.TI 同花顺算力主题精选``）
    会查询官方辅助目录节点（如 ``081001109004`` 特色指数 → ``category="featured"``）精确归类。
  - 主链路使用 ``data_pool(081001109008)`` 拉目录 + ``THS_BD`` 拉「股票 → 概念指数」，
    避开 ``data_pool(001042_XXXXXX, hist_date)`` 的历史未来信息泄露，且单日仅耗 ~12k–35k cells。
  - 严格断言 ``len(codes) == len(names)`` 与 ``^\\d{6}\\.TI$``，异常或批次失败直接拒覆旧快照。
  - 提供 ``backfill_ifind_concepts`` 支持按交易日历幂等回补最近 60 个交易日。
"""
from __future__ import annotations

import logging
import re
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import polars as pl

from app.market_time import cn_now, cn_today
from app.plugins.ifind.client import IFindClient, IFindError
from app.services.board_store import (
    CATALOG_SCHEMA,
    MEMBERSHIP_SCHEMA,
    BoardStore,
    make_board_id,
)
from app.services.ext_data import build_code_lookup, normalize_symbol

logger = logging.getLogger(__name__)

_MIN_INTERVAL_S = 0.12  # 安全低于试用版单函数 10 QPS
_MAX_RETRIES = 3


def _request_with_retry(
    client: IFindClient,
    endpoint: str,
    body: dict[str, Any],
    *,
    min_interval_s: float = _MIN_INTERVAL_S,
    max_retries: int = _MAX_RETRIES,
) -> dict[str, Any]:
    """调用官方 ``IFindClient.request``，叠加轻微节流与瞬时 429/5xx/网络退避。"""
    for attempt in range(max_retries + 1):
        if min_interval_s > 0 and attempt == 0:
            time.sleep(min_interval_s)
        try:
            return client.request(endpoint, body)
        except IFindError as exc:
            retryable = exc.kind in {"timeout", "network"} or (
                exc.kind == "http" and exc.status_code is not None and (exc.status_code == 429 or exc.status_code >= 500)
            )
            if not retryable or attempt >= max_retries:
                raise
            wait = min(10.0, 1.0 * (2 ** attempt))
            time.sleep(wait)
    raise AssertionError("unreachable")


def _data_pool(
    client: IFindClient,
    *,
    reportname: str,
    date_str: str,
    blockname: str,
    outputpara: str,
    iv_type: str = "allcontract",
) -> dict[str, Any]:
    return _request_with_retry(
        client,
        "data_pool",
        {
            "reportname": reportname,
            "functionpara": {
                "date": date_str,
                "blockname": blockname,
                "iv_type": iv_type,
            },
            "outputpara": outputpara,
        },
    )


def _basic_data_service(
    client: IFindClient,
    codes: list[str],
    indipara: list[dict[str, Any]],
) -> dict[str, Any]:
    return _request_with_retry(
        client,
        "basic_data_service",
        {
            "codes": ",".join(codes),
            "indipara": indipara,
        },
    )


def _get_trade_dates(
    client: IFindClient,
    start_date: date,
    end_date: date,
    *,
    marketcode: str = "212001",
) -> list[date]:
    body = _request_with_retry(
        client,
        "get_trade_dates",
        {
            "marketcode": marketcode,
            "startdate": start_date.isoformat(),
            "enddate": end_date.isoformat(),
            "functionpara": {
                "mode": "1",
                "dateType": "0",
                "period": "D",
                "dateFormat": "0",
            },
        },
    )
    tables = body.get("tables")
    raw_dates: list[str] = []
    if isinstance(tables, dict) and isinstance(tables.get("time"), list):
        raw_dates = [str(x) for x in tables["time"]]
    elif isinstance(body.get("dates"), list):
        raw_dates = [str(x) for x in body["dates"]]
    elif isinstance(tables, list) and tables and isinstance(tables[0], dict):
        tbl = tables[0].get("table")
        if isinstance(tbl, dict):
            for key in ("time", "dates"):
                if isinstance(tbl.get(key), list):
                    raw_dates = [str(x) for x in tbl[key]]
                    break
    out: list[date] = []
    for item in raw_dates:
        text = item.strip()[:10].replace("/", "-")
        if len(text) == 8 and text.isdigit():
            text = f"{text[:4]}-{text[4:6]}-{text[6:8]}"
        try:
            out.append(date.fromisoformat(text))
        except ValueError:
            continue
    return sorted(set(out))

IFIND_PROVIDER = "ifind"
CONCEPT_CATALOG_REPORT = "p03291"
CONCEPT_CATALOG_BLOCK = "081001109008"
INDUSTRY_L2_CATALOG_BLOCK = "081001109001001"
INDUSTRY_L3_CATALOG_BLOCK = "081001109001002"
INDUSTRY_L1_SOURCE_BLOCK = "ths_industry_lt1"
ALL_A_UNIVERSE_BLOCK = "001005010"
CATALOG_OUTPUT_PARA = "p03291_f001,p03291_f002,p03291_f003,p03291_f004"

IND_CONCEPT_CODES = "ths_the_ths_concept_index_code_stock"
IND_CONCEPT_NAMES = "ths_the_ths_concept_index_stock"
ORIGIN_API_THS_BD = "ths_bd_concept_index"

IND_INDUSTRY_NAMES = "ths_the_ths_industry_stock"
IND_INDUSTRY_CODES = "ths_royalflush_industry_index_code_stock"
ORIGIN_API_THS_BD_INDUSTRY = "ths_bd_industry_tree"

CONCEPT_REPLACE_CATEGORIES: frozenset[str] = frozenset({"concept", "featured", "index_sample"})
INDUSTRY_REPLACE_CATEGORIES: frozenset[str] = frozenset({"industry"})

DEFAULT_BATCH_SIZE = 200
DEFAULT_BACKFILL_DAYS = 60

_TI_CODE_RE = re.compile(r"^\d{6}\.TI$")
_BARE_TI_DIGITS_RE = re.compile(r"^\d{6}$")


def _normalize_ti_code(raw_code: Any) -> str:
    """将 ``ths_royalflush_industry_index_code_stock`` 等返回的裸 6 位数字归一化为 ``XXXXXX.TI``。"""
    code = str(raw_code or "").strip().upper()
    if not code:
        return ""
    if _BARE_TI_DIGITS_RE.match(code):
        return f"{code}.TI"
    return code

# 官方同花顺指数分类树节点（实测 data_pool p03291 可直接拉取，替代不可靠的代码前缀规则）
IFIND_TAXONOMY_BLOCKS: tuple[tuple[str, str], ...] = (
    ("081001109008", "concept"),   # 同花顺 A 股概念指数（主目录）
    ("081001109004", "featured"),  # 同花顺特色指数（含 883436.TI 周期、883443.TI 同花顺算力主题精选）
    ("081001109001", "industry"),  # 同花顺行业指数
    ("081001109003", "region"),    # 同花顺地域指数
    ("081001109006", "theme"),     # 同花顺主题指数
    ("081001109007", "style"),     # 同花顺风格指数
)

# 除主目录 081001109008 外用于识别 THS_BD 目录外代码真实归属的辅助官方节点
IFIND_AUX_TAXONOMY_BLOCKS: tuple[tuple[str, str], ...] = tuple(
    pair for pair in IFIND_TAXONOMY_BLOCKS if pair[0] != CONCEPT_CATALOG_BLOCK
)

# 显式白名单: 位于 081001109008（A 股概念）但本质为宽基成分样本股的指数
INDEX_SAMPLE_WHITELIST: frozenset[str] = frozenset({
    "883300.TI",  # 沪深300样本股
    "883301.TI",  # 上证50样本股
    "883302.TI",  # 上证180成份股
    "883303.TI",  # 上证380成份股
    "883304.TI",  # 中证500成份股
})


class IfindCollectorError(RuntimeError):
    """iFinD 概念采集或一致性校验失败。"""


def classify_ifind_code(
    raw_code: str,
    *,
    taxonomy_index: dict[str, tuple[str, str]] | None = None,
    in_concept_catalog: bool = False,
) -> tuple[str, str | None]:
    """依据 iFinD 官方目录节点判定 ``(category, source_block_id)``。

    - 若代码在 ``081001109008``（A 股概念目录）内：
      - 命中 ``INDEX_SAMPLE_WHITELIST`` → ``("index_sample", "081001109008")``
      - 其余 → ``("concept", "081001109008")``
    - 否则查询官方辅助节点映射 ``taxonomy_index``（``081001109004/001/003/006/007``）。
    - 均未命中（如已下线或切换中的历史指数）返回 ``("concept", None)``，保留可审计空 ``source_block_id``。
    """
    code = str(raw_code or "").strip().upper()
    if in_concept_catalog:
        cat = "index_sample" if code in INDEX_SAMPLE_WHITELIST else "concept"
        return cat, CONCEPT_CATALOG_BLOCK
    if taxonomy_index and code in taxonomy_index:
        return taxonomy_index[code]
    if code in INDEX_SAMPLE_WHITELIST:
        return "index_sample", CONCEPT_CATALOG_BLOCK
    return "concept", None


def fetch_ifind_taxonomy_index(
    client: IFindClient,
    as_of_date: date,
    *,
    blocks: tuple[tuple[str, str], ...] = IFIND_AUX_TAXONOMY_BLOCKS,
) -> tuple[dict[str, tuple[str, str]], int]:
    """拉取官方辅助指数节点，返回 ``({raw_code: (category, source_block_id)}, data_vol)``。"""
    mapping: dict[str, tuple[str, str]] = {}
    total_vol = 0
    date_str = as_of_date.strftime("%Y%m%d")
    for block_id, category in blocks:
        try:
            payload = _data_pool(
                client,
                reportname=CONCEPT_CATALOG_REPORT,
                date_str=date_str,
                blockname=block_id,
                outputpara="p03291_f002",
            )
        except IFindError as exc:
            logger.warning("拉取 iFinD 官方分类节点 %s (%s) 失败，跳过: %s", block_id, category, exc)
            continue
        total_vol += _extract_data_vol(payload)
        tbl = _extract_data_pool_table(payload)
        for raw_code in tbl.get("p03291_f002") or []:
            code = str(raw_code or "").strip().upper()
            if code and code not in mapping:
                mapping[code] = (category, block_id)
    return mapping, total_vol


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
    client: IFindClient,
    as_of_date: date,
    *,
    observed_at: str | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """拉取指定交易日的同花顺 A 股概念指数目录（``.TI``）。"""
    obs = observed_at or cn_now().replace(microsecond=0).isoformat()
    payload = _data_pool(
        client,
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
        cat, source_block_id = classify_ifind_code(code, in_concept_catalog=True)
        disp = display_names[idx] if idx < len(display_names) else None
        rows.append({
            "board_id": make_board_id(IFIND_PROVIDER, cat, code),
            "provider": IFIND_PROVIDER,
            "category": cat,
            "raw_code": code,
            "name": name or code,
            "display_name": str(disp).strip() if disp not in (None, "") else None,
            "parent_id": None,
            "source_block_id": source_block_id,
            "member_count": 0,
            "is_active": True,
            "as_of_date": as_of_date,
            "observed_at": obs,
        })
    return rows, _extract_data_vol(payload)


def load_stock_universe(
    data_dir: Path,
    *,
    client: IFindClient | None = None,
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
        payload = _data_pool(
            client,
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
    taxonomy_index: dict[str, tuple[str, str]] | None = None,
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
                cat, source_block_id = classify_ifind_code(
                    code, taxonomy_index=taxonomy_index, in_concept_catalog=False
                )
                meta = {
                    "board_id": make_board_id(IFIND_PROVIDER, cat, code),
                    "provider": IFIND_PROVIDER,
                    "category": cat,
                    "raw_code": code,
                    "name": raw_name or code,
                    "display_name": raw_name or None,
                    "parent_id": None,
                    "source_block_id": source_block_id,
                    "member_count": 0,
                    "is_active": True,
                    "as_of_date": as_of_date,
                    "observed_at": observed_at,
                }
                catalog_by_code[code] = meta
                extra_catalog.append(meta)
                if source_block_id:
                    logger.info(
                        "THS_BD 返回目录外指数 %s (%s)，按官方节点 %s 归类为 %s",
                        code, raw_name, source_block_id, cat,
                    )
                else:
                    logger.warning(
                        "THS_BD 返回未命中任何官方节点的指数 %s (%s)，暂归为 %s (source_block_id=null)",
                        code, raw_name, cat,
                    )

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
    client: IFindClient,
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

    taxonomy_index: dict[str, tuple[str, str]] | None = None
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
            payload = _basic_data_service(client, batch, indipara)
        except IFindError as exc:
            raise IfindCollectorError(
                f"iFinD THS_BD 批次 {start // batch_size + 1} ({len(batch)} 只) 失败，保留旧快照: {exc}"
            ) from exc
        total_data_vol += _extract_data_vol(payload)
        if not payload.get("tables"):
            raise IfindCollectorError(
                f"iFinD THS_BD 批次 {start // batch_size + 1} ({len(batch)} 只) 返回空 tables，保留旧快照"
            )
        # 仅当本批实际出现目录外 .TI 代码时才按需拉取官方辅助节点，节省常规调用配额
        raw_tables = payload.get("tables")
        if taxonomy_index is None and isinstance(raw_tables, list):
            has_unknown = False
            for entry in raw_tables:
                if not isinstance(entry, dict) or not isinstance(entry.get("table"), dict):
                    continue
                for raw_c in _split_csv_cell(_first_str_value(entry["table"].get(IND_CONCEPT_CODES))):
                    c_up = raw_c.upper()
                    if _TI_CODE_RE.match(c_up) and c_up not in catalog_by_code:
                        has_unknown = True
                        break
                if has_unknown:
                    break
            if has_unknown:
                taxonomy_index, tax_vol = fetch_ifind_taxonomy_index(client, target_date)
                total_data_vol += tax_vol

        mem_rows, extra_cat, errs = _parse_ths_bd_batch(
            payload,
            catalog_by_code=catalog_by_code,
            stock_names=stock_names,
            as_of_date=target_date,
            observed_at=obs,
            is_pit=is_pit,
            taxonomy_index=taxonomy_index,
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
        replace_categories=CONCEPT_REPLACE_CATEGORIES,
        min_catalog_count=min_catalog_count,
        enforce_regression_guard=enforce_regression_guard,
        extra_meta={
            "origin_api": ORIGIN_API_THS_BD,
            "universe_mode": universe_mode,
            "universe_size": len(symbols),
            "data_vol": total_data_vol,
        },
    )


def fetch_ifind_industry_catalog(
    client: IFindClient,
    as_of_date: date,
    *,
    observed_at: str | None = None,
) -> tuple[dict[str, dict[str, Any]], int]:
    """拉取指定交易日的同花顺 A 股二级（``081001109001001``）与三级（``081001109001002``）行业指数目录。

    返回 ``({raw_code_with_TI: catalog_row}, data_vol)``。一级行业无 ``.TI`` 代码，
    将在 ``THS_BD(LT=1)`` 采集阶段按 ``L1:<name>`` 动态建节点并挂载二级/三级 ``parent_id``。
    """
    obs = observed_at or cn_now().replace(microsecond=0).isoformat()
    date_str = as_of_date.strftime("%Y%m%d")
    catalog_by_code: dict[str, dict[str, Any]] = {}
    total_vol = 0

    for block_id, level in (
        (INDUSTRY_L2_CATALOG_BLOCK, 2),
        (INDUSTRY_L3_CATALOG_BLOCK, 3),
    ):
        payload = _data_pool(
            client,
            reportname=CONCEPT_CATALOG_REPORT,
            date_str=date_str,
            blockname=block_id,
            outputpara=CATALOG_OUTPUT_PARA,
        )
        total_vol += _extract_data_vol(payload)
        tbl = _extract_data_pool_table(payload)
        codes = tbl.get("p03291_f002") or []
        names = tbl.get("p03291_f003") or []
        display_names = tbl.get("p03291_f004") or [None] * len(codes)

        if not codes:
            raise IfindCollectorError(f"iFinD L{level} 行业目录 ({block_id}, {as_of_date}) 返回为空")
        if len(codes) != len(names):
            raise IfindCollectorError(
                f"iFinD L{level} 行业目录字段长度不一致: codes={len(codes)}, names={len(names)}"
            )

        for idx, (raw_code, raw_name) in enumerate(zip(codes, names, strict=True)):
            code = _normalize_ti_code(raw_code)
            name = str(raw_name or "").strip()
            if not _TI_CODE_RE.match(code):
                raise IfindCollectorError(f"iFinD L{level} 行业目录含非法代码: {raw_code!r}")
            if code in catalog_by_code:
                continue
            disp = display_names[idx] if idx < len(display_names) else None
            catalog_by_code[code] = {
                "board_id": make_board_id(IFIND_PROVIDER, "industry", code),
                "provider": IFIND_PROVIDER,
                "category": "industry",
                "raw_code": code,
                "name": name or code,
                "display_name": str(disp).strip() if disp not in (None, "") else (name or None),
                "parent_id": None,
                "level": level,
                "source_block_id": block_id,
                "member_count": 0,
                "is_active": True,
                "as_of_date": as_of_date,
                "observed_at": obs,
            }
    return catalog_by_code, total_vol


def _clean_single_str(value: Any) -> str:
    text = _first_str_value(value).strip()
    if not text or text.lower() in {"none", "null", "nan"}:
        return ""
    return text


def _extract_bd_rows(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    tables = payload.get("tables")
    if not isinstance(tables, list):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for entry in tables:
        if not isinstance(entry, dict):
            continue
        sym = str(entry.get("thscode") or "").strip().upper()
        tbl = entry.get("table")
        if sym and isinstance(tbl, dict):
            out[sym] = tbl
    return out


def collect_ifind_industry_snapshot(
    client: IFindClient,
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
    """采集单个交易日的 iFinD 1/2/3 级行业树与成分并原子发布至 ``board_store``。

    - 参数顺序严格使用 ``[LT, D]``（层级在前，日期在后）。
    - 分开请求 LT=1 / LT=2 / LT=3，避免同一响应内重复指标名键冲突。
    - ``ths_royalflush_industry_index_code_stock`` 返回裸 6 位数字时自动补 ``.TI``。
    - 使用 ``replace_categories=frozenset({"industry"})``，绝不覆盖已有概念/特色/样本股数据。
    """
    if batch_size < 1 or batch_size > 1000:
        raise ValueError("batch_size 必须在 1..1000 之间")

    root_dir = Path(data_dir)
    target_date = as_of_date or cn_today()
    obs = cn_now().replace(microsecond=0).isoformat()
    date_iso = target_date.isoformat()

    total_data_vol = 0
    catalog_by_code, cat_vol = fetch_ifind_industry_catalog(client, target_date, observed_at=obs)
    total_data_vol += cat_vol

    stock_names, uni_vol = load_stock_universe(
        root_dir,
        client=client,
        as_of_date=target_date,
        universe_mode=universe_mode,
    )
    total_data_vol += uni_vol

    symbols = sorted(stock_names.keys())
    l1_catalog: dict[str, dict[str, Any]] = {}
    all_mem_rows: list[dict[str, Any]] = []
    all_errors: list[str] = []

    for start in range(0, len(symbols), batch_size):
        batch = symbols[start : start + batch_size]
        batch_no = start // batch_size + 1

        level_payloads: dict[int, dict[str, dict[str, Any]]] = {}
        for lt, indipara in (
            (1, [{"indicator": IND_INDUSTRY_NAMES, "indiparams": ["1", date_iso]}]),
            (
                2,
                [
                    {"indicator": IND_INDUSTRY_NAMES, "indiparams": ["2", date_iso]},
                    {"indicator": IND_INDUSTRY_CODES, "indiparams": ["2", date_iso]},
                ],
            ),
            (
                3,
                [
                    {"indicator": IND_INDUSTRY_NAMES, "indiparams": ["3", date_iso]},
                    {"indicator": IND_INDUSTRY_CODES, "indiparams": ["3", date_iso]},
                ],
            ),
        ):
            try:
                payload = _basic_data_service(client, batch, indipara)
            except IFindError as exc:
                raise IfindCollectorError(
                    f"iFinD 行业 LT={lt} 批次 {batch_no} ({len(batch)} 只) 失败，保留旧快照: {exc}"
                ) from exc
            total_data_vol += _extract_data_vol(payload)
            if not payload.get("tables"):
                raise IfindCollectorError(
                    f"iFinD 行业 LT={lt} 批次 {batch_no} ({len(batch)} 只) 返回空 tables，保留旧快照"
                )
            level_payloads[lt] = _extract_bd_rows(payload)

        t1_map = level_payloads[1]
        t2_map = level_payloads[2]
        t3_map = level_payloads[3]

        for sym in batch:
            stock_name = stock_names.get(sym) or None

            l1_name = _clean_single_str(t1_map.get(sym, {}).get(IND_INDUSTRY_NAMES))
            l1_bid: str | None = None
            if l1_name:
                l1_raw = f"L1:{l1_name}"
                l1_bid = make_board_id(IFIND_PROVIDER, "industry", l1_raw)
                if l1_bid not in l1_catalog:
                    l1_catalog[l1_bid] = {
                        "board_id": l1_bid,
                        "provider": IFIND_PROVIDER,
                        "category": "industry",
                        "raw_code": l1_raw,
                        "name": l1_name,
                        "display_name": l1_name,
                        "parent_id": None,
                        "level": 1,
                        "source_block_id": INDUSTRY_L1_SOURCE_BLOCK,
                        "member_count": 0,
                        "is_active": True,
                        "as_of_date": target_date,
                        "observed_at": obs,
                    }
                all_mem_rows.append({
                    "board_id": l1_bid,
                    "provider": IFIND_PROVIDER,
                    "category": "industry",
                    "symbol": sym,
                    "stock_name": stock_name,
                    "board_name": l1_name,
                    "origin_api": ORIGIN_API_THS_BD_INDUSTRY,
                    "as_of_date": target_date,
                    "observed_at": obs,
                    "is_pit": is_pit,
                })

            l2_name = _clean_single_str(t2_map.get(sym, {}).get(IND_INDUSTRY_NAMES))
            l2_code_raw = _clean_single_str(t2_map.get(sym, {}).get(IND_INDUSTRY_CODES))
            l2_code = _normalize_ti_code(l2_code_raw)
            l2_bid: str | None = None
            if l2_code:
                if not _TI_CODE_RE.match(l2_code):
                    all_errors.append(f"{sym}: 非法二级行业代码 {l2_code_raw!r}")
                else:
                    meta2 = catalog_by_code.get(l2_code)
                    if meta2 is None:
                        meta2 = {
                            "board_id": make_board_id(IFIND_PROVIDER, "industry", l2_code),
                            "provider": IFIND_PROVIDER,
                            "category": "industry",
                            "raw_code": l2_code,
                            "name": l2_name or l2_code,
                            "display_name": l2_name or None,
                            "parent_id": l1_bid,
                            "level": 2,
                            "source_block_id": None,
                            "member_count": 0,
                            "is_active": True,
                            "as_of_date": target_date,
                            "observed_at": obs,
                        }
                        catalog_by_code[l2_code] = meta2
                        logger.warning(
                            "THS_BD LT=2 返回目录外行业 %s (%s)，保留 source_block_id=null",
                            l2_code, l2_name,
                        )
                    elif meta2.get("parent_id") is None and l1_bid is not None:
                        meta2["parent_id"] = l1_bid
                    l2_bid = meta2["board_id"]
                    all_mem_rows.append({
                        "board_id": l2_bid,
                        "provider": IFIND_PROVIDER,
                        "category": "industry",
                        "symbol": sym,
                        "stock_name": stock_name,
                        "board_name": meta2["name"],
                        "origin_api": ORIGIN_API_THS_BD_INDUSTRY,
                        "as_of_date": target_date,
                        "observed_at": obs,
                        "is_pit": is_pit,
                    })

            l3_name = _clean_single_str(t3_map.get(sym, {}).get(IND_INDUSTRY_NAMES))
            l3_code_raw = _clean_single_str(t3_map.get(sym, {}).get(IND_INDUSTRY_CODES))
            l3_code = _normalize_ti_code(l3_code_raw)
            if l3_code:
                if not _TI_CODE_RE.match(l3_code):
                    all_errors.append(f"{sym}: 非法三级行业代码 {l3_code_raw!r}")
                else:
                    meta3 = catalog_by_code.get(l3_code)
                    if meta3 is None:
                        meta3 = {
                            "board_id": make_board_id(IFIND_PROVIDER, "industry", l3_code),
                            "provider": IFIND_PROVIDER,
                            "category": "industry",
                            "raw_code": l3_code,
                            "name": l3_name or l3_code,
                            "display_name": l3_name or None,
                            "parent_id": l2_bid,
                            "level": 3,
                            "source_block_id": None,
                            "member_count": 0,
                            "is_active": True,
                            "as_of_date": target_date,
                            "observed_at": obs,
                        }
                        catalog_by_code[l3_code] = meta3
                        logger.warning(
                            "THS_BD LT=3 返回目录外行业 %s (%s)，保留 source_block_id=null",
                            l3_code, l3_name,
                        )
                    elif meta3.get("parent_id") is None and l2_bid is not None:
                        meta3["parent_id"] = l2_bid
                    all_mem_rows.append({
                        "board_id": meta3["board_id"],
                        "provider": IFIND_PROVIDER,
                        "category": "industry",
                        "symbol": sym,
                        "stock_name": stock_name,
                        "board_name": meta3["name"],
                        "origin_api": ORIGIN_API_THS_BD_INDUSTRY,
                        "as_of_date": target_date,
                        "observed_at": obs,
                        "is_pit": is_pit,
                    })

    if all_errors:
        sample = "; ".join(all_errors[:3])
        raise IfindCollectorError(
            f"iFinD 行业映射校验失败 ({len(all_errors)} 处异常)，拒绝覆盖旧快照: {sample}"
        )

    if not all_mem_rows:
        raise IfindCollectorError(f"iFinD 行业成分 ({date_iso}) 解析为 0 行，拒绝覆盖旧快照")

    catalog_rows = list(l1_catalog.values()) + list(catalog_by_code.values())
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
        replace_categories=INDUSTRY_REPLACE_CATEGORIES,
        min_catalog_count=min_catalog_count,
        enforce_regression_guard=enforce_regression_guard,
        extra_meta={
            "origin_api": ORIGIN_API_THS_BD_INDUSTRY,
            "universe_mode": universe_mode,
            "universe_size": len(symbols),
            "data_vol": total_data_vol,
        },
    )


def resolve_backfill_trade_dates(
    client: IFindClient,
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
    dates = [d for d in _get_trade_dates(client, start, end) if d <= end]
    if len(dates) < trading_days:
        start = end - timedelta(days=lookback_cal * 2)
        dates = [d for d in _get_trade_dates(client, start, end) if d <= end]
    return dates[-trading_days:]


def backfill_ifind_concepts(
    client: IFindClient,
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


def backfill_ifind_industries(
    client: IFindClient,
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
    """用 ``THS_BD(LT=1/2/3)`` 按交易日历幂等回补 iFinD 行业树快照（仅替换 ``industry`` 分类）。"""
    root_dir = Path(data_dir)
    store = BoardStore(root_dir)
    target_dates = sorted(set(dates)) if dates is not None else resolve_backfill_trade_dates(
        client, trading_days=trading_days, end_date=end_date
    )
    if not target_dates:
        raise IfindCollectorError("未获取到任何可回补的交易日")

    latest_target = target_dates[-1]
    prev_state = store.get_sync_state(IFIND_PROVIDER)
    prev_latest_str = str(prev_state.get("as_of_date") or "") if prev_state else ""
    latest_has_industry = not store.get_membership_df(
        IFIND_PROVIDER, category="industry", as_of_date=None
    ).is_empty()

    completed: list[str] = []
    skipped: list[str] = []
    failed: list[dict[str, str]] = []
    total_data_vol = 0

    for d in target_dates:
        d_iso = d.isoformat()
        should_update_latest = (d == latest_target) and (
            not prev_latest_str or d_iso >= prev_latest_str or not latest_has_industry
        )
        has_day_industry = not store.get_membership_df(
            IFIND_PROVIDER, category="industry", as_of_date=d
        ).is_empty()
        if skip_existing and has_day_industry and not (should_update_latest and not latest_has_industry):
            skipped.append(d_iso)
            continue
        try:
            state = collect_ifind_industry_snapshot(
                client,
                root_dir,
                d,
                batch_size=batch_size,
                universe_mode=universe_mode,
                write_date_partition=True,
                update_latest=should_update_latest,
                min_catalog_count=min_catalog_count,
                enforce_regression_guard=should_update_latest and latest_has_industry,
                is_pit=True,
            )
            completed.append(d_iso)
            total_data_vol += int(state.get("data_vol") or 0)
            if should_update_latest:
                latest_has_industry = True
        except Exception as exc:  # noqa: BLE001 — 单日失败记录并继续，不影响已完成分区
            logger.exception("iFinD 行业回补日期 %s 失败", d_iso)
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
