"""Bounded synchronous gateway client; one process-wide request-start budget."""

from __future__ import annotations

import logging
import threading
import time
from contextlib import contextmanager
from urllib.parse import unquote, urlsplit

import httpx


def is_retired_url(url: str) -> bool:
    try:
        host = unquote(urlsplit(str(url).strip()).hostname or "").encode("idna").decode("ascii")
    except (ValueError, UnicodeError):
        return True
    host = host.casefold().rstrip(".")
    return any(host == domain or host.endswith("." + domain) for domain in ("tickflow.org", "fuyao.aicubes.cn"))


class GatewayError(RuntimeError):
    """Sanitized request failure, safe to display in TSP."""


@contextmanager
def private_request_logging():
    # Filters are thread-scoped; other requests keep their normal logging behavior.
    caller = threading.get_ident()
    names = {
        "httpx",
        "httpcore",
        *(
            f"httpcore.{name}"
            for name in ("connection", "connection_pool", "http11", "http2", "proxy", "socks")
        ),
    }
    names.update(
        name
        for name in tuple(logging.Logger.manager.loggerDict)
        if name.startswith(("httpx.", "httpcore."))
    )
    loggers = [logging.getLogger(name) for name in names]

    def other_thread(record):
        return record.thread != caller

    for logger in loggers:
        logger.addFilter(other_thread)
    try:
        yield
    finally:
        for logger in loggers:
            logger.removeFilter(other_thread)


class Client:
    _gate = threading.Lock()
    _last_start = 0.0

    def __init__(self, base_url, *, transport=None, interval=0.1, retries=2, timeout=10, event_hooks=None):
        parts = urlsplit(base_url)
        if (
            is_retired_url(base_url)
            or parts.scheme not in ("http", "https")
            or not parts.hostname
            or parts.username
            or parts.password
            or parts.query
            or parts.fragment
        ):
            raise GatewayError("Invalid gateway configuration")
        if interval < 0 or retries not in range(4) or not 0 < timeout <= 30:
            raise GatewayError("Invalid request budget")
        self._url = base_url.rstrip("/") + "/reqxml"
        self._http = httpx.Client(
            transport=transport, timeout=timeout, follow_redirects=False, event_hooks=event_hooks
        )
        self._lock = threading.Lock()
        self.interval, self.retries = interval, retries

    def request(self, params: dict) -> dict:
        with self._lock:
            for attempt in range(self.retries + 1):
                with Client._gate:
                    delay = self.interval - (time.monotonic() - Client._last_start)
                    if delay > 0:
                        time.sleep(delay)
                    Client._last_start = time.monotonic()
                try:
                    with private_request_logging():
                        response = self._http.get(self._url, params=params)
                    response.raise_for_status()
                    data = response.json()
                except (httpx.HTTPError, ValueError):
                    if attempt == self.retries:
                        raise GatewayError("Gateway transport or JSON failure") from None
                    time.sleep(0.25 * 2**attempt)
                    continue
                if not isinstance(data, dict):
                    raise GatewayError("Invalid gateway response structure")
                error = data.get("ErrorNo", data.get("errorno", 0))
                if str(error) not in ("0", "", "None"):
                    # Business failures must not become a successful empty history page.
                    raise GatewayError("Gateway rejected request")
                return data
        raise GatewayError("Gateway request failed")

    def close(self):
        with self._lock, private_request_logging():
            self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
