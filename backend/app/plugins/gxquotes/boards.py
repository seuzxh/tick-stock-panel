"""GXQuotes board catalogs with provider-native market-44 identities."""

from __future__ import annotations

import math

from .normalize import DataError, identities, symbol

CATEGORIES = {
    "industry": "0",
    "concept": "1",
    "region": "2",
    "style": "3",
}


def _pagination_int(value, field: str) -> int:
    """Parse gateway pagination metadata without lossy bool/float coercion."""
    if isinstance(value, bool):
        raise DataError(f"Invalid {field} pagination metadata")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdecimal():
        return int(value)
    raise DataError(f"Invalid {field} pagination metadata")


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
            total = _pagination_int(raw["max"], "catalog total")
            start = _pagination_int(raw["start"], "catalog start")
        except (KeyError, TypeError, ValueError):
            raise DataError("Invalid board pagination metadata") from None
        if (
            not 0 <= total <= 20000
            or (total == 0 and category != "style")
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


def fetch_members(client, category: str, code: str, *, batch_size: int = 100) -> list[dict]:
    if category not in CATEGORIES:
        raise DataError(f"Unsupported board category: {category}")
    code = str(code)
    if len(code) != 6 or not code.isdigit():
        raise DataError("Invalid board code")
    rows: list[dict] = []
    expected = None
    for offset in range(0, 20000, batch_size):
        raw = client.request(
            {
                "Action": 10005,
                "block": code,
                "block.type": 1,
                "block.include": 0,
                "routemarkets": "0,1,103",
                "props": "0|1|2",
                "sort": 0,
                "direction": 0,
                "start": offset,
                "count": batch_size,
                "outtype": 1,
            }
        )
        try:
            total = _pagination_int(raw["max"], "board-member total")
            start = _pagination_int(raw["start"], "board-member start")
        except (KeyError, TypeError, ValueError):
            raise DataError("Invalid board-member pagination metadata") from None
        if (
            not 0 <= total <= 20000
            or start != offset
            or (expected is not None and total != expected)
        ):
            raise DataError("Board members changed during pagination")
        expected = total
        page = identities(raw)
        names = raw.get("StockName")
        if (
            len(page) != min(batch_size, total - offset)
            or not isinstance(names, list)
            or len(names) != len(page)
            or any(not isinstance(name, str) or not name.strip() for name in names)
        ):
            raise DataError("Incomplete board-member page")
        for member_symbol, name in zip(page, names, strict=True):
            member_code, exchange = member_symbol.split(".", 1)
            rows.append(
                {
                    "board_id": f"gxquotes:{category}:{code}",
                    "provider": "gxquotes",
                    "category": category,
                    "board_code": code,
                    "symbol": member_symbol,
                    "name": name.strip(),
                    "code": member_code,
                    "exchange": exchange,
                }
            )
        if len(rows) >= total:
            break
    if (
        len(rows) != expected
        or len({row["symbol"] for row in rows}) != len(rows)
        or [row["code"] for row in rows] != sorted(row["code"] for row in rows)
    ):
        raise DataError("Board members have missing, duplicate or out-of-order rows")
    return rows


def _links(value) -> list[tuple[str, str]]:
    if value in (None, {}, []):
        return []
    if not isinstance(value, dict):
        raise DataError("Invalid stock-board relationship")
    codes = value.get("StockCode")
    markets = value.get("MarketSN")
    names = value.get("StockName")
    if (
        not isinstance(codes, list)
        or not isinstance(markets, list)
        or not isinstance(names, list)
        or not len(codes) == len(markets) == len(names)
    ):
        raise DataError("Invalid stock-board relationship")
    rows = []
    for code, market, name in zip(codes, markets, names, strict=True):
        code = str(code)
        if (
            len(code) != 6
            or not code.isdigit()
            or market != 44
            or not isinstance(name, str)
            or not name.strip()
        ):
            raise DataError("Invalid stock-board relationship")
        rows.append((code, name.strip()))
    return rows


def fetch_stock_boards(client, batches, catalogs: dict[str, list[dict]]) -> list[dict]:
    directory: dict[str, tuple[str, str]] = {}
    for category, items in catalogs.items():
        if category not in CATEGORIES:
            raise DataError(f"Unsupported board category: {category}")
        for item in items:
            code = str(item.get("code", ""))
            name = str(item.get("name", "")).strip()
            if not code or not name or code in directory:
                raise DataError("Board catalogs have duplicate or invalid codes")
            directory[code] = (category, name)

    merged: dict[tuple[str, str], dict] = {}
    properties = {900: "CoIndBlkIdx", 901: "CoBlkIdx", 923: "RegionBlkIdx"}
    for requested, params in batches:
        raw = client.request(
            {
                **params,
                "props": "0|1|2|900|901|923",
                "900.props": "0|1|2",
                "901.props": "0|1|2",
                "923.props": "0|1|2",
            }
        )
        returned = identities(raw)
        names = raw.get("StockName")
        if returned != requested or not isinstance(names, list) or len(names) != len(returned):
            raise DataError("Incomplete stock-board security set")
        for prop, key in properties.items():
            values = raw.get(key)
            if not isinstance(values, list) or len(values) != len(returned):
                raise DataError("Missing stock-board relationship column")
            for stock_symbol, stock_name, value in zip(
                returned, names, values, strict=True
            ):
                if not isinstance(stock_name, str) or not stock_name.strip():
                    raise DataError("Invalid stock-board security name")
                for board_code, board_name in _links(value):
                    board = directory.get(board_code)
                    if board is None or board[1] != board_name:
                        raise DataError("Stock-board relationship is absent from catalogs")
                    category, canonical_name = board
                    item = merged.setdefault(
                        (stock_symbol, board_code),
                        {
                            "symbol": stock_symbol,
                            "stock_name": stock_name.strip(),
                            "board_id": f"gxquotes:{category}:{board_code}",
                            "category": category,
                            "code": board_code,
                            "name": canonical_name,
                            "source_props": set(),
                        },
                    )
                    item["source_props"].add(prop)
    rows = []
    for item in merged.values():
        rows.append({**item, "source_props": sorted(item["source_props"])})
    return sorted(rows, key=lambda item: (item["symbol"], item["category"], item["code"]))
