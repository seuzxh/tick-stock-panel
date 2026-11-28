"""GXQuotes 中焯概念目录、当前成分与概念指数行情转换及采集服务。

能力边界（严格对齐 QUANT-119 确认方案与 QUANT-120 能力核验清单）：
1. 概念目录（Action=10007, market=44, subtype=1）：支持按页遍历与跨页去重，显式标识中焯概念。
2. 概念成分（Action=10005, market=44, block=板块代码）：强制剔除 market=44 的板块自身行，
   按非板块成分数推进 start，使用 (code, market) 联合键映射 .SZ/.SH/.BJ 并去重。
   仅提供查询时点当前成分，不支持任何历史日期成分查询或历史回补。
3. 概念指数行情（Action=10002, market=44, cqType=0）：仅支持已实测核验的日 K（500）与
   1 分钟 K（501，含 locator 游标翻页与北京墙钟对齐）；不支持复权，不冒充资金流或轮动。
4. 概念分时（Action=10001, market=44）：未经实测核验，明确拒绝，不用分钟 K 伪装分时。
"""
from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any, ClassVar

from app.extensions import (
    BACKEND_EXTENSION_API_VERSION,
    ExtCollector,
    ExtCollectorContext,
    ExtCollectorResult,
)
from app.market_time import cn_now, cn_today

from .client import (
    GXQuotesError,
    GXQuotesHttpClient,
    GXQuotesPayloadError,
    GXQuotesUnsupportedError,
)

Requester = Callable[[Mapping[str, Any]], dict[str, Any]]

PLATE_MARKET_SN = 44
CONCEPT_SUBTYPE = 1
MAX_PAGE_SIZE = 100
MAX_KLINE_COUNT = 1500
MAX_CATALOG_PAGES = 50
MAX_MEMBER_PAGES = 100

PRICE_SCALE = 1_000_000.0      # val_type=1: 百万倍元(点) ÷ 1e6 -> 点/元
TURNOVER_SCALE = 10_000.0      # val_type=2: 放大 1e4 -> 元
RATIO_DECIMAL_SCALE = 100_000.0  # val_type=5: 如 1.234% 在网关为 1234 -> ÷ 1e5 = 0.01234 (TSP 小数制)
VOL_RATIO_SCALE = 1_000.0      # val_type=4: 放大 1000 倍 -> 倍数
SHARES_PER_LOT = 100.0

STOCK_MARKET_MAP: dict[int, str] = {
    0: "SZ",
    1: "SH",
    103: "BJ",
}

SORT_PROP_MAP: dict[str, int] = {
    "change_pct": 514,
    "amount": 13,
    "turnover_rate": 551,
    "volume_ratio": 521,
    "price": 10,
}

CATALOG_PROPS = "0|1|2|4|5|6|7|10|11|12|13|27|60|61|62|510|513|514|521|551|595"
MEMBER_PROPS = "0|1|2|4|5|6|7|10|11|12|13|27|510|514|521|551|595"

COLLECTOR_ID = "gxquotes.concept.members"
EXT_CONFIG_ID = "ext_gn_gx"

EXT_CONCEPT_FIELDS: tuple[dict[str, str], ...] = (
    {"name": "symbol", "dtype": "string", "label": "标的代码"},
    {"name": "code", "dtype": "string", "label": "代码"},
    {"name": "股票代码", "dtype": "string", "label": "股票代码"},
    {"name": "股票简称", "dtype": "string", "label": "股票简称"},
    {"name": "所属中焯概念", "dtype": "string", "label": "所属中焯概念"},
    {"name": "概念代码", "dtype": "string", "label": "概念代码"},
    {"name": "概念数量", "dtype": "int", "label": "概念数量"},
    {"name": "成分口径", "dtype": "string", "label": "成分口径"},
    {"name": "采集时间", "dtype": "string", "label": "采集时间"},
)


def _finite_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool) or val == "":
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _finite_int(val: Any) -> int | None:
    num = _finite_float(val)
    if num is None:
        return None
    return int(num)


def _scale(val: Any, divisor: float, *, digits: int = 6) -> float | None:
    num = _finite_float(val)
    if num is None:
        return None
    return round(num / divisor, digits)


def _nonneg_count(val: Any) -> int | None:
    iv = _finite_int(val)
    if iv is None or iv < 0:
        return None
    return iv


def _format_hq_datetime(val: Any) -> str | None:
    """将 14 位 HQDateTime（YYYYMMDDHHMMSS，北京墙钟）格式化，非法或 0 返回 None。"""
    iv = _finite_int(val)
    if iv is None or iv <= 0:
        return None
    raw = str(iv).strip()
    if len(raw) == 8:
        try:
            return datetime.strptime(raw, "%Y%m%d").strftime("%Y-%m-%d")
        except ValueError:
            return None
    if len(raw) == 14:
        try:
            return datetime.strptime(raw, "%Y%m%d%H%M%S").strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
    return None


def _validate_plate_code(plate_code: str) -> str:
    cleaned = str(plate_code or "").strip()
    if not cleaned or not cleaned.isalnum() or len(cleaned) > 16:
        raise ValueError(f"非法概念板块代码: {plate_code!r}")
    return cleaned


def format_tsp_symbol(raw_code: Any, market_sn: Any) -> tuple[str, str] | None:
    """用 (证券代码, 市场序号) 联合键显式构造 TSP 标准证券键，保留前导零且绝不按代码段猜市场。"""
    mkt = _finite_int(market_sn)
    if mkt is None or mkt not in STOCK_MARKET_MAP:
        return None
    code_str = str(raw_code or "").strip()
    if not code_str or not code_str.isdigit() or len(code_str) > 6:
        return None
    padded = code_str.zfill(6)
    suffix = STOCK_MARKET_MAP[mkt]
    return f"{padded}.{suffix}", padded


def _col_list(payload: Mapping[str, Any], key: str, expected_len: int) -> list[Any]:
    if key not in payload or payload[key] is None:
        return [None] * expected_len
    col = payload[key]
    if not isinstance(col, list):
        raise GXQuotesPayloadError(f"字段 {key} 应为列数组，实际为 {type(col).__name__}")
    if len(col) < expected_len:
        return list(col) + [None] * (expected_len - len(col))
    return col[:expected_len]


def _parse_direction(direction: str) -> int:
    norm = str(direction or "desc").strip().lower()
    if norm == "asc":
        return 0
    if norm == "desc":
        return 1
    raise ValueError(f"不支持的排序方向: {direction!r}（可选 asc/desc）")


def _parse_sort_prop(sort_by: str) -> int:
    norm = str(sort_by or "change_pct").strip().lower()
    if norm not in SORT_PROP_MAP:
        raise ValueError(f"不支持的排序字段: {sort_by!r}（可选 {', '.join(sorted(SORT_PROP_MAP))}）")
    return SORT_PROP_MAP[norm]


def fetch_concept_catalog(
    *,
    requester: Requester | None = None,
    limit: int | None = None,
    page_size: int = MAX_PAGE_SIZE,
    sort_by: str = "change_pct",
    direction: str = "desc",
    observed_at: str | None = None,
) -> dict[str, Any]:
    """查询中焯概念板块目录及板块指数快照（Action=10007, market=44, subtype=1）。"""
    if page_size < 1 or page_size > MAX_PAGE_SIZE:
        raise ValueError(f"page_size 必须在 1..{MAX_PAGE_SIZE} 之间")
    if limit is not None and limit < 1:
        raise ValueError("limit 必须为正整数")

    sort_prop = _parse_sort_prop(sort_by)
    dir_code = _parse_direction(direction)
    req = requester or GXQuotesHttpClient().request
    obs = observed_at or cn_now().replace(microsecond=0).isoformat()

    items: list[dict[str, Any]] = []
    seen_codes: set[str] = set()
    duplicate_count = 0
    skipped_non_plate = 0
    reported_total: int | None = None
    start = 0
    pages_fetched = 0

    for _ in range(MAX_CATALOG_PAGES):
        if limit is not None and len(items) >= limit:
            break
        req_count = page_size if limit is None else min(page_size, limit - len(items))
        raw = req({
            "Action": 10007,
            "market": PLATE_MARKET_SN,
            "routemarkets": str(PLATE_MARKET_SN),
            "subtype": CONCEPT_SUBTYPE,
            "sort": sort_prop,
            "direction": dir_code,
            "start": start,
            "count": req_count,
            "props": CATALOG_PROPS,
            "outtype": 1,
        })
        pages_fetched += 1

        if reported_total is None and raw.get("max") is not None:
            reported_total = _nonneg_count(raw.get("max"))

        codes_raw = raw.get("StockCode")
        if codes_raw is None:
            raise GXQuotesPayloadError("响应缺少 StockCode 列，不能视为空数据")
        if codes_raw == []:
            break
        if not isinstance(codes_raw, list):
            raise GXQuotesPayloadError("10007 响应 StockCode 不是数组")

        n_rows = len(codes_raw)
        if n_rows == 0:
            break

        names = _col_list(raw, "StockName", n_rows)
        markets = _col_list(raw, "MarketSN", n_rows)
        if "StockName" in raw and isinstance(raw["StockName"], list) and len(raw["StockName"]) != n_rows:
            raise GXQuotesPayloadError("10007 响应 StockCode 与 StockName 列长度不一致")
        if "MarketSN" in raw and isinstance(raw["MarketSN"], list) and len(raw["MarketSN"]) != n_rows:
            raise GXQuotesPayloadError("10007 响应 StockCode 与 MarketSN 列长度不一致")

        quote_last = _col_list(raw, "QuoteLast", n_rows)
        pre_close = _col_list(raw, "PreClose", n_rows)
        quote_pre_close = _col_list(raw, "QuotePreClose", n_rows)
        opens = _col_list(raw, "Open", n_rows)
        highs = _col_list(raw, "High", n_rows)
        lows = _col_list(raw, "Low", n_rows)
        px_chg = _col_list(raw, "PxChg", n_rows)
        px_chg_pct = _col_list(raw, "PxChgPct", n_rows)
        amplitudes = _col_list(raw, "Amplitude", n_rows)
        turnover_rates = _col_list(raw, "TurnoverRate", n_rows)
        vol_ratios = _col_list(raw, "VolRelRatio", n_rows)
        volumes = _col_list(raw, "Volume", n_rows)
        turnovers = _col_list(raw, "Turnover", n_rows)
        up_qtys = _col_list(raw, "UpQty", n_rows)
        down_qtys = _col_list(raw, "DownQty", n_rows)
        equal_qtys = _col_list(raw, "EqualQty", n_rows)
        timestamps = _col_list(raw, "TimeStamp", n_rows)
        hq_datetimes = _col_list(raw, "HQDateTime", n_rows)

        for idx in range(n_rows):
            code = str(codes_raw[idx] or "").strip()
            mkt = _finite_int(markets[idx])
            if not code:
                continue
            if mkt is not None and mkt != PLATE_MARKET_SN:
                skipped_non_plate += 1
                continue
            if code in seen_codes:
                duplicate_count += 1
                continue
            seen_codes.add(code)

            vol_shares = _finite_float(volumes[idx])
            prev = _scale(pre_close[idx], PRICE_SCALE, digits=4)
            if prev is None:
                prev = _scale(quote_pre_close[idx], PRICE_SCALE, digits=4)
            ts_sec = _nonneg_count(timestamps[idx])
            if ts_sec == 0:
                ts_sec = None

            items.append({
                "plate_code": code,
                "name": str(names[idx] or "").strip() or code,
                "vendor_market": PLATE_MARKET_SN,
                "source": "gxquotes",
                "taxonomy": "zhongzhuo_concept",
                "last_price": _scale(quote_last[idx], PRICE_SCALE, digits=4),
                "prev_close": prev,
                "open": _scale(opens[idx], PRICE_SCALE, digits=4),
                "high": _scale(highs[idx], PRICE_SCALE, digits=4),
                "low": _scale(lows[idx], PRICE_SCALE, digits=4),
                "change_amount": _scale(px_chg[idx], PRICE_SCALE, digits=4),
                "change_pct": _scale(px_chg_pct[idx], RATIO_DECIMAL_SCALE, digits=6),
                "amplitude": _scale(amplitudes[idx], RATIO_DECIMAL_SCALE, digits=6),
                "turnover_rate": _scale(turnover_rates[idx], RATIO_DECIMAL_SCALE, digits=6),
                "volume_ratio": _scale(vol_ratios[idx], VOL_RATIO_SCALE, digits=4),
                "volume_shares": vol_shares if (vol_shares is not None and vol_shares >= 0) else None,
                "volume_lots": (
                    round(vol_shares / SHARES_PER_LOT, 2)
                    if (vol_shares is not None and vol_shares >= 0)
                    else None
                ),
                "amount": _scale(turnovers[idx], TURNOVER_SCALE, digits=2),
                "up_count": _nonneg_count(up_qtys[idx]),
                "down_count": _nonneg_count(down_qtys[idx]),
                "flat_count": _nonneg_count(equal_qtys[idx]),
                "event_timestamp_s": ts_sec,
                "hq_datetime": _format_hq_datetime(hq_datetimes[idx]),
                "observed_at": obs,
            })
            if limit is not None and len(items) >= limit:
                break

        start += n_rows
        if n_rows < req_count:
            break
        if reported_total is not None and start >= reported_total:
            break

    else:
        raise GXQuotesPayloadError("概念目录超过分页上限，拒绝截断结果")

    return {
        "source": "gxquotes",
        "taxonomy": "zhongzhuo_concept",
        "taxonomy_note": "中焯概念板块（market=44, subtype=1），不等同于同花顺概念分类",
        "observed_at": obs,
        "time_semantics_note": (
            "event_timestamp_s(TimeStamp) 与 hq_datetime(HQDateTime) 在盘后样本存在差异，"
            "仅作上游原始时间参考；observed_at 为客户端查询时间，不替代行情时间"
        ),
        "is_consistent_snapshot": pages_fetched <= 1,
        "pages_fetched": pages_fetched,
        "reported_total": reported_total,
        "count": len(items),
        "duplicate_count": duplicate_count,
        "skipped_non_plate": skipped_non_plate,
        "items": items,
    }


def fetch_concept_members(
    plate_code: str,
    *,
    requester: Requester | None = None,
    page_size: int = MAX_PAGE_SIZE,
    sort_by: str = "change_pct",
    direction: str = "desc",
    as_of: str | None = None,
    observed_at: str | None = None,
) -> dict[str, Any]:
    """查询指定中焯概念板块的当前成分股（Action=10005），严格剔除 market=44 自身行并去重。"""
    if as_of is not None and str(as_of).strip() != "":
        raise GXQuotesUnsupportedError(
            "GXQuotes 10005 仅返回查询时点的当前成分，不提供历史生效日期或历史时点成分；"
            "已拒绝历史成分查询，禁止将当前成分用于历史回测样本"
        )
    code_clean = _validate_plate_code(plate_code)
    if page_size < 1 or page_size > MAX_PAGE_SIZE:
        raise ValueError(f"page_size 必须在 1..{MAX_PAGE_SIZE} 之间")

    sort_prop = _parse_sort_prop(sort_by)
    dir_code = _parse_direction(direction)
    req = requester or GXQuotesHttpClient().request
    obs = observed_at or cn_now().replace(microsecond=0).isoformat()

    members: list[dict[str, Any]] = []
    seen_symbols: set[str] = set()
    plate_self_filtered = 0
    duplicate_count = 0
    skipped_unsupported_count = 0
    reported_total: int | None = None
    plate_name: str | None = None
    start = 0
    pages_fetched = 0

    for _ in range(MAX_MEMBER_PAGES):
        raw = req({
            "Action": 10005,
            "routemarkets": str(PLATE_MARKET_SN),
            "block": code_clean,
            "block.type": 1,
            "block.include": 1,
            "sort": sort_prop,
            "direction": dir_code,
            "start": start,
            "count": page_size,
            "props": MEMBER_PROPS,
            "outtype": 1,
        })
        pages_fetched += 1

        if reported_total is None and raw.get("max") is not None:
            reported_total = _nonneg_count(raw.get("max"))

        codes_raw = raw.get("StockCode")
        if codes_raw is None:
            raise GXQuotesPayloadError("响应缺少 StockCode 列，不能视为空数据")
        if codes_raw == []:
            break
        if not isinstance(codes_raw, list):
            raise GXQuotesPayloadError("10005 响应 StockCode 不是数组")

        n_rows = len(codes_raw)
        if n_rows == 0:
            break

        if "MarketSN" not in raw or not isinstance(raw["MarketSN"], list) or len(raw["MarketSN"]) != n_rows:
            raise GXQuotesPayloadError("10005 响应缺少与 StockCode 等长的 MarketSN 列")
        if "StockName" in raw and isinstance(raw["StockName"], list) and len(raw["StockName"]) != n_rows:
            raise GXQuotesPayloadError("10005 响应 StockCode 与 StockName 列长度不一致")

        names = _col_list(raw, "StockName", n_rows)
        markets = raw["MarketSN"]
        quote_last = _col_list(raw, "QuoteLast", n_rows)
        pre_close = _col_list(raw, "PreClose", n_rows)
        quote_pre_close = _col_list(raw, "QuotePreClose", n_rows)
        px_chg = _col_list(raw, "PxChg", n_rows)
        px_chg_pct = _col_list(raw, "PxChgPct", n_rows)
        turnover_rates = _col_list(raw, "TurnoverRate", n_rows)
        vol_ratios = _col_list(raw, "VolRelRatio", n_rows)
        volumes = _col_list(raw, "Volume", n_rows)
        turnovers = _col_list(raw, "Turnover", n_rows)
        timestamps = _col_list(raw, "TimeStamp", n_rows)
        hq_datetimes = _col_list(raw, "HQDateTime", n_rows)

        non_plate_rows_in_page = 0
        for idx in range(n_rows):
            row_code = str(codes_raw[idx] or "").strip()
            row_mkt = _finite_int(markets[idx])
            row_name = str(names[idx] or "").strip()

            # 10005 在 block.include=1 时首项返回板块自身（market=44），必须剔除且不计入 start 步进
            if row_mkt == PLATE_MARKET_SN or (row_code == code_clean and row_mkt is None):
                plate_self_filtered += 1
                if not plate_name and row_code == code_clean and row_name:
                    plate_name = row_name
                continue

            non_plate_rows_in_page += 1
            mapped = format_tsp_symbol(row_code, row_mkt)
            if mapped is None:
                skipped_unsupported_count += 1
                continue
            symbol, padded_code = mapped
            if symbol in seen_symbols:
                duplicate_count += 1
                continue
            seen_symbols.add(symbol)

            vol_shares = _finite_float(volumes[idx])
            prev = _scale(pre_close[idx], PRICE_SCALE, digits=4)
            if prev is None:
                prev = _scale(quote_pre_close[idx], PRICE_SCALE, digits=4)
            ts_sec = _nonneg_count(timestamps[idx])
            if ts_sec == 0:
                ts_sec = None

            members.append({
                "symbol": symbol,
                "code": padded_code,
                "name": row_name,
                "vendor_market": row_mkt,
                "last_price": _scale(quote_last[idx], PRICE_SCALE, digits=4),
                "prev_close": prev,
                "change_amount": _scale(px_chg[idx], PRICE_SCALE, digits=4),
                "change_pct": _scale(px_chg_pct[idx], RATIO_DECIMAL_SCALE, digits=6),
                "turnover_rate": _scale(turnover_rates[idx], RATIO_DECIMAL_SCALE, digits=6),
                "volume_ratio": _scale(vol_ratios[idx], VOL_RATIO_SCALE, digits=4),
                "volume_shares": vol_shares if (vol_shares is not None and vol_shares >= 0) else None,
                "volume_lots": (
                    round(vol_shares / SHARES_PER_LOT, 2)
                    if (vol_shares is not None and vol_shares >= 0)
                    else None
                ),
                "amount": _scale(turnovers[idx], TURNOVER_SCALE, digits=2),
                "event_timestamp_s": ts_sec,
                "hq_datetime": _format_hq_datetime(hq_datetimes[idx]),
            })

        if non_plate_rows_in_page == 0:
            break
        start += non_plate_rows_in_page
        if non_plate_rows_in_page < page_size:
            break
        if reported_total is not None and start >= reported_total:
            break

    else:
        raise GXQuotesPayloadError("概念成分超过分页上限，拒绝截断结果")

    return {
        "plate_code": code_clean,
        "plate_name": plate_name,
        "vendor_market": PLATE_MARKET_SN,
        "source": "gxquotes",
        "membership_scope": "current_only",
        "membership_note": "当前成分（查询时点快照），无历史生效日期版本，禁止用于历史回测样本",
        "observed_at": obs,
        "is_consistent_snapshot": pages_fetched <= 1,
        "pages_fetched": pages_fetched,
        "reported_total": reported_total,
        "member_count": len(members),
        "plate_self_filtered": plate_self_filtered,
        "duplicate_count": duplicate_count,
        "skipped_unsupported_count": skipped_unsupported_count,
        "members": members,
    }


def _normalize_yyyymmdd(raw: str | None, field_name: str) -> str | None:
    if raw is None or str(raw).strip() == "":
        return None
    s = str(raw).strip().replace("-", "")
    if len(s) != 8 or not s.isdigit():
        raise ValueError(f"{field_name} 日期格式无效（应为 YYYY-MM-DD 或 YYYYMMDD）: {raw!r}")
    datetime.strptime(s, "%Y%m%d")
    return s


def _extract_kline_records(raw: Mapping[str, Any], key: str) -> list[dict[str, Any]]:
    if key not in raw or raw[key] is None:
        raise GXQuotesPayloadError(f"10002 响应缺少 {key}")
    outer = raw[key]
    if not isinstance(outer, list):
        raise GXQuotesPayloadError(f"10002 响应 {key} 不是列表")
    if not outer:
        return []
    inner = outer[0] if isinstance(outer[0], list) else outer
    if not all(isinstance(item, Mapping) for item in inner):
        raise GXQuotesPayloadError(f"10002 响应 {key} 元素不是对象字典")
    return list(inner)


def _extract_next_locator(raw: Mapping[str, Any], klinetype: int) -> str | None:
    loc = raw.get(f"{klinetype}.locator")
    if loc is None:
        return None
    # HQP3 locator 结构在 JSON 中可能为嵌套列表或起止二元组，向前翻页取起始定位符
    cur: Any = loc
    while isinstance(cur, list) and cur:
        cur = cur[0]
    if isinstance(cur, str) and cur.strip():
        return cur.strip()
    return None


def _parse_bar_datetime(bar: Mapping[str, Any], *, is_minute: bool) -> str:
    raw_time = bar.get("Time")
    raw_date = bar.get("HqDate")
    t_str = str(_finite_int(raw_time) or raw_time or "").strip()
    d_str = str(_finite_int(raw_date) or raw_date or "").strip()

    if is_minute:
        if len(t_str) == 14 and t_str.isdigit():
            dt = datetime.strptime(t_str, "%Y%m%d%H%M%S")
            return dt.strftime("%Y-%m-%d %H:%M:%S")
        if len(d_str) == 8 and d_str.isdigit() and t_str.isdigit() and len(t_str) in (4, 6):
            padded_t = t_str.ljust(6, "0") if len(t_str) == 4 else t_str
            dt = datetime.strptime(f"{d_str}{padded_t}", "%Y%m%d%H%M%S")
            return dt.strftime("%Y-%m-%d %H:%M:%S")
        raise GXQuotesPayloadError(f"分钟 K 线缺少合法北京墙钟时间戳: Time={raw_time!r}, HqDate={raw_date!r}")

    if len(d_str) == 8 and d_str.isdigit():
        return datetime.strptime(d_str, "%Y%m%d").strftime("%Y-%m-%d")
    if len(t_str) >= 8 and t_str[:8].isdigit():
        return datetime.strptime(t_str[:8], "%Y%m%d").strftime("%Y-%m-%d")
    raise GXQuotesPayloadError(f"日 K 线缺少合法交易日期: Time={raw_time!r}, HqDate={raw_date!r}")


def _parse_kline_bar(bar: Mapping[str, Any], *, is_minute: bool) -> dict[str, Any]:
    key_val = _parse_bar_datetime(bar, is_minute=is_minute)
    open_p = _scale(bar.get("OpenPrice"), PRICE_SCALE, digits=4)
    high_p = _scale(bar.get("HighPrice"), PRICE_SCALE, digits=4)
    low_p = _scale(bar.get("LowPrice"), PRICE_SCALE, digits=4)
    close_p = _scale(bar.get("ClosePrice"), PRICE_SCALE, digits=4)

    if None in (open_p, high_p, low_p, close_p):
        raise GXQuotesPayloadError(f"K 线价格字段缺失或非有限数值 @ {key_val}")
    assert open_p is not None and high_p is not None and low_p is not None and close_p is not None
    if min(open_p, high_p, low_p, close_p) <= 0:
        raise GXQuotesPayloadError(f"K 线价格出现非正数 @ {key_val}")
    if low_p > high_p or not (low_p - 1e-6 <= open_p <= high_p + 1e-6) or not (low_p - 1e-6 <= close_p <= high_p + 1e-6):
        raise GXQuotesPayloadError(
            f"K 线高低价区间越界 @ {key_val}: O={open_p}, H={high_p}, L={low_p}, C={close_p}"
        )

    vol_shares = _finite_float(bar.get("PeriodVolume"))
    if vol_shares is not None and vol_shares < 0:
        raise GXQuotesPayloadError(f"K 线成交量为负数 @ {key_val}: {vol_shares}")
    amount = _scale(bar.get("PeriodTurnover"), TURNOVER_SCALE, digits=2)
    if amount is not None and amount < 0:
        raise GXQuotesPayloadError(f"K 线成交额为负数 @ {key_val}: {amount}")

    out: dict[str, Any] = {
        ("datetime" if is_minute else "date"): key_val,
        "open": open_p,
        "high": high_p,
        "low": low_p,
        "close": close_p,
        "volume_shares": vol_shares,
        "volume_lots": round(vol_shares / SHARES_PER_LOT, 2) if vol_shares is not None else None,
        "amount": amount,
    }
    return out


def fetch_concept_kline(
    plate_code: str,
    *,
    period: str = "daily",
    count: int = 120,
    pages: int = 1,
    begin_date: str | None = None,
    end_date: str | None = None,
    adjust: str = "none",
    requester: Requester | None = None,
    observed_at: str | None = None,
) -> dict[str, Any]:
    """查询中焯概念板块指数日 K（500）或 1 分钟 K（501，仅限 QUANT-120 已核验周期）。"""
    code_clean = _validate_plate_code(plate_code)
    norm_adjust = str(adjust or "none").strip().lower()
    if norm_adjust != "none":
        raise GXQuotesUnsupportedError(
            f"概念板块指数仅支持不复权原值点位（adjust=none），不支持 adjust={adjust!r}"
        )

    norm_period = str(period or "daily").strip().lower()
    if norm_period not in ("daily", "1m"):
        raise GXQuotesUnsupportedError(
            f"概念板块指数行情仅核验支持 daily（日 K）与 1m（1 分钟 K），不支持 period={period!r}"
        )

    if count < 1 or count > MAX_KLINE_COUNT:
        raise ValueError(f"单页 K 线数量 count 必须在 1..{MAX_KLINE_COUNT} 之间")
    if pages < 1 or pages > 20:
        raise ValueError("翻页次数 pages 必须在 1..20 之间")

    b_date = _normalize_yyyymmdd(begin_date, "begin_date")
    e_date = _normalize_yyyymmdd(end_date, "end_date")
    if b_date and e_date and b_date > e_date:
        raise ValueError("begin_date 不能晚于 end_date")
    if norm_period == "1m" and (b_date or e_date):
        raise GXQuotesUnsupportedError("概念板块 1 分钟 K 线使用 count + pages 游标翻页，不支持按日期窗口请求")

    req = requester or GXQuotesHttpClient().request
    obs = observed_at or cn_now().replace(microsecond=0).isoformat()
    is_minute = norm_period == "1m"
    klinetype = 501 if is_minute else 500
    resp_key = "Min1KLine" if is_minute else "DayKLine"
    key_field = "datetime" if is_minute else "date"

    by_key: dict[str, dict[str, Any]] = {}
    duplicate_count = 0
    locator: str | None = None
    pages_fetched = 0
    max_pages = pages if is_minute else 1

    for page_idx in range(max_pages):
        params: dict[str, Any] = {
            "Action": 10002,
            "code": code_clean,
            "market": PLATE_MARKET_SN,
            "klinetype": klinetype,
            "cqType": 0,  # 板块指数固定驼峰 cqType=0 不复权
            "props": "0|1|2",
            "outtype": 1,
        }
        if not is_minute and (b_date or e_date):
            if b_date:
                params["begindate"] = int(b_date)
            if e_date:
                params["enddate"] = int(e_date)
            else:
                params["daycount"] = count
        else:
            params[f"{klinetype}.count"] = -count
            if locator is not None:
                params[f"{klinetype}.locator"] = locator

        raw = req(params)
        pages_fetched += 1
        raw_bars = _extract_kline_records(raw, resp_key)
        if not raw_bars:
            break

        prev_unique = len(by_key)
        for raw_bar in raw_bars:
            parsed = _parse_kline_bar(raw_bar, is_minute=is_minute)
            k = parsed[key_field]
            if k in by_key:
                duplicate_count += 1
            by_key[k] = parsed

        if not is_minute or page_idx + 1 >= max_pages:
            break
        next_loc = _extract_next_locator(raw, klinetype)
        if not next_loc or next_loc == locator or len(by_key) == prev_unique:
            break
        locator = next_loc

    bars = [by_key[k] for k in sorted(by_key)]
    return {
        "plate_code": code_clean,
        "vendor_market": PLATE_MARKET_SN,
        "source": "gxquotes",
        "period": norm_period,
        "adjust": "none",
        "price_unit": "index_points",
        "timezone": "Asia/Shanghai",
        "time_note": (
            "1 分钟 K 线使用无时区北京墙钟结束时刻（如 09:31:00—15:00:00）；"
            "板块指数点数不代表资金流，亦不替代全量分钟成分聚合轮动"
            if is_minute
            else "日 K 线按交易日升序排列，指数原值点数，不复权"
        ),
        "observed_at": obs,
        "pages_fetched": pages_fetched,
        "duplicate_count": duplicate_count,
        "count": len(bars),
        "bars": bars,
    }


def reject_concept_trend(plate_code: str) -> None:
    """概念分时（Action=10001, market=44）未经实测核验，明确拒绝。"""
    _validate_plate_code(plate_code)
    raise GXQuotesUnsupportedError(
        "中焯概念分时（Action=10001, market=44）在 QUANT-120 中未经网关实测核验，"
        "当前明确不可用；禁止使用概念分钟 K 伪装分时，且不回退 TickFlow"
    )


def reject_concept_history_members(plate_code: str) -> None:
    """概念历史成分能力缺失，明确拒绝。"""
    _validate_plate_code(plate_code)
    raise GXQuotesUnsupportedError(
        "GXQuotes 不提供概念历史时点成分或生效日期历史，当前明确不可用；"
        "禁止使用当前成分冒充历史回测样本"
    )


def collect_concept_member_rows(
    *,
    requester: Requester | None = None,
    max_plates: int | None = None,
    page_size: int = MAX_PAGE_SIZE,
    observed_at: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any], tuple[str, ...]]:
    """拉取概念目录与各板块当前成分，反转为 TSP ext_data「个股 -> 所属中焯概念」快照行。"""
    req = requester or GXQuotesHttpClient().request
    obs = observed_at or cn_now().replace(microsecond=0).isoformat()

    catalog_res = fetch_concept_catalog(
        requester=req,
        limit=max_plates,
        page_size=min(page_size, MAX_PAGE_SIZE),
        observed_at=obs,
    )
    plates = catalog_res["items"]
    if not plates:
        raise GXQuotesPayloadError("GXQuotes 概念目录返回 0 个板块，拒绝覆盖本地扩展表")

    stock_names: dict[str, str] = {}
    stock_codes: dict[str, str] = {}
    stock_concepts: dict[str, dict[str, str]] = {}  # symbol -> {plate_code: plate_name}
    partial_errors: list[str] = []
    succeeded_plates = 0
    empty_plates = 0
    total_duplicate_members = 0
    total_self_filtered = 0

    for plate in plates:
        p_code = plate["plate_code"]
        p_name = plate["name"]
        try:
            mem_res = fetch_concept_members(
                p_code,
                requester=req,
                page_size=min(page_size, MAX_PAGE_SIZE),
                observed_at=obs,
            )
        except GXQuotesError as exc:
            partial_errors.append(f"{p_code}({p_name}): {exc}")
            continue

        if mem_res["skipped_unsupported_count"]:
            raise GXQuotesPayloadError("成分证券映射不完整，拒绝覆盖快照")
        succeeded_plates += 1
        total_duplicate_members += int(mem_res["duplicate_count"])
        total_self_filtered += int(mem_res["plate_self_filtered"])
        members = mem_res["members"]
        if not members:
            empty_plates += 1
            continue

        for m in members:
            sym = m["symbol"]
            stock_codes[sym] = m["code"]
            if m["name"] and not stock_names.get(sym):
                stock_names[sym] = m["name"]
            stock_concepts.setdefault(sym, {})[p_code] = p_name

    if succeeded_plates == 0:
        detail = partial_errors[0] if partial_errors else "全部概念板块成分请求均失败"
        raise GXQuotesPayloadError(f"中焯概念成分采集全部失败，保留原快照不覆盖: {detail}")

    rows: list[dict[str, Any]] = []
    for sym in sorted(stock_concepts):
        code_to_name = stock_concepts[sym]
        ordered_pairs = sorted(code_to_name.items(), key=lambda kv: (kv[1], kv[0]))
        concept_names = ";".join(name for _, name in ordered_pairs)
        concept_codes = ";".join(code for code, _ in ordered_pairs)
        rows.append({
            "symbol": sym,
            "code": stock_codes[sym],
            "股票代码": sym,
            "股票简称": stock_names.get(sym, ""),
            "所属中焯概念": concept_names,
            "概念代码": concept_codes,
            "概念数量": len(ordered_pairs),
            "成分口径": "current_only",
            "采集时间": obs,
        })

    stats = {
        "catalog_plates": len(plates),
        "succeeded_plates": succeeded_plates,
        "failed_plates": len(partial_errors),
        "empty_plates": empty_plates,
        "stocks_covered": len(rows),
        "duplicate_members_deduped": total_duplicate_members,
        "plate_self_filtered": total_self_filtered,
        "observed_at": obs,
    }
    return rows, stats, tuple(partial_errors)


class GXQuotesConceptMembersCollector(ExtCollector):
    """接入 TSP ext_data / PullScheduler 的中焯概念当前成分快照采集器。"""

    api_version = BACKEND_EXTENSION_API_VERSION
    label = "中焯概念（GXQuotes 当前成分）"
    description = (
        "拉取 GXQuotes 概念目录（10007）与各板块当前成分（10005），剔除 market=44 自身行并去重后"
        "生成「个股 -> 所属中焯概念」快照；仅支持当前成分，不支持历史时点补录"
    )
    default_mode = "snapshot"
    default_fields = EXT_CONCEPT_FIELDS
    params_schema: ClassVar[Mapping[str, Any]] = {
        "max_plates": {
            "type": "int",
            "label": "最多采集概念板块数（0 表示全量）",
            "default": 0,
            "min": 0,
            "max": 2000,
        },
    }

    def __init__(self, *, requester: Requester | None = None) -> None:
        self._requester = requester

    def collect(self, context: ExtCollectorContext) -> ExtCollectorResult:
        today = cn_today()
        if context.target_date != today:
            raise GXQuotesUnsupportedError(
                f"GXQuotes 10005 无历史生效版本，仅允许采集当天，拒绝日期 {context.target_date.isoformat()} 的概念成分"
            )

        raw_max = context.params.get("max_plates") if hasattr(context.params, "get") else None
        max_plates = _nonneg_count(raw_max)
        if max_plates == 0:
            max_plates = None
        if context.is_test and (max_plates is None or max_plates > 2):
            max_plates = 2

        rows, stats, partial_errors = collect_concept_member_rows(
            requester=self._requester,
            max_plates=max_plates,
        )
        # 成分缺失不能解释为退出概念，任何部分失败均保留旧快照。
        if partial_errors:
            raise GXQuotesPayloadError(
                f"部分板块失败，快照不完整，拒绝覆盖原快照: {partial_errors[0]}"
            )
        msg = (
            f"中焯概念当前成分: 扫描 {stats['succeeded_plates']}/{stats['catalog_plates']} 个板块"
            f"（空板块 {stats['empty_plates']} 个），覆盖 {stats['stocks_covered']} 只股票 @ {stats['observed_at']}"
        )
        return ExtCollectorResult(
            rows=tuple(rows),
            message=msg,
            allow_empty=not bool(partial_errors),
            partial_errors=partial_errors,
            replace_partition=True,
        )
