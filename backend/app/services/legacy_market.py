"""Compatibility boundary for persisted market source identifiers and URLs."""
from __future__ import annotations

from app.plugins.gxquotes.client import is_retired_url as is_retired_url

RETIRED_ID = "tickflow"
RETIRED_SECRETS = ("tickflow_api_key", "tickflow_base_url")
CURRENT_VERSION = 3


class RetiredSourceError(ValueError):
    """Persisted or submitted configuration names a decommissioned provider."""


def is_retired(name: object) -> bool:
    return str(name or "").strip().casefold() == RETIRED_ID


def checked_version(saved: dict, legacy: bool) -> int:
    if not isinstance(saved, dict):
        raise ValueError("偏好设置损坏，无法安全识别原行情源")
    version = saved.get("provider_routes_version", 1 if legacy else CURRENT_VERSION)
    if type(version) is not int or version not in (1, 2, CURRENT_VERSION):
        raise ValueError("无法识别行情源配置版本")
    return version


def plan_routes(saved: dict, *, legacy: bool, factors_verified: bool) -> dict[str, str]:
    """v1 defaulted all routes to the old provider. v2 left finance and factors blank."""
    from app.data_providers.capabilities import DEFAULT_ROUTES

    version = checked_version(saved, legacy)
    defaults = dict(DEFAULT_ROUTES, financial_data_provider="akshare",
                    adj_factor_provider="baostock" if factors_verified else "")
    routes = {}
    for field, default in defaults.items():
        implicit = "" if version == 2 and field in ("financial_data_provider", "adj_factor_provider") else default
        value = saved.get(field, implicit)
        if value is not None and not isinstance(value, str):
            raise ValueError("行情源配置损坏")
        routes[field] = default if is_retired(value) else (value or "").strip()
    return routes
