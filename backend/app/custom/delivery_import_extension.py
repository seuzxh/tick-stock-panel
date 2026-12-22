"""后端扩展入口：注册交割单导入路由。

模块名刻意避开包名 ``app.custom.delivery_import``，否则自动发现时包与模块会互相遮蔽。
``setup`` 阶段数据目录尚未就绪，因此路由通过惰性访问器取存储与预览目录。
"""

from __future__ import annotations

from pathlib import Path

from app.extensions import (
    BACKEND_EXTENSION_API_VERSION,
    BackendExtensionRegistrar,
    ExtensionContext,
)

from ._delivery_import.routes import build_router
from ._delivery_import.store import DeliveryStore

EXTENSION_ID = "tsp.delivery-import"
EXTENSION_API_VERSION = BACKEND_EXTENSION_API_VERSION


class _Runtime:
    """由 startup 填充；未初始化时所有请求以 503 失败，不影响主程序启动。"""

    def __init__(self) -> None:
        self.store: DeliveryStore | None = None
        self.work_root: Path | None = None


_runtime = _Runtime()


def setup(registrar: BackendExtensionRegistrar) -> None:
    registrar.include_router(build_router(_require_store, _require_work_root))


def startup(context: ExtensionContext) -> None:
    root = context.data_dir / "user_data" / "extensions" / "delivery_import"
    _runtime.work_root = root / "previews"
    _runtime.work_root.mkdir(parents=True, exist_ok=True)
    _runtime.store = DeliveryStore(root)
    if _runtime.store.get_account("default") is None:
        _runtime.store.create_account("default", "默认账户")


def _require_store() -> DeliveryStore:
    if _runtime.store is None:
        raise RuntimeError("交割单存储尚未初始化")
    return _runtime.store


def _require_work_root() -> Path:
    if _runtime.work_root is None:
        raise RuntimeError("交割单预览目录尚未初始化")
    return _runtime.work_root
