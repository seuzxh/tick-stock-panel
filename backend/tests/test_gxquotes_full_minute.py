"""未声明 GXQuotes 全量分钟能力时不能借用旧能力快照启动采集。"""
import time
from types import SimpleNamespace
from unittest.mock import Mock

import polars as pl
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_minute_refresh import _inc_df, _svc

from app.api.settings import router
from app.data_providers import custom
from app.services import kline_sync, preferences


@pytest.fixture
def unavailable(tmp_path, monkeypatch):
    svc = _svc(tmp_path, monkeypatch, full_minute_provider="gxquotes")
    preferences.save({"full_minute_data_provider": "gxquotes"})
    provider = SimpleNamespace(config=SimpleNamespace(datasets={"minute": object()}))
    monkeypatch.setattr(custom, "get_provider", lambda name: provider)
    # 旧来源的成功轮次和能力快照不能为新来源背书。
    svc._thread = SimpleNamespace(is_alive=lambda: True)
    svc._state.last_round_at = time.time()
    for name in ("fetch_intraday_full_market_burst", "fetch_intraday_universe_increment",
                 "_write_minute_partition"):
        monkeypatch.setattr(kline_sync, name, Mock(side_effect=AssertionError(name)))
    return svc


def test_missing_full_minute_rejects_manual_and_scheduler(unavailable, monkeypatch):
    start = Mock()
    monkeypatch.setattr("app.services.minute_refresh.threading.Thread", start)
    assert unavailable.capability_ok() is False
    assert unavailable._gate_reason() == "capability"
    assert unavailable.trigger_manual_round() == {"ok": False, "reason": "capability"}
    start.assert_not_called()
    unavailable._run_round()
    assert unavailable._state.last_requests == 0
    assert unavailable._state.rounds == 0


def test_status_endpoint_rejects_stale_health(unavailable):
    app = FastAPI()
    app.include_router(router)
    app.state.minute_refresh = unavailable
    with TestClient(app) as client:
        response = client.get("/api/settings/minute-refresh/status")
    assert response.status_code == 200
    status = response.json()
    assert status["provider_effective"] == "unavailable:gxquotes"
    assert status["capability_ok"] is False
    assert status["healthy"] is False
    assert status["gate_reason"] == "capability"


def test_plugin_unload_then_recovery(unavailable, monkeypatch):
    monkeypatch.setattr(custom, "get_provider", Mock(side_effect=ValueError("unloaded")))
    assert unavailable.capability_ok() is False
    assert unavailable.is_healthy() is False
    assert unavailable.trigger_manual_round()["ok"] is False
    # 仅完整能力恢复后才允许调度；不把本测试当作 GXQuotes 吞吐证据。
    provider = SimpleNamespace(config=SimpleNamespace(datasets={"full_minute": object()}))
    monkeypatch.setattr(custom, "get_provider", lambda name: provider)
    assert unavailable.capability_ok() is True


@pytest.mark.parametrize("mode", ["full", "increment"])
@pytest.mark.parametrize("result", ["normal", "empty", "rate_limit", "interrupted"])
def test_declared_provider_never_falls_back(tmp_path, monkeypatch, mode, result):
    def fetch(*args, **kwargs):
        if result == "rate_limit":
            raise RuntimeError("429 rate limited")
        if result == "interrupted":
            raise ConnectionError("connection interrupted")
        return _inc_df() if result == "normal" else pl.DataFrame()

    provider = SimpleNamespace(get_intraday_batch=fetch, get_intraday_latest=fetch)
    svc = _svc(tmp_path, monkeypatch, full_minute_provider="verified-test-source", custom=provider)
    monkeypatch.setattr(svc, "_select_mode", lambda: mode)
    for name in ("fetch_intraday_full_market_burst", "fetch_intraday_universe_increment"):
        monkeypatch.setattr(kline_sync, name, Mock(side_effect=AssertionError(name)))
    write = Mock(return_value=1)
    monkeypatch.setattr(kline_sync, "_write_minute_partition", write)
    svc._run_round()
    if result == "normal":
        write.assert_called_once()
        assert svc._state.rounds == 1
        assert svc._state.last_error is None
    else:
        write.assert_not_called()
        assert svc._state.rounds == 0
        assert "no data" in svc._state.last_error
        # 中断/空轮后恢复仍只调用同一来源。
        provider.get_intraday_batch = lambda *a, **kw: _inc_df()
        provider.get_intraday_latest = lambda *a, **kw: _inc_df()
        svc._run_round()
        write.assert_called_once()
        assert svc._state.rounds == 1
        assert svc._state.last_error is None
