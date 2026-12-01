"""指数/ETF 标的目录使用独立数据源路由，不随日 K 且不静默跨源。"""

from __future__ import annotations

from types import SimpleNamespace

import polars as pl

from app.services import index_sync, preferences


def _custom(monkeypatch, provider) -> None:
    from app.data_providers import custom as custom_sources

    monkeypatch.setattr(preferences, "configured_instruments_data_provider", lambda: "gxquotes")
    monkeypatch.setattr(custom_sources, "is_custom_provider", lambda name: name == "gxquotes")
    monkeypatch.setattr(custom_sources, "provider_has_dataset", lambda name, ds: ds == "instruments")
    monkeypatch.setattr(custom_sources, "get_provider", lambda name: provider)
    monkeypatch.setattr(
        index_sync,
        "get_client",
        lambda: (_ for _ in ()).throw(AssertionError("must not fall back to TickFlow")),
    )


def test_missing_selected_index_catalog_does_not_cross_source(monkeypatch) -> None:
    from app.data_providers import custom as custom_sources

    monkeypatch.setattr(
        preferences, "configured_instruments_data_provider", lambda: "missing-source"
    )
    monkeypatch.setattr(custom_sources, "is_custom_provider", lambda name: False)
    monkeypatch.setattr(
        index_sync,
        "get_client",
        lambda: (_ for _ in ()).throw(AssertionError("must not fall back")),
    )

    assert index_sync._fetch_instruments_by_type("index", "index").is_empty()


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


def test_index_catalog_uses_selected_instrument_provider(monkeypatch) -> None:
    calls: list[str] = []
    provider = SimpleNamespace(
        get_instruments=lambda asset_type: calls.append(asset_type)
        or [
            {
                "symbol": "000001.SH",
                "name": "上证指数",
                "code": "000001",
                "exchange": "SH",
                "asset_type": "index",
            },
            {
                "symbol": "899050.BJ",
                "name": "北证50",
                "code": "899050",
                "exchange": "BJ",
                "asset_type": "index",
            },
        ]
    )
    _custom(monkeypatch, provider)

    frame = index_sync._fetch_instruments_by_type("index", "index")

    assert calls == ["index"]
    assert frame["symbol"].to_list() == ["000001.SH", "899050.BJ"]
    assert frame["asset_type"].to_list() == ["index", "index"]


def test_custom_catalog_never_runs_tickflow_paid_supplement(monkeypatch) -> None:
    provider = SimpleNamespace(
        get_instruments=lambda asset_type: [
            {
                "symbol": "000001.SH",
                "name": "上证指数",
                "code": "000001",
                "exchange": "SH",
                "asset_type": "index",
            }
        ]
    )
    _custom(monkeypatch, provider)
    monkeypatch.setattr(
        "app.tickflow.policy.detect_capabilities",
        lambda force=False: SimpleNamespace(has=lambda cap: True),
    )

    saved: list[pl.DataFrame] = []
    repo = SimpleNamespace(
        save_index_instruments=lambda df: saved.append(df),
        save_etf_instruments=lambda df: None,
        refresh_index_views=lambda: None,
    )

    assert index_sync.sync_index_instruments(repo, pull_index=True, pull_etf=False) == 1
    assert saved[0]["symbol"].to_list() == ["000001.SH"]


def test_index_catalog_requires_exact_asset_identity(monkeypatch) -> None:
    provider = SimpleNamespace(
        get_instruments=lambda asset_type: [
            {
                "symbol": "000001.SH",
                "name": "上证指数",
                "code": "000001",
                "exchange": "SH",
            }
        ]
    )
    _custom(monkeypatch, provider)

    assert index_sync._fetch_instruments_by_type("index", "index").is_empty()
