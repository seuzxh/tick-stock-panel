"""交易日三态、无跨源请求、日期边界、缓存恢复及调用方门控测试。"""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from app.config import settings
from app.data_providers import custom
from app.services import preferences, trading_day
from app.services.trading_day import is_trading_day, reset_cache

CN = timezone(timedelta(hours=8))


@pytest.fixture(autouse=True)
def _clean_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(custom, "is_custom_provider", lambda name: name == "fuyao")

    def bundled_provider(name):
        if not custom.is_custom_provider(name):
            raise ValueError("fixture provider unavailable")
        return custom.get_provider(name)

    monkeypatch.setattr(custom, "get_bundled_provider", bundled_provider)
    reset_cache()
    yield
    reset_cache()


def _no_probes(monkeypatch):
    """探测函数替换为爆炸 — 用于验证未被打到。"""
    monkeypatch.setattr(trading_day, "_probe_fuyao", lambda now: (_ for _ in ()).throw(AssertionError("不应探测")))


# ---- 周末零成本直判 ----

def test_weekend_returns_false_without_probing(monkeypatch):
    sat = datetime(2026, 8, 29, 10, 0, tzinfo=CN)  # 周六
    sun = datetime(2026, 8, 30, 10, 0, tzinfo=CN)  # 周日
    _no_probes(monkeypatch)
    assert is_trading_day(sat) is False
    assert is_trading_day(sun) is False


# ---- 探测链优先级 ----

def test_fuyao_calendar_is_authoritative_even_before_open(monkeypatch):
    """fuyao 日历结论无时段依赖: 开盘缓冲窗内也直接生效。"""
    holiday_mon = datetime(2026, 9, 7, 9, 31, tzinfo=CN)  # 周一 (缓冲窗内)
    monkeypatch.setattr(trading_day, "_probe_fuyao", lambda now: False)
    assert is_trading_day(holiday_mon) is False


def test_all_probes_unknown_returns_none(monkeypatch):
    monday = datetime(2026, 9, 7, 10, 0, tzinfo=CN)
    monkeypatch.setattr(trading_day, "_probe_fuyao", lambda now: None)
    assert is_trading_day(monday) is None


def test_concurrent_cold_oracle_requests_share_one_upstream_probe(monkeypatch):
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor

    barrier = threading.Barrier(20)
    calls = []
    monday = datetime(2026, 9, 7, 10, 0, tzinfo=CN)

    def probe(now):
        calls.append(1)
        time.sleep(0.05)
        return False

    monkeypatch.setattr(trading_day, "_probe_fuyao", probe)

    def request(_):
        barrier.wait(3)
        return is_trading_day(monday)

    with ThreadPoolExecutor(20) as pool:
        assert list(pool.map(request, range(20))) == [False] * 20
    assert calls == [1]


def test_slow_oracle_followers_degrade_to_unknown_without_duplicate_probes(monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    entered, release = threading.Event(), threading.Event()
    calls = []
    monday = datetime(2026, 9, 7, 10, 0, tzinfo=CN)

    def probe(now):
        calls.append(1)
        entered.set()
        assert release.wait(3)
        return False

    monkeypatch.setattr(trading_day, "_probe_fuyao", probe)
    with ThreadPoolExecutor(1) as pool:
        owner = pool.submit(is_trading_day, monday)
        assert entered.wait(1)
        try:
            assert is_trading_day(monday) is None
            assert calls == [1]
        finally:
            release.set()
        assert owner.result(1) is False
    assert is_trading_day(monday) is False


# ---- TTL 缓存 ----

def test_verdict_cached_within_ttl(monkeypatch):
    monday = datetime(2026, 9, 7, 10, 0, tzinfo=CN)
    calls = {"n": 0}

    def _counting_probe(now):
        calls["n"] += 1
        return True

    monkeypatch.setattr(trading_day, "_probe_fuyao", _counting_probe)
    assert is_trading_day(monday) is True
    assert is_trading_day(monday) is True
    assert is_trading_day(monday) is True
    assert calls["n"] == 1  # 命中缓存, 只探一次


def test_unknown_verdict_retries_after_short_ttl(monkeypatch):
    monday = datetime(2026, 9, 7, 10, 0, tzinfo=CN)
    calls = {"n": 0}

    def _counting_probe(now):
        calls["n"] += 1
        return None

    monkeypatch.setattr(trading_day, "_probe_fuyao", _counting_probe)
    assert is_trading_day(monday) is None
    # 手动把缓存时间拨回 10 分钟前 (超过 unknown TTL 300s) → 重探
    with trading_day._CACHE_LOCK:
        trading_day._CACHE.probed_at -= 600
    assert is_trading_day(monday) is None
    assert calls["n"] == 2


# ---- 消费方 1: 实时行情门控 ----

def test_quote_service_holiday_gate_blocks_polling(monkeypatch):
    from app.services.quote_service import QuoteService

    qs = QuoteService()
    monkeypatch.setattr(trading_day, "is_trading_day", lambda now=None: False)
    assert qs._should_poll_for_phase("morning") is False
    assert qs._should_poll_for_phase("preopen") is False
    # final 定版同样被剔除: 休市日没有需要定版的当日行情
    assert qs._should_poll_for_phase("close_final") is False


def test_quote_service_polls_when_trading_or_unknown(monkeypatch):
    from app.services.quote_service import QuoteService

    qs = QuoteService()
    monkeypatch.setattr(trading_day, "is_trading_day", lambda now=None: True)
    assert qs._should_poll_for_phase("morning") is True
    # 未知 → 维持现状 (周几近似)
    monkeypatch.setattr(trading_day, "is_trading_day", lambda now=None: None)
    assert qs._should_poll_for_phase("morning") is True


# ---- 消费方 2: 分钟增量 gate_reason ----

def _minute_service(monkeypatch):
    from app.services.minute_refresh import MinuteRefreshService

    svc = MinuteRefreshService.__new__(MinuteRefreshService)
    svc._app_state = None
    monkeypatch.setattr(
        "app.services.minute_refresh.preferences.get_minute_refresh_enabled",
        lambda: True,
    )
    monkeypatch.setattr(svc, "capability_ok", lambda: True)
    return svc


def test_minute_refresh_gate_returns_holiday(monkeypatch):
    """周几+时段门控放行 (周一盘中) 但探针判休市 → holiday。"""
    svc = _minute_service(monkeypatch)
    monkeypatch.setattr(
        "app.services.minute_refresh._in_continuous_session", lambda now=None: True
    )
    monkeypatch.setattr(trading_day, "is_trading_day", lambda now=None: False)
    assert svc._gate_reason() == "holiday"


def test_minute_refresh_gate_passes_when_trading(monkeypatch):
    svc = _minute_service(monkeypatch)
    monkeypatch.setattr(
        "app.services.minute_refresh._in_continuous_session", lambda now=None: True
    )
    monkeypatch.setattr(trading_day, "is_trading_day", lambda now=None: True)
    assert svc._gate_reason() is None


# ---- fuyao 日历解析 ----

def test_fuyao_provider_trading_days_conversion(monkeypatch):
    from app.plugins.fuyao import provider as fp
    from app.plugins.fuyao.provider import FuyaoProvider

    class _CalClient:
        def close(self):
            pass

        def trading_days(self):
            # 上海零点戳按 provider 的 _ms_of_date 口径构造
            def _midnight_ms(d):
                import calendar
                return (calendar.timegm(d.timetuple()) - 28800) * 1000

            d4, d7 = date(2026, 9, 4), date(2026, 9, 7)
            return [
                {"date": "20260904", "date_ms": _midnight_ms(d4)},
                {"date": "20260907", "date_ms": _midnight_ms(d7)},
            ]

    monkeypatch.setattr(
        fp, "fuyao_client", type("M", (), {"FuyaoClient": lambda **kw: _CalClient()})
    )
    monkeypatch.setattr(fp, "get_api_key", lambda: "test-key")
    days = FuyaoProvider().trading_days()
    assert days == {date(2026, 9, 4), date(2026, 9, 7)}


def test_unknown_verdict_is_cached_within_short_ttl(monkeypatch):
    """未知结论也要按 _TTL_UNKNOWN_S 缓存: 轮询每拍重探会重复打日历请求。"""
    monday = datetime(2026, 9, 7, 10, 0, tzinfo=CN)
    calls = {"fuyao": 0}

    def _fuyao(now):
        calls["fuyao"] += 1
        return None

    monkeypatch.setattr(trading_day, "_probe_fuyao", _fuyao)

    assert is_trading_day(monday) is None
    assert is_trading_day(monday) is None
    assert is_trading_day(monday) is None
    assert calls == {"fuyao": 1}


def test_missing_calendar_never_requests_other_source(monkeypatch):
    monkeypatch.setattr(trading_day, "_probe_fuyao", lambda now: None)
    monkeypatch.setattr(custom, "get_provider", lambda name: pytest.fail("unexpected provider"))
    assert is_trading_day(datetime(2026, 9, 7, 10, tzinfo=CN)) is None


def test_calendar_preferences_switch_and_disable_without_touching_routes(monkeypatch):
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api import settings as api

    app = FastAPI()
    app.include_router(api.router)
    client = TestClient(app)
    now = datetime(2026, 9, 7, 10, tzinfo=CN)
    calls = []

    def provider(name):
        if name == "fuyao":
            return SimpleNamespace(trading_days=lambda: calls.append(name) or {now.date()})
        if name == "baostock":
            return SimpleNamespace(trading_day_on=lambda day: calls.append(name) or False)
        raise ValueError(name)

    monkeypatch.setattr(custom, "get_provider", provider)
    monkeypatch.setattr(custom, "is_custom_provider", lambda name: True)
    url = "/api/settings/preferences/trading-calendar"
    field = "trading_calendar_provider"
    assert client.get("/api/settings/preferences").json()[field] == "fuyao"
    assert calls == []
    assert is_trading_day(now) is True
    stamp = preferences.data_source_stamp()
    assert client.put(url, json={field: "baostock"}).json() == {field: "baostock"}
    assert preferences.data_source_stamp() == stamp
    assert trading_day.cached_verdict(now) is None
    assert is_trading_day(now) is False
    assert client.put(url, json={field: "other"}).status_code == 422
    assert is_trading_day(now) is False
    assert client.put(url, json={field: ""}).json() == {field: ""}
    assert trading_day.cached_verdict(now) is None
    assert is_trading_day(now) is None
    assert calls == ["fuyao", "baostock"]
    assert preferences.load() == {field: ""}


def test_unset_calendar_and_provider_change_invalidate_cached_verdict(monkeypatch):
    from types import SimpleNamespace

    now = datetime(2026, 9, 7, 10, tzinfo=CN)
    monkeypatch.setattr(custom, "is_custom_provider", lambda name: name == "baostock")
    monkeypatch.setattr(custom, "get_provider", lambda name: SimpleNamespace(trading_day_on=lambda day: False))
    assert preferences.get_trading_calendar_provider() == "baostock"
    assert is_trading_day(now) is False
    monkeypatch.setattr(custom, "is_custom_provider", lambda name: True)
    assert trading_day.cached_verdict(now) is None
    monkeypatch.setattr(trading_day, "_probe_fuyao", lambda now: True)
    assert is_trading_day(now) is True


@pytest.mark.parametrize("name", ["baostock", "ifind"])
def test_explicit_unavailable_calendar_does_not_switch(monkeypatch, name):
    preferences.save({"trading_calendar_provider": name})
    assert preferences.get_trading_calendar_provider() == name
    monkeypatch.setattr(custom, "get_provider", lambda name: pytest.fail("unexpected request"))
    monkeypatch.setattr(trading_day, "_probe_fuyao", lambda now: pytest.fail("unexpected fallback"))
    assert is_trading_day(datetime(2026, 9, 7, 10, tzinfo=CN)) is None


@pytest.mark.parametrize("days", [
    set(), {date(2025, 9, 5)}, {date(2027, 9, 7)}, {"2026-09-07"},
])
def test_missing_or_out_of_range_calendar_is_unknown(monkeypatch, days):
    from types import SimpleNamespace

    from app.data_providers import custom
    monkeypatch.setattr(custom, "is_custom_provider", lambda name: True)
    monkeypatch.setattr(custom, "get_provider",
                        lambda name: SimpleNamespace(trading_days=lambda: days))
    assert trading_day._probe_fuyao(datetime(2026, 9, 7, 10, tzinfo=CN)) is None


def test_utc_weekend_boundary_uses_beijing_date(monkeypatch):
    _no_probes(monkeypatch)
    assert is_trading_day(datetime(2026, 9, 4, 17, tzinfo=UTC)) is False
    assert trading_day.cached_verdict(datetime(2026, 9, 4, 17, tzinfo=UTC)) is False


@pytest.mark.parametrize(("day", "expected"), [(4, True), (7, False), (8, True)])
def test_calendar_membership_and_holiday_fixture(monkeypatch, day, expected):
    from types import SimpleNamespace

    from app.data_providers import custom
    # 合成日历：7 日为缺席的工作日，不声称这是实际节假日。
    days = {date(2026, 9, 4), date(2026, 9, 8)}
    monkeypatch.setattr(custom, "is_custom_provider", lambda name: True)
    monkeypatch.setattr(custom, "get_provider",
                        lambda name: SimpleNamespace(trading_days=lambda: days))
    assert is_trading_day(datetime(2026, 9, day, 10, tzinfo=CN)) is expected


def test_calendar_failure_recovers_after_unknown_ttl(monkeypatch):
    from types import SimpleNamespace

    from app.data_providers import custom
    now = datetime(2026, 9, 7, 10, tzinfo=CN)
    responses = iter([TimeoutError("calendar unavailable"), {now.date()}])
    calls = []
    def fetch():
        calls.append(1)
        response = next(responses)
        if isinstance(response, Exception):
            raise response
        return response
    monkeypatch.setattr(custom, "is_custom_provider", lambda name: True)
    monkeypatch.setattr(custom, "get_provider",
                        lambda name: SimpleNamespace(trading_days=fetch))
    assert is_trading_day(now) is None
    assert is_trading_day(now) is None
    assert len(calls) == 1
    with trading_day._CACHE_LOCK:
        trading_day._CACHE.probed_at -= 301
    assert is_trading_day(now) is True
    assert len(calls) == 2


def test_reset_during_probe_discards_old_result_and_recovers(monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    entered, release = threading.Event(), threading.Event()
    now = datetime(2026, 9, 7, 10, tzinfo=CN)
    def probe(now):
        entered.set()
        assert release.wait(3)
        return False
    monkeypatch.setattr(trading_day, "_probe_fuyao", probe)
    with ThreadPoolExecutor(1) as pool:
        pending = pool.submit(is_trading_day, now)
        assert entered.wait(1)
        try:
            reset_cache()
        finally:
            release.set()
        assert pending.result(1) is None
    assert trading_day.cached_verdict(now) is None
    monkeypatch.setattr(trading_day, "_probe_fuyao", lambda now: True)
    assert is_trading_day(now) is True


def test_cross_day_and_naive_beijing_time(monkeypatch):
    calls = []
    monkeypatch.setattr(trading_day, "_probe_fuyao", lambda now: calls.append(now.date()) or True)
    assert is_trading_day(datetime(2026, 9, 7, 23, 59)) is True
    assert trading_day.cached_verdict(datetime(2026, 9, 8)) is None
    assert is_trading_day(datetime(2026, 9, 8)) is True
    assert calls == [date(2026, 9, 7), date(2026, 9, 8)]


def test_minute_refresh_unknown_is_not_holiday(monkeypatch):
    svc = _minute_service(monkeypatch)
    monkeypatch.setattr("app.services.minute_refresh._in_continuous_session", lambda now=None: True)
    monkeypatch.setattr(trading_day, "is_trading_day", lambda now=None: None)
    assert svc._gate_reason() is None


def test_abnormal_moves_unknown_is_not_holiday(monkeypatch):
    from app.services.abnormal_moves import _is_closed_session
    monkeypatch.setattr(trading_day, "is_trading_day", lambda now=None: None)
    assert _is_closed_session() is False


def test_switch_during_probe_rejects_stale_verdict(monkeypatch):
    now = datetime(2026, 9, 7, 10, tzinfo=CN)

    def changed(now):
        preferences.save({"trading_calendar_provider": ""})
        return False

    monkeypatch.setattr(trading_day, "_probe_fuyao", changed)
    assert is_trading_day(now) is None
    assert trading_day.cached_verdict(now) is None


def test_explicit_calendar_disappears_while_holiday_is_cached(monkeypatch):
    now = datetime(2026, 9, 7, 10, tzinfo=CN)
    preferences.save({"trading_calendar_provider": "fuyao"})
    monkeypatch.setattr(trading_day, "_probe_fuyao", lambda now: False)
    assert is_trading_day(now) is False
    monkeypatch.setattr(custom, "is_custom_provider", lambda name: False)
    assert trading_day.cached_verdict(now) is None
    assert is_trading_day(now) is None


def test_quote_status_never_initiates_calendar_request(monkeypatch):
    from app.services.quote_service import QuoteService

    service = QuoteService()
    monkeypatch.setattr(service, "_market_phase", lambda: "morning")
    monkeypatch.setattr(trading_day, "is_trading_day", lambda: pytest.fail("unexpected request"))
    monkeypatch.setattr(trading_day, "cached_verdict", lambda: False)
    assert service.status()["is_polling_window"] is False
    monkeypatch.setattr(trading_day, "cached_verdict", lambda: None)
    assert service.status()["is_polling_window"] is True


def test_ifind_switch_is_independent_and_uses_exact_beijing_day(monkeypatch):
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api import settings as api

    app = FastAPI()
    app.include_router(api.router)
    monkeypatch.setenv("IFIND_API_KEY", "fixture-key")
    monkeypatch.setattr(custom, "is_custom_provider", lambda name: True)
    days = []

    def get_provider(name):
        assert name == "ifind"
        return SimpleNamespace(trading_day_on=lambda day: days.append(day) or False)

    monkeypatch.setattr(custom, "get_provider", get_provider)
    preferences.save({"trading_calendar_provider": "baostock"})
    stamp = preferences.data_source_stamp()
    field = "trading_calendar_provider"
    with TestClient(app) as client:
        response = client.put("/api/settings/preferences/trading-calendar", json={field: "ifind"})
        assert response.json() == {field: "ifind"}
        assert client.get("/api/settings/preferences").json()[field] == "ifind"
    assert preferences.data_source_stamp() == stamp
    assert is_trading_day(datetime(2026, 9, 6, 17, tzinfo=UTC)) is False
    assert days == [date(2026, 9, 7)]


def test_calendar_credential_change_expires_cached_verdict(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(custom, "is_custom_provider", lambda name: name == "ifind")
    preferences.save({"trading_calendar_provider": "ifind"})
    monkeypatch.setenv("IFIND_API_KEY", "first-fixture-key")
    responses = iter([False, True])
    monkeypatch.setattr(custom, "get_provider", lambda name: SimpleNamespace(
        trading_day_on=lambda day: next(responses),
    ))
    now = datetime(2026, 9, 7, 10, tzinfo=CN)
    assert is_trading_day(now) is False
    assert trading_day.cached_verdict(now) is False
    monkeypatch.setenv("IFIND_API_KEY", "second-fixture-key")
    assert trading_day.cached_verdict(now) is None
    assert is_trading_day(now) is True



@pytest.mark.parametrize("stamp", ["malformed-fixture", False, 0, 1_788_537_601_000])
def test_fuyao_malformed_row_cannot_render_an_interior_day_closed(monkeypatch, stamp):
    import calendar

    from app.plugins.fuyao import provider as fuyao

    rows = [
        {"date_ms": calendar.timegm(day.timetuple()) * 1000 - 28_800_000}
        for day in (date(2026, 9, 4), date(2026, 9, 8))
    ]
    rows.insert(1, {"date_ms": stamp})
    monkeypatch.setattr(fuyao, "get_api_key", lambda: "fixture-key")
    monkeypatch.setattr(fuyao.fuyao_client, "FuyaoClient", lambda **kwargs: type(
        "CalendarClient", (), {"trading_days": lambda self: rows, "close": lambda self: None}
    )())
    monkeypatch.setattr(custom, "get_provider", lambda name: fuyao.FuyaoProvider())

    assert is_trading_day(datetime(2026, 9, 7, 10, tzinfo=CN)) is None


def test_failed_calendar_preference_write_keeps_selection_and_verdict(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api import settings as api

    field = "trading_calendar_provider"
    preferences.save({field: "fuyao"})
    monkeypatch.setattr(trading_day, "_probe_fuyao", lambda now: False)
    now = datetime(2026, 9, 7, 10, tzinfo=CN)
    assert is_trading_day(now) is False

    def fail(*args, **kwargs):
        raise OSError("fixture write failure")

    monkeypatch.setattr(preferences, "atomic_write_text", fail)
    app = FastAPI()
    app.include_router(api.router)
    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.put("/api/settings/preferences/trading-calendar", json={field: "ifind"}).status_code == 500
        assert client.get("/api/settings/preferences").json()[field] == "fuyao"
    assert trading_day.cached_verdict(now) is False


def test_corrupt_calendar_credential_store_is_unknown(monkeypatch):
    from app import secrets_store

    now = datetime(2026, 9, 7, 10, tzinfo=CN)
    monkeypatch.setattr(custom, "is_custom_provider", lambda name: name == "ifind")
    preferences.save({"trading_calendar_provider": "ifind"})
    secrets_store.file_path().write_text("[]", encoding="utf-8")
    monkeypatch.setattr(custom, "get_bundled_provider", lambda name: object())
    monkeypatch.setattr(trading_day, "_probe_day", lambda *args: pytest.fail("unexpected request"))

    assert trading_day.cached_verdict(now) is None
    assert is_trading_day(now) is None
    assert trading_day.trading_calendar(now.date(), now.date()) is None


def test_ifind_availability_does_not_make_it_default(monkeypatch):
    monkeypatch.setattr(custom, "is_custom_provider", lambda name: name == "ifind")
    assert preferences.get_trading_calendar_provider() == "baostock"



@pytest.mark.parametrize("in_flight", [False, True])
def test_fuyao_calendar_rotation_reads_new_key_without_replacing_quote_client(monkeypatch, in_flight):
    import calendar
    import json
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from app import secrets_store
    from app.plugins.fuyao import provider as fuyao

    checked = date(2026, 9, 7)
    now = datetime(2026, 9, 7, 10, tzinfo=CN)
    first, second = "fuyao-first-fixture", "fuyao-second-fixture"
    monkeypatch.delenv("FUYAO_API_KEY", raising=False)
    secrets_store.save({"fuyao_api_key": first})
    entered, release = Event(), Event()
    keys = []
    clients = []

    class Client:
        def __init__(self, *, api_key):
            if not api_key:
                raise fuyao.FuyaoError("未配置")
            self.key = api_key
            self.closed = False
            clients.append(self)

        def trading_days(self):
            assert not self.closed
            keys.append(self.key)
            if self.key == first and in_flight:
                entered.set()
                assert release.wait(timeout=3)
            days = [date(2026, 9, 4), date(2026, 9, 8)]
            if self.key == second:
                days.append(checked)
            return [{"date_ms": calendar.timegm(day.timetuple()) * 1000 - 28_800_000} for day in days]

        def close(self):
            self.closed = True

    monkeypatch.setattr(fuyao.fuyao_client, "FuyaoClient", Client)
    provider = fuyao.FuyaoProvider()
    quote_client = provider._get_client()
    monkeypatch.setattr(custom, "get_provider", lambda name: provider)

    def rotate():
        secrets_store.file_path().write_text(json.dumps({"fuyao_api_key": second}), encoding="utf-8")

    if in_flight:
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(is_trading_day, now)
            assert entered.wait(timeout=1)
            try:
                rotate()
            finally:
                release.set()
            assert pending.result(timeout=1) is None
    else:
        assert is_trading_day(now) is False
        rotate()

    assert trading_day.cached_verdict(now) is None
    assert is_trading_day(now) is True
    date_range = trading_day.trading_calendar(checked, checked)
    assert date_range is not None and date_range.verdict(checked) is True

    secrets_store.clear("fuyao_api_key")
    assert is_trading_day(now) is None
    assert trading_day.trading_calendar(checked, checked) is None
    assert keys == [first, second, second]
    assert provider._get_client() is quote_client and not quote_client.closed
    assert all(client.closed for client in clients[1:])
    provider.close()
