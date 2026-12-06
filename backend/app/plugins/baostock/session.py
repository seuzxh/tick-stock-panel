"""Only allow the anonymous read operations used by the provider."""

from threading import Event, Lock
from time import monotonic

from app.plugins.sdk_worker import REQUEST_TIMEOUT, SDKRequestError, run_isolated

_METHODS = {
    "query_trade_dates",
    "query_hs300_stocks",
    "query_zz500_stocks",
    "query_sz50_stocks",
    "query_profit_data",
    "query_adjust_factor",
}
_session_lock = Lock()

# BaoStock 0.9.4 reports protocol errors on the result object, including login
# failures. Only the SDK worker's allow-listed statuses may cross the process boundary.
_ERROR_STATUS = {
    "10001001": 401,  # no login
    "10001002": 401,  # invalid credentials
    "10001005": 429,  # login count limit
    "10001006": 403,  # insufficient access
    "10001007": 403,  # activation required
    "10001008": 401,  # missing username
    "10001009": 401,  # missing password
    "10001011": 403,  # blocked account
    "10001012": 401,  # invalid key
}


def _check(result) -> None:
    if result.error_code != "0":
        raise SDKRequestError(_ERROR_STATUS.get(result.error_code))


def _read(method: str, params: dict) -> list[dict]:
    import baostock

    _check(baostock.login())
    try:
        result = getattr(baostock, method)(**params)
        _check(result)
        rows = []
        while result.next():
            _check(result)
            values = result.get_row_data()
            _check(result)
            rows.append(dict(zip(result.fields, values, strict=True)))
        # A failed page fetch also returns False from next().
        _check(result)
        # BaoStock 0.9.4 leaves the exhausted full page and success code intact
        # when the next response is missing. A valid empty page clears data.
        if len(result.data) == baostock.cons.BAOSTOCK_PER_PAGE_COUNT:
            raise RuntimeError("BaoStock 分页响应缺失")
        return rows
    finally:
        baostock.logout()


def query(method: str, *, cancel: Event | None = None, **params: object) -> list[dict]:
    from app.data_providers.base import ProviderRequestError

    if method not in _METHODS:
        raise ValueError("不支持的 BaoStock 查询")
    deadline = monotonic() + REQUEST_TIMEOUT
    while not _session_lock.acquire(timeout=0.1):
        if cancel is not None and cancel.is_set():
            raise ProviderRequestError("BaoStock 请求已取消")
        if monotonic() >= deadline:
            raise ProviderRequestError("BaoStock 会话等待超时")
    try:
        return run_isolated(_read, method, params, timeout=deadline - monotonic(), cancel=cancel)
    finally:
        _session_lock.release()
