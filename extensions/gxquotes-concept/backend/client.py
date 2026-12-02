"""GXQuotes 中焯行情 3.0 协议 HTTP 客户端（仅依据官方协议文档实现）。

约束与边界：
- 传输固定为 GET {base_url}/reqxml?Action=...&outtype=1（JSON 响应）。
- 网关地址从 secrets.json（gxquotes_base_url / kline_api_base_url）或环境变量
  （GXQUOTES_BASE_URL / KLINE_API_BASE_URL）读取；缺失时明确报错，绝不回退其他行情源。
- 遵守进程级共享请求间隔（默认 0.1s）与不可重试业务错误码立即失败语义。
- 错误文本对网关地址脱敏，不在异常或日志中泄露连接凭据。
"""
from __future__ import annotations

import os
import threading
import time
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

import httpx

DEFAULT_REQUEST_INTERVAL_S = 0.1
MIN_SAFE_INTERVAL_S = 0.1
DEFAULT_TIMEOUT_S = 15.0
DEFAULT_MAX_RETRIES = 2
NON_RETRYABLE_ERROR_NOS = frozenset({"-2300", "-989903", "-200608", "-206008"})

_RATE_LOCK = threading.Lock()
_LAST_REQUEST_MONO: float = 0.0


class GXQuotesError(RuntimeError):
    """GXQuotes 概念扩展基础异常。"""

    code: str = "gxquotes_error"


class GXQuotesConfigError(GXQuotesError):
    """网关未配置或配置非法。"""

    code = "gateway_not_configured"


class GXQuotesUnsupportedError(GXQuotesError):
    """未核验或不支持的能力明确拒绝。"""

    code = "unsupported_capability"


class GXQuotesAPIError(GXQuotesError):
    """网关返回业务错误码（ErrorNo / errorno）。"""

    code = "upstream_api_error"

    def __init__(self, error_no: str, message: str) -> None:
        self.error_no = str(error_no)
        super().__init__(f"GXQuotes 网关业务错误 ({self.error_no})")


class GXQuotesTransportError(GXQuotesError):
    """网络连接、HTTP 状态或超时错误。"""

    code = "upstream_transport_error"


class GXQuotesPayloadError(GXQuotesError):
    """网关响应非合法 JSON 或违反列式/结构契约。"""

    code = "upstream_payload_error"


def resolve_gateway_base_url() -> str:
    """按 TSP 优先级解析 GXQuotes 网关根地址（secrets.json > 环境变量）。"""
    candidates: list[str] = []
    try:
        from app import secrets_store

        loaded = secrets_store.load()
        for key in ("gxquotes_base_url", "kline_api_base_url"):
            val = loaded.get(key)
            if isinstance(val, str) and val.strip():
                candidates.append(val.strip())
    except (ImportError, OSError, ValueError):
        pass

    for env_key in ("GXQUOTES_BASE_URL", "KLINE_API_BASE_URL"):
        env_val = os.environ.get(env_key, "").strip()
        if env_val:
            candidates.append(env_val)

    if not candidates:
        raise GXQuotesConfigError(
            "未配置 GXQuotes 网关地址：请在环境变量 KLINE_API_BASE_URL（或 secrets.json 的 "
            "gxquotes_base_url）中配置已授权网关，当前不可用且不回退 TickFlow"
        )

    raw = candidates[0].rstrip("/")
    parsed = urlsplit(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise GXQuotesConfigError("GXQuotes 网关地址格式无效，须为 http:// 或 https:// 开头的完整地址")
    if raw.endswith("/reqxml"):
        raw = raw[: -len("/reqxml")]
    return raw


def is_gateway_configured() -> bool:
    """检查是否已配置合法格式的 GXQuotes 网关地址（不发起网络请求、不回显地址）。"""
    try:
        resolve_gateway_base_url()
        return True
    except GXQuotesConfigError:
        return False


def _resolve_interval_s(explicit: float | None) -> float:
    if explicit is not None:
        return max(MIN_SAFE_INTERVAL_S, float(explicit))
    raw = os.environ.get("GXQUOTES_REQUEST_INTERVAL_S", "").strip()
    if raw:
        try:
            return max(MIN_SAFE_INTERVAL_S, float(raw))
        except ValueError:
            pass
    return DEFAULT_REQUEST_INTERVAL_S


def _throttle(interval_s: float) -> None:
    """进程级共享限流：跨实例串行计算下一次允许请求的单调时钟时刻。"""
    global _LAST_REQUEST_MONO
    if interval_s <= 0:
        return
    sleep_for = 0.0
    with _RATE_LOCK:
        now = time.monotonic()
        earliest = _LAST_REQUEST_MONO + interval_s
        if earliest > now:
            sleep_for = earliest - now
            _LAST_REQUEST_MONO = earliest
        else:
            _LAST_REQUEST_MONO = now
    if sleep_for > 0:
        time.sleep(sleep_for)


def _extract_error(payload: Mapping[str, Any]) -> tuple[str, str] | None:
    for key in ("ErrorNo", "errorno", "ERRORNO"):
        if key in payload and payload[key] is not None:
            raw_no = str(payload[key]).strip()
            if raw_no and raw_no != "0":
                msg = str(
                    payload.get("ErrorMessage")
                    or payload.get("errormessage")
                    or payload.get("ERRORMESSAGE")
                    or "上游未返回错误详情"
                ).strip()
                return raw_no, msg
    return None


class GXQuotesHttpClient:
    """基于 httpx 的轻量只读协议客户端。"""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        request_interval_s: float | None = None,
        max_retries: int = DEFAULT_MAX_RETRIES,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._explicit_base_url = base_url.strip().rstrip("/") if isinstance(base_url, str) and base_url.strip() else None
        self._timeout_s = float(timeout_s)
        self._interval_s = _resolve_interval_s(request_interval_s)
        self._max_retries = max(0, int(max_retries))
        self._transport = transport

    def _endpoint(self) -> str:
        if self._explicit_base_url:
            parsed = urlsplit(self._explicit_base_url)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise GXQuotesConfigError("GXQuotes 网关地址格式无效")
            base = self._explicit_base_url[:-7] if self._explicit_base_url.endswith("/reqxml") else self._explicit_base_url
            return f"{base}/reqxml"
        return f"{resolve_gateway_base_url()}/reqxml"

    def request(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """发送单次 /reqxml GET 请求并返回校验后的 JSON 字典。"""
        endpoint = self._endpoint()
        query: dict[str, Any] = {str(k): v for k, v in params.items() if v is not None}
        query.setdefault("outtype", 1)

        last_exc: GXQuotesError | None = None
        attempts = self._max_retries + 1

        for attempt in range(attempts):
            _throttle(self._interval_s)
            try:
                with httpx.Client(timeout=self._timeout_s, transport=self._transport) as client:
                    resp = client.get(endpoint, params=query)
            except httpx.TimeoutException as exc:
                last_exc = GXQuotesTransportError(f"GXQuotes 网关请求超时（Action={query.get('Action')}）")
                if attempt + 1 < attempts:
                    time.sleep(min(0.2 * (2 ** attempt), 1.0))
                    continue
                raise last_exc from exc
            except httpx.HTTPError as exc:
                last_exc = GXQuotesTransportError(f"GXQuotes 网关网络连接失败（Action={query.get('Action')}）")
                if attempt + 1 < attempts:
                    time.sleep(min(0.2 * (2 ** attempt), 1.0))
                    continue
                raise last_exc from exc

            status = resp.status_code
            if status == 429 or status >= 500:
                last_exc = GXQuotesTransportError(
                    f"GXQuotes 网关返回 HTTP {status}（Action={query.get('Action')}）"
                )
                if attempt + 1 < attempts:
                    time.sleep(min(0.3 * (2 ** attempt), 1.5))
                    continue
                raise last_exc
            if status >= 400:
                raise GXQuotesTransportError(
                    f"GXQuotes 网关拒绝请求 HTTP {status}（Action={query.get('Action')}）"
                )

            try:
                data = resp.json()
            except ValueError as exc:
                raise GXQuotesPayloadError(
                    f"GXQuotes 网关返回非 JSON 内容（Action={query.get('Action')}）"
                ) from exc

            if not isinstance(data, dict):
                raise GXQuotesPayloadError(
                    f"GXQuotes 网关响应顶层须为 JSON 对象，实际为 {type(data).__name__}"
                )

            err = _extract_error(data)
            if err is not None:
                err_no, err_msg = err
                api_err = GXQuotesAPIError(err_no, err_msg)
                if err_no in NON_RETRYABLE_ERROR_NOS or attempt + 1 >= attempts:
                    raise api_err
                last_exc = api_err
                time.sleep(min(0.2 * (2 ** attempt), 1.0))
                continue

            return data

        assert last_exc is not None
        raise last_exc
