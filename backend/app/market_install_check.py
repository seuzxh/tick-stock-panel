"""Offline release check for the installed workbench and its native dependencies."""

import os
import socket
import sys
from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


def check_installation() -> None:
    # Run as a dedicated process, before importing settings. Never load an
    # operator's dotenv, secrets or external plugin directory.
    with TemporaryDirectory(prefix="tsp-check-") as tmp:
        os.environ.update(
            DATA_DIR=tmp,
            TSP_ENV_FILE=str(Path(tmp) / "empty.env"),
            KLINE_API_BASE_URL="https://gateway.invalid",
        )
        from fastapi.testclient import TestClient
        from py_mini_racer import mini_racer

        from app.data_providers.capabilities import CAPABILITY_REGISTRY
        from app.data_providers.custom import loader
        from app.services.legacy_market import RETIRED_ID

        if find_spec(RETIRED_ID) is not None:
            raise RuntimeError("发行包包含已退役行情 SDK")
        try:
            version(RETIRED_ID)
        except PackageNotFoundError:
            pass
        else:
            raise RuntimeError("发行包保留了旧行情 SDK 元数据")
        if getattr(sys, "frozen", False):
            resources = Path(sys._MEIPASS)
            if (resources / "tiers.yaml").exists():
                raise RuntimeError("发行包包含已停用的能力配置")
            if any(resources.glob(f"{RETIRED_ID}-*.dist-info")):
                raise RuntimeError("安装目录中保留了旧行情 SDK 元数据")

        for name in ("akshare", "baostock"):
            import_module(name)
            version(name)
        with mini_racer() as runtime:
            if runtime.eval("1+1") != 2:
                raise RuntimeError("财务数据脚本运行库异常")

        names = ("gxquotes", "akshare", "baostock")
        try:
            for name in names:
                loader.load_bundled_manifest(name)
                if not loader.is_builtin(name) or name not in loader.names():
                    raise RuntimeError(f"内置插件不可用 {name}")
            if len(CAPABILITY_REGISTRY) != 9:
                raise RuntimeError("发行包能力清单不完整")
            for item in CAPABILITY_REGISTRY:
                if not loader.provider_has_dataset(item["default"], item["id"]):
                    raise RuntimeError(f"默认能力不可用 {item['id']}")
        finally:
            for name in names:
                if name in loader.names():
                    loader.get_provider(name).close()

        # Exercise first start and shutdown inside the packaged interpreter.
        # Allow the event loop's local socket pair, but no outgoing connections.
        from app.main import app

        original = socket.socket.connect

        def offline(sock, address):
            if sock.family in (socket.AF_INET, socket.AF_INET6) and address[0] not in (
                "127.0.0.1",
                "::1",
            ):
                raise OSError("offline installation check")
            return original(sock, address)

        with (
            patch.object(socket.socket, "connect", offline),
            patch.object(socket, "getaddrinfo", side_effect=OSError("offline installation check")),
            TestClient(app) as client,
        ):
            if app.state.extension_registry.get_ext_collector("market_news.events") is None:
                raise RuntimeError("发行包缺少公告、新闻和研报采集器")
            response = client.get("/health")
            if response.status_code != 200 or response.json().get("status") != "ok":
                raise RuntimeError("离线启动健康检查失败")


if __name__ == "__main__":
    check_installation()
