"""Stable code-ordered A-share universe, refreshed atomically each Beijing day."""

from __future__ import annotations

import threading
from datetime import datetime

from .normalize import SHANGHAI, DataError, identities


class Universe:
    def __init__(self, client, *, batch_size=100):
        self.client, self.batch_size = client, batch_size
        self._lock = threading.Lock()
        self._day = None
        self._symbols = ()

    def symbols(self) -> tuple[str, ...]:
        with self._lock:
            today = datetime.now(SHANGHAI).date()
            if self._day == today and self._symbols:
                return self._symbols
            rows, expected = [], None
            for offset in range(0, 20000, self.batch_size):
                raw = self.client.request(
                    dict(
                        Action=10006,
                        markettype="JHSASH",
                        routemarkets="0,1,103",
                        props="0|1|2",
                        sort=0,
                        direction=0,
                        start=offset,
                        count=self.batch_size,
                        outtype=1,
                    )
                )
                try:
                    total, start = int(raw["max"]), int(raw["start"])
                except (KeyError, ValueError, TypeError):
                    raise DataError("Invalid universe pagination metadata") from None
                if (
                    not 0 < total <= 20000
                    or start != offset
                    or (expected is not None and expected != total)
                ):
                    raise DataError("Universe changed during enumeration")
                expected = total
                page = identities(raw)
                if len(page) != min(self.batch_size, total - offset):
                    raise DataError("Incomplete universe page")
                rows.extend(page)
                if len(rows) >= total:
                    break
            if (
                len(rows) != expected
                or len(set(rows)) != expected
                or [s[:6] for s in rows] != sorted(s[:6] for s in rows)
            ):
                raise DataError("Universe has missing, duplicate or out-of-order securities")
            self._symbols, self._day = tuple(rows), today
            return self._symbols
