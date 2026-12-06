import json
import os
import threading
from dataclasses import asdict
from datetime import UTC, date, datetime
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import polars as pl
import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from tivelo_contracts.data import BarQuery
from tivelo_contracts.errors import ErrorCode, TiveloError
from tivelo_data import DataEngine
from tivelo_data.providers import FixedSourceResolver, SyncContext, local_context

from app import secrets_store
from app.api.engine_jobs import router
from app.config import settings
from app.data_providers.custom import loader
from app.data_providers.custom.config import (
    CN_RAW_DAILY_PROFILE,
    AuthConfig,
    CustomSourceConfig,
    DatasetConfig,
)
from app.data_providers.custom.provider import GenericHTTPProvider
from app.services import preferences
from app.services.engine_jobs.manager import EngineJobManager
from app.services.engine_jobs.models import JobRequest, ResearchNode
from app.services.engine_jobs.preparation_models import (
    CaptureRequest,
    DailySymbol,
    RoutedDailyInput,
)
from app.services.engine_jobs.routed_daily import open_daily_source, open_factor_source
from app.services.engine_jobs.storage import JobStore

FIELDS = {
    key: key for key in ("symbol", "date", "open", "high", "low", "close", "volume", "amount")
}
ROW = dict(
    symbol="600000.SH",
    date="2025-07-01",
    open="10.01",
    high="11",
    low="10",
    close="10.5",
    volume="12.5",
    amount="13125",
)


def daily_config(url="http://test.invalid/daily", **kwargs):
    return DatasetConfig(url=url, response_path="data.rows", field_map=FIELDS, **kwargs)


@pytest.fixture
def checked_source():
    providers = []

    def build(handler, auth=None):
        source = GenericHTTPProvider(
            CustomSourceConfig("desk", "Desk", auth or AuthConfig(), {"daily": daily_config()})
        )
        source._client.close()
        source._client = httpx.Client(transport=httpx.MockTransport(handler))
        providers.append(source)
        return source

    yield build
    for source in providers:
        source.close()


def fetch(source):
    return source.get_daily_checked(
        ["600000.SH"], datetime(2025, 7, 1), datetime(2025, 7, 1, 23, 59, 59)
    )


@pytest.mark.parametrize("rows", [[], [ROW]])
def test_checked_daily_distinguishes_successful_empty(checked_source, rows):
    source = checked_source(lambda request: httpx.Response(200, json={"data": {"rows": rows}}))
    assert fetch(source).height == len(rows)


@pytest.mark.parametrize(
    ("status", "payload", "code"),
    [
        (401, {}, ErrorCode.AUTHENTICATION_FAILED),
        (403, {}, ErrorCode.AUTHENTICATION_FAILED),
        (429, {}, ErrorCode.RATE_LIMITED),
        (502, {}, ErrorCode.SOURCE_UNAVAILABLE),
        (200, {"error": "secret"}, ErrorCode.CONTRACT_INVALID),
        (200, {"data": {"rows": [ROW, 4]}}, ErrorCode.CONTRACT_INVALID),
        (200, {"data": {"rows": [dict(ROW, volume=None)]}}, ErrorCode.CONTRACT_INVALID),
        (200, {"data": {"rows": [dict(ROW, open="oops")]}}, ErrorCode.CONTRACT_INVALID),
    ],
)
def test_checked_daily_errors_are_not_empty(checked_source, status, payload, code):
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(status, json=payload, headers={"retry-after": "11"})

    with pytest.raises(TiveloError) as error:
        fetch(checked_source(respond))
    assert error.value.code == code and len(calls) == 1
    assert error.value.retry_after == (11 if status == 429 else None)
    assert "secret" not in str(error.value) and "http" not in str(error.value)


def test_checked_daily_missing_credentials_fails_before_network(checked_source, monkeypatch):
    monkeypatch.setattr("app.data_providers.custom.provider._token_from_env", lambda name: None)
    source = checked_source(
        lambda request: pytest.fail("uncredentialed request"),
        AuthConfig("bearer", "SAMPLE_TEST_KEY"),
    )
    with pytest.raises(TiveloError) as error:
        fetch(source)
    assert error.value.code == ErrorCode.AUTHENTICATION_FAILED


def test_checked_daily_query_token_stays_out_of_logs(checked_source, monkeypatch, caplog):
    marker = "fixture-only-provider-credential"
    monkeypatch.setattr("app.data_providers.custom.provider._token_from_env", lambda name: marker)
    seen = []

    def respond(request):
        seen.append(request.url.params["token"])
        return httpx.Response(401, json={"message": marker})

    caplog.set_level("INFO", logger="httpx")
    with pytest.raises(TiveloError) as error:
        fetch(checked_source(respond, AuthConfig("query", "SAMPLE_TEST_KEY")))
    assert seen == [marker] and marker not in str(error.value) and marker not in caplog.text


@pytest.fixture
def feed(tmp_path, monkeypatch):
    state = SimpleNamespace(status=200, rows=[ROW], calls=[])

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            state.calls.append(parse_qs(urlsplit(self.path).query))
            status, rows = (
                state.respond(state.calls[-1])
                if hasattr(state, "respond")
                else (state.status, state.rows)
            )
            body = {"data": getattr(state, "sdk_data", {"rows": rows})}
            if hasattr(state, "reply"):
                status, body = state.reply(urlsplit(self.path).path, state.calls[-1], self.headers)
            if urlsplit(self.path).path.startswith("/api/a-share/"):
                body["code"] = 0
            payload = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr(secrets_store, "_cache", None)
    monkeypatch.setattr(secrets_store, "_cache_sig", None)
    monkeypatch.delenv("KLINE_API_BASE_URL", raising=False)
    monkeypatch.setattr(settings, "kline_api_base_url", "")
    monkeypatch.setattr(loader, "_PROVIDERS", {})
    monkeypatch.setattr(loader, "_PLUGIN_STATUS", {})
    monkeypatch.setattr(loader, "_LOAD_ERRORS", [])
    monkeypatch.setattr(preferences, "_cache", None)
    monkeypatch.setattr(preferences, "_cache_sig", None)
    state.cfg = asdict(
        daily_config(
            f"http://127.0.0.1:{server.server_port}/bars",
            batch=1,
            params={"stream": "test-only-source-option"},
            research_profile=CN_RAW_DAILY_PROFILE,
        )
    )
    state.path = tmp_path / "data_sources" / "desk.yaml"
    state.path.parent.mkdir()

    def install():
        state.path.write_text(yaml.safe_dump({"name": "desk", "datasets": {"daily": state.cfg}}))
        loader.load_all(include_plugins=False)

    state.install = install
    install()
    preferences.save({"daily_data_provider": "desk"})
    state.store = JobStore(tmp_path)
    try:
        yield state
    finally:
        for handle in loader._PROVIDERS.values():
            handle.close()
        server.shutdown()
        server.server_close()
        thread.join()


def routed(symbols=("600000.SH",), start="2025-06-30T16:00:00Z", end="2025-07-02T16:00:00Z"):
    bindings = tuple(
        DailySymbol(
            instrument_id=f"security-{n}",
            symbol=sym,
            venue_id="XSHG" if sym.endswith(".SH") else "XSHE",
        )
        for n, sym in enumerate(symbols)
    )
    return RoutedDailyInput(
        kind="tsp_daily",
        expected_provider="desk",
        calendar_version="2026.1.0",
        symbols=bindings,
        request={
            "dataset_id": "raw-daily",
            "record_type": "bar",
            "market_id": "cn.equity",
            "asset_class": "equity",
            "timeframe": "1d",
            "price_basis": "raw",
            "instrument_ids": [item.instrument_id for item in bindings],
            "start": start,
            "end": end,
        },
    )


def data_plan(store, spec):
    provider = open_daily_source(store, spec)
    engine = DataEngine(
        store.path("data"), FixedSourceResolver(provider, provider.configuration_digest)
    )
    return provider, engine, engine.plan_sync(spec.request)


def gx_capture(feed, monkeypatch):
    from test_gxquotes_provider import bar, response

    monkeypatch.setenv("KLINE_API_BASE_URL", feed.cfg["url"].removesuffix("/bars"))
    loader.load_bundled_manifest("gxquotes")
    preferences.save({"daily_data_provider": "gxquotes"})
    feed.gx_rows = [
        dict(bar(20250701000000), OpenPrice=10_010_000, PeriodVolume=1250, PeriodTurnover=131_250_000)
    ]

    def reply(path, query, headers):
        if query["Action"] == ["10006"]:
            return 200, dict(StockCode=["600000"], MarketSN=[1], StockName=["sample"], max=1, start=0)
        return 200, response(feed.gx_rows, key="DayKLine", code="600000")

    feed.reply = reply
    return routed().model_copy(update={"expected_provider": "gxquotes"})


def factor_input(bars):
    from app.services.engine_jobs.preparation_models import RoutedFactorInput

    request = bars.request.model_dump(exclude={"timeframe", "price_basis"})
    request.update(dataset_id="factors", record_type="adjustment_factor")
    return RoutedFactorInput(
        kind="tsp_factors",
        expected_provider="dividends",
        symbols=bars.symbols,
        representation="cumulative_forward",
        baseline_date="2025-07-01",
        request=request,
    )


def test_confirmed_empty_is_distinct_from_missing():
    from app.services.engine_jobs.bao_factors import factor_rows

    assert factor_rows(pl.DataFrame(), set()) == []
    assert factor_rows(pl.DataFrame(), {"600000.SH"}) == [("600000.SH", None, None)]
    frame = pl.DataFrame({"symbol": ["600000.SH"], "trade_date": [date(2025, 7, 1)], "ex_factor": [1.25]})
    assert factor_rows(frame, set()) == [("600000.SH", date(2025, 7, 1), Decimal("1.25"))]


def bao_capture(bars):
    from importlib.util import find_spec

    if find_spec("baostock") is None:
        pytest.skip("BaoStock runtime lock requires the open-data extra")
    loader.load_bundled_manifest("baostock")
    preferences.save({"adj_factor_provider": "baostock"})
    return factor_input(bars).model_copy(update={"expected_provider": "baostock"})


@pytest.mark.parametrize("mode", ["implicit", "empty", "changed", "unavailable", "unregistered", "external"])
def test_bao_factor_selection_must_be_explicit_and_available(feed, mode, monkeypatch):
    from app.plugins.baostock import provider

    spec = factor_input(routed()).model_copy(update={"expected_provider": "baostock"})
    monkeypatch.setattr(provider, "find_spec", lambda _: None if mode == "unavailable" else object())
    loader.load_bundled_manifest("baostock")
    if mode != "implicit":
        preferences.save({"adj_factor_provider": {"empty": "", "changed": "other"}.get(mode, "baostock")})
    if mode == "unregistered":
        loader._PROVIDERS.pop("baostock").close()
    elif mode == "external":
        loader._PLUGIN_STATUS["baostock"]["origin"] = "external"
    with pytest.raises(TiveloError) as err:
        open_factor_source(feed.store, spec)
    expected = {"changed": ErrorCode.DATA_CONFLICT, "external": ErrorCode.UNSUPPORTED_CAPABILITY}
    assert err.value.code == expected.get(mode, ErrorCode.SOURCE_UNAVAILABLE)


def test_bao_capture_locks_semantics_and_confirms_each_empty_history(feed, monkeypatch):
    from app.plugins.baostock import session
    from app.services.engine_jobs.preparation import freeze

    calls = []

    def query(method, *, code, start_date, end_date, cancel):
        calls.append((code, end_date, cancel))
        if code == "sz.000001":
            return []
        return [
            dict(code=code, dividOperateDate="2025-06-30", backAdjustFactor="3"),
            dict(code=code, dividOperateDate="2025-07-01", backAdjustFactor="4"),
        ]

    monkeypatch.setattr(session, "query", query)
    spec = bao_capture(routed(symbols=("600000.SH", "000001.SZ")))
    locked = freeze(feed.store, ResearchNode(node_id="prices", capture=CaptureRequest(datasets=(spec,))))
    assert set(locked.requirements) == {"tivelo-data", "tivelo-market-cn", "baostock"}
    assert any(p.name == "baostock" and p.version for p in locked.packages)
    assert not calls
    plan = locked.sources[0].plan
    assert plan.capability.knowledge_basis == "latest_reconstruction"
    events = spec.model_copy(update={"representation": "event_ratio", "baseline_date": None})
    provider = open_factor_source(feed.store, events)
    assert provider.configuration_digest != plan.source_configuration_digest
    context = local_context()
    provider.check_ready(context)
    page = provider.fetch(events.request, None, context)
    assert [(r.instrument_id, r.value) for r in page.records] == [("security-0", Decimal("1.333333333333"))]
    assert page.coverage.completed_units == 2
    assert [(code, end) for code, end, _ in calls] == [("sh.600000", "2025-07-02"), ("sz.000001", "2025-07-02")]
    assert all(cancel.is_set() for _, _, cancel in calls)


@pytest.mark.parametrize("case, code", [
    ("cancel", ErrorCode.CANCELLED),
    ("failure", ErrorCode.SOURCE_UNAVAILABLE),
    ("changed", ErrorCode.DATA_CONFLICT),
    ("migration", ErrorCode.SOURCE_UNAVAILABLE),
])
def test_bao_discards_interrupted_capture_and_closes_handle(feed, monkeypatch, case, code):
    from app.data_providers.base import ProviderRequestError
    from app.plugins.baostock import session

    handles = []
    cancelled = threading.Event()

    def query(method, *, cancel, **kwargs):
        handles.append(cancel)
        if case == "cancel":
            cancelled.set()
        elif case == "failure":
            raise ProviderRequestError("private")
        elif case == "migration":
            preferences.save({"provider_routes_version": 2})
        else:
            preferences.save({"adj_factor_provider": "other"})
        return []

    monkeypatch.setattr(session, "query", query)
    spec = bao_capture(routed())
    provider = open_factor_source(feed.store, spec)
    engine = DataEngine(feed.store.path("data"), FixedSourceResolver(provider, provider.configuration_digest))
    context = SyncContext(local_context().resolve_credentials, cancelled.is_set, lambda *_: None)
    with pytest.raises(TiveloError) as error:
        engine.sync(engine.plan_sync(spec.request), context)
    assert error.value.code == code
    assert "private" not in str(error.value)
    assert len(handles) == 1 and handles[0].is_set()


@pytest.mark.parametrize("status, expected", [
    ("blocked", ErrorCode.CANCELLED),
    ("10001001", ErrorCode.AUTHENTICATION_FAILED),
    ("10001006", ErrorCode.AUTHENTICATION_FAILED),
    ("10001005", ErrorCode.RATE_LIMITED),
    ("10005001", ErrorCode.SOURCE_UNAVAILABLE),
])
def test_bao_isolated_sdk_interruption_and_result_codes(feed, monkeypatch, tmp_path, status, expected):
    import psutil

    spec = bao_capture(routed())
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setenv("BAO_TEST_RESULT", status)
    (tmp_path / "baostock.py").write_text(
        """
import os
import time
from pathlib import Path
from types import SimpleNamespace

status = os.environ["BAO_TEST_RESULT"]

def login():
    return SimpleNamespace(error_code=status if status == "10001005" else "0")

def query_adjust_factor(**params):
    if status == "blocked":
        pid = Path(__file__).with_suffix(".pid")
        pid.with_suffix(".tmp").write_text(str(os.getpid()))
        pid.with_suffix(".tmp").replace(pid)
        time.sleep(3)
        Path(__file__).with_suffix(".finished").touch()
    return SimpleNamespace(error_code=status, error_msg="private")

def logout():
    pass
""", encoding="utf-8")
    marker = tmp_path / "baostock.pid"
    context = SyncContext(local_context().resolve_credentials, marker.exists, lambda *_: None)
    provider = open_factor_source(feed.store, spec)
    engine = DataEngine(feed.store.path("data"), FixedSourceResolver(provider, provider.configuration_digest))
    with pytest.raises(TiveloError) as error:
        engine.sync(engine.plan_sync(spec.request), context)
    assert error.value.code == expected
    assert "private" not in str(error.value)
    if status == "blocked":
        assert not (tmp_path / "baostock.finished").exists()
        assert not psutil.pid_exists(int(marker.read_text()))


@pytest.mark.parametrize("case", ["untyped_empty", "null_day", "zero", "outside", "wrong_symbol"])
def test_bao_invalid_responses_never_confirm_empty(feed, monkeypatch, case):
    from app.plugins.baostock.provider import Provider

    frame = pl.DataFrame({
        "symbol": ["000001.SZ" if case == "wrong_symbol" else "600000.SH"],
        "trade_date": [{"null_day": None, "outside": date(2025, 7, 3)}.get(case, date(2025, 7, 2))],
        "ex_factor": [0.0 if case == "zero" else 1.25],
    }, schema_overrides={"trade_date": pl.Date})
    if case == "untyped_empty":
        frame = pl.DataFrame()
    monkeypatch.setattr(Provider, "get_adj_factors", lambda *args, **kwargs: frame)
    spec = bao_capture(routed())
    provider = open_factor_source(feed.store, spec)
    engine = DataEngine(feed.store.path("data"), FixedSourceResolver(provider, provider.configuration_digest))
    with pytest.raises(TiveloError) as err:
        engine.sync(engine.plan_sync(spec.request))
    assert err.value.code == (
        ErrorCode.DATA_CONFLICT if case in ("outside", "wrong_symbol") else ErrorCode.CONTRACT_INVALID
    )


def test_routed_factor_permission_and_source_change(feed):
    from app.services.engine_jobs.preparation import source_provider

    spec = factor_input(routed())
    old = spec.model_copy(update={"expected_provider": "tickflow"})
    with pytest.raises(TiveloError) as denied:
        source_provider(feed.store, old)
    assert denied.value.code == ErrorCode.SOURCE_UNAVAILABLE
    preferences.save({"adj_factor_provider": "missing_plugin"})
    assert preferences.get_adj_factor_provider() == "missing_plugin"
    with pytest.raises(TiveloError) as changed:
        source_provider(feed.store, spec)
    assert changed.value.code == ErrorCode.DATA_CONFLICT
    with pytest.raises(TiveloError) as missing:
        source_provider(feed.store, spec.model_copy(update={"expected_provider": "missing_plugin"}))
    assert missing.value.code == ErrorCode.SOURCE_UNAVAILABLE
    assert not feed.calls


@pytest.mark.parametrize(
    "name, module, variable",
    [
        ("fuyao", "tivelo_data.fuyao_factors", "FUYAO_API_KEY"),
        ("tdxquant", "tivelo_data.tdx_factors", "TDXQUANT_API_KEY"),
    ],
)
def test_prior_data_release_keeps_bundled_daily_if_factor_adapter_is_missing(
    feed, monkeypatch, name, module, variable
):
    import sys

    from app.data_providers.custom.loader import load_bundled_manifest
    from app.services.engine_jobs.routed_daily import open_daily_source, open_factor_source

    monkeypatch.setenv(variable, "offline-compatibility")
    load_bundled_manifest(name)
    preferences.save({"adj_factor_provider": name, "daily_data_provider": name})
    bars = routed().model_copy(update={"expected_provider": name})
    factors = factor_input(bars).model_copy(update={"expected_provider": name})
    monkeypatch.setitem(sys.modules, module, None)
    with pytest.raises(TiveloError) as missing:
        open_factor_source(feed.store, factors)
    assert missing.value.code == ErrorCode.UNSUPPORTED_CAPABILITY
    daily = open_daily_source(feed.store, bars)
    try:
        assert daily.describe().provider_id == name and not feed.calls
    finally:
        daily.close()


def _offline_bao_worker(task, events, cancel):
    from unittest.mock import patch

    from app.backtest.worker import _worker_entry
    from app.plugins.baostock import session

    def query(method, *, code, start_date, end_date, cancel):
        assert code == "sh.600000" and end_date == "2025-07-03"
        return [
            dict(code=code, dividOperateDate=f"2025-07-0{day}", backAdjustFactor=value)
            for day, value in [(1, "1"), (2, "2"), (3, "2.5")]
        ]

    with patch.object(session, "query", query):
        _worker_entry(task, events, cancel)


@pytest.mark.parametrize("factor_source", ["dividends", "fuyao", "tdxquant", "baostock"])
def test_different_daily_and_factor_sources_reach_both_free_views_through_workers(
    feed, monkeypatch, factor_source
):
    from tivelo_backtest.price_views import StaticPriceView
    from tivelo_backtest.snapshot import PortableSnapshotReader
    from tivelo_contracts.data import HistoryQuery
    from tivelo_contracts.execution import PriceViewSpec

    from app.services import heavy_job_limiter

    monkeypatch.setattr(heavy_job_limiter, "_memory_admission_ok", lambda: True)
    bars = routed(end="2025-07-03T16:00:00Z")
    factors = factor_input(bars).model_copy(update={"expected_provider": factor_source})
    endpoint = feed.cfg["url"].removesuffix("/bars")
    paths_expected = ["/bars"]
    if factor_source == "baostock":
        from test_gxquotes_provider import bar

        from app.backtest import worker

        gx_capture(feed, monkeypatch)
        bars = bars.model_copy(update={"expected_provider": "gxquotes"})
        feed.gx_rows = [
            dict(bar(20250700000000 + day * 1000000, price), OpenPrice=price, HighPrice=price, LowPrice=price)
            for day, price in [(1, 10_000_000), (2, 5_500_000), (3, 4_800_000)]
        ]
        factors = bao_capture(bars)
        monkeypatch.setattr(worker, "_worker_entry", _offline_bao_worker)
        paths_expected = []
    elif factor_source in ("fuyao", "tdxquant"):
        from app.data_providers.custom.loader import load_bundled_manifest
        from app.services.engine_jobs.preparation import source_provider

        monkeypatch.syspath_prepend(
            str(Path(__file__).resolve().parents[2] / "packages/tivelo-data/tests")
        )
        from stock_factor_fixture import (
            DUMP,
            OBJECT,
            RAW,
            STOCK,
            parquet_bytes,
            raw_bars,
            tdx_replies,
        )

        if factor_source == "fuyao":
            from tivelo_data.fuyao_daily import FuyaoDailyConfig as Config
            from tivelo_data.fuyao_factors import FuyaoFactorProvider as Provider

            from app.backtest import worker

            monkeypatch.setenv("FUYAO_API_KEY", "local-fuyao-test")
            monkeypatch.setenv("TIVELO_TEST_FUYAO_LOOPBACK", endpoint)
            monkeypatch.setattr(worker, "_worker_entry", _loopback_fuyao_worker)
            paths_expected.extend((DUMP, OBJECT, RAW))
        else:
            from stock_history_fixture import install_tdx_transport
            from tivelo_data.tdx_daily import TdxQuantDailyConfig as Config
            from tivelo_data.tdx_factors import TdxQuantFactorProvider as Provider

            monkeypatch.setenv("TDXQUANT_API_KEY", "local-tdx-a")
            log, data = install_tdx_transport(feed.store.data_dir, monkeypatch, {})
            data.write_text(json.dumps(tdx_replies()))
        load_bundled_manifest(factor_source)
    else:
        from app.api.settings import CustomSourceIn

        factor_path = "/events"
        paths_expected.append(factor_path)
        path = feed.path.with_name("dividends.yaml")
        dataset = {
            "url": endpoint + factor_path,
            "field_map": {
                "code": "symbol",
                "day": "trade_date",
                "ratio": "ex_factor",
                "state": "event_status",
            },
            "response_path": "rows",
            "research_profile": "cn.equity.ex-factor.events.v1",
        }
        path.write_text(
            yaml.safe_dump({"name": factor_source, "datasets": {"adj_factor": dataset}})
        )
        loader.load_all(include_plugins=False)
        public = loader.get_config_dict(factor_source)
        loader.save_config(factor_source, CustomSourceIn.model_validate(public).model_dump())
        assert (
            yaml.safe_load(path.read_text())["datasets"]["adj_factor"]["research_profile"]
            == dataset["research_profile"]
        )
        loader.load_all(include_plugins=False)
    preferences.save({"adj_factor_provider": factor_source})
    if factor_source in ("fuyao", "tdxquant"):
        hosted = source_provider(feed.store, factors)
        standalone = Provider(factors, Config())
        assert hosted.describe() == standalone.describe()
        assert hosted.configuration_digest == standalone.configuration_digest
        hosted.close()
        standalone.close()
    paths = []

    def reply(path, params, headers):
        paths.append(path)
        if factor_source == "fuyao":
            if path == DUMP:
                assert headers.get("x-api-key") == "local-fuyao-test"
                return 200, {
                    "code": 0,
                    "data": {"presigned_url": endpoint + OBJECT + "?signature=fixture-signature"},
                }
            if path == OBJECT:
                assert not headers.get("x-api-key")
                return 200, parquet_bytes()
            if path == RAW:
                assert params["thscode"] == [STOCK] and params["adjust"] == ["none"]
                return 200, {
                    "code": 0,
                    "data": {
                        "thscode": STOCK,
                        "interval": "1d",
                        "adjust": "none",
                        "item": raw_bars(),
                    },
                }
        if path == "/events":
            assert not headers.get("x-api-key")
            return 200, {
                "rows": [
                    {"code": "600000.SH", "day": "2025-07-02", "ratio": 2},
                    {"code": "600000.SH", "day": "2025-07-03", "ratio": 1.25},
                ]
            }
        assert path == "/bars" and not headers.get("x-api-key")
        return 200, {
            "data": {
                "rows": [
                    dict(
                        ROW,
                        date=f"2025-07-0{day}",
                        **dict.fromkeys(("open", "high", "low", "close"), price),
                    )
                    for day, price in [(1, "10"), (2, "5.5"), (3, "4.8")]
                ]
            }
        }

    if factor_source != "baostock":
        feed.reply = reply
    job = JobRequest(
        idempotency_key="two-routed-sources",
        nodes=(ResearchNode(node_id="prices", capture=CaptureRequest(datasets=(factors, bars))),),
    ).model_dump(mode="json")
    manager = EngineJobManager(feed.store.data_dir, autostart=False)
    app = FastAPI()
    app.include_router(router)
    app.state.engine_job_manager = manager
    root = "/api/engine-jobs"
    try:
        with TestClient(app) as api:
            preview = api.post(root + "/preview", json=job)
            assert preview.status_code == 200, preview.text
            assert (
                not paths
                and "fixture-factor-key" not in preview.text
                and "127.0.0.1" not in preview.text
            )
            result = api.post(
                root, params={"expected_plan_id": preview.json()["plan_id"]}, json=job
            )
            assert result.status_code == 200, result.text
            url = root + "/" + result.json()["job_id"]
            for _ in range(10):
                manager.run_once()
                state = api.get(url).json()
                if state["status"] in ("failed", "succeeded"):
                    break
            assert state["status"] == "succeeded", state
            assert all(
                n["attempts"][0]["worker"]["pid"] != os.getpid() for n in state["nodes"].values()
            )
            result = api.get(url + "/snapshots/prices")
            assert result.status_code == 200, result.text
            info = result.json()
            assert sorted(paths) == sorted(paths_expected)
            if factor_source == "tdxquant":
                calls = [json.loads(line) for line in log.read_text().splitlines()]
                assert len(calls) == 2 and calls[1][2][-2:] == ["none", 3]
                assert calls[0][0] == calls[1][0] and not Path(calls[0][1]).exists()
            assert all(ds["coverage"]["status"] == "complete" for ds in info["datasets"])
            with PortableSnapshotReader(
                feed.store.path(info["path"]), snapshot_id=info["snapshot_id"]
            ) as reader:
                reader.verify()
                now = datetime.now(UTC)
                scope = bars.request
                prices = tuple(
                    reader.bars(
                        BarQuery(
                            instrument_ids=scope.instrument_ids,
                            timeframe="1d",
                            start=scope.start,
                            end=scope.end,
                            as_of=now,
                        )
                    )
                )
                q = HistoryQuery(
                    instrument_ids=scope.instrument_ids, effective_at=scope.end, as_of=now
                )
                points = tuple(reader.factors(q))
                assert not reader.factors(q.model_copy(update={"as_of": scope.end}))
                assert [p.value for p in points] == [1, 2, Decimal("2.5")]
                assert {p.source_id for p in points} == {factor_source}
                assert {bar.source_id for bar in prices} == {bars.expected_provider}
                for mode, index, closes in (
                    ("qfq", -1, ["4", "4.4", "4.8"]),
                    ("hfq", 0, ["10", "11", "12"]),
                ):
                    view = StaticPriceView(mode)
                    spec = PriceViewSpec(
                        mode=mode,
                        provider_id=view.provider_id,
                        anchor_at=prices[index].bar_start,
                        factor_definition_id=points[0].definition_id,
                        factor_baseline_id=points[0].baseline_id,
                    )
                    projected = view.project(prices, points, spec, decision_at=now)
                    assert [p.close for p in projected] == list(map(Decimal, closes))
                    assert [(p.volume, p.turnover) for p in projected] == [
                        (p.volume, p.turnover) for p in prices
                    ]
            if factor_source == "dividends":
                legacy = loader.get_provider("dividends").get_adj_factors(
                    ["600000.SH"], datetime(2025, 7, 1), datetime(2025, 7, 3), asset_type="stock"
                )
                assert legacy["ex_factor"].to_list() == [2, 1.25]
    finally:
        assert manager.shutdown()


def test_missing_plugin_and_retired_input_never_open_in_a_frozen_capture(feed):
    preferences.save({"daily_data_provider": "temporarily_missing_plugin"})
    assert preferences.get_daily_data_provider() == "temporarily_missing_plugin"
    for expected, code in (
        ("tickflow", ErrorCode.SOURCE_UNAVAILABLE),
        ("other", ErrorCode.DATA_CONFLICT),
        ("temporarily_missing_plugin", ErrorCode.SOURCE_UNAVAILABLE),
    ):
        with pytest.raises(TiveloError) as error:
            open_daily_source(
                feed.store, routed().model_copy(update={"expected_provider": expected})
            )
        assert error.value.code == code
    assert not feed.calls


@pytest.mark.parametrize("selection", [None, "", "   ", False, 42])
def test_daily_requires_explicit_source_before_default_adapter(feed, monkeypatch, selection):
    from app.services.engine_jobs import routed_daily

    preferences._path().write_text(json.dumps({"daily_data_provider": selection}))
    preferences._invalidate_cache()
    calls = []
    monkeypatch.setattr(routed_daily.custom_sources, "get_provider", lambda source: calls.append(source))
    with pytest.raises(TiveloError) as error:
        open_daily_source(feed.store, routed().model_copy(update={"expected_provider": "gxquotes"}))
    assert error.value.code == ErrorCode.SOURCE_UNAVAILABLE
    assert not calls and not feed.calls


@pytest.mark.parametrize("mode", ["missing_selection", "external", "missing_plugin", "changed"])
def test_daily_gate_api_explains_failure_without_fetch_or_cache(feed, monkeypatch, mode):

    def forbidden(*args, **kwargs):
        pytest.fail("Rejected daily input must not open another source or local cache")

    monkeypatch.setattr("tivelo_data.repository_daily.RepositoryDailyProvider", forbidden)
    spec = routed()
    expected_code = "SOURCE_UNAVAILABLE"
    if mode == "missing_selection":
        preferences._path().write_text("{}")
        preferences._invalidate_cache()
        spec = spec.model_copy(update={"expected_provider": "gxquotes"})
        message = "请先在数据源设置中明确选择日 K 来源"
    elif mode == "external":
        # Python providers use the managed handle's builtin flag, including external packages.
        monkeypatch.setattr(loader._PROVIDERS["desk"], "builtin", True)
        monkeypatch.setitem(loader._PLUGIN_STATUS, "desk", {
            "name": "desk", "datasets": ["daily"], "available": True, "origin": "external",
        })
        expected_code = "UNSUPPORTED_CAPABILITY"
        message = "外部 Python 数据源包暂不可用于引擎日 K"
    elif mode == "missing_plugin":
        preferences.save({"daily_data_provider": "missing_plugin"})
        spec = spec.model_copy(update={"expected_provider": "missing_plugin"})
        message = "所选日 K 来源不可用"
    else:
        preferences.save({"daily_data_provider": "other"})
        expected_code = "DATA_CONFLICT"
        message = "日 K 来源已变更"
    request = JobRequest(
        idempotency_key="daily-gate",
        nodes=(ResearchNode(node_id="prices", capture=CaptureRequest(datasets=(spec,))),),
    )
    manager = EngineJobManager(feed.store.data_dir, autostart=False)
    app = FastAPI()
    app.include_router(router)
    app.state.engine_job_manager = manager
    try:
        with TestClient(app) as api:
            for suffix in ("/preview", ""):
                response = api.post("/api/engine-jobs" + suffix, json=request.model_dump(mode="json"))
                assert response.status_code == 409, response.text
                assert response.json()["detail"]["code"] == expected_code
                assert message in response.json()["detail"]["message"]
            assert api.get("/api/engine-jobs").json()["items"] == []
        assert not feed.calls
    finally:
        assert manager.shutdown()


def test_standalone_and_workbench_lock_the_same_source_declaration(feed, tmp_path, capsys):
    from tivelo_contracts.base import canonical_bytes
    from tivelo_data.cli import main

    spec = routed()
    provider, _, hosted_plan = data_plan(feed.store, spec)
    provider.close()
    capture = tmp_path / "capture.json"
    capture.write_text(spec.model_dump_json(exclude={"kind"}))
    root = tmp_path / "standalone"
    assert (
        main(
            [
                "--root",
                str(root),
                "plan-http",
                "--capture",
                str(capture),
                "--source",
                str(feed.path),
            ]
        )
        == 0
    )
    assert capsys.readouterr().out.rstrip().encode() == canonical_bytes(hosted_plan)
    assert not root.exists() and not feed.calls


@pytest.mark.parametrize("source", ["desk", pytest.param("gxquotes", id="gx_capture")])
def test_routed_daily_preserves_market_units_visibility_and_gaps(feed, monkeypatch, source):
    spec = gx_capture(feed, monkeypatch) if source == "gxquotes" else routed()
    _, engine, plan = data_plan(feed.store, spec)
    before = datetime.now(UTC)
    candidate = engine.sync(plan)
    after = datetime.now(UTC)
    version = engine.publish(candidate)
    coverage = version.contents.coverage
    assert (coverage.status, coverage.requested_units, coverage.completed_units) == (
        "partial",
        2,
        1,
    )
    assert coverage.issues[0].reason == "missing"
    assert "2025-07-02" in coverage.issues[0].detail
    assert version.contents.knowledge_basis == "latest_reconstruction"
    if source == "gxquotes":
        assert [call["Action"] for call in feed.calls] == [["10006"], ["10002"]]
        assert feed.calls[1]["begindate"] == ["20250701"]
        assert feed.calls[1]["enddate"] == ["20250702"]
        assert feed.calls[1]["cqtype"] == ["0"]
    else:
        assert len(feed.calls) == 1 and feed.calls[0]["symbols"] == ["600000.SH"]
        assert feed.calls[0]["start_time"] == ["2025-07-01T00:00:00"]
        assert feed.calls[0]["end_time"] == ["2025-07-02T23:59:59.999999"]
    snapshot = engine.create_snapshot((version.version_id,))
    with engine.open_reader(snapshot.snapshot_id) as reader:
        query = BarQuery(
            instrument_ids=spec.request.instrument_ids,
            timeframe="1d",
            start=spec.request.start,
            end=spec.request.end,
            as_of=after,
        )
        (bar,) = reader.bars(query)
        assert reader.bars(query.model_copy(update={"as_of": spec.request.end})) == ()
    assert (bar.instrument_id, bar.open, bar.volume, bar.turnover, bar.quote_currency) == (
        "security-0",
        Decimal("10.01"),
        Decimal("1250"),
        Decimal("13125"),
        "CNY",
    )
    assert bar.available_at == bar.ingested_at and before <= bar.ingested_at <= after
    assert (bar.source_id, bar.price_basis, bar.quantity_unit) == (source, "raw", "share")
    assert (bar.bar_start.hour, bar.bar_start.minute, bar.bar_end.hour, bar.bar_end.minute) == (
        1,
        30,
        7,
        0,
    )


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [ROW, ROW],
        [dict(ROW, symbol="000001.SZ")],
        [dict(ROW, date="2025-07-06")],
        [dict(ROW, low="0")],
    ],
)
def test_routed_daily_empty_and_invalid_observations(feed, rows):
    feed.rows = rows
    _, engine, plan = data_plan(feed.store, routed())
    if rows:
        with pytest.raises(TiveloError):
            engine.sync(plan)
    else:
        coverage = engine.sync(plan).version.contents.coverage
        assert coverage.status == "empty" and coverage.issues[0].reason == "missing"


def test_gx_capture_locks_gateway_and_dependencies(feed, monkeypatch):
    from app.services.engine_jobs.preparation import freeze

    spec = gx_capture(feed, monkeypatch)
    locked = freeze(feed.store, ResearchNode(node_id="daily", capture=CaptureRequest(datasets=(spec,))))
    assert set(locked.requirements) == {"tivelo-data", "tivelo-market-cn", "httpx"}
    assert "127.0.0.1" not in locked.model_dump_json()
    original = locked.sources[0].plan
    provider, engine, plan = data_plan(feed.store, spec)
    assert plan == original
    monkeypatch.setenv("KLINE_API_BASE_URL", "https://sample.invalid")
    with pytest.raises(TiveloError) as error:
        engine.sync(original)
    assert error.value.code == ErrorCode.DATA_CONFLICT
    provider.close()
    changed, engine, plan = data_plan(feed.store, spec)
    assert plan.plan_id != original.plan_id and "sample.invalid" not in plan.model_dump_json()
    with pytest.raises(TiveloError) as error:
        engine.sync(original)
    assert error.value.code == ErrorCode.DATA_CONFLICT
    changed.close()
    assert not feed.calls


def test_gx_requires_selection_even_with_usable_default(feed, monkeypatch):
    spec = gx_capture(feed, monkeypatch)
    preferences.save({"daily_data_provider": ""})
    with pytest.raises(TiveloError) as error:
        open_daily_source(feed.store, spec)
    assert error.value.code == ErrorCode.SOURCE_UNAVAILABLE and not feed.calls


def test_gx_capture_rejects_retired_gateway_alias_before_connection(feed, monkeypatch):
    import socket

    spec = gx_capture(feed, monkeypatch)
    _, engine, plan = data_plan(feed.store, spec)
    monkeypatch.setattr(
        socket, "getaddrinfo",
        lambda host, port, **kw: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "api.tickflow.org", ("127.0.0.1", port))
        ],
    )
    with pytest.raises(TiveloError) as error:
        engine.sync(plan)
    assert error.value.code == ErrorCode.SOURCE_UNAVAILABLE and not feed.calls


@pytest.mark.parametrize(
    "status,code",
    [
        (401, ErrorCode.AUTHENTICATION_FAILED),
        (403, ErrorCode.AUTHENTICATION_FAILED),
        (429, ErrorCode.RATE_LIMITED),
    ],
)
def test_gx_capture_reports_http_refusal(feed, monkeypatch, status, code):
    spec = gx_capture(feed, monkeypatch)
    feed.reply = lambda *_: (status, {"message": "private"})
    _, engine, plan = data_plan(feed.store, spec)
    with pytest.raises(TiveloError) as error:
        engine.sync(plan)
    assert error.value.code == code and len(feed.calls) == 1
    assert "private" not in str(error.value)


@pytest.mark.parametrize("action", ["10006", "10002"])
def test_gx_capture_guards_each_request_against_route_changes(feed, monkeypatch, action):
    spec = gx_capture(feed, monkeypatch)
    reply = feed.reply

    def switch_while_replying(path, query, headers):
        if query["Action"] == [action]:
            preferences.save({"daily_data_provider": "desk"})
        return reply(path, query, headers)

    feed.reply = switch_while_replying
    _, engine, plan = data_plan(feed.store, spec)
    with pytest.raises(TiveloError) as error:
        engine.sync(plan)
    assert error.value.code == ErrorCode.DATA_CONFLICT
    assert len(feed.calls) == (1 if action == "10006" else 2)


@pytest.mark.parametrize("case", ["duplicate", "out_of_range", "zero_price", "empty", "wrong_symbol"])
def test_gx_capture_rejects_bad_gateway_data_and_counts_empty(feed, monkeypatch, case):
    spec = gx_capture(feed, monkeypatch)
    if case == "duplicate":
        feed.gx_rows *= 2
    elif case == "out_of_range":
        feed.gx_rows[0]["Time"] = 20250703000000
    elif case == "zero_price":
        feed.gx_rows[0]["LowPrice"] = 0
    elif case == "empty":
        feed.gx_rows.clear()
    else:
        feed.reply = lambda *_: (
            200, dict(StockCode=["000001"], MarketSN=[0], StockName=["sample"], max=1, start=0)
        )
    _, engine, plan = data_plan(feed.store, spec)
    if case == "empty":
        coverage = engine.sync(plan).version.contents.coverage
        assert (coverage.status, coverage.completed_units, coverage.requested_units) == ("empty", 0, 2)
        assert coverage.issues[0].reason == "missing"
    else:
        with pytest.raises(TiveloError):
            engine.sync(plan)


def test_source_change_and_cancellation_before_network(feed):
    spec = routed()
    provider, _, original = data_plan(feed.store, spec)
    provider.close()
    feed.cfg["params"]["stream"] = "updated"
    feed.install()
    provider, engine, changed = data_plan(feed.store, spec)
    try:
        assert original.plan_id != changed.plan_id
        with pytest.raises(TiveloError) as error:
            engine.sync(original)
        assert error.value.code == ErrorCode.DATA_CONFLICT
        with pytest.raises(TiveloError) as error:
            engine.sync(
                changed,
                SyncContext(local_context().resolve_credentials, lambda: True, lambda *_: None),
            )
        assert error.value.code == ErrorCode.CANCELLED
    finally:
        provider.close()
    feed.cfg.pop("research_profile")
    feed.install()
    with pytest.raises(TiveloError) as error:
        open_daily_source(feed.store, spec)
    assert error.value.code == ErrorCode.PRICE_BASIS_UNPROVEN
    preferences.save({"daily_data_provider": "other"})
    with pytest.raises(TiveloError) as error:
        open_daily_source(feed.store, spec)
    assert error.value.code == ErrorCode.DATA_CONFLICT
    assert not feed.calls


def _loopback_fuyao_worker(task, events, cancel):
    from unittest.mock import patch

    from tivelo_data.legacy.fuyao_history import BASE_URL

    from app.backtest.worker import _worker_entry

    client = httpx.Client

    def local_client(*args, **kwargs):
        if kwargs.get("base_url") == BASE_URL:
            kwargs["base_url"] = os.environ["TIVELO_TEST_FUYAO_LOOPBACK"]
        return client(*args, **kwargs)

    with patch.object(httpx, "Client", local_client):
        _worker_entry(task, events, cancel)


@pytest.mark.parametrize("source_name", ["desk", "fuyao", "tdxquant", "gxquotes"])
def test_capture_through_api_spawn_and_export(feed, monkeypatch, source_name):
    import app.services.heavy_job_limiter as limiter

    monkeypatch.setattr(limiter, "_memory_admission_ok", lambda: True)
    manager = EngineJobManager(feed.store.data_dir, autostart=False)
    root = "/api/engine-jobs"
    app = FastAPI()
    app.include_router(router)
    app.state.engine_job_manager = manager
    spec = routed()
    expected_volume = Decimal("1250")
    if source_name == "desk":
        from test_source_packages import CODE, bundle, install

        from app.data_providers.custom import packages
        # A separate, already-installed v1 plugin has an upgrade pending a TSP restart.
        load_log = feed.store.data_dir / "provider-imports.txt"
        tracked = (
            "from pathlib import Path\n"
            f"with Path({str(load_log)!r}).open('a') as f: f.write('loaded\\n')\n"
        ) + CODE
        install(bundle(code=tracked))
        install(bundle("2.0.0", code=tracked))
        previous_loads = load_log.read_text()
        installed = packages.read_state("demo_source")
        assert installed["active"] == "1.0.0" and installed["pending"] == "2.0.0"
    elif source_name == "gxquotes":
        spec = gx_capture(feed, monkeypatch)
    elif source_name in ("fuyao", "tdxquant"):
        from app.data_providers.custom.loader import load_bundled_manifest
        from app.services.engine_jobs.preparation import source_provider

        if source_name == "fuyao":
            from tivelo_data.fuyao_daily import FuyaoDailyConfig as Config
            from tivelo_data.fuyao_daily import FuyaoDailyProvider as Provider

            from app.backtest import worker

            monkeypatch.setenv("FUYAO_API_KEY", "local-fuyao-test")
            monkeypatch.setenv("TIVELO_TEST_FUYAO_LOOPBACK", feed.cfg["url"].removesuffix("/bars"))
            monkeypatch.setattr(worker, "_worker_entry", _loopback_fuyao_worker)
            feed.sdk_data = {
                "interval": "1d",
                "adjust": "none",
                "item": [
                    {
                        "thscode": "600000.SH",
                        "item": [
                            {
                                "date_ms": 1751299200000,
                                "open_price": 10,
                                "high_price": 11,
                                "low_price": 9,
                                "close_price": 10.5,
                                "volume": 1207,
                                "turnover": 12673.5001,
                            }
                        ],
                    }
                ],
            }
        else:
            from tivelo_data.tdx_daily import TdxQuantDailyConfig as Config
            from tivelo_data.tdx_daily import TdxQuantDailyProvider as Provider

            monkeypatch.syspath_prepend(
                str(Path(__file__).resolve().parents[2] / "packages/tivelo-data/tests")
            )
            from stock_history_fixture import install_tdx_transport

            monkeypatch.setenv("TDXQUANT_API_KEY", "local-tdx-a")
            columns = {
                "Date": [20250701],
                "Open": [10],
                "High": [11],
                "Low": [9],
                "Close": [10.5],
                "Volume": [1207],
                "Amount": [1.26735001],
            }
            tdx_log, _ = install_tdx_transport(feed.store.data_dir, monkeypatch, columns)
        load_bundled_manifest(source_name)
        preferences.save({"daily_data_provider": source_name})
        spec = spec.model_copy(update={"expected_provider": source_name})
        hosted = source_provider(feed.store, spec)
        standalone = Provider(spec, Config())
        assert standalone.configuration_digest == hosted.configuration_digest
        assert standalone.describe() == hosted.describe()
        expected_volume = Decimal("1207")
    job = JobRequest(
        idempotency_key="observation-1",
        nodes=(ResearchNode(node_id="prices", capture=CaptureRequest(datasets=(spec,))),),
    ).model_dump(mode="json")
    try:
        with TestClient(app) as api:
            preview = api.post(root + "/preview", json=job)
            assert preview.status_code == 200, preview.text
            assert not feed.calls and "test-only-source-option" not in preview.text
            plan = preview.json()
            assert plan["plan"]["plan_version"] == "1.2"
            submitted = api.post(root, params={"expected_plan_id": plan["plan_id"]}, json=job)
            assert submitted.status_code == 200, submitted.text
            job_url = root + "/" + submitted.json()["job_id"]
            for _ in range(5):
                manager.run_once()
                state = api.get(job_url).json()
                if state["status"] in ("failed", "succeeded"):
                    break
            assert state["status"] == "succeeded", state
            assert all(
                item["attempts"][0]["worker"]["pid"] != os.getpid()
                for item in state["nodes"].values()
            )
            result = api.get(job_url + "/snapshots/prices")
            assert result.status_code == 200, result.text
            info = result.json()
            assert info["datasets"][0]["knowledge_basis"] == "latest_reconstruction"
            assert info["datasets"][0]["coverage"]["status"] == "partial"
            assert info["snapshot_id"] != info["bundle_id"]
            from tivelo_backtest.snapshot import PortableSnapshotReader

            with PortableSnapshotReader(
                feed.store.path(info["path"]), snapshot_id=info["snapshot_id"]
            ) as reader:
                reader.verify()
                prices = reader.bars(
                    BarQuery(
                        instrument_ids=spec.request.instrument_ids,
                        timeframe="1d",
                        start=spec.request.start,
                        end=spec.request.end,
                        as_of=datetime.now(UTC),
                    )
                )
                assert len(prices) == 1 and prices[0].volume == expected_volume
                assert prices[0].source_id == source_name
                if source_name in ("fuyao", "tdxquant"):
                    assert prices[0].turnover == Decimal("12673.5001")
            assert (
                json.loads((feed.store.path(info["path"]) / "bundle.json").read_bytes())[
                    "snapshot"
                ]["snapshot_id"]
                == info["snapshot_id"]
            )
            assert api.get(job_url + "/reports/prices").status_code == 404
            if source_name == "desk":
                assert packages.read_state("demo_source") == installed
                assert load_log.read_text() == previous_loads
            assert api.get(job_url + "/snapshots/impostor").status_code == 404
            assert api.post(root, json=job).json()["job_id"] == plan["plan_id"]
            if source_name == "tdxquant":
                entries = tdx_log.read_text().splitlines()
                assert len(entries) == 1 and not feed.calls
                native_pid, sdk_dir, args = json.loads(entries[0])
                assert native_pid not in {
                    os.getpid(),
                    *(n["attempts"][0]["worker"]["pid"] for n in state["nodes"].values()),
                }
                assert not Path(sdk_dir).exists() and args == [
                    "600000.SH",
                    "",
                    "2025-07-02 00:00:00",
                    "1d",
                    "none",
                    2,
                ]
            elif source_name == "gxquotes":
                assert [call["Action"] for call in feed.calls] == [["10006"], ["10002"]]
            else:
                assert len(feed.calls) == 1
    finally:
        assert manager.shutdown()


def test_capture_rejects_conflicting_modes_and_symbol_venue():
    spec = routed()
    with pytest.raises(ValidationError):
        ResearchNode(
            node_id="prices", capture=CaptureRequest(datasets=(spec,)), snapshot="old", run="old"
        )
    with pytest.raises(ValidationError):
        DailySymbol(instrument_id="id", symbol="000001.SZ", venue_id="XSHG")


def test_capture_does_not_publish_a_failed_second_page_and_cancels_between_pages(feed):
    from threading import Event

    spec = routed(symbols=("600000.SH", "600001.SH"), end="2025-07-01T16:00:00Z")
    feed.respond = lambda query: (200, [ROW]) if query["symbols"] == ["600000.SH"] else (502, [])
    _, engine, plan = data_plan(feed.store, spec)
    with pytest.raises(TiveloError) as error:
        engine.sync(plan)
    assert error.value.code == ErrorCode.SOURCE_UNAVAILABLE and len(feed.calls) == 2
    assert not list(engine.store.path("dataset_versions").glob("*/manifest.json"))
    feed.calls.clear()
    cancelled = Event()
    _, engine, plan = data_plan(feed.store, spec)
    context = SyncContext(
        local_context().resolve_credentials,
        cancelled.is_set,
        lambda count, phase: cancelled.set() if phase == "staging" else None,
    )
    with pytest.raises(TiveloError) as error:
        engine.sync(plan, context)
    assert error.value.code == ErrorCode.CANCELLED and len(feed.calls) == 1


def test_capture_pages_consume_source_rpm_and_count_every_symbol_session(feed, monkeypatch):
    from app.data_providers.minute_stream import RequestPacer

    waits = []
    monkeypatch.setattr(
        RequestPacer, "wait", lambda self, scope, rpm, checkpoint: waits.append((scope, rpm))
    )
    feed.cfg["rpm"] = 20
    feed.install()
    feed.respond = lambda query: (200, [dict(ROW, symbol=query["symbols"][0])])
    _, engine, plan = data_plan(
        feed.store, routed(symbols=("600000.SH", "000001.SZ"), end="2025-07-01T16:00:00Z")
    )
    result = engine.sync(plan).version.contents
    assert result.coverage.status == "complete" and result.coverage.completed_units == 2
    assert waits == [("daily", 20), ("daily", 20)]
    assert {request["symbols"][0] for request in feed.calls} == {"600000.SH", "000001.SZ"}


def test_weekend_source_coverage_and_unfinished_session(feed, monkeypatch):
    _, engine, plan = data_plan(
        feed.store, routed(start="2025-07-04T16:00:00Z", end="2025-07-06T16:00:00Z")
    )
    coverage = engine.sync(plan).version.contents.coverage
    assert coverage.status == "empty" and coverage.issues[0].reason == "no_trades"

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2025, 7, 1, 4, tzinfo=UTC)

    monkeypatch.setattr("app.services.engine_jobs.routed_daily.datetime", Clock)
    _, engine, plan = data_plan(feed.store, routed(end="2025-07-01T16:00:00Z"))
    with pytest.raises(TiveloError) as error:
        engine.sync(plan)
    assert error.value.code == ErrorCode.FUTURE_INFORMATION and not feed.calls


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2025-07-01T01:31:00Z", "2025-07-01T07:00:00Z"),
        ("2025-07-01T01:30:00Z", "2025-07-01T06:59:59Z"),
    ],
)
def test_intraday_window_cannot_be_published_as_a_complete_daily_session(feed, start, end):
    _, engine, plan = data_plan(feed.store, routed(start=start, end=end))
    with pytest.raises(TiveloError) as error:
        engine.sync(plan)
    assert error.value.code == ErrorCode.DATA_COVERAGE_INSUFFICIENT and not feed.calls


@pytest.mark.parametrize("kind", ["desk", "gxquotes", "factors"])
def test_client_cannot_upgrade_source_provenance_or_start_strict_run(feed, monkeypatch, kind):
    from app.services.engine_jobs.artifacts import freeze_request
    from app.services.engine_jobs.preparation_models import PreparationRequest
    from app.services.engine_jobs.storage import JobError

    source = gx_capture(feed, monkeypatch) if kind == "gxquotes" else routed()
    if kind == "factors":
        source = factor_input(source)
    with pytest.raises(ValidationError):
        type(source).model_validate(
            {**source.model_dump(), "knowledge_basis": "historical_versions"}
        )
    prepared = PreparationRequest(
        datasets=(source,),
        definition="strategy",
        run={
            "universe": ["security-0"],
            "start": "2025-07-01",
            "end": "2025-07-02",
            "initial_capital": "10000",
            "account": {"currency": "CNY"},
            "market": {"adapter_id": "cn.equity", "distribution": "tivelo-market-cn"},
            "price_view": {"mode": "raw", "provider_id": "builtin"},
        },
    )
    request = JobRequest(
        idempotency_key="strict", nodes=(ResearchNode(node_id="research", prepare=prepared),)
    )
    with pytest.raises(JobError) as error:
        freeze_request(feed.store, request)
    assert error.value.code == "FUTURE_INFORMATION" and not feed.calls


def test_profile_edit_round_trips_through_settings_without_disclosing_static_request_data(feed):
    from app.api.settings import CustomSourceIn

    public = loader.get_config_dict("desk")
    assert "test-only-source-option" not in json.dumps(public)
    public["datasets"]["daily"]["research_profile"] = None
    loader.save_config("desk", CustomSourceIn.model_validate(public).model_dump())
    saved = yaml.safe_load(feed.path.read_text())["datasets"]["daily"]
    assert "research_profile" not in saved and saved["params"] == feed.cfg["params"]
    public["datasets"]["daily"]["research_profile"] = CN_RAW_DAILY_PROFILE
    loader.save_config("desk", CustomSourceIn.model_validate(public).model_dump())
    loader.load_all(include_plugins=False)
    provider, _, _ = data_plan(feed.store, routed())
    provider.close()


def test_new_observation_needed_only_for_unsealed_live_sync(feed):
    from test_engine_jobs import drain, inline_worker

    from app.services.engine_jobs.storage import JobError

    source = routed()
    request = JobRequest(
        idempotency_key="failed-observation",
        nodes=(ResearchNode(node_id="daily", capture=CaptureRequest(datasets=(source,))),),
    )
    feed.status = 401
    manager = EngineJobManager(feed.store.data_dir, worker_runner=inline_worker, autostart=False)
    try:
        job_id = manager.submit(request)["job_id"]
        assert drain(manager, job_id)["status"] == "failed"
        feed.status = 200
        with pytest.raises(JobError) as error:
            manager.retry(job_id)
        assert error.value.code == "DATA_CONFLICT" and len(feed.calls) == 1
        new = manager.submit(request.model_copy(update={"idempotency_key": "new-observation"}))
        assert drain(manager, new["job_id"])["status"] == "succeeded" and len(feed.calls) == 2
    finally:
        assert manager.shutdown()


@pytest.mark.parametrize("kind", ["daily", "baostock"])
def test_retry_after_publication_failure_reuses_sealed_facts(feed, monkeypatch, kind):
    from test_engine_jobs import drain, inline_worker

    from app.backtest.worker import BacktestWorkerError
    from app.services.engine_jobs.models import stages

    fail = True
    supervised = []

    def runner(task, *args, **kwargs):
        nonlocal fail
        if task["node_id"] == "prices.sync_00":
            supervised.append(task["native_data"])
        if task["node_id"] == "prices.publish_00" and fail:
            fail = False
            raise BacktestWorkerError("test publication interruption", code="RESOURCE_LIMIT")
        return inline_worker(task, *args, **kwargs)

    source = routed()
    if kind == "baostock":
        from app.plugins.baostock import session

        def query(method, **kwargs):
            feed.calls.append(method)
            return []

        monkeypatch.setattr(session, "query", query)
        source = bao_capture(source)
    capture = CaptureRequest(datasets=(source,))
    request = JobRequest(
        idempotency_key="reuse-capture", nodes=(ResearchNode(node_id="prices", capture=capture),)
    )
    manager = EngineJobManager(feed.store.data_dir, worker_runner=runner, autostart=False)
    try:
        job_id = manager.submit(request)["job_id"]
        first = drain(manager, job_id)
        assert first["nodes"]["prices.sync_00"]["status"] == "succeeded"
        assert supervised == [kind == "baostock"]
        assert first["status"] == "failed" and len(feed.calls) == 1
        preferences.save({"daily_data_provider": "tickflow", "adj_factor_provider": "other"})
        manager.retry(job_id)
        done = drain(manager, job_id)
        assert done["status"] == "succeeded" and len(feed.calls) == 1
        assert (
            first["nodes"]["prices.sync_00"]["artifact"]
            == done["nodes"]["prices.sync_00"]["artifact"]
        )
        locked = manager.store.plan(job_id)
        downstream = ResearchNode(
            node_id="research", run="run", snapshot="snapshot", depends_on=("prices",)
        )
        from app.services.engine_jobs.models import LockedInput

        archived = LockedInput(
            request=downstream,
            run_archive_id="0" * 64,
            lock_id="1" * 64,
            snapshot_id="2" * 64,
            bundle_id="3" * 64,
        )
        graph = locked.model_copy(
            update={
                "request": request.model_copy(update={"nodes": (*request.nodes, downstream)}),
                "inputs": (*locked.inputs, archived),
            }
        )
        assert stages(graph)["research.validate"][2] == ("prices.snapshot",)
    finally:
        assert manager.shutdown()
