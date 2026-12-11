"""BaoStock reference queries. Never infer a missing day or use a different period."""

import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from threading import Event

from app.data_providers.base import ProviderRequestError

from .session import query

_POOLS = {"CSI300": "query_hs300_stocks", "CSI500": "query_zz500_stocks", "SSE50": "query_sz50_stocks"}
_STOCK = re.compile(r"(?:6[0-9]{5}\.SH|[03][0-9]{5}\.SZ)")


def trading_day_on(day: date, *, cancel: Event | None = None) -> bool | None:
    stamp = day.isoformat()
    try:
        rows = query("query_trade_dates", start_date=stamp, end_date=stamp, cancel=cancel)
    except (ProviderRequestError, OSError):
        return None
    flags = {row.get("is_trading_day") for row in rows if row.get("calendar_date") == stamp}
    if flags == {"1"}:
        return True
    if flags == {"0"}:
        return False
    return None


def trading_days(start: date, end: date, *, cancel: Event | None = None) -> set[date] | None:
    """Inclusive open days, only when BaoStock accounts for every requested date."""
    try:
        rows = query(
            "query_trade_dates", start_date=start.isoformat(), end_date=end.isoformat(), cancel=cancel,
        )
        flags = {}
        for row in rows:
            stamp, flag = row.get("calendar_date"), row.get("is_trading_day")
            day = date.fromisoformat(stamp)
            if stamp != day.isoformat() or not start <= day <= end or flag not in ("0", "1"):
                return None
            if day in flags and flags[day] != flag:
                return None
            flags[day] = flag
    except (ProviderRequestError, OSError, AttributeError, TypeError, ValueError):
        return None
    if len(flags) != (end - start).days + 1:
        return None
    return {day for day, flag in flags.items() if flag == "1"}


def constituents(pool_id: str, day: date, *, cancel: Event | None = None) -> list[str]:
    if pool_id not in _POOLS:
        raise ValueError("不支持的指数成分池")
    stamp = day.isoformat()
    rows = query(_POOLS[pool_id], date=stamp, cancel=cancel)
    symbols = set()
    # All three indices publish a weekly snapshot on Monday.
    monday = (day - timedelta(days=day.weekday())).isoformat()
    for row in rows:
        if row.get("updateDate") != monday:
            return []
        market, _, code = str(row.get("code")).partition(".")
        symbol = f"{code}.{market.upper()}"
        if not _STOCK.fullmatch(symbol) or (pool_id == "SSE50" and market != "sh"):
            return []
        symbols.add(symbol)
    return sorted(symbols)


def _shares(value: object) -> int:
    count = Decimal(str(value))
    if not count.is_finite() or not 0 < count < 2**63 or count != count.to_integral_value():
        raise ValueError("股数无效")
    return int(count)


def quarter_shares(symbol: str, year: int, quarter: int, *, cancel: Event | None = None) -> dict:
    """Read the exact quarter for verification only. Counts are shares, not lots."""
    if not _STOCK.fullmatch(symbol) or quarter not in (1, 2, 3, 4):
        raise ValueError("不支持的证券或季度")
    period = date(year, quarter * 3, (31, 30, 30, 31)[quarter - 1])
    code = f"{symbol[-2:].lower()}.{symbol[:6]}"
    rows = query("query_profit_data", code=code, year=year, quarter=quarter, cancel=cancel)
    if len(rows) != 1:
        return {}
    row = rows[0]
    if row.get("code") != code or row.get("statDate") != period.isoformat():
        return {}
    try:
        announcement = date.fromisoformat(row["pubDate"])
        total = _shares(row["totalShare"])
        floating = _shares(row["liqaShare"])
    except (KeyError, TypeError, ValueError, InvalidOperation):
        return {}
    if announcement < period or floating > total:
        return {}
    return {
        "symbol": symbol, "asset_type": "stock", "period_end": period, "announce_date": announcement,
        "total_shares": total, "float_shares": floating, "float_scope": "circulating_total",
    }
