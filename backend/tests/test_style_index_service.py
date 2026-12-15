"""On-demand style-board snapshots stay isolated from core index quotes."""

from __future__ import annotations

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import intraday
from app.services import style_index_service as service

ROW = {
    "board_id": "gxquotes:style:993001",
    "name": "低价股",
    "code": "993001",
    "change_pct": 0.03196,
    "leader_symbol": "600667.SH",
    "leader_name": "太极实业",
}


@pytest.fixture
def setup(monkeypatch):
    clock = [100.0]
    selected = ["gxquotes"]
    provider = SimpleNamespace(get_board_catalog=Mock(return_value=[ROW]), generation=0)
    resolve = Mock(return_value=provider)
    monkeypatch.setattr(service.preferences, "get_realtime_data_provider", lambda: selected[0])
    monkeypatch.setattr(service.custom, "get_provider", resolve)
    monkeypatch.setattr(service.custom, "provider_has_dataset", lambda name, dataset: True)
    instance = service.StyleIndexService(clock=lambda: clock[0])
    monkeypatch.setattr(service, "_service", instance)
    return SimpleNamespace(
        clock=clock, selected=selected, provider=provider, resolve=resolve, instance=instance
    )


def test_snapshot_preserves_board_identity_ratio_and_null_leaders(setup):
    setup.provider.get_board_catalog.return_value = [ROW, {
        **ROW, "board_id": "gxquotes:style:993002", "code": "993002",
        "leader_symbol": None, "leader_name": None, "change_pct": -0.00001,
    }]
    result = service.get_style_indices()
    assert result["status"] == "ok"
    assert result["message"] is None
    assert result["rows"] == setup.provider.get_board_catalog.return_value
    assert all("symbol" not in row for row in result["rows"])
    setup.provider.get_board_catalog.assert_called_once_with("style")


def test_short_cache_is_batch_snapshot_and_cannot_be_mutated(setup):
    result = service.get_style_indices()
    result["rows"][0]["name"] = "changed"
    result["rows"].clear()
    assert service.get_style_indices()["rows"] == [ROW]
    setup.provider.get_board_catalog.assert_called_once()
    setup.clock[0] += 6
    service.get_style_indices()
    assert setup.provider.get_board_catalog.call_count == 2


def test_empty_success_replaces_old_snapshot_and_is_cached(setup):
    service.get_style_indices()
    setup.clock[0] += 6
    setup.provider.get_board_catalog.return_value = []
    assert service.get_style_indices() == {"rows": [], "status": "ok", "message": None}
    service.get_style_indices()
    assert setup.provider.get_board_catalog.call_count == 2


@pytest.mark.parametrize("previous", [None, [], [ROW]])
@pytest.mark.parametrize("failure", ["exception", "malformed"])
def test_failure_retains_same_source_success_including_empty_and_throttles_retry(
    setup, previous, failure
):
    if previous is not None:
        setup.provider.get_board_catalog.return_value = previous
        service.get_style_indices()
        setup.clock[0] += 6
    if failure == "exception":
        setup.provider.get_board_catalog.side_effect = RuntimeError("secret gateway token")
    else:
        setup.provider.get_board_catalog.return_value = None
    result = service.get_style_indices()
    assert result["rows"] == (previous or [])
    assert result["status"] == ("error" if previous is None else "stale")
    assert result["message"] and "secret" not in result["message"]
    calls = setup.provider.get_board_catalog.call_count
    assert service.get_style_indices() == result
    assert setup.provider.get_board_catalog.call_count == calls
    setup.clock[0] += 6
    setup.provider.get_board_catalog.side_effect = None
    setup.provider.get_board_catalog.return_value = [ROW]
    assert service.get_style_indices()["status"] == "ok"


@pytest.mark.parametrize("rows", [
    None, {}, [None], [{**ROW, "change_pct": None}], [{**ROW, "change_pct": True}],
    [{**ROW, "change_pct": float("nan")}], [{**ROW, "change_pct": float("inf")}],
    [{**ROW, "board_id": "993001.SH"}], [{**ROW, "code": 993001}],
    [{**ROW, "board_id": ":style:993001"}], [{**ROW, "board_id": "bad:id:style:993001"}],
    [{**ROW, "name": ""}], [{**ROW, "leader_name": 2}], [ROW, ROW],
])
def test_malformed_snapshots_fail_closed(setup, rows):
    setup.provider.get_board_catalog.return_value = rows
    result = service.get_style_indices()
    assert result["status"] == "error"
    assert result["rows"] == []


def test_missing_optional_method_is_unsupported(setup):
    setup.resolve.return_value = SimpleNamespace()
    result = service.get_style_indices()
    assert result["status"] == "unsupported"
    assert result["rows"] == []
    assert result["message"]


def test_unimplemented_optional_method_is_unsupported(setup):
    setup.provider.get_board_catalog.side_effect = NotImplementedError
    assert service.get_style_indices()["status"] == "unsupported"


def test_unconfigured_route_is_unsupported_without_opening_provider(setup):
    setup.selected[0] = ""
    assert service.get_style_indices()["status"] == "unsupported"
    setup.resolve.assert_not_called()


def test_missing_realtime_capability_is_unsupported(setup, monkeypatch):
    monkeypatch.setattr(service.custom, "provider_has_dataset", lambda *args: False)
    assert service.get_style_indices()["status"] == "unsupported"
    setup.resolve.assert_not_called()


def test_unavailable_selected_source_is_error_without_fallback(setup):
    setup.resolve.side_effect = ValueError("private config")
    result = service.get_style_indices()
    assert result["status"] == "error"
    assert result["rows"] == []
    assert "private" not in result["message"]
    setup.resolve.assert_called_once_with("gxquotes")


def test_source_switch_does_not_reuse_other_source_cache(setup):
    service.get_style_indices()
    setup.selected[0] = "another"
    setup.resolve.return_value = SimpleNamespace(get_board_catalog=Mock(side_effect=RuntimeError))
    result = service.get_style_indices()
    assert result["rows"] == []
    assert result["status"] == "error"
    assert setup.resolve.call_args.args == ("another",)


@pytest.mark.parametrize("replace", [False, True])
def test_provider_reconfiguration_does_not_reuse_old_cache(setup, replace):
    service.get_style_indices()
    if replace:
        setup.resolve.return_value = SimpleNamespace(get_board_catalog=Mock(side_effect=RuntimeError))
    else:
        setup.provider.generation += 1
        setup.provider.get_board_catalog.side_effect = RuntimeError
    result = service.get_style_indices()
    assert result["rows"] == []
    assert result["status"] == "error"


def test_concurrent_calls_share_one_fetch_without_holding_cache_lock(setup):
    entered, release = threading.Event(), threading.Event()

    def fetch(category):
        entered.set()
        assert release.wait(3)
        return [ROW]

    setup.provider.get_board_catalog.side_effect = fetch
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(service.get_style_indices) for _ in range(8)]
        try:
            assert entered.wait(3)
            assert setup.instance._lock.acquire(timeout=1)
            setup.instance._lock.release()
        finally:
            release.set()
        results = [future.result(timeout=3) for future in futures]
    assert all(result["rows"] == [ROW] for result in results)
    setup.provider.get_board_catalog.assert_called_once_with("style")


@pytest.mark.parametrize("switch", ["source", "generation"])
def test_inflight_old_context_is_not_published_after_switch(setup, switch):
    def fetch(category):
        if switch == "source":
            setup.selected[0] = "another"
        else:
            setup.provider.generation += 1
        return [ROW]

    setup.provider.get_board_catalog.side_effect = fetch
    result = service.get_style_indices()
    assert result["status"] == "error"
    assert result["rows"] == []


def test_new_source_fetch_is_not_blocked_by_old_inflight_request(setup):
    entered, release = threading.Event(), threading.Event()

    def fetch(category):
        entered.set()
        assert release.wait(3)
        return [ROW]

    setup.provider.get_board_catalog.side_effect = fetch
    with ThreadPoolExecutor(max_workers=2) as pool:
        old = pool.submit(service.get_style_indices)
        try:
            assert entered.wait(3)
            setup.selected[0] = "another"
            new_row = {**ROW, "board_id": "another:style:993001", "change_pct": -0.05}
            setup.resolve.return_value = SimpleNamespace(
                get_board_catalog=Mock(return_value=[new_row])
            )
            current = pool.submit(service.get_style_indices).result(timeout=1)
            assert current["rows"] == [new_row]
        finally:
            release.set()
        assert old.result(timeout=3)["rows"] == []
    assert service.get_style_indices()["rows"] == [new_row]


@pytest.mark.parametrize("kind", ["ok", "empty", "error", "stale", "unsupported"])
def test_api_contract(setup, kind):
    if kind == "empty":
        setup.provider.get_board_catalog.return_value = []
    elif kind in ("error", "stale"):
        if kind == "stale":
            service.get_style_indices()
            setup.clock[0] += 6
        setup.provider.get_board_catalog.side_effect = RuntimeError
    elif kind == "unsupported":
        setup.resolve.return_value = SimpleNamespace()
    app = FastAPI()
    app.include_router(intraday.router)
    response = TestClient(app).get("/api/intraday/style-indices")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == ("ok" if kind == "empty" else kind)
    assert body["rows"] == ([ROW] if kind in ("ok", "stale") else [])
    if kind in ("ok", "empty"):
        assert body["message"] is None
    else:
        assert isinstance(body["message"], str) and body["message"]


async def test_api_fetch_does_not_block_event_loop(setup):
    entered, release = threading.Event(), threading.Event()

    def fetch(category):
        entered.set()
        assert release.wait(3)
        return [ROW]

    setup.provider.get_board_catalog.side_effect = fetch
    app = FastAPI()
    app.include_router(intraday.router)

    @app.get("/ping")
    async def ping():
        return {"alive": True}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        pending = asyncio.create_task(client.get("/api/intraday/style-indices"))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            assert (await asyncio.wait_for(client.get("/ping"), 1)).json() == {"alive": True}
        finally:
            release.set()
        assert (await pending).json()["rows"] == [ROW]
