from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace

import polars as pl
import pytest
from test_engine_routed_daily import factor_input, routed
from tivelo_contracts.errors import ErrorCode, TiveloError
from tivelo_data.providers import local_context

from app.config import settings
from app.data_providers import custom as custom_sources
from app.data_providers.base import ProviderRequestError
from app.data_providers.custom import loader
from app.plugins.ifind.client import IFindError
from app.plugins.ifind.factors import fetch_adj_factors
from app.services import preferences
from app.services.engine_jobs import routed_daily
from app.services.engine_jobs.routed_daily import open_factor_source


@pytest.fixture(autouse=True)
def isolated_route(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(loader, "_PROVIDERS", {})
    monkeypatch.setattr(loader, "_PLUGIN_STATUS", {})
    monkeypatch.setattr(preferences, "_cache", None)
    monkeypatch.setattr(preferences, "_cache_sig", None)
    monkeypatch.delenv("IFIND_API_KEY", raising=False)


def ifind_input(symbols=("600000.SH",), **updates):
    spec = factor_input(routed(symbols=symbols)).model_copy(update={
        "expected_provider": "ifind",
        "representation": "event_ratio",
        "baseline_date": None,
    })
    return spec.model_copy(update=updates)


def enable_ifind_route(monkeypatch):
    loader.load_bundled_manifest("ifind")
    preferences.save({"adj_factor_provider": "ifind"})
    monkeypatch.setattr(routed_daily, "check_workspace", lambda store: None)
    monkeypatch.setattr(routed_daily, "resolve_capability_sources", lambda: [
        {"id": "adj_factor", "source": "ifind", "usable": True},
    ])
    monkeypatch.setattr(custom_sources, "provider_has_dataset", lambda name, dataset: True)
    monkeypatch.setattr(custom_sources, "get_provider", lambda name: SimpleNamespace(builtin=True))


def test_open_uses_builtin_ifind_observation(monkeypatch):
    enable_ifind_route(monkeypatch)

    provider = open_factor_source(SimpleNamespace(), ifind_input())

    assert type(provider).__name__ == "IFindFactorObservation"
    provider.close()


def test_mixed_history_confirms_unchanged_stock_without_fabricating_an_event(monkeypatch):
    enable_ifind_route(monkeypatch)
    spec = ifind_input(symbols=("600000.SH", "000001.SZ"))
    observation = open_factor_source(SimpleNamespace(), spec)
    context = local_context()
    observation.check_ready(context)

    def verified_events(symbols, lower, upper, asset_type):
        assert symbols == ["600000.SH", "000001.SZ"]
        assert (lower, upper) == (date(2025, 7, 1), date(2025, 7, 2))
        return pl.DataFrame({
            "symbol": ["600000.SH"], "trade_date": [lower], "ex_factor": [1.25],
        })

    monkeypatch.setattr(observation.client, "get_adj_factors", verified_events)
    try:
        page = observation.fetch(spec.request, None, context)
        assert page.coverage.completed_units == 2
        assert [record.instrument_id for record in page.records] == ["security-0"]
    finally:
        observation.close()


@pytest.mark.parametrize(("selected", "origin", "code"), [
    ("", "builtin", ErrorCode.SOURCE_UNAVAILABLE),
    ("other", "builtin", ErrorCode.DATA_CONFLICT),
    ("ifind", "external", ErrorCode.UNSUPPORTED_CAPABILITY),
])
def test_open_rejects_invalid_or_external_ifind_route(monkeypatch, selected, origin, code):
    enable_ifind_route(monkeypatch)
    preferences.save({"adj_factor_provider": selected})
    monkeypatch.setattr(custom_sources, "is_builtin", lambda name: origin == "builtin")

    with pytest.raises(TiveloError) as error:
        open_factor_source(SimpleNamespace(), ifind_input())

    assert error.value.code == code


def test_capture_publishes_only_price_factor_metadata(monkeypatch):
    from app.services.engine_jobs.ifind_factors import IFindFactorObservation

    enable_ifind_route(monkeypatch)
    frame = pl.DataFrame({
        "symbol": ["600000.SH"],
        "trade_date": [date(2025, 7, 1)],
        "ex_factor": [1.25],
    })
    monkeypatch.setattr(
        "app.plugins.ifind.provider.Provider.get_adj_factors",
        lambda *args, **kwargs: frame,
    )
    observed = datetime(2025, 7, 3, 12, tzinfo=UTC)
    provider = IFindFactorObservation(ifind_input(), now=lambda: observed)
    context = local_context()
    provider.check_ready(context)

    page = provider.fetch(ifind_input().request, None, context)

    assert [(record.instrument_id, record.value) for record in page.records] == [
        ("security-0", Decimal("1.250000000000")),
    ]
    record = page.records[0]
    assert record.source_id == "ifind"
    assert record.available_at == observed
    assert record.definition_id == "ifind.cn.af2-price.ratio-dec12.v1"
    assert record.factor_kind == "event_ratio"
    assert "latest_reconstruction" in provider.describe().capabilities[0].knowledge_basis
    provider.close()


def ready_provider(monkeypatch, observed=None):
    from app.services.engine_jobs.ifind_factors import IFindFactorObservation

    enable_ifind_route(monkeypatch)
    observed = observed or datetime(2025, 7, 3, 12, tzinfo=UTC)
    provider = IFindFactorObservation(ifind_input(), now=lambda: observed)
    context = local_context()
    provider.check_ready(context)
    return provider, context


@pytest.mark.parametrize(("status", "code"), [
    (401, ErrorCode.AUTHENTICATION_FAILED),
    (403, ErrorCode.AUTHENTICATION_FAILED),
    (429, ErrorCode.RATE_LIMITED),
    (503, ErrorCode.SOURCE_UNAVAILABLE),
])
def test_provider_errors_keep_status_and_hide_details(monkeypatch, status, code):
    provider, context = ready_provider(monkeypatch)

    def fail(*args, **kwargs):
        error = ProviderRequestError("safe generic message")
        error.status_code = status
        raise error

    monkeypatch.setattr(provider.client, "get_adj_factors", fail)

    with pytest.raises(TiveloError) as error:
        provider.fetch(ifind_input().request, None, context)

    assert error.value.code == code
    assert "safe generic message" not in str(error.value)
    provider.close()


def test_cancelled_provider_error_is_cancellation(monkeypatch):
    provider, _ = ready_provider(monkeypatch)

    def fail(*args, **kwargs):
        raise ProviderRequestError("cancelled")

    monkeypatch.setattr(provider.client, "get_adj_factors", fail)
    context = SimpleNamespace(
        cancelled=lambda: True,
        check_cancelled=lambda: (_ for _ in ()).throw(TiveloError(ErrorCode.CANCELLED, "cancelled")),
    )

    with pytest.raises(TiveloError) as error:
        provider._read_window(("600000.SH",), date(2025, 6, 30), date(2025, 7, 3), context)

    assert error.value.code == ErrorCode.CANCELLED
    provider.close()


def test_route_change_after_response_is_rejected(monkeypatch):
    provider, context = ready_provider(monkeypatch)
    frame = pl.DataFrame({
        "symbol": ["600000.SH"], "trade_date": [date(2025, 7, 1)], "ex_factor": [1.25],
    })

    def fetch(*args, **kwargs):
        preferences.save({"adj_factor_provider": "other"})
        return frame

    monkeypatch.setattr(provider.client, "get_adj_factors", fetch)

    with pytest.raises(TiveloError) as error:
        provider.fetch(ifind_input().request, None, context)

    assert error.value.code == ErrorCode.DATA_CONFLICT
    provider.close()


def test_empty_frame_confirms_no_events_for_each_requested_symbol(monkeypatch):
    provider, context = ready_provider(monkeypatch)
    monkeypatch.setattr(provider.client, "get_adj_factors", lambda *args, **kwargs: pl.DataFrame({
        "symbol": pl.Series([], dtype=pl.String),
        "trade_date": pl.Series([], dtype=pl.Date),
        "ex_factor": pl.Series([], dtype=pl.Float64),
    }))

    page = provider.fetch(ifind_input().request, None, context)

    assert not page.records
    assert page.coverage.completed_units == 1
    provider.close()


@pytest.mark.parametrize("frame", [
    pl.DataFrame(),
    pl.DataFrame({"symbol": ["600000.SH"], "trade_date": ["2025-07-01"], "ex_factor": [1.25]}),
])
def test_invalid_frame_never_becomes_confirmed_empty(monkeypatch, frame):
    provider, context = ready_provider(monkeypatch)
    monkeypatch.setattr(provider.client, "get_adj_factors", lambda *args, **kwargs: frame)

    with pytest.raises(TiveloError) as error:
        provider.fetch(ifind_input().request, None, context)

    assert error.value.code == ErrorCode.CONTRACT_INVALID
    provider.close()


@pytest.mark.parametrize("status", [401, 403, 429, 503])
def test_workbench_error_preserves_http_status_for_engine_mapping(monkeypatch, status):
    monkeypatch.setattr("app.plugins.ifind.factors.sleep_between_batches", lambda *args: None)

    def fail(endpoint, body):
        raise IFindError("http", status_code=status)

    client = SimpleNamespace(request=fail)
    with pytest.raises(ProviderRequestError) as error:
        fetch_adj_factors(
            client, lambda start, end: set(), ["600000.SH"], date(2025, 7, 1), date(2025, 7, 2),
            asset_type="stock", as_of=date(2025, 7, 3), on_chunk_done=None, cancel=None,
        )

    assert error.value.status_code == status
