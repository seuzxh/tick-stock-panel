"""TSP v1 adapter for GXQuotes' HTTP gateway. Raw prices only."""

from __future__ import annotations

import logging
import os
from datetime import date, datetime, time, timedelta
from types import SimpleNamespace

import polars as pl

from app.data_providers.base import ProviderRequestError

from .client import Client, GatewayError
from .normalize import (
    SHANGHAI,
    DataError,
    bar_records,
    bars,
    depth_books,
    empty_bars,
    identities,
    quotes,
    split_symbol,
    trade_detail_records,
    wall_time,
)

FREQUENCIES = {
    "1m": ("501", "Min1KLine", 1),
    "5m": ("502", "Min5KLine", 5),
    "15m": ("565", "Min15KLine", 15),
    "30m": ("566", "Min30KLine", 30),
    "60m": ("567", "Min60KLine", 60),
}
DATASETS = (
    "instruments",
    "daily",
    "minute",
    "realtime",
    "full_minute",
    "depth5",
    "trade_detail",
)
logger = logging.getLogger(__name__)


def trading_date():
    return datetime.now(SHANGHAI).date()


def trade_detail_session_date(day=None):
    """Expected current exchange session; weekends retain Friday's close."""
    day = day or trading_date()
    return day - timedelta(days=day.weekday() - 4) if day.weekday() >= 5 else day


def availability():
    return (
        (True, "")
        if os.environ.get("KLINE_API_BASE_URL")
        else (False, "Configure KLINE_API_BASE_URL in the backend environment")
    )


def boundary(value, *, end=False):
    if value is None:
        value = datetime.now(SHANGHAI).replace(tzinfo=None)
    if isinstance(value, datetime):
        return (
            value.astimezone(SHANGHAI).replace(tzinfo=None) if value.tzinfo else value
        )
    if isinstance(value, date):
        return datetime.combine(value, time.max if end else time.min)
    raise DataError("Expected date or datetime boundary")


def parameters(sym, kind):
    code, market = split_symbol(sym)
    return dict(
        Action=10002,
        code=code,
        market=market,
        klinetype=kind,
        cqtype=0,
        props="0|1|2|3|4|191|190|519|1500",
        outtype=1,
        rights=0,
    )


class Provider:
    name = "gxquotes"
    complete_instrument_types = ("stock", "etf", "index")
    reports_index_daily_rejections = True

    def __init__(self, *, client=None, batch_size=100, strict_daily=False):
        from .universe import Universe

        if not 1 <= batch_size <= 100:
            raise DataError("Batch size must be between 1 and 100")
        self.batch_size = batch_size
        self.strict_daily = strict_daily
        self.config = SimpleNamespace(datasets={key: {} for key in DATASETS})
        self._client = client or Client(os.environ.get("KLINE_API_BASE_URL", ""))
        self._universe = Universe(self._client, batch_size=batch_size)
        self._catalogs = {
            "stock": self._universe,
            "etf": Universe(self._client, batch_size=batch_size, asset_type="etf"),
            "index": Universe(self._client, batch_size=batch_size, asset_type="index"),
        }

    def close(self):
        self._client.close()

    def get_instruments(self, asset_type="stock"):
        catalog = self._catalogs.get(asset_type)
        if catalog is None:
            raise ProviderRequestError(
                f"GXQuotes instrument catalog does not support {asset_type} yet"
            )
        try:
            return [dict(item) for item in catalog.instruments()]
        except (GatewayError, DataError) as exc:
            raise ProviderRequestError(str(exc)) from None

    def get_board_catalog(self, category):
        from .boards import fetch_catalog

        try:
            return fetch_catalog(self._client, category, batch_size=self.batch_size)
        except (GatewayError, DataError) as exc:
            raise ProviderRequestError(str(exc)) from None

    def get_board_members(self, category, code):
        from .boards import CATEGORIES, fetch_members

        try:
            # Action 10005 receives only the board code and cannot prove its
            # category.  Resolve the provider-scoped identity first so callers
            # cannot relabel an industry snapshot as concept/style/region.
            matches = [
                catalog_category
                for catalog_category in CATEGORIES
                if any(
                    str(item.get("code")) == str(code)
                    for item in self.get_board_catalog(catalog_category)
                )
            ]
            if category not in matches:
                raise DataError("Board code is absent from the requested category catalog")
            if matches != [category]:
                raise DataError("Board code is ambiguous across multiple category catalogs")
            return fetch_members(
                self._client, category, code, batch_size=self.batch_size
            )
        except (GatewayError, DataError) as exc:
            raise ProviderRequestError(str(exc)) from None

    def get_stock_boards(self, symbols):
        from .boards import CATEGORIES, fetch_stock_boards

        try:
            catalogs = {
                category: self.get_board_catalog(category)
                for category in CATEGORIES
            }
            return fetch_stock_boards(self._client, self._batches(symbols), catalogs)
        except (GatewayError, DataError) as exc:
            raise ProviderRequestError(str(exc)) from None

    def _page(self, sym, params, key, *, minute=False, on_invalid_envelope=None):
        data = self._client.request(params)
        if identities(data) != [sym]:
            raise DataError("Unexpected security symbol in response")
        chunks = data.get(key)
        if not isinstance(chunks, list) or len(chunks) != 1:
            raise DataError("Missing K-line response column")
        return bars(chunks[0], sym, minute=minute,
                    on_invalid_envelope=on_invalid_envelope), data

    def iter_daily(
        self, symbols, start_time, end_time, asset_type="stock", on_chunk_done=None,
        on_rejected=None,
    ):
        try:
            catalog = self._catalogs.get(asset_type)
            if catalog is None:
                raise DataError(f"Unsupported daily asset catalog: {asset_type}")
            known_symbols = set(catalog.symbols())
            unknown = sorted(set(symbols) - known_symbols)
            if unknown:
                raise DataError(
                    f"Securities are outside the requested {asset_type} asset catalog"
                )
            end = boundary(end_time, end=True).date()
            start = boundary(start_time).date() if start_time is not None else end
            if start > end:
                raise DataError("Reversed date range")
            def reject_index_bar(row):
                logger.warning(
                    "GXQuotes index daily rejected invalid OHLC: "
                    "symbol=%s date=%s open=%s high=%s low=%s close=%s",
                    row["symbol"], row["date"], row["open"], row["high"],
                    row["low"], row["close"],
                )
                if on_rejected is not None:
                    on_rejected(row)

            # Strict research ingestion must still reject every malformed bar.
            on_invalid = reject_index_bar if asset_type == "index" and not self.strict_daily else None
            for i, sym in enumerate(symbols):
                if start_time is None:
                    frame, _ = self._page(
                        sym, {**parameters(sym, "500"), "500.count": -1500}, "DayKLine",
                        on_invalid_envelope=on_invalid,
                    )
                    frame = frame.filter(pl.col("date") <= end)
                    if not frame.is_empty():
                        yield frame
                    if on_chunk_done:
                        on_chunk_done(i + 1, len(symbols))
                    continue
                day = start
                while day <= end:
                    stop = min(day + timedelta(days=364), end)
                    params = {
                        **parameters(sym, "500"),
                        "begindate": day.strftime("%Y%m%d"),
                        "enddate": stop.strftime("%Y%m%d"),
                    }
                    frame, raw = self._page(
                        sym, params, "DayKLine", on_invalid_envelope=on_invalid,
                    )
                    if frame.height > 365:
                        raise DataError("Unexpected daily window size")
                    # Research must reject rows that display-oriented deduplication or
                    # window clipping would otherwise hide from the observation.
                    frame = frame.filter(pl.col("date").is_between(day, stop))
                    if self.strict_daily and frame.height != len(raw["DayKLine"][0]):
                        raise DataError("Duplicate or out-of-scope daily observations")
                    if not frame.is_empty():
                        yield frame
                    day = stop + timedelta(days=1)
                if on_chunk_done:
                    on_chunk_done(i + 1, len(symbols))
        except (GatewayError, DataError) as exc:
            raise ProviderRequestError(str(exc)) from None

    def get_daily(
        self, symbols, start_time, end_time, asset_type="stock", on_chunk_done=None,
        on_rejected=None,
    ):
        frames = list(
            self.iter_daily(symbols, start_time, end_time, asset_type,
                            on_chunk_done, on_rejected)
        )
        return pl.concat(frames).sort(["symbol", "date"]) if frames else empty_bars()

    def iter_minute(
        self,
        symbols,
        start_time,
        end_time,
        asset_type="stock",
        freq="1m",
        on_chunk_done=None,
    ):
        try:
            if freq not in FREQUENCIES:
                raise DataError("Unsupported minute frequency")
            end = boundary(end_time, end=True)
            start = boundary(start_time) if start_time is not None else datetime.min
            if start > end:
                raise DataError("Reversed datetime range")
            kind, key, minutes = FREQUENCIES[freq]
            for i, sym in enumerate(symbols):
                # The gateway can return an old 60-minute segment for legal
                # large windows (for example -1500). A 1000-row first page
                # stays on the latest segment and the locator is then the
                # authoritative way to walk backwards for every frequency.
                params = {**parameters(sym, kind), f"{kind}.count": -1000}
                previous = None
                locators = set()
                covered = False
                opening = datetime.combine(start.date(), time(9, 30)) + timedelta(
                    minutes=minutes
                )
                target = max(start, opening)
                for _ in range(256):
                    frame, raw = self._page(sym, params, key, minute=True)
                    if frame.is_empty():
                        break
                    listing = raw.get("ListDate")
                    if isinstance(listing, list) and len(listing) == 1 and listing[0]:
                        try:
                            inception = datetime.strptime(
                                str(listing[0]), "%Y%m%d"
                            ).date()
                        except ValueError:
                            raise DataError("Invalid listing date") from None
                        first_bar = datetime.combine(
                            inception, time(9, 30)
                        ) + timedelta(minutes=minutes)
                        target = max(target, first_bar)
                    earliest = frame["datetime"].min()
                    if previous is not None and earliest >= previous:
                        raise DataError("Minute pagination made no progress")
                    selected = frame.filter(pl.col("datetime").is_between(start, end))
                    if previous is not None:
                        selected = selected.filter(pl.col("datetime") < previous)
                    if not selected.is_empty():
                        yield selected
                    if earliest <= target or (start_time is None and earliest <= end):
                        if start_time is not None and selected.is_empty() and previous is None:
                            raise DataError(
                                "Minute page is entirely before the requested range"
                            )
                        covered = True
                        break
                    previous = earliest
                    locator = raw.get(f"{kind}.locator")
                    if (
                        not isinstance(locator, list)
                        or len(locator) != 1
                        or not isinstance(locator[0], list)
                        or not locator[0]
                    ):
                        break
                    token = locator[0][0]
                    if not isinstance(token, str) or not token or token in locators:
                        raise DataError("Repeated or invalid minute locator")
                    locators.add(token)
                    params[f"{kind}.locator"] = token
                    if on_chunk_done:
                        on_chunk_done(i, len(symbols))
                else:
                    raise DataError("Minute pagination page limit reached")
                if not covered:
                    raise DataError("Requested minute history coverage not reached")
                if on_chunk_done:
                    on_chunk_done(i + 1, len(symbols))
        except (GatewayError, DataError) as exc:
            raise ProviderRequestError(str(exc)) from None

    def get_minute(
        self,
        symbols,
        start_time,
        end_time,
        asset_type="stock",
        on_chunk_done=None,
        freq="1m",
    ):
        frames = list(
            self.iter_minute(
                symbols, start_time, end_time, asset_type, freq, on_chunk_done
            )
        )
        return (
            pl.concat(frames).sort(["symbol", "datetime"])
            if frames
            else empty_bars(True)
        )

    def _batches(self, symbols):
        symbols = list(dict.fromkeys(symbols))
        for offset in range(0, len(symbols), self.batch_size):
            batch = symbols[offset : offset + self.batch_size]
            keys = [split_symbol(sym) for sym in batch]
            yield (
                batch,
                dict(
                    Action=10000,
                    codes=",".join(f"{code}|{market}" for code, market in keys),
                    routemarkets=",".join(str(m) for m in sorted({m for _, m in keys})),
                    count=len(batch),
                    outtype=1,
                ),
            )

    def _snapshots(self, symbols):
        result = []
        for batch, params in self._batches(symbols):
            raw = self._client.request(
                {**params, "props": "0|1|2|4|5|6|7|10|12|13|30|33|34|514|551|510|595"}
            )
            rows = quotes(raw)
            if {row["symbol"] for row in rows} != set(batch):
                raise DataError("Incomplete snapshot security set")
            if any(row["timestamp"] is None for row in rows):
                raise DataError(
                    "Missing exchange quote time; refusing an untimed current candle"
                )
            result.extend(rows)
        return result

    def get_realtime(self):
        try:
            return self._snapshots(self._universe.symbols())
        except (GatewayError, DataError) as exc:
            # Raising skips the service's partial-symbol supplement on an empty full round.
            raise ProviderRequestError(str(exc)) from None

    def get_realtime_symbols(self, symbols, *, asset_type="stock"):
        try:
            return self._snapshots(symbols)
        except (GatewayError, DataError):
            logger.warning("GXQuotes supplement failed; retain previous quotes")
            return None

    def get_realtime_indices(self, symbols):
        return self.get_realtime_symbols(symbols, asset_type="index")

    def get_depth_batch(self, symbols):
        try:
            result = {}
            for batch, params in self._batches(symbols):
                raw = self._client.request({**params, "props": "0|1|2|24|595"})
                books = depth_books(raw)
                if set(books) != set(batch):
                    raise DataError("Incomplete depth security set")
                result.update(books)
            return result
        except (GatewayError, DataError) as exc:
            raise ProviderRequestError(str(exc)) from None

    def get_trade_details(self, symbol, count=100):
        if (
            isinstance(count, bool)
            or not isinstance(count, int)
            or not 1 <= count <= 1500
        ):
            raise ProviderRequestError("Trade-detail count must be between 1 and 1500")
        try:
            code, market = split_symbol(symbol)
            raw = self._client.request(
                {
                    "Action": 10003,
                    "code": code,
                    "market": market,
                    "detailtypes": "504",
                    "504.count": -count,
                    "props": "0|1|2|25|595",
                    "outtype": 1,
                }
            )
            return trade_detail_records(raw, symbol, trade_detail_session_date())
        except (GatewayError, DataError) as exc:
            raise ProviderRequestError(str(exc)) from None

    def get_intraday_batch(self, symbols, count=300, asset_type="stock"):
        if not 1 <= count <= 1500:
            raise ProviderRequestError("Minute count must be between 1 and 1500")
        try:
            frames = []
            today = trading_date()
            for batch, params in self._batches(symbols):
                raw = self._client.request(
                    {
                        **params,
                        "props": "0|1|2|12|30|34|595|501",
                        "cqtype": 0,
                        "501.count": -count,
                    }
                )
                returned = identities(raw)
                series = raw.get("Min1KLine")
                if (
                    set(returned) != set(batch)
                    or not isinstance(series, list)
                    or len(series) != len(returned)
                ):
                    raise DataError("Incomplete batch minute security set")
                records = []
                for index, (sym, items) in enumerate(
                    zip(returned, series, strict=True)
                ):
                    current = [
                        row
                        for row in bar_records(items, sym, minute=True)
                        if row["datetime"].date() == today
                    ]
                    if not current:

                        def cell(key, data=raw, position=index, securities=returned):
                            values = data.get(key)
                            return (
                                values[position]
                                if isinstance(values, list)
                                and len(values) == len(securities)
                                else None
                            )

                        volume, phase, suspension = (
                            cell("Volume"),
                            cell("NowTrdPhase"),
                            cell("SuspFlag"),
                        )
                        stamp = cell("HQDateTime")
                        historical = bool(stamp) and wall_time(stamp).date() < today
                        halted = phase == 4 or suspension in (2, 3, 4, 98, 99)
                        no_trades = volume == 0 or (
                            volume == -999999 and phase in (0, 1, 2, 9)
                        )
                        if not (halted or historical or no_trades):
                            raise DataError(
                                "Missing current minute data for active or unverified security"
                            )
                    records.extend(current)
                if records:
                    frames.append(
                        pl.DataFrame(records, schema=empty_bars(True).schema).unique(
                            subset=["symbol", "datetime"], keep="last"
                        )
                    )
            return (
                pl.concat(frames).sort(["symbol", "datetime"])
                if frames
                else empty_bars(True)
            )
        except (GatewayError, DataError) as exc:
            raise ProviderRequestError(str(exc)) from None

    def get_intraday_latest(self, symbols=None, count=3):
        try:
            selected = self._universe.symbols() if symbols is None else symbols
            return self.get_intraday_batch(selected, count=count)
        except (GatewayError, DataError) as exc:
            raise ProviderRequestError(str(exc)) from None

    def test_dataset(self, dataset, symbols):
        symbols = list(symbols or ["600519.SH"])[:3]
        today = datetime.now(SHANGHAI).date()
        try:
            if dataset == "instruments":
                frame = pl.DataFrame(self.get_instruments("stock"))
            elif dataset == "realtime":
                frame = pl.DataFrame(self._snapshots(symbols))
            elif dataset == "full_minute":
                frame = self.get_intraday_batch(symbols, count=3)
            elif dataset == "daily":
                frames = []
                remaining = set(symbols)
                for asset_type, catalog in self._catalogs.items():
                    known = set(catalog.symbols())
                    selected = [symbol for symbol in symbols if symbol in known]
                    if not selected:
                        continue
                    frames.append(
                        self.get_daily(
                            selected,
                            today - timedelta(days=7),
                            today,
                            asset_type=asset_type,
                        )
                    )
                    remaining.difference_update(selected)
                if remaining:
                    raise DataError("Sample contains securities outside all asset catalogs")
                frame = (
                    pl.concat(frames, how="diagonal_relaxed")
                    if frames
                    else empty_bars(minute=False)
                )
            elif dataset == "minute":
                frames = [
                    self._page(
                        sym,
                        {**parameters(sym, "501"), "501.count": -3},
                        "Min1KLine",
                        minute=True,
                    )[0]
                    for sym in symbols
                ]
                frame = pl.concat(frames)
            elif dataset == "depth5":
                rows = [
                    {"symbol": symbol, **book}
                    for symbol, book in self.get_depth_batch(symbols).items()
                ]
                frame = pl.DataFrame(rows)
            elif dataset == "trade_detail":
                frame = pl.DataFrame(self.get_trade_details(symbols[0], count=3))
            else:
                raise DataError("Dataset not supported")
            return dict(
                provider=self.name,
                dataset=dataset,
                rows=frame.height,
                columns=frame.columns,
                preview=[
                    {
                        k: v.isoformat() if isinstance(v, (datetime, date)) else v
                        for k, v in r.items()
                    }
                    for r in frame.head(3).to_dicts()
                ],
            )
        except (GatewayError, DataError, ProviderRequestError) as exc:
            return dict(
                provider=self.name,
                dataset=dataset,
                rows=0,
                columns=[],
                preview=[],
                error=str(exc),
            )
