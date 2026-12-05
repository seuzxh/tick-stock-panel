"""Opt-in fixtures for source-independent storage and calculation tests."""

import pytest


@pytest.fixture
def verified_adjustment(monkeypatch):
    """Supply a declared factor capability; production admission stays enabled.

    This fixture does not claim that the real GXQuotes plugin has factors.
    Gate and provider integration tests must not request it.
    """
    from app.data_providers import custom
    from app.services import preferences

    original = custom.provider_has_dataset
    monkeypatch.setattr(preferences, "get_adj_factor_provider", lambda: "gxquotes")
    monkeypatch.setattr(custom, "provider_has_dataset", lambda name, dataset:
                        True if (name, dataset) == ("gxquotes", "adj_factor")
                        else original(name, dataset))
