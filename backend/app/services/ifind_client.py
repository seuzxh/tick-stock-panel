"""同花顺 iFinD 数据接口 HTTP 客户端（运行时精简实现）。

不依赖 ``ifind-data-api`` 技能目录下的 ``scripts/`` 或 ``config/token_config.json``。
凭证来源按优先级:
  1. 显式传入的 ``access_token`` / ``refresh_token`` 或 ``refresh_token_provider`` 回调
     （便于后续直接接入另一分支的 refresh token 配置页）。
  2. 环境变量: ``IFIND_API_ACCESS_TOKEN`` / ``IFIND_API_REFRESH_TOKEN`` / ``IFIND_API_BASE_URL``。
  3. 插件凭证回退: ``app.plugins.ifind.credentials.get_refresh_token()``（不可用时静默返回 ``None``）。

并发与安全:
  - ``access_token`` 缓存与单次刷新受 ``threading.Lock`` 保护。
  - HTTP 401 或鉴权类业务错误码最多自动刷新一次并重试。
  - 日志严禁打印任何 token 值或敏感请求头。
"""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import date
from typing import Any, Callable

import httpx

logger = logging.getLogger(__name__)

DEFAULT_IFIND_BASE_URL = "https://quantapi.51ifind.com/api/v1"
DEFAULT_TIMEOUT_S = 30.0
DEFAULT_MIN_INTERVAL_S = 0.12  # 安全低于试用版单函数 10 QPS

# 常见 iFinD 鉴权失效错误码（同时配合 errmsg 关键词判定）
_AUTH_ERROR_CODES = frozenset({-1010, -1302, -1303, -4000})


class IfindApiError(RuntimeError):
    """iFinD HTTP 或业务接口错误。"""

    def __init__(self, message: str, *, errorcode: int | None = None, status_code: int | None = None) -> None:
        super().__init__(message)
        self.errorcode = errorcode
        self.status_code = status_code


class IfindAuthError(IfindApiError):
    """iFinD 凭证缺失或鉴权失败。"""


def _clean_secret(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in {"none", "null", "your_refresh_token", "your_access_token"}:
        return None
    return text


def _coerce_error_code(raw: Any) -> int | None:
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        text = raw.strip()
        if text.lstrip("-").isdigit():
            return int(text)
    return None


def _is_auth_failure(payload: dict[str, Any]) -> bool:
    code = _coerce_error_code(payload.get("errorcode"))
    if code is not None and code in _AUTH_ERROR_CODES:
        return True
    msg = str(payload.get("errmsg") or "").lower()
    if any(k in msg for k in ("access_token", "token invalid", "token expired", "unauthorized", "令牌")):
        return True
    return False


class IfindClient:
    """线程安全的 iFinD Data API 客户端（支持数据池、基础函数与交易日历）。"""

    def __init__(
        self,
        *,
        access_token: str | None = None,
        refresh_token: str | None = None,
        refresh_token_provider: Callable[[], str | None] | None = None,
        base_url: str | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        min_interval_s: float = DEFAULT_MIN_INTERVAL_S,
        max_retries: int = 3,
        http_client: httpx.Client | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        env_base = os.getenv("IFIND_API_BASE_URL") or os.getenv("IFIND_DATA_API_BASE_URL")
        self.base_url = (base_url or env_base or DEFAULT_IFIND_BASE_URL).rstrip("/")
        self.timeout_s = float(timeout_s)
        self.min_interval_s = max(0.0, float(min_interval_s))
        self.max_retries = max(0, int(max_retries))
        self._sleep = sleep_fn
        self._refresh_token_static = _clean_secret(refresh_token)
        self._refresh_token_provider = refresh_token_provider
        self._access_token = _clean_secret(
            access_token
            if access_token is not None
            else (os.getenv("IFIND_API_ACCESS_TOKEN") or os.getenv("ifind_api_access_token"))
        )
        self._lock = threading.Lock()
        self._rate_lock = threading.Lock()
        self._last_request_ts = 0.0
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(timeout=self.timeout_s)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> IfindClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _resolve_refresh_token(self) -> str | None:
        if self._refresh_token_static:
            return self._refresh_token_static
        if self._refresh_token_provider is not None:
            provided = _clean_secret(self._refresh_token_provider())
            if provided:
                return provided
        env_token = _clean_secret(
            os.getenv("IFIND_API_REFRESH_TOKEN") or os.getenv("ifind_api_refresh_token")
        )
        if env_token:
            return env_token
        try:
            from app.plugins.ifind.credentials import get_refresh_token

            return _clean_secret(get_refresh_token())
        except Exception:  # noqa: BLE001
            return None

    def _throttle(self) -> None:
        if self.min_interval_s <= 0:
            return
        with self._rate_lock:
            now = time.monotonic()
            wait = self.min_interval_s - (now - self._last_request_ts)
            if wait > 0:
                self._sleep(wait)
                now = time.monotonic()
            self._last_request_ts = now

    def _ensure_access_token(self, *, force_refresh: bool = False, failed_token: str | None = None) -> str:
        with self._lock:
            if not force_refresh and self._access_token:
                return self._access_token
            # 若其他线程已刷新为新 token，直接复用，避免并发重复刷新
            if force_refresh and self._access_token and failed_token and self._access_token != failed_token:
                return self._access_token
            refresh = self._resolve_refresh_token()
            if not refresh:
                raise IfindAuthError("缺少 iFinD refresh_token 或有效 access_token，请检查环境变量或令牌配置")
            url = f"{self.base_url}/get_access_token"
            try:
                resp = self._client.post(
                    url,
                    headers={"Content-Type": "application/json", "refresh_token": refresh},
                    timeout=self.timeout_s,
                )
            except httpx.HTTPError as exc:
                raise IfindAuthError(f"iFinD 刷新令牌网络失败: {type(exc).__name__}") from exc
            if resp.status_code != 200:
                raise IfindAuthError(
                    f"iFinD 刷新令牌失败: HTTP {resp.status_code}",
                    status_code=resp.status_code,
                )
            try:
                payload = resp.json()
            except ValueError as exc:
                raise IfindAuthError("iFinD 刷新令牌响应不是合法 JSON") from exc
            data = payload.get("data") if isinstance(payload, dict) else None
            token = _clean_secret(data.get("access_token") if isinstance(data, dict) else None)
            if not token:
                code = _coerce_error_code(payload.get("errorcode")) if isinstance(payload, dict) else None
                errmsg = str(payload.get("errmsg") or "未返回 access_token") if isinstance(payload, dict) else "响应异常"
                raise IfindAuthError(f"iFinD 刷新令牌失败 (code={code}): {errmsg}", errorcode=code)
            self._access_token = token
            logger.info("iFinD access_token 已刷新")
            return token

    def post_json(self, endpoint: str, payload: dict[str, Any]) -> dict[str, Any]:
        """调用 iFinD POST 数据接口，含节流、瞬时重试与独立预算的单次令牌自动刷新。"""
        url = f"{self.base_url}/{endpoint.lstrip('/')}"
        refreshed = False
        attempt = 0

        while True:
            token = self._ensure_access_token(force_refresh=False)
            self._throttle()
            try:
                resp = self._client.post(
                    url,
                    json=payload,
                    headers={"Content-Type": "application/json", "access_token": token},
                    timeout=self.timeout_s,
                )
            except httpx.HTTPError as exc:
                if attempt < self.max_retries:
                    attempt += 1
                    self._sleep(min(4.0, 0.5 * (2 ** (attempt - 1))))
                    continue
                raise IfindApiError(f"iFinD 请求 {endpoint} 网络异常: {type(exc).__name__}") from exc

            if resp.status_code == 401:
                if not refreshed:
                    refreshed = True
                    self._ensure_access_token(force_refresh=True, failed_token=token)
                    continue
                raise IfindAuthError(f"iFinD 接口 {endpoint} 鉴权失败: HTTP 401", status_code=401)

            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt < self.max_retries:
                    attempt += 1
                    self._sleep(min(10.0, 1.0 * (2 ** (attempt - 1))))
                    continue
                raise IfindApiError(
                    f"iFinD 接口 {endpoint} 返回 HTTP {resp.status_code}",
                    status_code=resp.status_code,
                )

            if resp.status_code != 200:
                raise IfindApiError(
                    f"iFinD 接口 {endpoint} 返回 HTTP {resp.status_code}",
                    status_code=resp.status_code,
                )

            try:
                body = resp.json()
            except ValueError as exc:
                raise IfindApiError(f"iFinD 接口 {endpoint} 响应不是合法 JSON") from exc
            if not isinstance(body, dict):
                raise IfindApiError(f"iFinD 接口 {endpoint} 响应结构不是对象")

            raw_code = body.get("errorcode")
            errorcode = _coerce_error_code(raw_code)
            if errorcode not in (0, None) or (raw_code not in (0, None, "0") and errorcode is None):
                if _is_auth_failure(body) and not refreshed:
                    refreshed = True
                    self._ensure_access_token(force_refresh=True, failed_token=token)
                    continue
                errmsg = str(body.get("errmsg") or "")
                raise IfindApiError(
                    f"iFinD 接口 {endpoint} 返回错误 code={raw_code}: {errmsg}",
                    errorcode=errorcode,
                )
            return body

    def data_pool(
        self,
        *,
        reportname: str,
        date_str: str,
        blockname: str,
        outputpara: str,
        iv_type: str = "allcontract",
    ) -> dict[str, Any]:
        return self.post_json(
            "data_pool",
            {
                "reportname": reportname,
                "functionpara": {
                    "date": date_str,
                    "blockname": blockname,
                    "iv_type": iv_type,
                },
                "outputpara": outputpara,
            },
        )

    def basic_data_service(
        self,
        codes: list[str] | str,
        indipara: list[dict[str, Any]],
    ) -> dict[str, Any]:
        codes_str = ",".join(codes) if isinstance(codes, list) else str(codes)
        return self.post_json(
            "basic_data_service",
            {
                "codes": codes_str,
                "indipara": indipara,
            },
        )

    def get_trade_dates(
        self,
        start_date: date,
        end_date: date,
        *,
        marketcode: str = "212001",
    ) -> list[date]:
        body = self.post_json(
            "get_trade_dates",
            {
                "marketcode": marketcode,
                "startdate": start_date.isoformat(),
                "enddate": end_date.isoformat(),
                "functionpara": {
                    "mode": "1",
                    "dateType": "0",
                    "period": "D",
                    "dateFormat": "0",
                },
            },
        )
        tables = body.get("tables")
        raw_dates: list[str] = []
        if isinstance(tables, dict) and isinstance(tables.get("time"), list):
            raw_dates = [str(x) for x in tables["time"]]
        elif isinstance(body.get("dates"), list):
            raw_dates = [str(x) for x in body["dates"]]
        elif isinstance(tables, list) and tables and isinstance(tables[0], dict):
            tbl = tables[0].get("table")
            if isinstance(tbl, dict):
                for key in ("time", "dates"):
                    if isinstance(tbl.get(key), list):
                        raw_dates = [str(x) for x in tbl[key]]
                        break
        out: list[date] = []
        for item in raw_dates:
            text = item.strip()[:10].replace("/", "-")
            if len(text) == 8 and text.isdigit():
                text = f"{text[:4]}-{text[4:6]}-{text[6:8]}"
            try:
                out.append(date.fromisoformat(text))
            except ValueError:
                continue
        return sorted(set(out))
