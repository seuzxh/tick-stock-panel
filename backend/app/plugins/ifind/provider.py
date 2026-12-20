"""iFinD China A-share calendar, price factors, and internal financial adapters."""

from datetime import date, datetime, timedelta
from threading import Event
from types import SimpleNamespace

import polars as pl

from app.market_time import cn_today

from .client import IFindClient, IFindError
from .credentials import get_refresh_token
from .factors import fetch_adj_factors, supports_adj_factor
from .financials import fetch_financials
from .metrics import fetch_metrics

# This is the shared A-share calendar in TSP, not a cross-market calendar.
_A_SHARE_MARKET = "212001"


def availability() -> tuple[bool, str]:
    """Registration is a local configuration check, never a network probe."""
    if get_refresh_token():
        return True, "ok"
    return False, "缺少 iFinD refresh token（可直接填写或配置 IFIND_API_KEY）"


def probe_api_key(api_key: str) -> tuple[bool, str]:
    """Test the candidate refresh token and calendar permission without saving it."""
    # A small recent window spans holidays without assuming any weekday is open.
    end = cn_today() - timedelta(days=1)
    start = end - timedelta(days=29)
    try:
        with IFindClient(refresh_token=api_key) as client:
            if Provider(client=client).trading_days(start, end):
                return True, "ok"
    except IFindError as error:
        return False, str(error)
    return False, "iFinD 交易日历未返回预期的交易日"


class Provider:
    name = "ifind"

    def __init__(self, *, client: IFindClient | None = None, cancel: Event | None = None):
        self.config = SimpleNamespace(datasets={"adj_factor": None, "financial": None})
        self._client = client if client is not None else IFindClient()
        self._cancel = cancel

    def close(self) -> None:
        self._client.close()

    supports_adj_factor = staticmethod(supports_adj_factor)

    def get_adj_factors(
        self, symbols: list[str], start_time: date | datetime | None = None,
        end_time: date | datetime | None = None, asset_type: str = "stock", on_chunk_done=None,
    ) -> pl.DataFrame:
        """Fetch dated price changes, not cash or share adjustment events."""
        return fetch_adj_factors(
            self._client, self.trading_days, symbols, start_time, end_time,
            asset_type=asset_type, as_of=cn_today(), on_chunk_done=on_chunk_done, cancel=self._cancel,
        )

    def get_factor_details(self, symbol: str, year: int) -> list[dict]:
        from .actions import fetch_factor_details

        return fetch_factor_details(self._client, self.trading_days, symbol, year, as_of=cn_today())

    def get_financials(
        self, table: str, symbols: list[str], latest_only: bool = True,
    ) -> pl.DataFrame:
        """Fetch statement data through the internal adapter."""
        if table == "shares":
            return pl.DataFrame()
        if table == "metrics":
            return fetch_metrics(
                self._client, symbols, as_of=cn_today(), trading_days=self.trading_days,
            )
        return fetch_financials(
            self._client, table, symbols, latest_only=latest_only, as_of=cn_today(),
        )

    def trading_days(self, start: date, end: date) -> set[date]:
        """Inclusive range. An explicit empty list means no open dates in it."""
        if type(start) is not date or type(end) is not date or end < start:
            raise ValueError("无效的交易日历查询区间")
        payload = self._client.request("get_trade_dates", {
            "marketcode": _A_SHARE_MARKET,
            "startdate": start.isoformat(),
            "enddate": end.isoformat(),
            "functionpara": {"mode": "1", "dateType": "0", "period": "D", "dateFormat": "0"},
        })
        tables = payload.get("tables")
        values = tables.get("time") if isinstance(tables, dict) else None
        if not isinstance(values, list):
            raise IFindError("response")
        days = set()
        for value in values:
            try:
                day = date.fromisoformat(value)
            except (TypeError, ValueError):
                day = None
            if day is None or value != day.isoformat() or not start <= day <= end or day in days:
                raise IFindError("response")
            days.add(day)
        return days

    def trading_day_on(self, day: date) -> bool | None:
        try:
            return day in self.trading_days(day, day)
        except IFindError:
            return None
