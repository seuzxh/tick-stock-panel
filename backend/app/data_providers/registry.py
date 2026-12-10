"""Resolve explicitly selected, managed market providers."""
from __future__ import annotations

from app.data_providers.base import ProviderRequestError


def get_provider(name: str):
    from app.data_providers import custom
    from app.services.provider_routing import ensure_market_ready

    ensure_market_ready()
    if not name:
        raise ProviderRequestError("尚未配置行情来源")
    try:
        return custom.get_provider(name)
    except Exception as exc:
        raise ProviderRequestError("所选行情来源不可用") from exc


def require_provider(dataset: str):
    """Only open a provider that declares the requested capability."""
    from app.data_providers import custom
    from app.data_providers.capabilities import CAPABILITY_REGISTRY, current_routing

    cap = next((item for item in CAPABILITY_REGISTRY if item['id'] == dataset), None)
    name = current_routing().get(cap["field"]) if cap else None
    if not name or not custom.provider_has_dataset(name, dataset):
        raise ProviderRequestError(f"未配置可用的 {dataset} 数据源")
    return get_provider(name)
