"""Translate BaoStock's cumulative back-adjustment chain into dated events."""

import math
import re
from datetime import date, datetime
from decimal import Decimal, DecimalException
from threading import Event

import polars as pl

from app.data_providers.base import ProviderRequestError
from app.market_time import CN_TZ, cn_today

from . import session

_HISTORY_START = date(1990, 12, 19)
_STOCK = re.compile(r"(?:6[08][0-9]{4}\.SH|(?:00|30)[0-9]{4}\.SZ)")
_SCHEMA = {"symbol": pl.String, "trade_date": pl.Date, "ex_factor": pl.Float64}


def supports_adj_factor(symbol: str, asset_type: str) -> bool:
    return asset_type == "stock" and _STOCK.fullmatch(symbol) is not None


def _positive(value: Decimal | None) -> Decimal:
    if value is None or not value.is_finite() or value <= 0:
        raise ValueError("累计因子或前序锚点无效")
    return value


def event_ratio(previous: Decimal | None, current: Decimal) -> Decimal:
    return _positive(_positive(current) / _positive(previous))


def _day(value: date) -> date:
    if isinstance(value, datetime):
        return (value.astimezone(CN_TZ) if value.tzinfo else value).date()
    return value


def _events(symbol: str, start: date, end: date, cancel: Event) -> list[tuple[str, date, float]]:
    code = f"{symbol[-2:].lower()}.{symbol[:6]}"
    # A fixed lookback can miss the anchor after years without distributions.
    records = session.query(
        "query_adjust_factor", code=code, start_date=_HISTORY_START.isoformat(),
        end_date=end.isoformat(), cancel=cancel,
    )
    chain = {}
    for record in records:
        day = date.fromisoformat(record["dividOperateDate"])
        current = _positive(Decimal(record["backAdjustFactor"]))
        if record["code"] != code or not _HISTORY_START <= day <= end:
            raise ValueError("证券或日期不匹配")
        if chain.setdefault(day, current) != current:
            raise ValueError("同日累计因子冲突")

    events = []
    previous = None
    for day, current in sorted(chain.items()):
        # The first unit record is the listing baseline, not an ex-date.
        if day >= start and not (previous is None and current == 1):
            ratio = float(event_ratio(previous, current))
            if not math.isfinite(ratio) or ratio <= 0:
                raise ValueError("单次因子超出存储范围")
            events.append((symbol, day, ratio))
        previous = current
    return events


def get_adj_factors(symbols, start_time, end_time, asset_type, on_chunk_done, *, cancel: Event) -> pl.DataFrame:
    start = _day(start_time) if start_time else _HISTORY_START
    end = _day(end_time) if end_time else cn_today()
    if start > end:
        raise ProviderRequestError("BaoStock 复权因子起止日期无效")
    if asset_type != "stock":
        raise ProviderRequestError(f"BaoStock 暂不支持 {asset_type} 复权因子，仅支持沪深 A 股")
    unique = list(dict.fromkeys(symbols))
    for symbol in unique:
        if not supports_adj_factor(symbol, asset_type):
            raise ProviderRequestError(f"BaoStock 复权因子不支持该证券 {symbol}，仅支持沪深 A 股")
    events = []
    for i, symbol in enumerate(unique, 1):
        try:
            events.extend(_events(symbol, start, end, cancel))
        except ProviderRequestError as exc:
            raise ProviderRequestError(f"BaoStock {symbol} 复权因子请求失败，{exc}") from exc
        except (OSError, KeyError, TypeError, ValueError, DecimalException):
            raise ProviderRequestError(f"BaoStock {symbol} 复权因子请求失败或累计因子链无效") from None
        if on_chunk_done:
            on_chunk_done(i, len(unique))
    return pl.DataFrame(events, schema=_SCHEMA, orient="row")
