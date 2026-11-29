"""GXQuotes 10002/501 → TSP 原价分钟契约；不持有行情缓存。"""
import math
import os
import re
import threading
import time
from datetime import datetime
from datetime import time as wall_time
from types import SimpleNamespace
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx
import polars as pl

from app.data_providers.base import ProviderRequestError

CN = ZoneInfo("Asia/Shanghai")
SCHEMA = {"symbol": pl.String, "datetime": pl.Datetime("us"),
          **dict.fromkeys(("open", "high", "low", "close", "volume", "amount"), pl.Float64)}
_LOCK = threading.Lock()
_LAST_REQUEST = 0.0


def _now():
    return datetime.now(CN).replace(tzinfo=None)


def _wall(value):
    return value.astimezone(CN).replace(tzinfo=None) if value.tzinfo else value


def _throttle():
    global _LAST_REQUEST
    with _LOCK:
        delay = 0.1 - (time.monotonic() - _LAST_REQUEST)
        if delay > 0:
            time.sleep(delay)
        _LAST_REQUEST = time.monotonic()


def availability():
    try:
        url = urlsplit(os.environ.get("GXQUOTES_BASE_URL", ""))
        valid = url.scheme in {"http", "https"} and bool(url.hostname)
        valid = valid and not (url.username or url.password or url.query or url.fragment)
    except ValueError:
        valid = False
    return valid, "已配置" if valid else "请配置有效的 GXQUOTES_BASE_URL（不含凭据或查询参数）"


def _parse(item, symbol):
    try:
        stamp = str(item["Time"])
        if len(stamp) != 14 or not stamp.isascii() or not stamp.isdigit():
            raise ValueError
        dt = datetime.strptime(stamp, "%Y%m%d%H%M%S")
        t = dt.time()
        if dt.second or not (wall_time(9, 31) <= t <= wall_time(11, 30)
                             or wall_time(13, 1) <= t <= wall_time(15)):
            raise ValueError
        values = {}
        for key, raw, scale in (("open", "OpenPrice", 1e6), ("high", "HighPrice", 1e6),
                                ("low", "LowPrice", 1e6), ("close", "ClosePrice", 1e6),
                                ("volume", "PeriodVolume", 100), ("amount", "PeriodTurnover", 1e4)):
            value = item.get(raw)
            if value is None and key == "amount":
                values[key] = None
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError
            if not math.isfinite(value) or value < 0:
                raise ValueError
            values[key] = value / scale
        if not (0 < values["low"] <= min(values["open"], values["close"])
                <= max(values["open"], values["close"]) <= values["high"]):
            raise ValueError
        return {"symbol": symbol, "datetime": dt, **values}
    except (KeyError, TypeError, ValueError, OverflowError):
        raise ProviderRequestError("GXQuotes 分钟字段或时间无效") from None


class Provider:
    name = "gxquotes_minute"

    def __init__(self):
        ok, reason = availability()
        if not ok:
            raise ProviderRequestError(reason)
        self.config = SimpleNamespace(datasets={"minute": {}})
        self._url = os.environ["GXQUOTES_BASE_URL"].rstrip("/") + "/reqxml"
        self._client = httpx.Client(timeout=10, follow_redirects=False)

    def close(self):
        self._client.close()

    def _request(self, params):
        _throttle()
        try:
            response = self._client.get(self._url, params=params)
            response.raise_for_status()
            raw = response.json()
        except (httpx.HTTPError, ValueError):
            # HTTP 异常可能含私有地址；只交付固定错误信息。
            raise ProviderRequestError("GXQuotes 分钟请求失败，请稍后重试") from None
        if not isinstance(raw, dict) or str(raw.get("ErrorNo", "")) != "0":
            raise ProviderRequestError("GXQuotes 分钟业务响应异常")
        data = raw.get("Min1KLine")
        if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], list):
            raise ProviderRequestError("GXQuotes 分钟响应结构无效")
        if len(data[0]) > 1500:
            raise ProviderRequestError("GXQuotes 分钟响应超过单页上限")
        return raw

    def _symbol_frame(self, symbol, start, end, progress):
        code, suffix = symbol.split(".")
        params = {"Action": 10002, "code": code, "market": {"SH": 1, "SZ": 0}[suffix],
                  "klinetype": "501", "cqtype": 0, "props": "0|1|2|3|4|191|190|519",
                  "outtype": 1, "rights": 0, "Route": 1, "501.count": -1500}
        rows, cursors = {}, set()
        first_expected = max(start, datetime.combine(start.date(), wall_time(9, 31)))
        for _ in range(20):
            progress()
            raw = self._request(params)
            items = raw["Min1KLine"][0]
            if not items:
                if cursors:
                    raise ProviderRequestError("GXQuotes 分钟历史覆盖不足，后续分页为空")
                break
            parsed = [_parse(item, symbol) for item in items]
            for row in parsed:
                stamp = row["datetime"]
                if start <= stamp <= end:
                    if stamp in rows and rows[stamp] != row:
                        raise ProviderRequestError("GXQuotes 分钟重复时间的数据冲突")
                    rows[stamp] = row
            if min(row["datetime"] for row in parsed) <= first_expected:
                break
            locator = raw.get("501.locator")
            if not (isinstance(locator, list) and len(locator) == 1
                    and isinstance(locator[0], list) and len(locator[0]) == 1
                    and isinstance(locator[0][0], (str, int))):
                raise ProviderRequestError("GXQuotes 分钟历史覆盖不足，无法继续分页")
            cursor = str(locator[0][0])
            if not cursor or cursor in cursors:
                raise ProviderRequestError("GXQuotes 分钟分页未推进")
            cursors.add(cursor)
            params["501.locator"] = cursor
        else:
            raise ProviderRequestError("GXQuotes 分钟达到分页上限，历史覆盖未完成")
        return pl.DataFrame([rows[key] for key in sorted(rows)], schema=SCHEMA)

    def iter_minute(self, symbols, start_time, end_time, asset_type="stock", freq="1m",
                    on_chunk_done=None):
        if asset_type != "stock" or freq != "1m":
            raise ProviderRequestError("GXQuotes 仅支持沪深个股一分钟 K")
        symbols = list(dict.fromkeys(symbols))
        if any(not isinstance(s, str) or not re.fullmatch(r"(?:6[0-9]{5}\.SH|(?:00[0-3]|30[01])[0-9]{3}\.SZ)", s)
               for s in symbols):
            raise ProviderRequestError("GXQuotes 仅支持显式沪深个股证券键")
        now = _now().replace(second=0, microsecond=0)
        start = _wall(start_time) if start_time else now.replace(hour=0, minute=0)
        end = min(_wall(end_time), now) if end_time else now
        if start_time and end_time and _wall(start_time) > _wall(end_time):
            raise ProviderRequestError("分钟开始时间不能晚于结束时间")
        if start > end:
            return
        for index, symbol in enumerate(symbols):
            def progress(index=index):
                if on_chunk_done:
                    on_chunk_done(index, len(symbols))
            yield self._symbol_frame(symbol, start, end, progress)
            if on_chunk_done:
                on_chunk_done(index + 1, len(symbols))

    def get_minute(self, symbols, start_time, end_time, asset_type="stock",
                   on_chunk_done=None, freq="1m"):
        frames = list(self.iter_minute(symbols, start_time, end_time, asset_type, freq,
                                       on_chunk_done))
        return pl.concat(frames) if frames else pl.DataFrame(schema=SCHEMA)
