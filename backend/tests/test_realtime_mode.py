"""Realtime mode follows the routed capability and migration status."""
import pytest

from app.data_providers import custom
from app.services import preferences, provider_routing
from app.services.quote_service import QuoteService


@pytest.mark.parametrize(("name", "ready", "pending", "mode"), [
    ("gxquotes", True, False, "full_market"), ("tdxquant", True, False, "full_market"),
    ("", True, False, "none"), ("unknown", False, False, "none"),
    ("gxquotes", True, True, "none"),
])
def test_realtime_mode(monkeypatch, name, ready, pending, mode):
    monkeypatch.setattr(preferences, "get_realtime_data_provider", lambda: name)
    monkeypatch.setattr(custom, "provider_has_dataset", lambda provider, cap: ready and cap == "realtime")
    monkeypatch.setattr(provider_routing, "migration_pending", lambda: pending)
    assert QuoteService.realtime_mode() == mode
    assert QuoteService.is_realtime_allowed() is (mode != "none")
