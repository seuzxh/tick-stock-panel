"""Validate iFinD's cumulative price chain and project only dated changes."""

import re
from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta
from decimal import Context, Decimal, DecimalException, localcontext
from functools import lru_cache
from math import isfinite
from threading import Event

import polars as pl

from app.data_providers.base import ProviderRequestError
from app.data_providers.rate_limits import apply_safety_rpm, chunked, sleep_between_batches
from app.market_time import CN_TZ

from .client import IFindClient, IFindError

_FACTOR = "ths_af2_stock"
_LISTED = "ths_listed_date_stock"
_STOCK = re.compile(r"(?:60|68)[0-9]{4}\.SH|(?:00|30)[0-9]{4}\.SZ")
_BATCH_SIZE = 50
_WINDOW_DAYS = 366
_RPM = apply_safety_rpm(10 * 60)
_SCHEMA = {"symbol": pl.String, "trade_date": pl.Date, "ex_factor": pl.Float64}


def supports_adj_factor(symbol: str, asset_type: str) -> bool:
    return asset_type == "stock" and isinstance(symbol, str) and _STOCK.fullmatch(symbol) is not None


def _day(value: date | datetime) -> date:
    if isinstance(value, datetime):
        return (value.astimezone(CN_TZ) if value.tzinfo else value).date()
    if type(value) is date:
        return value
    raise ProviderRequestError("iFinD 复权因子起止日期无效")


def _parse_day(value, *, compact: bool = False) -> date:
    if isinstance(value, str):
        try:
            day = date.fromisoformat(value)
        except ValueError:
            pass
        else:
            canonical = day.isoformat()
            if value == (canonical.replace("-", "") if compact else canonical):
                return day
    raise IFindError("response")


def _groups(payload: dict, symbols: list[str]) -> dict[str, dict]:
    groups = payload.get("tables")
    if not isinstance(groups, list):
        raise IFindError("response")
    requested = set(symbols)
    result = {}
    for group in groups:
        symbol = group.get("thscode") if isinstance(group, dict) else None
        if not isinstance(symbol, str) or symbol not in requested or symbol in result:
            raise IFindError("response")
        result[symbol] = group
    if result.keys() != requested:
        raise IFindError("response")
    return result


def _values(group: dict, field: str) -> list:
    table = group.get("table")
    values = table.get(field) if isinstance(table, dict) else None
    if not isinstance(values, list):
        raise IFindError("response")
    return values


def _listing_dates(payload: dict, symbols: list[str], as_of: date) -> dict[str, date]:
    result = {}
    for symbol, group in _groups(payload, symbols).items():
        values = _values(group, _LISTED)
        if len(values) != 1:
            raise IFindError("response")
        day = _parse_day(values[0], compact=True)
        if day > as_of:
            raise IFindError("response")
        result[symbol] = day
    return result


def _series(group: dict, market_days: set[date], listed: date) -> dict[date, Decimal]:
    times = group.get("time")
    values = _values(group, _FACTOR)
    if not isinstance(times, list) or len(times) != len(values):
        raise IFindError("response")
    series = {}
    for raw_day, value in zip(times, values, strict=True):
        day = _parse_day(raw_day)
        if day not in market_days:
            raise IFindError("response")
        if day < listed and value is None:
            continue
        if day < listed or type(value) not in (int, Decimal):
            raise IFindError("response")
        factor = Decimal(value)
        if (not factor.is_finite() or factor <= 0 or (day == listed and factor != 1)
                or series.setdefault(day, factor) != factor):
            raise IFindError("response")
    if series.keys() != {day for day in market_days if day >= listed}:
        raise IFindError("response")
    return series


def _event_ratio(current: Decimal, previous: Decimal) -> float:
    # Do not round the cumulative inputs or use the caller's ambient Decimal context.
    with localcontext(Context(prec=34)):
        ratio = float(current / previous)
    if not isfinite(ratio) or ratio <= 0:
        raise IFindError("response")
    return ratio


def _previous_day(calendar: Callable[[date, date], set[date]], start: date) -> date:
    # Grow a bounded lookback for long holidays. Never infer weekdays or an
    # exchange session from start minus one calendar day.
    end = start - timedelta(days=1)
    for lookback in (14, 60, 366):
        first = date.fromordinal(max(1, start.toordinal() - lookback))
        days = calendar(first, end)
        if days:
            return max(days)
        if first == date.min:
            break
        end = first - timedelta(days=1)
    raise IFindError("response")


def _batch_events(
    request: Callable[[str, dict], dict], calendar: Callable[[date, date], set[date]],
    listed: dict[str, date], start: date, end: date,
) -> Iterator[tuple[str, date, float]]:
    previous_day = None
    previous_values: dict[str, Decimal] = {}
    while start <= end:
        stop = min(end, start + timedelta(days=_WINDOW_DAYS - 1))
        days = sorted(calendar(start, stop))
        day_set = set(days)
        if any(start <= listed_day <= stop and listed_day not in day_set for listed_day in listed.values()):
            raise IFindError("response")
        if days:
            active = [symbol for symbol, listed_day in listed.items() if listed_day <= days[-1]]
            anchored = any(listed[symbol] < days[0] for symbol in active)
            if anchored and previous_day is None:
                previous_day = _previous_day(calendar, start)
            if anchored and any(previous_day < listed[symbol] < days[0] for symbol in active):
                raise IFindError("response")
            query_start = previous_day if anchored else days[0]
            if anchored:
                day_set.add(previous_day)
            payload = request("date_sequence", {
                "codes": ",".join(active), "startdate": query_start.isoformat(), "enddate": days[-1].isoformat(),
                "functionpara": {"Interval": "D", "Days": "Tradedays", "Fill": "Blank"},
                "indipara": [{"indicator": _FACTOR, "indiparams": []}],
            })
            for symbol, group in _groups(payload, active).items():
                series = _series(group, day_set, listed[symbol])
                previous = series.get(previous_day)
                if symbol in previous_values and previous_values[symbol] != previous:
                    raise IFindError("response")
                for day in days:
                    if day < listed[symbol]:
                        continue
                    current = series[day]
                    if previous is None and day != listed[symbol]:
                        raise IFindError("response")
                    if previous is not None and current != previous:
                        yield symbol, day, _event_ratio(current, previous)
                    previous = current
                previous_values[symbol] = series[days[-1]]
            previous_day = days[-1]
        if stop == end:
            break
        start = stop + timedelta(days=1)


def fetch_adj_factors(
    client: IFindClient, trading_days: Callable[[date, date], set[date]], symbols: list[str],
    start_time: date | datetime | None, end_time: date | datetime | None, *, asset_type: str,
    as_of: date, on_chunk_done: Callable[[int, int], None] | None, cancel: Event | None,
) -> pl.DataFrame:
    """Read bounded windows. No frames are visible until all batches validate."""
    if asset_type != "stock" or any(not supports_adj_factor(symbol, asset_type) for symbol in symbols):
        raise ProviderRequestError("iFinD 复权因子暂仅支持使用标准代码的沪深 A 股")
    start = _day(start_time) if start_time is not None else None
    end = _day(end_time) if end_time is not None else as_of
    if end > as_of or (start is not None and start > end):
        raise ProviderRequestError("iFinD 复权因子起止日期无效")

    def check_cancel() -> None:
        if cancel is not None and cancel.is_set():
            raise ProviderRequestError("iFinD 复权因子请求已取消")

    def pace() -> None:
        check_cancel()
        # Use the shared process-local budget even for the first request of a call.
        sleep_between_batches(1, _RPM)
        check_cancel()

    def request(endpoint: str, body: dict) -> dict:
        pace()
        result = client.request(endpoint, body)
        check_cancel()
        return result

    @lru_cache(maxsize=128)
    def calendar(first: date, last: date) -> set[date]:
        pace()
        return trading_days(first, last)

    batches = chunked(list(dict.fromkeys(symbols)), _BATCH_SIZE)
    events = []
    failure_status = None
    failure_kind = None
    try:
        for index, batch in enumerate(batches, 1):
            payload = request("basic_data_service", {
                "codes": ",".join(batch), "indipara": [{"indicator": _LISTED, "indiparams": []}],
            })
            listed = _listing_dates(payload, batch, as_of)
            first_listing = min(listed.values())
            first = first_listing if start is None else max(start, first_listing)
            if first <= end:
                events.extend(_batch_events(request, calendar, listed, first, end))
            check_cancel()
            if on_chunk_done is not None:
                on_chunk_done(index, len(batches))
        check_cancel()
        return pl.DataFrame(events, schema=_SCHEMA, orient="row").sort(["symbol", "trade_date"])
    except IFindError as error:
        failure_status = error.status_code
        failure_kind = error.kind
    except (DecimalException, OverflowError):
        pass
    # Do not chain parsing or upstream errors containing untrusted request/response details.
    wrapped = ProviderRequestError("iFinD 复权因子查询失败，请检查授权、历史范围及累计因子覆盖")
    wrapped.status_code = failure_status
    wrapped.error_kind = failure_kind
    raise wrapped
