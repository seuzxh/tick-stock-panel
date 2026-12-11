"""iFinD HTTP and credential contracts without network or real credentials."""

from __future__ import annotations

import json
import logging
import traceback
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

import httpx
import pytest

from app import secrets_store
from app.config import settings
from app.plugins.ifind.client import IFindClient, IFindError

_REFRESH_URL = "https://quantapi.51ifind.com/api/v1/get_access_token"
_TRADING_DATES_URL = "https://quantapi.51ifind.com/api/v1/get_trade_dates"
_PARAMS = {
    "marketcode": "212001",
    "startdate": "2025-01-01",
    "enddate": "2025-01-02",
    "functionpara": {"mode": "1", "dateType": "0", "period": "D", "dateFormat": "0"},
}
_DATA = {"errorcode": 0, "errmsg": "", "tables": {"time": ["2025-01-02"]}}
_REFRESH = "fixture-refresh-only"
_ACCESS = "fixture-access-only"
_SENSITIVE = "fixture-untrusted-detail"


@pytest.fixture(autouse=True)
def isolated_credentials(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setenv("IFIND_API_KEY", _REFRESH)


def _token(value=_ACCESS):
    return httpx.Response(200, json={"errorcode": 0, "errmsg": "", "data": {"access_token": value}})


def _call(client):
    return client.request("get_trade_dates", _PARAMS)


def _safe_error(exc, kind, *, status=None, code=None):
    assert isinstance(exc, IFindError)
    assert (exc.kind, exc.status_code, exc.error_code) == (kind, status, code)
    detail = "".join(traceback.format_exception(exc))
    assert all(value not in detail for value in (_REFRESH, _ACCESS, _SENSITIVE))
    assert exc.__cause__ is None
    assert exc.__context__ is None


def test_fixed_urls_auth_headers_json_body_and_cached_token(monkeypatch):
    monkeypatch.setenv("IFIND_DATA_API_BASE_URL", "https://untrusted.example")
    requests = []

    def handle(request):
        requests.append(request)
        if str(request.url) == _REFRESH_URL:
            assert request.method == "POST"
            assert request.headers["refresh_token"] == _REFRESH
            assert "access_token" not in request.headers
            assert request.headers["content-type"] == "application/json"
            assert not request.content
            return _token()
        assert str(request.url) == _TRADING_DATES_URL
        assert request.method == "POST"
        assert request.headers["access_token"] == _ACCESS
        assert "refresh_token" not in request.headers
        assert request.headers["content-type"] == "application/json"
        assert json.loads(request.content) == _PARAMS
        return httpx.Response(200, json=_DATA)

    with IFindClient(transport=httpx.MockTransport(handle)) as client:
        assert _call(client) == _DATA
        assert _call(client) == _DATA
    assert [str(req.url) for req in requests] == [
        _REFRESH_URL,
        _TRADING_DATES_URL,
        _TRADING_DATES_URL,
    ]
    assert not secrets_store.file_path().exists()


def test_token_exchange_can_omit_errorcode():
    def handle(request):
        if str(request.url) == _REFRESH_URL:
            return httpx.Response(200, json={"data": {"access_token": _ACCESS}})
        assert request.headers["access_token"] == _ACCESS
        return httpx.Response(200, json=_DATA)

    with IFindClient(transport=httpx.MockTransport(handle)) as client:
        assert _call(client) == _DATA


def test_config_precedence_rotation_and_removal(monkeypatch):
    seen = []

    def handle(request):
        if str(request.url) == _REFRESH_URL:
            value = request.headers["refresh_token"]
            seen.append(value)
            return _token(f"access-for-{value}")
        seen.append(request.headers["access_token"])
        return httpx.Response(200, json=_DATA)

    secrets_store.save({"ifind_api_key": " saved-one "})
    with IFindClient(transport=httpx.MockTransport(handle)) as client:
        assert _call(client) == _DATA
        # External editor updates should be seen by the same client.
        secrets_store.file_path().write_text(
            '{"ifind_api_key":"saved-new-value"}', encoding="utf-8"
        )
        assert _call(client) == _DATA
        secrets_store.clear("ifind_api_key")
        assert _call(client) == _DATA
        monkeypatch.delenv("IFIND_API_KEY")
        monkeypatch.setenv("IFIND_API_ACCESS_TOKEN", "fixture-dev-access")
        monkeypatch.setenv("IFIND_API_REFRESH_TOKEN", "fixture-dev-refresh")
        with pytest.raises(RuntimeError) as error:
            _call(client)
        _safe_error(error.value, "configuration")

    assert seen == [
        "saved-one",
        "access-for-saved-one",
        "saved-new-value",
        "access-for-saved-new-value",
        _REFRESH,
        f"access-for-{_REFRESH}",
    ]


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://untrusted.example",
        "//untrusted.example",
        "get_trade_dates?target=evil",
        "../get_access_token",
        "get_access_token",
    ],
)
def test_unapproved_endpoint_cannot_start_requests(endpoint):
    def handle(request):
        pytest.fail("unapproved endpoint initiated a network request")

    with (
        IFindClient(transport=httpx.MockTransport(handle)) as client,
        pytest.raises(RuntimeError) as error,
    ):
        client.request(endpoint, _PARAMS)
    _safe_error(error.value, "configuration")


@pytest.mark.parametrize("redirect_from", [_REFRESH_URL, _TRADING_DATES_URL])
def test_redirect_never_resends_credential(redirect_from):
    seen = []

    def handle(request):
        seen.append(str(request.url))
        if str(request.url) == redirect_from:
            return httpx.Response(307, headers={"Location": "https://untrusted.example"})
        return _token()

    with (
        IFindClient(transport=httpx.MockTransport(handle)) as client,
        pytest.raises(RuntimeError) as error,
    ):
        _call(client)
    _safe_error(error.value, "http", status=307)
    assert seen == (
        [_REFRESH_URL] if redirect_from == _REFRESH_URL else [_REFRESH_URL, _TRADING_DATES_URL]
    )


def test_concurrent_first_use_fetches_one_access_token():
    start = Barrier(8)
    refreshes = []

    def handle(request):
        if str(request.url) == _REFRESH_URL:
            refreshes.append(1)
            return _token()
        assert request.headers["access_token"] == _ACCESS
        return httpx.Response(200, json=_DATA)

    def worker(client):
        start.wait(timeout=5)
        return _call(client)

    with (
        IFindClient(transport=httpx.MockTransport(handle)) as client,
        ThreadPoolExecutor(8) as pool,
    ):
        assert list(pool.map(worker, [client] * 8)) == [_DATA] * 8
    assert len(refreshes) == 1


@pytest.mark.parametrize("status,code", [(200, -1302), (200, "-1302"), (401, -1302)])
def test_only_documented_invalid_access_token_triggers_retry(status, code):
    seen = []

    def handle(request):
        if str(request.url) == _REFRESH_URL:
            seen.append("refresh")
            return _token(f"token-{len(seen)}")
        value = request.headers["access_token"]
        seen.append(value)
        if value == "token-1":
            return httpx.Response(status, json={"errorcode": code, "errmsg": _SENSITIVE})
        return httpx.Response(200, json=_DATA)

    with IFindClient(transport=httpx.MockTransport(handle)) as client:
        assert _call(client) == _DATA
    assert seen == ["refresh", "token-1", "refresh", "token-3"]


@pytest.mark.parametrize("refresh_fails", [False, True])
def test_concurrent_rejections_share_one_refresh_outcome_even_if_late(refresh_fails):
    late_request_started = Event()
    release_late = Event()
    refreshes = []
    data_auth = []

    def handle(request):
        if str(request.url) == _REFRESH_URL:
            refreshes.append(1)
            if len(refreshes) == 2 and refresh_fails:
                return httpx.Response(200, json={"errorcode": -1301, "errmsg": _SENSITIVE})
            # The official API may return an unchanged token value within its lifespan.
            return _token()
        data_auth.append(request.headers["access_token"])
        if len(data_auth) == 1:
            late_request_started.set()
            assert release_late.wait(timeout=5)
        return httpx.Response(200, json={"errorcode": -1302, "errmsg": _SENSITIVE})

    def request_until_failure(client):
        with pytest.raises(RuntimeError) as error:
            _call(client)
        return error.value

    with (
        IFindClient(transport=httpx.MockTransport(handle)) as client,
        ThreadPoolExecutor(2) as pool,
    ):
        late = pool.submit(request_until_failure, client)
        try:
            assert late_request_started.wait(timeout=5)
            early = pool.submit(request_until_failure, client)
            _safe_error(early.result(timeout=5), "business", code=-1301 if refresh_fails else -1302)
        finally:
            release_late.set()
        _safe_error(late.result(timeout=5), "business", code=-1301 if refresh_fails else -1302)

    assert len(refreshes) == 2
    assert data_auth == [_ACCESS] * (2 if refresh_fails else 4)


def test_second_rejection_stops_retry_and_discards_rejected_token():
    refreshes = []
    access_values = []

    def handle(request):
        if str(request.url) == _REFRESH_URL:
            refreshes.append(1)
            return _token(f"generation-{len(refreshes)}")
        access = request.headers["access_token"]
        access_values.append(access)
        if access != "generation-3":
            return httpx.Response(200, json={"errorcode": -1302, "errmsg": _SENSITIVE})
        return httpx.Response(200, json=_DATA)

    with IFindClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(RuntimeError) as error:
            _call(client)
        _safe_error(error.value, "business", code=-1302)
        assert len(refreshes) == 2
        assert access_values == ["generation-1", "generation-2"]
        assert _call(client) == _DATA
        assert access_values[-1] == "generation-3"


def test_in_flight_exchange_cannot_restore_rotated_token(monkeypatch):
    old_refresh_started = Event()
    release_old = Event()
    seen = []

    def handle(request):
        if str(request.url) == _REFRESH_URL:
            if request.headers["refresh_token"] == _REFRESH:
                old_refresh_started.set()
                assert release_old.wait(timeout=5)
                return _token("old-access")
            return _token("new-access")
        seen.append(request.headers["access_token"])
        return httpx.Response(200, json=_DATA)

    with (
        IFindClient(transport=httpx.MockTransport(handle)) as client,
        ThreadPoolExecutor(2) as pool,
    ):
        old = pool.submit(_call, client)
        try:
            assert old_refresh_started.wait(timeout=5)
            monkeypatch.setenv("IFIND_API_KEY", "rotated-refresh")
            assert pool.submit(_call, client).result(timeout=5) == _DATA
        finally:
            release_old.set()
        with pytest.raises(RuntimeError) as error:
            old.result(timeout=5)
        _safe_error(error.value, "configuration")
        assert _call(client) == _DATA
    assert seen == ["new-access", "new-access"]


def test_overlapping_requests_cannot_skip_wire_log_privacy_filter(caplog):
    logger = logging.getLogger("httpcore.http11")
    caplog.set_level(logging.DEBUG, logger=logger.name)
    first_in_transport = Event()
    release_first = Event()
    second_filter_or_logged = Event()
    release_second_log = Event()

    def pause_second_log(record):
        if record.msg == "untrusted wire header: %s":
            # Let the first request leave while the second logger's filter loop is active.
            second_filter_or_logged.set()
            assert release_second_log.wait(timeout=5)
        return True

    def handle(request):
        if str(request.url) == _REFRESH_URL:
            return _token()
        start = json.loads(request.content)["startdate"]
        if start == "2025-01-03":
            first_in_transport.set()
            assert release_first.wait(timeout=5)
        elif start == "2025-01-06":
            logger.debug("untrusted wire header: %s", request.headers["access_token"])
            # With stable filtering, the private record may never reach pause_second_log.
            second_filter_or_logged.set()
        return httpx.Response(200, json=_DATA)

    def worker(client, start):
        result = client.request("get_trade_dates", dict(_PARAMS, startdate=start))
        logger.debug("worker logs restored for %s", start)
        return result

    with (
        IFindClient(transport=httpx.MockTransport(handle)) as client,
        ThreadPoolExecutor(2) as pool,
    ):
        assert _call(client) == _DATA
        first = pool.submit(worker, client, "2025-01-03")
        try:
            assert first_in_transport.wait(timeout=5)
            # Position this filter between the per-request filters in the old implementation.
            logger.addFilter(pause_second_log)
            second = pool.submit(worker, client, "2025-01-06")
            assert second_filter_or_logged.wait(timeout=5)
            logger.debug("unrelated thread still logs")
            release_first.set()
            assert first.result(timeout=5) == _DATA
            release_second_log.set()
            assert second.result(timeout=5) == _DATA
        finally:
            release_first.set()
            release_second_log.set()
            logger.removeFilter(pause_second_log)

    assert _ACCESS not in caplog.text
    assert "unrelated thread still logs" in caplog.messages
    assert "worker logs restored for 2025-01-03" in caplog.messages
    assert "worker logs restored for 2025-01-06" in caplog.messages


@pytest.mark.parametrize(
    ("case", "kind", "status", "code"),
    [
        ("timeout", "timeout", None, None),
        ("transport", "network", None, None),
        ("rate_limit", "http", 429, None),
        ("server", "http", 503, None),
        ("unauthorized", "http", 401, None),
        ("forbidden", "http", 403, None),
        ("quota", "business", None, -4400),
        ("device", "business", None, -1303),
        ("refresh_code_on_data_call", "business", None, -1301),
        ("bad_json", "response", None, None),
        ("bad_type", "response", None, None),
        ("no_errorcode", "response", None, None),
        ("bad_errorcode", "response", None, None),
        ("boolean_errorcode", "response", None, None),
    ],
)
def test_non_expiry_failures_are_sanitized_and_not_retried(caplog, case, kind, status, code):
    caplog.set_level(logging.DEBUG)
    seen = []

    def handle(request):
        seen.append(str(request.url))
        if str(request.url) == _REFRESH_URL:
            return _token()
        logging.getLogger("httpcore.http11").debug("untrusted headers: %s", _ACCESS)
        if case == "timeout":
            raise httpx.ReadTimeout(_ACCESS, request=request)
        if case == "transport":
            raise httpx.ConnectError(_ACCESS, request=request)
        if status is not None:
            return httpx.Response(status, content=_SENSITIVE)
        if code is not None:
            return httpx.Response(200, json={"errorcode": code, "errmsg": _SENSITIVE})
        if case == "bad_json":
            return httpx.Response(200, content=_SENSITIVE)
        return httpx.Response(
            200,
            json={
                "bad_type": [_SENSITIVE],
                "no_errorcode": {"errmsg": _SENSITIVE},
                "bad_errorcode": {"errorcode": _SENSITIVE},
                "boolean_errorcode": {"errorcode": False, "errmsg": _SENSITIVE},
            }[case],
        )

    with (
        IFindClient(transport=httpx.MockTransport(handle)) as client,
        pytest.raises(RuntimeError) as error,
    ):
        _call(client)
    _safe_error(error.value, kind, status=status, code=code)
    assert all(value not in caplog.text for value in (_REFRESH, _ACCESS, _SENSITIVE))
    assert seen == [_REFRESH_URL, _TRADING_DATES_URL]


@pytest.mark.parametrize(
    "bad_token_response",
    [
        {"errorcode": 0, "data": {}},
        {"errorcode": None, "data": {"access_token": _ACCESS}},
        {"errorcode": 0, "data": {"access_token": " "}},
        {"errorcode": 0, "data": {"access_token": {"raw": _SENSITIVE}}},
        {"errorcode": 0, "data": {"access_token": f"invalid\r\n{_SENSITIVE}"}},
    ],
)
def test_malformed_refresh_is_not_cached(bad_token_response):
    seen = []

    def handle(request):
        seen.append(str(request.url))
        if len(seen) == 1:
            return httpx.Response(200, json=bad_token_response)
        return _token() if str(request.url) == _REFRESH_URL else httpx.Response(200, json=_DATA)

    with IFindClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(RuntimeError) as error:
            _call(client)
        _safe_error(error.value, "response")
        assert _call(client) == _DATA
    assert seen == [_REFRESH_URL, _REFRESH_URL, _TRADING_DATES_URL]
