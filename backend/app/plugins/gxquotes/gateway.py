"""Host configuration and network boundary for the bundled GXQuotes adapter."""

from __future__ import annotations

import ipaddress
import os
import socket

import httpx

from app import secrets_store
from app.config import settings
from app.services.legacy_market import is_retired_url

from .client import Client, GatewayError
from .provider import Provider

SECRET = "gxquotes_gateway_url"


def configured_gateway() -> tuple[str, str]:
    local = str(secrets_store.load().get(SECRET) or "").strip()
    if local:
        return local, "local"
    env = os.getenv("KLINE_API_BASE_URL", settings.kline_api_base_url).strip()
    return env, "env" if env else "none"


def validate_url(value: str) -> None:
    if (
        not value
        or len(value) > 2048
        or any(c in value for c in ("?", "#", "@", "\\", "%"))
        or any(c.isspace() or not c.isprintable() for c in value)
    ):
        raise GatewayError("网关地址无效")
    url = httpx.URL(value)
    if (
        is_retired_url(value)
        or url.scheme not in ("http", "https")
        or not url.host
        or (url.port is not None and not 1 <= url.port <= 65535)
    ):
        raise GatewayError("网关地址无效")


class PublicTransport(httpx.HTTPTransport):
    """Pin each UI-configured connection to a vetted address, retaining Host and TLS SNI."""

    def __init__(self, *, public_only=True, **kwargs):
        super().__init__(**kwargs)
        self.public_only = public_only

    def handle_request(self, request):
        host = request.url.raw_host.decode("ascii")
        try:
            addresses = socket.getaddrinfo(host, request.url.port, type=socket.SOCK_STREAM, flags=socket.AI_CANONNAME)
            if any(row[3] and is_retired_url("https://" + row[3]) for row in addresses):
                raise GatewayError("行情服务地址已停用")
            ips = [ipaddress.ip_address(item[4][0]) for item in addresses]
        except (OSError, ValueError):
            raise GatewayError("网关域名解析失败") from None
        if not ips or (self.public_only and any(
            not ip.is_global
            or ip.is_multicast
            or ip.is_reserved
            or str(ip) == "168.63.129.16"
            or (
                ip.version == 6
                and (ip.is_site_local or ip.sixtofour or ip.teredo or ip.ipv4_mapped)
            )
            for ip in ips
        )):
            raise GatewayError("请使用公网网关，内网地址只能由部署者通过环境变量配置")
        request.extensions["sni_hostname"] = host
        request.url = request.url.copy_with(host=str(ips[0]))
        return super().handle_request(request)


def availability():
    try:
        url, _ = configured_gateway()
        if not url:
            return False, "待配置 GXQuotes 网关"
        validate_url(url)
    except (GatewayError, ValueError, httpx.InvalidURL, OSError):
        return False, "GXQuotes 网关配置无效"
    return True, "已配置"


class BuiltinProvider(Provider):
    def __init__(self, *, gateway=None, event_hooks=None, strict_daily=False):
        url, source = gateway if gateway is not None else configured_gateway()
        validate_url(url)
        transport = PublicTransport(public_only=source == "local", trust_env=False)
        super().__init__(
            client=Client(url, transport=transport, event_hooks=event_hooks),
            strict_daily=strict_daily,
        )


def probe(url: str, *, public_only: bool) -> None:
    validate_url(url)
    transport = PublicTransport(public_only=public_only, trust_env=False)
    with Client(url, transport=transport, retries=0, timeout=5) as client:
        if not Provider(client=client).get_realtime_symbols(["600519.SH"]):
            raise GatewayError("网关未返回有效快照")
