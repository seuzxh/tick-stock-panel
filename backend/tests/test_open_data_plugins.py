"""Offline contracts for optional SDK discovery, conflicts and worker cleanup."""

import multiprocessing
import os
import socket
import struct
import sys
import threading
import time
from importlib import import_module
from unittest.mock import Mock

import pytest

from app.config import settings
from app.data_providers import custom
from app.data_providers.base import ProviderRequestError
from app.data_providers.custom import loader, packages


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(loader, "_PROVIDERS", {})
    monkeypatch.setattr(loader, "_PLUGIN_STATUS", {})
    monkeypatch.setattr(loader, "_LOAD_ERRORS", [])
    yield
    for provider in loader._PROVIDERS.values():
        provider.close()


def test_discovery_requires_neither_network_nor_sdk_import(isolated, monkeypatch):
    monkeypatch.setattr(socket.socket, "connect", Mock(side_effect=AssertionError))
    for name in ("akshare", "baostock"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    custom.load_all()
    plugins = {p["name"]: p for p in custom.list_plugins()}
    for name in ("akshare", "baostock"):
        assert plugins[name]["runtime"] == "none"
        assert name not in sys.modules
        assert plugins[name]["available"] == (name in custom.names())
    socket.socket.connect.assert_not_called()


@pytest.mark.parametrize("name", ["akshare", "baostock"])
def test_missing_sdk_only_disables_its_provider(isolated, monkeypatch, name):
    other = "akshare" if name == "baostock" else "baostock"
    for source in (name, other):
        module = import_module(f"app.plugins.{source}.provider")
        monkeypatch.setattr(module, "find_spec", lambda pkg: None if pkg == name else object())
        loader.load_bundled_manifest(source)
    assert name not in custom.names()
    assert "open-data" in loader._PLUGIN_STATUS[name]["status"]
    provider = custom.get_provider(other)
    assert provider.name == other
    assert set(provider.config.datasets) == set(custom.plugin_manifest(other)["datasets"])
    assert not custom.provider_has_dataset(other, "daily")


@pytest.mark.parametrize("name", ["akshare", "baostock"])
@pytest.mark.parametrize("conflict", ["yaml", "external"])
def test_conflicting_source_retires_handle(isolated, monkeypatch, name, conflict):
    module = import_module(f"app.plugins.{name}.provider")
    monkeypatch.setattr(module, "find_spec", lambda pkg: object())
    loader.load_bundled_manifest(name)
    handle = custom.get_provider(name)
    if conflict == "yaml":
        custom.data_sources_dir().mkdir()
        (custom.data_sources_dir() / f"{name}.yml").write_text("{}", encoding="utf-8")
    else:
        packages.write_state(name, {"schema": 1, "pending": "1.0.0", "remove": True})
    custom.refresh_plugin(name)
    assert name not in custom.names()
    assert "冲突" in loader._PLUGIN_STATUS[name]["status"]
    assert handle._closed.is_set()
    if conflict == "external":
        packages.discover()
        assert packages.read_state(name)["pending"] == "1.0.0"


def test_collision_with_yaml_and_prior_external_handle(isolated):
    from app.plugins.akshare.provider import Provider

    old = Provider()
    loader.publish_external({"name": "akshare"}, old, "", metadata=False)
    packages.write_state("akshare", {"schema": 1, "active": "1.0.0"})
    custom.data_sources_dir().mkdir()
    (custom.data_sources_dir() / "legacy.yaml").write_text(
        "name: akshare\ndatasets:\n  realtime:\n    url: https://example.invalid\n"
        "    field_map: {code: symbol, price: last_price, hi: high, lo: low, "
        "open: open, prev: prev_close, vol: volume}\n",
        encoding="utf-8",
    )
    custom.load_all()
    assert not custom.errors()
    assert "akshare" not in custom.names()
    assert old._closed.is_set()


@pytest.mark.parametrize("name", ["akshare", "baostock"])
def test_corrupt_sdk_discovery_does_not_leak_import_error(isolated, monkeypatch, name):
    module = import_module(f"app.plugins.{name}.provider")
    monkeypatch.setattr(module, "find_spec", Mock(side_effect=ValueError("private-path")))
    available, reason = module.availability()
    assert not available
    assert "private-path" not in reason


def test_worker_isolates_and_redacts_errors():
    from app.plugins.sdk_worker import run_isolated

    assert run_isolated(os.getpid) != os.getpid()
    with pytest.raises(ProviderRequestError) as error:
        run_isolated(int, "private-request")
    assert "private-request" not in str(error.value)


@pytest.mark.parametrize("cancelled", [True, False])
def test_interrupted_worker_is_reaped(cancelled):
    from app.plugins.sdk_worker import run_isolated

    before = set(multiprocessing.active_children())
    cancel = threading.Event()
    if cancelled:
        threading.Timer(0.2, cancel.set).start()
    with pytest.raises(ProviderRequestError, match="取消" if cancelled else "超时"):
        run_isolated(time.sleep, 20, timeout=5 if cancelled else 0.2, cancel=cancel)
    assert set(multiprocessing.active_children()) <= before


@pytest.mark.skipif(os.name == "nt", reason="Windows uses message-oriented named pipes")
@pytest.mark.parametrize("cancelled", [True, False])
def test_interrupted_result_transfer_obeys_deadline_and_cancel(monkeypatch, cancelled):
    from app.plugins.sdk_worker import run_isolated

    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    # A partially written Connection frame is readable but recv still needs the body.
    os.write(sender.fileno(), struct.pack("!i", 1024))
    monkeypatch.setattr(context, "Pipe", lambda *, duplex: (receiver, sender))
    cancel = threading.Event()
    if cancelled:
        threading.Timer(0.2, cancel.set).start()
    started = time.monotonic()
    with pytest.raises(ProviderRequestError, match="取消" if cancelled else "超时"):
        run_isolated(time.sleep, 2, timeout=5 if cancelled else 0.2, cancel=cancel)
    assert time.monotonic() - started < 1.5
    assert receiver.closed and sender.closed


def test_baostock_rejects_non_query_methods():
    from app.plugins.baostock import session

    with pytest.raises(ValueError):
        session.query("logout")


@pytest.mark.parametrize("response", [None, "  ", "empty_page"])
def test_baostock_full_page_requires_a_valid_next_response(monkeypatch, response):
    sdk = pytest.importorskip("baostock")
    from baostock.data import resultset

    from app.plugins.baostock import session

    result = resultset.ResultData()
    result.error_code = "0"
    result.fields = ["calendar_date"]
    result.cur_page_num = "1"
    result.msg_type = sdk.cons.MESSAGE_TYPE_QUERYTRADEDATES_REQUEST
    result.msg_body = sdk.cons.MESSAGE_SPLIT.join(["query_trade_dates", "anonymous", "1"])
    result.data = [["2024-06-03"]] * sdk.cons.BAOSTOCK_PER_PAGE_COUNT
    monkeypatch.setattr(sdk, "login", lambda: result)
    monkeypatch.setattr(sdk, "logout", lambda: None)
    monkeypatch.setattr(sdk, "query_trade_dates", lambda: result)
    valid_end = response == "empty_page"
    if valid_end:
        body = sdk.cons.MESSAGE_SPLIT.join([
            "0", "", "query_trade_dates", "anonymous", "2", str(result.per_page_count), '{"record":[]}',
        ])
        response = resultset.msgheader.to_message_header(result.msg_type, len(body)) + body + "\n"
    monkeypatch.setattr(resultset.sock, "send_msg", lambda _: response)
    if valid_end:
        assert len(session._read("query_trade_dates", {})) == sdk.cons.BAOSTOCK_PER_PAGE_COUNT
    else:
        with pytest.raises(RuntimeError):
            session._read("query_trade_dates", {})
        assert result.error_code == "0"


@pytest.mark.parametrize("mode", ["success", "empty", "login", "query", "row", "next"])
def test_baostock_checks_whole_response_and_logs_out(tmp_path, monkeypatch, mode):
    from app.plugins.baostock import session

    monkeypatch.syspath_prepend(str(tmp_path))
    (tmp_path / "baostock.py").write_text(
        """
from pathlib import Path
from types import SimpleNamespace

mode = MODE
cons = SimpleNamespace(BAOSTOCK_PER_PAGE_COUNT=2000)

def login():
    return SimpleNamespace(error_code="1" if mode == "login" else "0")

def logout():
    Path(__file__).with_suffix(".done").touch()
    return SimpleNamespace(error_code="0")

class Result:
    data = [] if mode == "empty" else [["2024-06-03", "1"]]
    error_code = "1" if mode == "query" else "0"
    fields = ["calendar_date", "is_trading_day"]
    read = False

    def next(self):
        if self.read and mode == "next":
            self.error_code = "1"
        return not self.read and mode != "empty"

    def get_row_data(self):
        self.read = True
        if mode == "row":
            self.error_code = "1"
        return ["2024-06-03", "1"]

def query_trade_dates(start_date):
    assert start_date == "2024-06-03"
    return Result()
""".replace("MODE", repr(mode)),
        encoding="utf-8",
    )
    if mode in ("success", "empty"):
        rows = session.query("query_trade_dates", start_date="2024-06-03")
        assert rows == ([] if mode == "empty" else [{"calendar_date": "2024-06-03", "is_trading_day": "1"}])
    else:
        with pytest.raises(ProviderRequestError):
            session.query("query_trade_dates", start_date="2024-06-03")
    if mode != "login":
        assert (tmp_path / "baostock.done").exists()
