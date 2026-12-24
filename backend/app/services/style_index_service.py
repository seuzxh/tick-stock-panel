"""On-demand style-board snapshots from the explicitly selected realtime source.

Optional provider contract: ``get_board_catalog("style")`` returns a complete
list of normalized board rows; [] is a successful empty snapshot, while None
or exceptions mean failure. Changes are decimal ratios, and board identities
remain provider-native (for example gxquotes:style:993001), never securities.
"""

from __future__ import annotations

import logging
import math
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass, field

from app.data_providers import custom
from app.services import preferences

logger = logging.getLogger(__name__)
CACHE_SECONDS = 5.0


def _response(rows: list[dict], status: str, message: str | None = None) -> dict:
    return {"rows": [dict(row) for row in rows], "status": status, "message": message}


def _validate_rows(rows) -> list[dict]:
    if not isinstance(rows, list):
        raise ValueError("Malformed style-board snapshot")
    normalized = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Malformed style-board row")
        board_id, code, name = (row.get(key) for key in ("board_id", "code", "name"))
        change = row.get("change_pct")
        leader_symbol, leader_name = row.get("leader_symbol"), row.get("leader_name")
        if (
            not isinstance(code, str)
            or not re.fullmatch(r"[0-9]{6}", code)
            or not isinstance(board_id, str)
            or not re.fullmatch(rf"[^:\s]+:style:{code}", board_id)
            or board_id in seen
            or not isinstance(name, str)
            or not name.strip()
            or type(change) not in (int, float)
            or not math.isfinite(change)
            or (leader_symbol is not None and (
                not isinstance(leader_symbol, str)
                or not re.fullmatch(r"[0-9]{6}\.(SH|SZ|BJ)", leader_symbol)
            ))
            or (leader_name is not None and not isinstance(leader_name, str))
        ):
            raise ValueError("Malformed style-board row")
        seen.add(board_id)
        normalized.append({
            "board_id": board_id,
            "code": code,
            "name": name,
            "change_pct": float(change),
            "leader_symbol": leader_symbol,
            "leader_name": leader_name,
        })
    return normalized


@dataclass
class _Entry:
    provider: object
    generation: int
    rows: list[dict] | None = None
    result: dict | None = None
    expires_at: float = 0.0
    pending: Future = field(default_factory=Future)


class StyleIndexService:
    def __init__(self, *, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: dict[str, _Entry] = {}

    def _current_response(self, name: str, entry: _Entry, result: dict) -> dict:
        try:
            current = (
                preferences.get_realtime_data_provider() == name
                and custom.get_provider(name) is entry.provider
                and getattr(entry.provider, "generation", 0) == entry.generation
            )
        except Exception:  # noqa: BLE001 — registry replacement invalidates this response
            current = False
        if not current:
            return _response([], "error", "实时数据源已变更，请重试")
        return _response(result["rows"], result["status"], result["message"])

    def get_snapshot(self) -> dict:
        name = preferences.get_realtime_data_provider()
        if not name:
            return _response([], "unsupported", "尚未选择实时数据源")
        try:
            if not custom.provider_has_dataset(name, "realtime"):
                return _response([], "unsupported", "所选实时数据源不提供风格指数")
            provider = custom.get_provider(name)
            generation = getattr(provider, "generation", 0)
            method = getattr(provider, "get_board_catalog", None)
        except Exception:  # noqa: BLE001 — optional source resolution must fail closed
            logger.warning("Style-board provider resolution failed")
            return _response([], "error", "所选实时数据源暂不可用")
        if not callable(method):
            return _response([], "unsupported", "所选实时数据源不提供风格指数")

        with self._lock:
            entry = self._entries.get(name)
            if entry is None or entry.provider is not provider or entry.generation != generation:
                entry = _Entry(provider, generation)
                self._entries[name] = entry
                owner = True
            elif (
                entry.result is not None and self._clock() < entry.expires_at
            ) or not entry.pending.done():
                owner = False
            else:
                entry.pending = Future()
                owner = True
            pending = entry.pending
            cached = entry.result if self._clock() < entry.expires_at else None

        if cached is not None:
            return self._current_response(name, entry, cached)
        if not owner:
            return self._current_response(name, entry, pending.result())

        try:
            rows = _validate_rows(method("style"))
            result = _response(rows, "ok")
        except NotImplementedError:
            rows = None
            result = _response([], "unsupported", "所选实时数据源不提供风格指数")
        except Exception:  # noqa: BLE001 — retain only the same instance/generation's last success
            logger.warning("Style-board snapshot fetch failed")
            rows = None
            result = _response(
                entry.rows or [], "stale" if entry.rows is not None else "error",
                "风格指数刷新失败，保留上次快照" if entry.rows is not None else "风格指数暂不可用",
            )
        except BaseException as exc:
            pending.set_exception(exc)
            raise

        with self._lock:
            if rows is not None:
                entry.rows = rows
            entry.result = result
            entry.expires_at = self._clock() + CACHE_SECONDS
        pending.set_result(result)
        return self._current_response(name, entry, result)


_service = StyleIndexService()


def get_style_indices() -> dict:
    return _service.get_snapshot()
