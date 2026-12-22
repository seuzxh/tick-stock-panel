"""Register the built-in iFinD board collector."""

from app.extensions import BACKEND_EXTENSION_API_VERSION, BackendExtensionRegistrar
from app.plugins.ifind.boards import COLLECTOR_ID, BoardCollector

EXTENSION_ID = "ifind_boards"
EXTENSION_API_VERSION = BACKEND_EXTENSION_API_VERSION


def setup(registrar: BackendExtensionRegistrar) -> None:
    registrar.register_ext_collector(COLLECTOR_ID, BoardCollector())
