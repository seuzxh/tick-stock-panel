"""Stable code-ordered instrument catalogs, refreshed atomically each Beijing day."""

from __future__ import annotations

import threading
from datetime import datetime

from .normalize import SHANGHAI, DataError, identities

CATALOGS = {
    "stock": ("JHSASH", "0,1,103"),
    "etf": ("HSEFUND", "0,1"),
}


class Universe:
    def __init__(self, client, *, batch_size=100, asset_type="stock"):
        if asset_type not in CATALOGS:
            raise DataError(f"Unsupported instrument catalog: {asset_type}")
        self.client, self.batch_size = client, batch_size
        self.asset_type = asset_type
        self._lock = threading.Lock()
        self._day = None
        self._symbols = ()
        self._instruments = ()

    def _refresh(self) -> None:
        today = datetime.now(SHANGHAI).date()
        if self._day == today and self._instruments:
            return
        rows, expected = [], None
        instruments = []
        market_type, route_markets = CATALOGS[self.asset_type]
        for offset in range(0, 20000, self.batch_size):
            raw = self.client.request(
                dict(
                    Action=10006,
                    markettype=market_type,
                    routemarkets=route_markets,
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
            names = raw.get("StockName")
            if (
                len(page) != min(self.batch_size, total - offset)
                or not isinstance(names, list)
                or len(names) != len(page)
                or any(not isinstance(name, str) or not name.strip() for name in names)
            ):
                raise DataError("Incomplete universe page")
            rows.extend(page)
            for sym, name in zip(page, names, strict=True):
                code, exchange = sym.split(".", 1)
                instruments.append(
                    {
                        "symbol": sym,
                        "name": name.strip(),
                        "code": code,
                        "exchange": exchange,
                        "asset_type": self.asset_type,
                        "type": self.asset_type,
                        "region": "CN",
                        "ext": {},
                    }
                )
            if len(rows) >= total:
                break
        if (
            len(rows) != expected
            or len(set(rows)) != expected
            or [s[:6] for s in rows] != sorted(s[:6] for s in rows)
        ):
            raise DataError("Universe has missing, duplicate or out-of-order securities")
        self._symbols = tuple(rows)
        self._instruments = tuple(instruments)
        self._day = today

    def symbols(self) -> tuple[str, ...]:
        with self._lock:
            self._refresh()
            return self._symbols

    def instruments(self) -> tuple[dict, ...]:
        with self._lock:
            self._refresh()
            return self._instruments
