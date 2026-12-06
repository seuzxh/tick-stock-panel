"""公告和滚动资讯只使用离线响应，覆盖采集、分区和回补。"""

import sys
from datetime import date, datetime, time
from types import SimpleNamespace

import polars as pl
import pytest

from app.custom import market_news
from app.custom.market_news import MarketNewsCollector, event_id
from app.data_providers.base import ProviderRequestError
from app.extensions import BACKEND_EXTENSION_API_VERSION, ExtCollectorContext
from app.extensions.registry import BackendExtensionRegistrar, BackendExtensionRegistry
from app.market_time import CN_TZ
from app.services import ext_pull
from app.services.ext_data import ExtConfigStore


class _Response(list):
    def to_dict(self, orient):
        assert orient == "records"
        return self


def test_simultaneous_bulletins_keep_distinct_links():
    stamp = "2025-04-30T00:00:00+08:00"
    a = event_id("cninfo", "https://example.org/1", "季报", stamp)
    assert a == event_id("cninfo", "https://example.org/1", "标题更新", stamp)
    assert a == event_id("cninfo", " HTTPS://EXAMPLE.ORG/1#page=2 ", "季报", stamp)
    assert a != event_id("cninfo", "https://example.org/2", "季报", stamp)
    assert event_id("cls", "", "甲", stamp) != event_id("cls", "", "乙", stamp)
    assert event_id("cls", "", "甲", stamp) != event_id("cls", "", "甲", "2025-05-01")
    assert len(bytes.fromhex(a)) == 32


@pytest.fixture
def news(tmp_path, monkeypatch):
    registry = BackendExtensionRegistry()
    registrar = BackendExtensionRegistrar("market_news", api_version=BACKEND_EXTENSION_API_VERSION)
    market_news.setup(registrar)
    registry.register(registrar)
    registry.freeze()
    state = SimpleNamespace(data_dir=tmp_path, extension_registry=registry)
    market_news.startup(state)
    monkeypatch.setattr(ext_pull.pull_scheduler, "_app_state", state)
    sdk = SimpleNamespace()
    monkeypatch.setitem(sys.modules, "akshare", sdk)
    monkeypatch.setattr(market_news, "availability", lambda: (True, ""))
    monkeypatch.setattr(market_news, "run_isolated", lambda fn, *args, **kw: fn(*args))
    return sdk, ExtConfigStore(tmp_path)


def test_startup_is_disabled_and_preserves_user_parameters(news, tmp_path):
    _, store = news
    configs = {cfg.id: cfg for cfg in store.load_all()}
    assert set(configs) == {"announcements", "stock_news", "research_reports", "market_briefs"}
    assert all(not cfg.pull.enabled and cfg.mode == "timeseries" for cfg in configs.values())
    assert configs["market_briefs"].market_level
    cfg = configs["stock_news"]
    cfg.pull.collector_params["symbols"] = ["000001.SZ"]
    store.upsert(cfg)
    market_news.startup(SimpleNamespace(data_dir=tmp_path))
    assert store.get("stock_news").pull.collector_params["symbols"] == ["000001.SZ"]


def test_empty_selection_and_rolling_backfill_fail_closed(news, tmp_path):
    _, store = news
    cfg = store.get("stock_news")
    ctx = ExtCollectorContext(1, tmp_path, date(2025, 1, 1), cfg.id, params=cfg.pull.collector_params)
    assert MarketNewsCollector().collect(ctx).skipped_reason
    with pytest.raises(ValueError, match="证券"):
        MarketNewsCollector().collect(ExtCollectorContext(
            1, tmp_path, market_news.cn_now().date(), cfg.id, params=cfg.pull.collector_params,
        ))


async def test_no_data_and_missing_sdk_do_not_publish_a_partition(news, tmp_path, monkeypatch):
    sdk, store = news
    cfg = store.get("announcements")
    cfg.pull.collector_params["symbols"] = ["920001.BJ"]
    sdk.stock_zh_a_disclosure_report_cninfo = lambda **kwargs: _Response()
    outcome = await ext_pull.fetch_and_ingest(cfg, tmp_path)
    assert outcome.status == "success" and outcome[0] == 0
    monkeypatch.setattr(market_news, "availability", lambda: (False, "缺少 AKShare"))
    with pytest.raises(ProviderRequestError, match="缺少 AKShare"):
        await ext_pull.fetch_and_ingest(cfg, tmp_path)
    assert not (tmp_path / "ext_data/announcements/timeseries").exists()


async def test_future_reports_and_rolling_history_are_rejected(news, tmp_path, monkeypatch):
    sdk, store = news
    cfg = store.get("stock_news")
    cfg.pull.collector_params["symbols"] = ["000001.SZ"]
    now = datetime(2025, 5, 1, 10, 1, tzinfo=CN_TZ)
    monkeypatch.setattr(market_news, "cn_now", lambda: now)
    sdk.stock_news_em = lambda *, symbol: _Response([
        {"关键词": symbol, "新闻标题": "尚未发布", "发布时间": "2025-05-01 11:00:00"},
    ])
    with pytest.raises(ProviderRequestError, match="时间"):
        await ext_pull.fetch_and_ingest(cfg, tmp_path, now.date())
    with pytest.raises(ValueError, match="滚动"):
        await ext_pull.backfill_history(cfg, tmp_path, now.date(), now.date())
    assert not (tmp_path / "ext_data/stock_news/timeseries").exists()


async def test_announcements_backfill_weekend_retains_success_on_retry(news, tmp_path):
    sdk, store = news
    cfg = store.get("announcements")
    cfg.pull.collector_params["symbols"] = "000001.SZ,600519.SH"
    day = date(2025, 5, 4)

    def announcements(*, symbol, start_date, end_date):
        assert start_date == end_date == "20250504"
        if symbol == "600519" and not retry:
            raise OSError("private upstream URL")
        return _Response([
            {"代码": symbol, "公告标题": "季报", "公告时间": "2025-05-04 00:00:00",
             "公告链接": f"https://example.org/{symbol}/{idx}"}
            for idx in (1, 2)
        ])

    sdk.stock_zh_a_disclosure_report_cninfo = announcements
    retry = False
    first = await ext_pull.backfill_history(cfg, tmp_path, day, day)
    assert first["rows_written"] == 2
    assert "600519.SH" in first["failed"][0]["reason"]
    assert "private" not in str(first)
    retry = True
    second = await ext_pull.backfill_history(cfg, tmp_path, day, day)
    assert second["failed"] == []
    frame = pl.read_parquet(tmp_path / "ext_data/announcements/timeseries/date=2025-05-04/part.parquet")
    assert frame.height == 4
    assert set(frame["symbol"]) == {"000001.SZ", "600519.SH"}
    assert set(frame["time_precision"]) == {"date"}
    assert set(frame["source"]) == {"cninfo"}
    assert set(frame["first_seen_at"]) != set(frame["published_at"])


async def test_rolling_briefs_keep_prior_day_events_and_first_observation(news, tmp_path, monkeypatch):
    sdk, store = news
    cfg = store.get("market_briefs")
    now = datetime(2025, 5, 1, 0, 1, tzinfo=CN_TZ)
    monkeypatch.setattr(market_news, "cn_now", lambda: now)
    sdk.stock_news_global_cls = lambda *, symbol: _Response([
        {"标题": title, "发布时间": time(23, 59), "发布日期": date(2025, 4, 30)}
        for title in ("甲", "乙")
    ])
    sdk.stock_news_global_em = lambda: _Response([
        {"标题": "丙", "发布时间": "2025-05-01 00:00:30", "链接": "https://example.org/3"},
    ])
    outcome = await ext_pull.fetch_and_ingest(cfg, tmp_path, now.date())
    assert outcome.status == "success"
    path = tmp_path / "ext_data/market_briefs/timeseries/date=2025-04-30/part.parquet"
    frame = pl.read_parquet(path)
    assert set(frame["title"]) == {"甲", "乙"}
    assert set(frame["scope"]) == {"market"}
    assert set(frame["symbol"]) == {""}
    assert set(frame["published_at"]) == {"2025-04-30T23:59:00+08:00"}
    assert set(frame["first_seen_at"]) == {now.isoformat()}
    assert pl.read_parquet(path.parent.parent / "date=2025-05-01/part.parquet")["title"].item() == "丙"
    now = now.replace(day=2)
    sdk.stock_news_global_em = lambda: (_ for _ in ()).throw(OSError("private error"))
    outcome = await ext_pull.fetch_and_ingest(cfg, tmp_path, now.date())
    assert outcome.status == "partial"
    assert "private" not in str(outcome.partial_errors)
    assert pl.read_parquet(path).equals(frame)
    assert not (path.parent.parent / "date=2025-05-02").exists()


def test_stock_news_and_report_only_index_selected_stock(news, tmp_path):
    sdk, _ = news
    sdk.stock_news_em = lambda *, symbol: _Response([
        {"关键词": symbol, "新闻标题": "甲", "文章来源": "媒体", "发布时间": "2025-04-30 11:00:11",
         "新闻链接": "https://example.org/1", "新闻内容": "正文"},
        {"关键词": "600519", "新闻标题": "乙", "发布时间": "2025-04-30 11:30:00"},
    ])
    sdk.stock_research_report_em = lambda *, symbol: _Response([
        {"股票代码": symbol, "报告名称": "研报", "机构": "甲机构", "东财评级": "评级",
         "报告PDF链接": "https://example.org/1.pdf", "日期": date(2025, 4, 30)},
    ])
    for kind in ("stock_news", "research_reports"):
        result = MarketNewsCollector().collect(ExtCollectorContext(
            1, tmp_path, market_news.cn_now().date(), kind,
            params={"kind": kind, "symbols": ["000001.SZ"]},
        ))
        assert not result.replace_partition
        row, = result.rows
        assert row["symbol"] == "000001.SZ" and row["asset_type"] == "stock"
        assert row["source"] == "eastmoney"
        assert "正文" not in str(row)
        if kind == "stock_news":
            assert result.partial_errors
            assert row["publisher"] == "媒体"
            assert row["time_precision"] == "second"
        else:
            assert row["publisher"] == "甲机构"
            assert row["rating"] == "评级"
            assert row["time_precision"] == "date"


@pytest.mark.parametrize("symbol", ["399001.SZ", "000001.SH", "510300.SH", "159919.SZ"])
def test_stock_news_rejects_non_stocks_before_access(news, symbol):
    with pytest.raises(ProviderRequestError, match="A 股"):
        market_news._requests("stock_news", [symbol])


def _upstream_error(status):
    import requests
    response = requests.Response()
    response.status_code = status
    raise requests.HTTPError("secret query", response=response)


@pytest.mark.parametrize("status", [401, 403, 429])
def test_worker_reports_only_safe_status(status):
    from app.plugins.sdk_worker import run_isolated

    with pytest.raises(ProviderRequestError, match=str(status)) as exc:
        run_isolated(_upstream_error, status)
    assert "secret" not in str(exc.value)


async def test_rate_limited_announcements_retry_the_collector(news, tmp_path, monkeypatch):
    from app.plugins.sdk_worker import SDKRequestError

    _, store = news
    cfg = store.get("announcements")
    cfg.pull.collector_params["symbols"] = ["600519.SH"]
    calls = []

    def fetch(*args, **kw):
        calls.append(1)
        if len(calls) == 1:
            raise SDKRequestError(429)
        return [], 0

    monkeypatch.setattr(ext_pull, "_BACKFILL_429_WAIT_S", 0)
    monkeypatch.setattr(market_news, "run_isolated", fetch)
    day = date(2025, 5, 4)
    result = await ext_pull.backfill_history(cfg, tmp_path, day, day)
    assert len(calls) == 2
    assert result["empty"] == 1 and not result["failed"]


def _limited_cninfo_call():
    from unittest.mock import patch

    import requests
    from akshare.stock.finance import stock_disclosure_cninfo as cninfo

    from app.plugins.akshare.news import fetch_news

    response = requests.Response()
    response.status_code = 429
    response._content = b"<html>private server detail</html>"
    with patch.object(cninfo, "__get_stock_json", return_value={"600519": "demo"}), \
            patch.object(cninfo.http.requests, "request", return_value=response):
        return fetch_news("announcements", "cninfo", "600519.SH", date(2025, 5, 4))


def test_real_sdk_announcement_html_rate_limit_crosses_worker():
    from importlib.util import find_spec

    from app.plugins.sdk_worker import SDKRequestError, run_isolated

    if find_spec("akshare") is None:
        pytest.skip("requires open-data")
    with pytest.raises(SDKRequestError, match="429") as exc:
        run_isolated(_limited_cninfo_call)
    assert "private" not in str(exc.value)
