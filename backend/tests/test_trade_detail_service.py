"""Provider-neutral L1 aggregated trade-detail routing and API contract."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import intraday
from app.data_providers.base import ProviderRequestError
from app.services import trade_detail_service

SYMBOL = "600519.SH"
ROW = {
    "symbol": SYMBOL,
    "sequence": 42,
    "timestamp": 1_796_007_600_000,
    "price": 1_420.01,
    "volume_shares": 100,
    "cumulative_volume_shares": 1_000,
    "trade_count": 2,
    "sign": 1,
}


def _route(monkeypatch, provider_name: str, provider=None, *, has_dataset: bool = True):
    monkeypatch.setattr("app.services.preferences.get_trade_detail_provider", lambda: provider_name)
    monkeypatch.setattr(
        "app.data_providers.custom.provider_has_dataset",
        lambda name, dataset: name == provider_name and dataset == "trade_detail" and has_dataset,
    )
    get_provider = MagicMock(return_value=provider)
    monkeypatch.setattr("app.data_providers.custom.get_provider", get_provider)
    return get_provider


def test_selected_provider_returns_l1_aggregated_rows(monkeypatch):
    provider = MagicMock()
    provider.get_trade_details.return_value = [ROW]
    _route(monkeypatch, "gxquotes", provider)

    result = trade_detail_service.get_trade_details(SYMBOL, count=20)

    assert result == {
        "provider": "gxquotes",
        "kind": "l1_aggregated",
        "symbol": SYMBOL,
        "count": 1,
        "rows": [ROW],
    }
    provider.get_trade_details.assert_called_once_with(SYMBOL, count=20)


@pytest.mark.parametrize(
    ("provider_name", "has_dataset"),
    [("tickflow", True), ("gxquotes", False)],
)
def test_unavailable_route_is_explicit_and_never_falls_back(
    monkeypatch, provider_name, has_dataset
):
    get_provider = _route(monkeypatch, provider_name, MagicMock(), has_dataset=has_dataset)

    with pytest.raises(trade_detail_service.TradeDetailUnavailableError):
        trade_detail_service.get_trade_details(SYMBOL, count=20)

    get_provider.assert_not_called()


@pytest.mark.parametrize(
    "rows",
    [
        {"not": "a list"},
        [{**ROW, "symbol": "000001.SZ"}],
        [{key: value for key, value in ROW.items() if key != "sign"}],
        [{**ROW, "price": float("nan")}],
        [{**ROW, "price": 0}],
        [{**ROW, "volume_shares": -1}],
        [{**ROW, "sequence": -1}],
        [{**ROW, "timestamp": 0}],
    ],
)
def test_malformed_provider_output_fails_closed(monkeypatch, rows):
    provider = MagicMock()
    provider.get_trade_details.return_value = rows
    _route(monkeypatch, "gxquotes", provider)

    with pytest.raises(ProviderRequestError, match="malformed"):
        trade_detail_service.get_trade_details(SYMBOL, count=20)


def test_provider_returning_more_than_requested_fails_closed(monkeypatch):
    provider = MagicMock()
    provider.get_trade_details.return_value = [ROW, {**ROW, "sequence": 43}]
    _route(monkeypatch, "gxquotes", provider)

    with pytest.raises(ProviderRequestError, match="malformed"):
        trade_detail_service.get_trade_details(SYMBOL, count=1)


def test_provider_load_race_is_explicitly_unavailable(monkeypatch):
    get_provider = _route(monkeypatch, "gxquotes", MagicMock())
    get_provider.side_effect = ValueError("registry changed")

    with pytest.raises(trade_detail_service.TradeDetailUnavailableError):
        trade_detail_service.get_trade_details(SYMBOL, count=20)


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(intraday.router)
    return TestClient(app)


def test_trade_detail_api_returns_normalized_response(monkeypatch):
    payload = {
        "provider": "gxquotes",
        "kind": "l1_aggregated",
        "symbol": SYMBOL,
        "count": 1,
        "rows": [ROW],
    }
    call = MagicMock(return_value=payload)
    monkeypatch.setattr("app.services.trade_detail_service.get_trade_details", call)

    response = _client().get("/api/intraday/trade-details", params={"symbol": SYMBOL, "count": 20})

    assert response.status_code == 200
    assert response.json() == payload
    call.assert_called_once_with(SYMBOL, count=20)


@pytest.mark.parametrize(
    ("params", "expected_status"),
    [
        ({"symbol": "bad", "count": 20}, 422),
        ({"symbol": SYMBOL, "count": 0}, 422),
        ({"symbol": SYMBOL, "count": 1501}, 422),
    ],
)
def test_trade_detail_api_validates_symbol_and_count(monkeypatch, params, expected_status):
    call = MagicMock()
    monkeypatch.setattr("app.services.trade_detail_service.get_trade_details", call)

    response = _client().get("/api/intraday/trade-details", params=params)

    assert response.status_code == expected_status
    call.assert_not_called()


def test_trade_detail_api_maps_unavailable_route_to_503(monkeypatch):
    monkeypatch.setattr(
        "app.services.trade_detail_service.get_trade_details",
        MagicMock(side_effect=trade_detail_service.TradeDetailUnavailableError("not configured")),
    )

    response = _client().get("/api/intraday/trade-details", params={"symbol": SYMBOL})

    assert response.status_code == 503
    assert response.json() == {"detail": "not configured"}
