"""指数/ETF 标的目录使用独立数据源路由，不随日 K 且不静默跨源。"""

from __future__ import annotations

from types import SimpleNamespace

from app.services import index_sync, preferences


def _custom(monkeypatch, provider) -> None:
    from app.data_providers import custom as custom_sources

    monkeypatch.setattr(preferences, "get_instruments_data_provider", lambda: "gxquotes")
    monkeypatch.setattr(custom_sources, "is_custom_provider", lambda name: name == "gxquotes")
    monkeypatch.setattr(custom_sources, "provider_has_dataset", lambda name, ds: ds == "instruments")
    monkeypatch.setattr(custom_sources, "get_provider", lambda name: provider)
    monkeypatch.setattr(
        index_sync,
        "get_client",
        lambda: (_ for _ in ()).throw(AssertionError("must not fall back to TickFlow")),
    )


def test_etf_catalog_uses_selected_instrument_provider(monkeypatch) -> None:
    calls: list[str] = []
    provider = SimpleNamespace(
        get_instruments=lambda asset_type: calls.append(asset_type)
        or [
            {
                "symbol": "510300.SH",
                "name": "沪深300ETF",
                "code": "510300",
                "exchange": "SH",
                "asset_type": "etf",
            }
        ]
    )
    _custom(monkeypatch, provider)

    frame = index_sync._fetch_instruments_by_type("etf", "etf")

    assert calls == ["etf"]
    assert frame.to_dicts() == [
        {
            "symbol": "510300.SH",
            "name": "沪深300ETF",
            "code": "510300",
            "asset_type": "etf",
        }
    ]


def test_selected_etf_catalog_failure_does_not_cross_source(monkeypatch) -> None:
    provider = SimpleNamespace(
        get_instruments=lambda asset_type: (_ for _ in ()).throw(RuntimeError("upstream down"))
    )
    _custom(monkeypatch, provider)

    assert index_sync._fetch_instruments_by_type("etf", "etf").is_empty()
