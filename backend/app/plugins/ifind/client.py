"""Synchronous client for the official iFinD data API."""

from __future__ import annotations

import logging
import re
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal, DecimalException
from threading import Lock, local
from typing import Any, Self

import httpx

from .credentials import get_refresh_token

_API = "https://quantapi.51ifind.com/api/v1"
_TOKEN_URL = _API + "/get_access_token"
_DATA_URLS = {
    "get_trade_dates": _API + "/get_trade_dates",
    "basic_data_service": _API + "/basic_data_service",
    "date_sequence": _API + "/date_sequence",
    "data_pool": _API + "/data_pool",
    "history_data": _API + "/history_data",
}
_INVALID_ACCESS_TOKEN = -1302

_ERROR_MESSAGES = {
    "configuration": "iFinD 配置不可用，请检查 refresh token",
    "timeout": "iFinD 请求超时",
    "network": "iFinD 网络请求失败",
    "http": "iFinD HTTP 请求失败",
    "business": "iFinD 拒绝请求",
    "response": "iFinD 返回无效响应",
}
_HTTP_LOGGERS = tuple(
    logging.getLogger(name)
    for name in (
        "httpx",
        "httpcore",
        "httpcore.connection",
        "httpcore.connection_pool",
        "httpcore.http11",
        "httpcore.http2",
        "httpcore.proxy",
        "httpcore.socks",
    )
)
_HTTP_LOG_STATE = local()
_HTTP_FILTER_LOCK = Lock()
_HTTP_FILTER_INSTALLED = False


class IFindError(RuntimeError):
    """Safe to display without including the request or vendor response."""

    def __init__(self, kind: str, *, status_code: int | None = None, error_code: int | None = None):
        self.kind = kind
        self.status_code = status_code
        self.error_code = error_code
        message = _ERROR_MESSAGES[kind]
        if status_code is not None:
            message += f"（HTTP {status_code}）"
        if error_code is not None:
            message += f"（错误码 {error_code}）"
        super().__init__(message)


@dataclass(repr=False, eq=False)
class _AccessToken:
    value: str
    # Late rejections of this generation share the same result, even when it failed
    # or the replacement was already rejected.
    replacement: Future[_AccessToken | IFindError] | None = None


@dataclass(repr=False, eq=False)
class _AuthState:
    refresh_token: str
    access: _AccessToken | None = None
    pending: Future[_AccessToken | IFindError] | None = None


def _outside_private_http(_record: logging.LogRecord) -> bool:
    return not getattr(_HTTP_LOG_STATE, "private", False)


def _install_private_http_filter() -> None:
    global _HTTP_FILTER_INSTALLED
    if _HTTP_FILTER_INSTALLED:
        return
    with _HTTP_FILTER_LOCK:
        if _HTTP_FILTER_INSTALLED:
            return
        for logger in _HTTP_LOGGERS:
            # Run before temporary filters from other clients. Removing an earlier
            # filter while logging iterates its list could otherwise skip this one.
            logger.filters.insert(0, _outside_private_http)
        _HTTP_FILTER_INSTALLED = True


@contextmanager
def _private_http_logging():
    # Wire-debug records can include headers. A stable filter only mutes this thread.
    _install_private_http_filter()
    previous = getattr(_HTTP_LOG_STATE, "private", False)
    _HTTP_LOG_STATE.private = True
    try:
        yield
    finally:
        _HTTP_LOG_STATE.private = previous


def _token_value(value: Any) -> str | None:
    if isinstance(value, str) and re.fullmatch(r"[!-~]+", value):
        return value
    return None


def _error_code(value: Any) -> int | None:
    if isinstance(value, str) and re.fullmatch(r"-?[0-9]{1,10}", value):
        value = int(value)
    if type(value) is int and -(2**31) <= value < 2**31:
        return value
    return None


def _decode_object(response: httpx.Response, *, decimal_numbers: bool = False) -> dict | None:
    try:
        payload = response.json(parse_float=Decimal) if decimal_numbers else response.json()
    except (ValueError, RecursionError, DecimalException):
        return None
    return payload if isinstance(payload, dict) else None


class IFindClient:
    """Reuse one instance per provider to share connection pooling and auth state."""

    def __init__(
        self, *, transport: httpx.BaseTransport | None = None, refresh_token: str | None = None
    ):
        # An explicit candidate belongs only to this short-lived client. Runtime
        # requests keep reading the TSP credential store for rotation.
        self._refresh_token = refresh_token
        self._http = httpx.Client(
            timeout=30,
            transport=transport,
            trust_env=False,
            follow_redirects=False,
        )
        self._lock = Lock()
        self._auth: _AuthState | None = None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()
        with self._lock:
            self._auth = None

    def request(self, endpoint: str, body: dict) -> dict:
        """POST a documented data API request; dataset validation stays with its adapter."""
        url = _DATA_URLS.get(endpoint)
        if url is None:
            raise IFindError("configuration")
        auth = self._get_access()
        for attempt in range(2):
            try:
                return self._post(url, "access_token", auth[1].value, body)
            except IFindError as error:
                if error.error_code != _INVALID_ACCESS_TOKEN:
                    raise
                if attempt:
                    with self._lock:
                        if auth[0].access is auth[1]:
                            auth[0].access = None
                    raise
            auth = self._get_access(rejected=auth)
        raise AssertionError("unreachable")

    def _current_auth(self) -> _AuthState | None:
        # Read under the same lock as the cache lookup so an older observation cannot
        # overwrite a newer one. The credential store already caches file contents.
        try:
            value = self._refresh_token if self._refresh_token is not None else get_refresh_token()
            refresh_token = _token_value(value)
        except (AttributeError, OSError, ValueError):
            refresh_token = None
        if refresh_token is None:
            self._auth = None
        elif self._auth is None or self._auth.refresh_token != refresh_token:
            self._auth = _AuthState(refresh_token)
        return self._auth

    def _get_access(
        self,
        rejected: tuple[_AuthState, _AccessToken] | None = None,
    ) -> tuple[_AuthState, _AccessToken]:
        with self._lock:
            state = self._current_auth()
            if state is None:
                raise IFindError("configuration")
            old = rejected[1] if rejected is not None and rejected[0] is state else None
            if old is not None and old.replacement is not None:
                flight, owner = old.replacement, False
            elif state.access is not None and state.access is not old:
                return state, state.access
            else:
                state.access = None
                owner = state.pending is None
                if state.pending is None:
                    state.pending = Future()
                flight = state.pending
                if old is not None:
                    old.replacement = flight
        if owner:
            self._refresh(state, flight)
        result = flight.result()
        with self._lock:
            if self._current_auth() is not state:
                raise IFindError("configuration")
        if isinstance(result, IFindError):
            # A new exception gives each caller its own traceback.
            raise IFindError(
                result.kind, status_code=result.status_code, error_code=result.error_code
            )
        return state, result

    def _refresh(self, state: _AuthState, flight: Future[_AccessToken | IFindError]) -> None:
        result: _AccessToken | IFindError = IFindError("network")
        try:
            payload = self._post(_TOKEN_URL, "refresh_token", state.refresh_token)
            data = payload.get("data")
            token = _token_value(data.get("access_token")) if isinstance(data, dict) else None
            result = _AccessToken(token) if token is not None else IFindError("response")
        except IFindError as error:
            result = IFindError(
                error.kind, status_code=error.status_code, error_code=error.error_code
            )
        finally:
            # Publish the outcome even if the owner was interrupted; never leave waiters stuck.
            with self._lock:
                state.access = result if isinstance(result, _AccessToken) else None
                state.pending = None
                flight.set_result(result)

    def _send(self, url: str, header: str, token: str, body: dict | None) -> httpx.Response:
        try:
            with _private_http_logging():
                return self._http.post(
                    url,
                    headers={"Content-Type": "application/json", header: token},
                    json=body,
                )
        except httpx.TimeoutException:
            kind = "timeout"
        except httpx.DecodingError:
            kind = "response"
        except httpx.RequestError:
            kind = "network"
        # Do not retain httpx's Request, which holds the credential in its headers.
        raise IFindError(kind)

    def _post(self, url: str, header: str, token: str, body: dict | None = None) -> dict:
        response = self._send(url, header, token, body)
        if url != _TOKEN_URL and response.status_code == 401:
            # A bare 401 is not proof of token expiry; require iFinD's explicit code.
            payload = _decode_object(response)
            if (
                payload is not None
                and _error_code(payload.get("errorcode")) == _INVALID_ACCESS_TOKEN
            ):
                raise IFindError("business", error_code=_INVALID_ACCESS_TOKEN)
        if not response.is_success:
            raise IFindError("http", status_code=response.status_code)
        payload = _decode_object(response, decimal_numbers=url == _DATA_URLS["date_sequence"])
        if payload is None:
            raise IFindError("response")
        if url == _TOKEN_URL and "errorcode" not in payload:
            return payload
        code = _error_code(payload.get("errorcode"))
        if code is None:
            raise IFindError("response")
        if code != 0:
            raise IFindError("business", error_code=code)
        return payload
