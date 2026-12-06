"""将 AKShare 五个资讯接口转换为可序列化的索引行，SDK 仅在请求进程导入。"""

from contextlib import ExitStack
from datetime import date, datetime, time
from functools import wraps
from hashlib import sha256
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.market_time import CN_TZ


def event_id(source: str, url: str, title: str, published_at: str) -> str:
    """原文链接标识同一来源的事件，保留区分公告的查询参数。"""
    if url.strip():
        parts = urlsplit(url.strip())
        query = urlencode(sorted(parse_qsl(parts.query, keep_blank_values=True)))
        canonical = urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, query, ""))
        key = (source, canonical)
    else:
        key = (source, title.strip(), published_at)
    return sha256("\0".join(key).encode()).hexdigest()


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _publication(value, kind: str) -> tuple[datetime, str]:
    raw = str(value).strip()
    stamp = datetime.fromisoformat(raw)
    stamp = stamp.astimezone(CN_TZ) if stamp.tzinfo else stamp.replace(tzinfo=CN_TZ)
    if len(raw) == 10 or (kind == "announcements" and stamp.time() == time.min):
        precision = "date"
    else:
        precision = "minute" if len(raw) == 16 else "second"
    return stamp, precision


def fetch_news(kind: str, source: str, symbol: str, day: date) -> tuple[list[dict], int]:
    import akshare as ak

    # Runs in a disposable worker. CNInfo and Eastmoney can call .json()
    # directly, losing the status of HTML error pages before raising.
    http = getattr(getattr(ak, "utils", None), "http", None)
    with ExitStack() as restore:
        if http is not None:
            for name in ("request", "curl_get", "curl_post"):
                original = getattr(http, name, None)
                if original is not None:
                    restore.callback(setattr, http, name, original)
                    setattr(http, name, _checked(original))
        return _read_news(ak, kind, source, symbol, day)


def _checked(request):
    @wraps(request)
    def send(*args, **kwargs):
        response = request(*args, **kwargs)
        if response.status_code in (401, 403, 429):
            from app.plugins.sdk_worker import SDKRequestError

            raise SDKRequestError(response.status_code)
        return response

    return send


def _read_news(ak, kind: str, source: str, symbol: str, day: date):
    code = symbol.partition(".")[0]
    if kind == "announcements":
        compact = day.strftime("%Y%m%d")
        frame = ak.stock_zh_a_disclosure_report_cninfo(
            symbol=code, start_date=compact, end_date=compact,
        )
        code_key, title_key, time_key, link_key = "代码", "公告标题", "公告时间", "公告链接"
    elif kind == "stock_news":
        frame = ak.stock_news_em(symbol=code)
        code_key, title_key, time_key, link_key = "关键词", "新闻标题", "发布时间", "新闻链接"
    elif kind == "research_reports":
        frame = ak.stock_research_report_em(symbol=code)
        code_key, title_key, time_key, link_key = "股票代码", "报告名称", "日期", "报告PDF链接"
    elif source == "cls":
        frame = ak.stock_news_global_cls(symbol="全部")
        code_key, title_key, time_key, link_key = "", "标题", "发布时间", ""
    else:
        frame = ak.stock_news_global_em()
        code_key, title_key, time_key, link_key = "", "标题", "发布时间", "链接"

    rows = []
    invalid = 0
    for item in frame.to_dict("records"):
        title = _text(item.get(title_key))
        if not title or (code_key and _text(item.get(code_key)) != code):
            invalid += 1
            continue
        raw_time = item.get(time_key)
        if source == "cls":
            raw_time = f"{item.get('发布日期')} {raw_time}"
        url = _text(item.get(link_key))
        try:
            stamp, precision = _publication(raw_time, kind)
            published_at = stamp.isoformat()
            identity = event_id(source, url, title, published_at)
        except ValueError:
            invalid += 1
            continue
        if stamp.date() > day or (kind == "announcements" and stamp.date() != day):
            invalid += 1
            continue
        rows.append({
            "scope": "stock" if symbol else "market",
            "asset_type": "stock" if symbol else "",
            "symbol": symbol,
            "event_id": identity,
            "source": source,
            "title": title,
            "url": url,
            "publisher": _text(item.get("文章来源")) or _text(item.get("机构")),
            "rating": _text(item.get("东财评级")),
            "published_at": published_at,
            "time_precision": precision,
        })
    return rows, invalid
