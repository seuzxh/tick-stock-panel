"""Register the built-in iFinD board collector."""

from app.extensions import BackendExtensionRegistrar
from app.plugins.ifind.boards import COLLECTOR_ID, BoardCollector


def setup(registrar: BackendExtensionRegistrar) -> None:
    registrar.register_ext_collector(COLLECTOR_ID, BoardCollector())
