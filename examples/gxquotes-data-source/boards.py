"""GXQuotes board catalogs with provider-native market-44 identities."""

from __future__ import annotations

import math

from .normalize import DataError, symbol

CATEGORIES = {
    "industry": "0",
    "concept": "1",
    "region": "2",
    "style": "3",
}


def _leader(value) -> tuple[str | None, str | None]:
    if value in (None, {}, []):
        return None, None
    if not isinstance(value, dict):
        raise DataError("Invalid board leader structure")
    codes = value.get("StockCode")
    markets = value.get("MarketSN")
    names = value.get("StockName")
    if (
        not isinstance(codes, list)
        or not isinstance(markets, list)
        or not isinstance(names, list)
        or not len(codes) == len(markets) == len(names) == 1
        or not isinstance(names[0], str)
        or not names[0].strip()
    ):
        raise DataError("Invalid board leader structure")
    return symbol(str(codes[0]), markets[0]), names[0].strip()


def fetch_catalog(client, category: str, *, batch_size: int = 100) -> list[dict]:
    subtype = CATEGORIES.get(category)
    if subtype is None:
        raise DataError(f"Unsupported board category: {category}")
    rows: list[dict] = []
    expected = None
    for offset in range(0, 20000, batch_size):
        raw = client.request(
            {
                "Action": 10007,
                "market": 44,
                "subtype": subtype,
                "routemarkets": "44",
                "props": "0|1|2|514|906",
                "906.props": "0|1|2",
                "sort": 0,
                "direction": 0,
                "start": offset,
                "count": batch_size,
                "outtype": 1,
            }
        )
        try:
            total, start = int(raw["max"]), int(raw["start"])
        except (KeyError, TypeError, ValueError):
            raise DataError("Invalid board pagination metadata") from None
        if (
            not 0 < total <= 20000
            or start != offset
            or (expected is not None and expected != total)
        ):
            raise DataError("Board catalog changed during pagination")
        expected = total
        codes = raw.get("StockCode")
        markets = raw.get("MarketSN")
        names = raw.get("StockName")
        changes = raw.get("PxChgPct")
        leaders = raw.get("CoLeadStock")
        expected_page = min(batch_size, total - offset)
        if (
            not all(isinstance(values, list) for values in (codes, markets, names, changes, leaders))
            or not len(codes) == len(markets) == len(names) == len(changes) == len(leaders) == expected_page
        ):
            raise DataError("Incomplete board catalog page")
        for code, market, name, change, leader in zip(
            codes, markets, names, changes, leaders, strict=True
        ):
            code = str(code)
            if (
                len(code) != 6
                or not code.isdigit()
                or market != 44
                or not isinstance(name, str)
                or not name.strip()
                or isinstance(change, bool)
                or not isinstance(change, (int, float))
                or not math.isfinite(change)
            ):
                raise DataError("Invalid board catalog row")
            leader_symbol, leader_name = _leader(leader)
            rows.append(
                {
                    "board_id": f"gxquotes:{category}:{code}",
                    "provider": "gxquotes",
                    "category": category,
                    "code": code,
                    "market": 44,
                    "name": name.strip(),
                    "change_pct": change / 100_000,
                    "leader_symbol": leader_symbol,
                    "leader_name": leader_name,
                }
            )
        if len(rows) >= total:
            break
    if (
        len(rows) != expected
        or len({row["board_id"] for row in rows}) != len(rows)
        or [row["code"] for row in rows] != sorted(row["code"] for row in rows)
    ):
        raise DataError("Board catalog has missing, duplicate or out-of-order rows")
    return rows
