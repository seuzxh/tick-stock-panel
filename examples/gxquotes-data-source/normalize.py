"""GXQuotes gateway units -> TSP v1. Protocol baseline: GXQuotes b3a6a896."""

from __future__ import annotations

import math
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import polars as pl

MARKETS = {"SH": 1, "SZ": 0, "BJ": 103}
SHANGHAI = ZoneInfo("Asia/Shanghai")
BAR_FIELDS = {"open": "OpenPrice", "high": "HighPrice", "low": "LowPrice", "close": "ClosePrice"}


class DataError(ValueError):
    """Malformed or incomplete vendor data; never replace it with zeroes."""


def split_symbol(value: str) -> tuple[str, int]:
    match = re.fullmatch(r"([0-9]{6})\.(SH|SZ|BJ)", value)
    if not match:
        raise DataError("Expected explicit symbol such as 000001.SZ")
    return match[1], MARKETS[match[2]]


def symbol(code, market) -> str:
    suffix = {v: k for k, v in MARKETS.items()}.get(market)
    if suffix is None or not re.fullmatch(r"[0-9]{6}", str(code)):
        raise DataError("Unknown security market or code")
    return f"{code}.{suffix}"


def number(value, scale=1, *, optional=False):
    if value is None and optional:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise DataError("Missing or non-finite numeric field")
    return value / scale


def wall_time(value) -> datetime:
    if not re.fullmatch(r"[0-9]{14}", str(value)):
        raise DataError("Invalid exchange datetime")
    try:
        return datetime.strptime(str(value), "%Y%m%d%H%M%S")
    except ValueError:
        raise DataError("Invalid exchange datetime") from None


def identities(data: dict) -> list[str]:
    codes, markets = data.get("StockCode"), data.get("MarketSN")
    if not isinstance(codes, list) or not isinstance(markets, list) or len(codes) != len(markets):
        raise DataError("Invalid security identity arrays")
    out = [symbol(c, m) for c, m in zip(codes, markets, strict=True)]
    if len(out) != len(set(out)):
        raise DataError("Duplicate security identities")
    return out


def quotes(data: dict) -> list[dict]:
    symbols = identities(data)
    required = dict(
        last_price=("QuoteLast", 1e6),
        prev_close=("PreClose", 1e6),
        open=("Open", 1e6),
        high=("High", 1e6),
        low=("Low", 1e6),
        volume=("Volume", 100),
    )
    optional = dict(
        amount=("Turnover", 1e4),
        change_pct=("PxChgPct", 1e5),
        turnover_rate=("TurnoverRate", 1e5),
        change_amount=("PxChg", 1e6),
    )
    for key in [
        *(v[0] for v in required.values()),
        *(v[0] for v in optional.values()),
        "StockName",
        "HQDateTime",
        "NowTrdPhase",
        "Instrument",
        "SuspFlag",
    ]:
        if key not in data and key not in [v[0] for v in required.values()]:
            continue
        if not isinstance(data.get(key), list) or len(data[key]) != len(symbols):
            raise DataError("Missing or truncated quote column")
    out = []
    for i, sym in enumerate(symbols):
        row = {"symbol": sym, "name": data.get("StockName", [None] * len(symbols))[i]}
        halted = data.get("NowTrdPhase", [None] * len(symbols))[i] == 4 or data.get(
            "SuspFlag", [None] * len(symbols)
        )[i] in (2, 3, 4, 98, 99)
        for field, (key, scale) in required.items():
            value = data[key][i]
            if halted and field in ("open", "high", "low", "volume") and value == -999999:
                value = None
            row[field] = number(
                value, scale, optional=halted and field in ("open", "high", "low", "volume")
            )
            if row[field] is not None and row[field] < 0:
                raise DataError("Negative quote value")
        for field, (key, scale) in optional.items():
            value = data.get(key, [None] * len(symbols))[i]
            row[field] = number(None if value == -999999 else value, scale, optional=True)
        stamp = data.get("HQDateTime", [None] * len(symbols))[i]
        row["timestamp"] = (
            int(wall_time(stamp).replace(tzinfo=SHANGHAI).timestamp() * 1000) if stamp else None
        )
        row["amplitude"] = None
        row["session"] = None
        out.append(row)
    return out


def empty_bars(minute=False) -> pl.DataFrame:
    return pl.DataFrame(
        schema={
            "symbol": pl.String,
            "datetime" if minute else "date": pl.Datetime("us") if minute else pl.Date,
            **dict.fromkeys([*BAR_FIELDS, "volume", "amount"], pl.Float64),
        }
    )


def bar_records(items: list, sym: str, *, minute=False) -> list[dict]:
    split_symbol(sym)
    if not isinstance(items, list):
        raise DataError("Invalid K-line array")
    out = []
    for item in items:
        if not isinstance(item, dict):
            raise DataError("Invalid K-line record")
        stamp = wall_time(item.get("Time"))
        row = {"symbol": sym, "datetime" if minute else "date": stamp if minute else stamp.date()}
        for field, key in BAR_FIELDS.items():
            row[field] = number(item.get(key), 1e6)
            if row[field] < 0:
                raise DataError("Negative K-line price")
        row["volume"] = number(item.get("PeriodVolume"), 100)
        row["amount"] = number(item.get("PeriodTurnover"), 1e4, optional=True)
        if row["volume"] < 0 or (row["amount"] is not None and row["amount"] < 0):
            raise DataError("Negative K-line volume or amount")
        out.append(row)
    return out


def bars(items: list, sym: str, *, minute=False) -> pl.DataFrame:
    out = bar_records(items, sym, minute=minute)
    key = "datetime" if minute else "date"
    return (
        pl.DataFrame(out, schema=empty_bars(minute).schema)
        .unique(subset=["symbol", key], keep="last")
        .sort(key)
    )
