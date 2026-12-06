"""Only usable selections grant runtime capabilities, independently by dataset."""
from unittest.mock import MagicMock

import pytest

from app.data_providers import capabilities
from app.data_providers.runtime import Cap, CapabilitySet, detect_capabilities, readiness_label
from app.services import provider_routing


@pytest.mark.parametrize(("dataset", "expected"), [
    ("daily", Cap.KLINE_DAILY_BATCH), ("minute", Cap.KLINE_MINUTE_BATCH),
    ("full_minute", Cap.INTRADAY_UNIVERSE), ("realtime", Cap.QUOTE_BATCH),
    ("instruments", Cap.INSTRUMENTS), ("trade_detail", Cap.TRADE_DETAIL),
    ("depth5", Cap.DEPTH5_BATCH), ("financial", Cap.FINANCIAL), ("adj_factor", Cap.ADJ_FACTOR),
])
@pytest.mark.parametrize("usable", [True, False])
def test_ready_dataset_grants_its_own_capability(monkeypatch, dataset, expected, usable):
    rows = [{"id": row["id"], "usable": row["id"] == dataset and usable}
            for row in capabilities.CAPABILITY_REGISTRY]
    monkeypatch.setattr(capabilities, "resolve_capability_sources", lambda: rows)
    monkeypatch.setattr(provider_routing, "migration_pending", lambda: False)
    caps = detect_capabilities()
    assert caps.has(expected) == usable
    assert readiness_label() == f"已就绪 {int(usable)}/9"
    assert caps.has(Cap.INTRADAY_UNIVERSE) == (usable and dataset == "full_minute")
    monkeypatch.setattr(provider_routing, "migration_pending", lambda: True)
    assert not detect_capabilities().all()


def test_update_data_providers_refreshes_capability_snapshot(monkeypatch):
    """切换数据源后 app.state.capabilities 快照应刷新 (读缓存+增广, 无网络)。"""
    from app.api import settings as settings_api

    monkeypatch.setattr("app.services.preferences.save", lambda upd: None)
    sentinel = CapabilitySet()
    monkeypatch.setattr(settings_api, "detect_capabilities", lambda: sentinel)

    mock_request = MagicMock()
    settings_api.update_data_providers(
        MagicMock(model_dump=lambda exclude_none: {"daily_data_provider": "mock_src"}),
        mock_request,
    )
    assert mock_request.app.state.capabilities is sentinel
