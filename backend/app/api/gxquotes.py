"""GXQuotes gateway settings. Never return user-supplied URLs or upstream errors."""

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from app import secrets_store
from app.api.auth import require_management
from app.api.settings import _sync_financial_scheduler_caps
from app.data_providers import custom
from app.plugins.gxquotes import gateway
from app.data_providers.runtime import detect_capabilities

router = APIRouter(prefix="/api/settings/gxquotes", tags=["settings"])
_MANAGE = [Depends(require_management)]


@router.get("/gateway")
def gateway_status():
    url, source = gateway.configured_gateway()
    plugin = next((p for p in custom.list_plugins() if p["name"] == "gxquotes"), {})
    return {
        "configured": bool(url),
        "source": source,
        "masked_url": "••••••••" if url else "",
        "available": bool(plugin.get("available")),
        "status": plugin.get("status", "GXQuotes 未加载"),
    }


def _test(body, *, required=False):
    # Avoid validation errors echoing a malformed secret value.
    if not isinstance(body, dict) or body.keys() - {"url"}:
        raise HTTPException(400, "请检查网关参数")
    value = body.get("url")
    if "url" in body or required:
        if not isinstance(value, str) or not value.strip():
            raise HTTPException(400, "请填写网关地址")
        url, source = value.strip(), "local"
    else:
        url, source = gateway.configured_gateway()
    try:
        gateway.probe(url, public_only=source != "env")
    except Exception:  # noqa: BLE001 — never propagate upstream messages or URL parsing errors
        raise HTTPException(
            400, "网关测试失败，请检查地址、网络和行情权限。内网地址请通过环境变量配置。"
        ) from None
    return url


@router.post("/gateway/test", dependencies=_MANAGE)
def test_gateway(body: object = Body(default_factory=dict)):
    _test(body)
    return {"ok": True, "message": "GXQuotes 快照测试成功"}


def _update(request, url):
    from app.services import preferences
    from app.services.provider_routing import invalidate_market_caches, routing_lock

    with routing_lock:
        try:
            if url:
                secrets_store.save({gateway.SECRET: url})
            else:
                secrets_store.clear(gateway.SECRET)
        except OSError:
            raise HTTPException(500, "无法写入网关配置，请检查目录权限") from None
        custom.refresh_plugin("gxquotes")
        state = request.app.state
        invalidate_market_caches(state)
        if preferences.load().get("last_fetch_ms") and preferences.get_realtime_data_provider() == "gxquotes":
            preferences.save({"last_fetch_ms": 0})
        state.capabilities = detect_capabilities()
        _sync_financial_scheduler_caps(state, state.capabilities)
        return gateway_status()


@router.put("/gateway", dependencies=_MANAGE)
def save_gateway(request: Request, body: object = Body()):
    return _update(request, _test(body, required=True))


@router.delete("/gateway", dependencies=_MANAGE)
def clear_gateway(request: Request):
    return _update(request, None)
