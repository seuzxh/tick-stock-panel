from __future__ import annotations

import math
import threading
import time
from datetime import date, datetime

import httpx

_MARKETS = {"SH": 1, "SZ": 0, "BJ": 103}
_REQUIRED_KLINE_FIELDS = {
    "Time", "OpenPrice", "HighPrice", "LowPrice", "ClosePrice", "PeriodVolume", "PeriodTurnover",
}


class GXQuotesError(RuntimeError):
    def __init__(self, message: str, error_no=None):
        super().__init__(message)
        self.error_no = error_no


class GXQuotesClient:
    def __init__(self, base_url: str, *, session=None):
        if not base_url or not base_url.strip():
            raise GXQuotesError("未配置 KLINE_API_BASE_URL")
        self._url = f"{base_url.rstrip('/')}/reqxml"
        self._session = session or httpx.Client(timeout=15)
        self._lock = threading.Lock()
        self._next_request = 0.0

    def close(self):
        self._session.close()

    def request(self, params: dict, *, accept_error_nos=()) -> dict:
        for attempt in range(3):
            with self._lock:
                delay = self._next_request - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
                self._next_request = time.monotonic() + 0.1
            try:
                response = self._session.get(self._url, params={**params, "outtype": 1})
                response.raise_for_status()
                payload = response.json()
                break
            except httpx.TransportError as exc:
                if attempt == 2:
                    raise GXQuotesError("行情网关连接或响应解析失败") from exc
                time.sleep(0.2 * (attempt + 1))
            except (httpx.HTTPError, ValueError) as exc:
                raise GXQuotesError("行情网关连接或响应解析失败") from exc
        if not isinstance(payload, dict):
            raise GXQuotesError("行情网关响应格式错误")
        error_no = payload.get("ErrorNo", 0)
        if str(error_no) not in {"0", "None", *[str(value) for value in accept_error_nos]}:
            raise GXQuotesError(f"行情网关返回错误（ErrorNo={error_no}）", error_no=error_no)
        return payload

    @staticmethod
    def split_symbol(symbol: str) -> tuple[str, int]:
        code, separator, exchange = symbol.upper().partition(".")
        if not separator or exchange not in _MARKETS or len(code) != 6 or not code.isdigit():
            raise GXQuotesError(f"无效证券代码：{symbol}")
        return code, _MARKETS[exchange]

    def daily(self, symbol: str, start: date, end: date) -> list[dict]:
        if start > end:
            raise GXQuotesError("结束日期不能早于开始日期")
        code, market = self.split_symbol(symbol)
        rows_by_date = {}
        for year in range(start.year, end.year + 1):
            window_start = max(start, date(year, 1, 1))
            window_end = min(end, date(year, 12, 31))
            payload = self.request({
                "Action": 10002,
                "code": code,
                "market": market,
                "klinetype": 500,
                "cqtype": 0,
                "props": "0|1|2|3|4|191|190|519",
                "rights": 0,
                "Route": 1,
                "begindate": int(window_start.strftime("%Y%m%d")),
                "enddate": int(window_end.strftime("%Y%m%d")),
            })
            groups = payload.get("DayKLine", [])
            if groups == []:
                continue
            if not isinstance(groups, list) or len(groups) != 1 or not isinstance(groups[0], list):
                raise GXQuotesError("日K响应结构错误")
            for item in groups[0]:
                if not isinstance(item, dict) or not item.keys() >= _REQUIRED_KLINE_FIELDS:
                    raise GXQuotesError("日K响应字段缺失")
                day = self._parse_day(item)
                if window_start <= day <= window_end:
                    rows_by_date[day] = item
        return [self._convert_row(item) for _, item in sorted(rows_by_date.items())]

    @staticmethod
    def _parse_day(item: dict) -> date:
        try:
            raw_time = str(item["Time"])
            if len(raw_time) != 14 or not raw_time.isdigit():
                raise ValueError
            return datetime.strptime(raw_time, "%Y%m%d%H%M%S").date()
        except (TypeError, ValueError) as exc:
            raise GXQuotesError("日K响应日期无效") from exc

    def _convert_row(self, item: dict) -> dict:
        try:
            values = [float(item[key]) for key in _REQUIRED_KLINE_FIELDS - {"Time"}]
            if not all(math.isfinite(value) for value in values):
                raise ValueError
            row = {
                "date": self._parse_day(item),
                "open": float(item["OpenPrice"]) / 1_000_000,
                "high": float(item["HighPrice"]) / 1_000_000,
                "low": float(item["LowPrice"]) / 1_000_000,
                "close": float(item["ClosePrice"]) / 1_000_000,
                "volume": float(item["PeriodVolume"]) / 100,
                "amount": float(item["PeriodTurnover"]) / 10_000,
            }
        except (TypeError, ValueError) as exc:
            raise GXQuotesError("日K响应数值无效") from exc
        if row["volume"] < 0 or row["amount"] < 0:
            raise GXQuotesError("日K响应量额不能为负数")
        return row
