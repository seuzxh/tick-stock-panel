"""GXQuotes contracts: synthetic HTTP responses exercise the real adapter."""

from __future__ import annotations

import importlib
import sys
import types
from datetime import datetime
from pathlib import Path

import httpx
import pytest

REPO = Path(__file__).resolve().parents[2]
ROOT = REPO / "backend/app/plugins/gxquotes"


@pytest.fixture
def gx():
    name = "gxquotes_test_plugin"
    package = types.ModuleType(name)
    package.__path__ = [str(ROOT)]
    sys.modules[name] = package
    return types.SimpleNamespace(
        **{
            part: importlib.import_module(f"{name}.{part}")
            for part in ("normalize", "client", "provider")
        }
    )


def bar(stamp=20261130093100, close=10_500_000):
    return dict(
        Time=stamp,
        OpenPrice=10_000_000,
        HighPrice=11_000_000,
        LowPrice=9_000_000,
        ClosePrice=close,
        PeriodVolume=10000,
        PeriodTurnover=1_050_000_000,
    )


def response(rows=None, *, key="Min1KLine", locator=None, code="600519", market=1):
    data = {key: [rows if rows is not None else [bar()]], "StockCode": [code], "MarketSN": [market]}
    if locator is not None:
        locator_kinds = {
            "DayKLine": "500",
            "Min1KLine": "501",
            "Min5KLine": "502",
            "Min15KLine": "565",
            "Min30KLine": "566",
            "Min60KLine": "567",
        }
        data[f"{locator_kinds[key]}.locator"] = [[locator, "end"]]
    return data


def allow_daily_symbols(provider, *symbols, asset_type="stock"):
    provider._catalogs[asset_type] = types.SimpleNamespace(symbols=lambda: tuple(symbols))


def quote(codes=("600519",), markets=(1,)):
    n = len(codes)
    return dict(
        StockCode=list(codes),
        MarketSN=list(markets),
        StockName=["sample"] * n,
        QuoteLast=[10_500_000] * n,
        PreClose=[10_000_000] * n,
        Open=[10_000_000] * n,
        High=[11_000_000] * n,
        Low=[9_000_000] * n,
        Volume=[10000] * n,
        Turnover=[1_050_000_000] * n,
        PxChgPct=[5000] * n,
        TurnoverRate=[3660] * n,
        HQDateTime=[20261130093100] * n,
        TimeStamp=[1796013864] * n,
    )


def gear10(levels=10):
    return [
        {
            "BuyPrice": 1_465_500_000 - index * 10_000,
            "BuyVolume": 2551 if index == 0 else (index + 1) * 100,
            "SellPrice": 1_465_810_000 + index * 10_000,
            "SellVolume": (index + 1) * 100,
        }
        for index in range(levels)
    ]


def trade_details():
    return {
        "StockCode": ["600519"],
        "MarketSN": [1],
        "StockName": ["贵州茅台"],
        "MarketDate": [20261130],
        "HQDateTime": [20261130153059],
        "504.index_start": "4395",
        "504.maxcount": "4400",
        "DetailsOp": [
            [
                {
                    "TimeH": 14,
                    "TimeM": 56,
                    "TimeS": 50,
                    "Price": 1_465_010_000,
                    "Volume": 700,
                    "Sign": 2,
                    "TotalVolume": 4_479_557,
                    "NumTrades": 7,
                },
                {
                    "TimeH": 15,
                    "TimeM": 0,
                    "TimeS": 0,
                    "Price": 1_465_500_000,
                    "Volume": 292_349,
                    "Sign": 1,
                    "TotalVolume": 4_775_406,
                    "NumTrades": 516,
                },
            ]
        ],
    }


def make_client(gx, handler, **kwargs):
    return gx.client.Client(
        "http://gateway.invalid",
        transport=httpx.MockTransport(handler),
        interval=0,
        retries=0,
        **kwargs,
    )


def test_market_units_and_exchange_time(gx):
    norm = gx.normalize
    assert norm.split_symbol("000001.SZ") == ("000001", 0)
    assert norm.split_symbol("000001.SH") == ("000001", 1)
    assert norm.symbol("920001", 103) == "920001.BJ"
    row = norm.quotes(quote())[0]
    assert row["last_price"] == 10.5
    assert row["volume"] == 100
    assert row["amount"] == 105000
    assert row["change_pct"] == 0.05
    assert row["turnover_rate"] == 0.0366
    assert row["timestamp"] == 1796002260000  # 2026-11-30 09:31 Asia/Shanghai
    data = quote()
    del data["HQDateTime"]
    assert norm.quotes(data)[0]["timestamp"] is None  # TimeStamp is not exchange time


@pytest.mark.parametrize("change", ["missing_price", "short_array", "unknown_market", "nan_price"])
def test_malformed_quotes_are_not_partial_success(gx, change):
    data = quote()
    if change == "missing_price":
        del data["QuoteLast"]
    elif change == "short_array":
        data["Volume"] = []
    elif change == "unknown_market":
        data["MarketSN"] = [999]
    else:
        data["QuoteLast"] = [float("nan")]
    with pytest.raises(gx.normalize.DataError):
        gx.normalize.quotes(data)


def test_bar_raw_units_and_no_zero_fabrication(gx):
    frame = gx.normalize.bars([bar()], "600519.SH", minute=True)
    assert frame.row(0, named=True) == dict(
        symbol="600519.SH",
        datetime=datetime(2026, 11, 30, 9, 31),
        open=10.0,
        high=11.0,
        low=9.0,
        close=10.5,
        volume=100.0,
        amount=105000.0,
    )
    bad = bar()
    del bad["OpenPrice"]
    with pytest.raises(gx.normalize.DataError):
        gx.normalize.bars([bad], "600519.SH", minute=True)


def test_bar_rejects_ohlc_outside_high_low_envelope(gx):
    bad = bar(close=95_000_000)
    with pytest.raises(gx.normalize.DataError, match=r"OHLC|high|low|高|低"):
        gx.normalize.bars([bad], "600519.SH", minute=True)


def test_index_daily_skips_only_invalid_envelope_row(gx, caplog):
    bad = bar(stamp=20251211000000)
    bad.update(OpenPrice=302450000, HighPrice=302450000,
               LowPrice=302440000, ClosePrice=302430000)
    good = bar(stamp=20251212000000)

    def handler(_request):
        return httpx.Response(200, json=response(
            [bad, good], key="DayKLine", code="000013", market=1,
        ))

    with make_client(gx, handler) as client:
        provider = gx.provider.Provider(client=client)
        allow_daily_symbols(provider, "000013.SH", asset_type="index")
        rejected = []
        frame = provider.get_daily(
            ["000013.SH"], datetime(2025, 12, 11),
            datetime(2025, 12, 12), asset_type="index",
            on_rejected=rejected.append,
        )

    assert frame.height == 1
    assert frame["date"].to_list()[0].isoformat() == "2025-12-12"
    assert "000013.SH" in caplog.text
    assert "2025-12-11" in caplog.text
    assert "302.43" in caplog.text
    assert len(rejected) == 1
    assert rejected[0]["symbol"] == "000013.SH"


@pytest.mark.parametrize("asset_type", ["stock", "etf"])
def test_non_index_daily_still_rejects_invalid_envelope(gx, asset_type):
    symbol = "600519.SH" if asset_type == "stock" else "510300.SH"
    code = symbol[:6]
    bad = bar(stamp=20251211000000, close=12_000_000)

    with make_client(gx, lambda _request: httpx.Response(
        200, json=response([bad], key="DayKLine", code=code, market=1),
    )) as client:
        provider = gx.provider.Provider(client=client)
        allow_daily_symbols(provider, symbol, asset_type=asset_type)
        with pytest.raises(gx.provider.ProviderRequestError, match="K-line OHLC falls outside"):
            provider.get_daily(
                [symbol], datetime(2025, 12, 11), datetime(2025, 12, 11),
                asset_type=asset_type,
            )


@pytest.mark.parametrize("change", ["missing_volume", "inverted_range"])
def test_index_daily_other_malformed_rows_still_fail(gx, change):
    bad = bar(stamp=20251211000000)
    if change == "missing_volume":
        bad.update(LowPrice=10_600_000, PeriodVolume=None)
    else:
        bad.update(HighPrice=9_000_000, LowPrice=11_000_000)
    with make_client(gx, lambda _request: httpx.Response(
        200, json=response([bad], key="DayKLine", code="000013", market=1),
    )) as client:
        provider = gx.provider.Provider(client=client)
        allow_daily_symbols(provider, "000013.SH", asset_type="index")
        with pytest.raises(gx.provider.ProviderRequestError):
            provider.get_daily(
                ["000013.SH"], datetime(2025, 12, 11), datetime(2025, 12, 11),
                asset_type="index",
            )


def test_transport_errors_are_redacted_and_missing_errorno_is_success(gx):
    with make_client(gx, lambda r: httpx.Response(200, json={"StockCode": []})) as client:
        assert client.request({"Action": 10000}) == {"StockCode": []}
    for payload in ({"ErrorNo": -2300, "ErrorMessage": "SECRET"}, ["bad"]):
        with make_client(
            gx, lambda r, payload=payload: httpx.Response(200, json=payload)
        ) as client:
            with pytest.raises(gx.client.GatewayError) as error:
                client.request({"Action": 10000})
            assert "SECRET" not in str(error.value)
            assert "gateway.invalid" not in str(error.value)


def test_invalid_http_body_is_not_retried_without_budget(gx):
    with make_client(gx, lambda r: httpx.Response(200, text="SECRET")) as client:
        with pytest.raises(gx.client.GatewayError) as error:
            client.request({"Action": 10000})
        assert "SECRET" not in str(error.value)


def test_daily_uses_raw_prices_explicit_market_and_date_range(gx):
    def handler(request):
        p = request.url.params
        assert p["cqtype"] == "0" and p["code"] == "000001" and p["market"] == "0"
        assert p["begindate"] == "20261127" and p["enddate"] == "20261130"
        return httpx.Response(
            200,
            json=response(
                [bar(20261127000000), bar(20261130000000)], key="DayKLine", code="000001", market=0
            ),
        )

    provider = gx.provider.Provider(client=make_client(gx, handler))
    allow_daily_symbols(provider, "000001.SZ")
    try:
        frame = provider.get_daily(["000001.SZ"], datetime(2026, 11, 27), datetime(2026, 11, 30))
        assert frame.height == 2 and frame["close"].to_list() == [10.5, 10.5]
        assert frame["volume"].to_list() == [100.0, 100.0]
    finally:
        provider.close()


def test_minute_locator_progress_and_range(gx):
    def handler(request):
        p = request.url.params
        assert p["cqtype"] == "0" and p["klinetype"] == "501"
        if "501.locator" not in p:
            data = response([bar(20261130093300), bar(20261130093400)], locator="older")
        else:
            assert p["501.locator"] == "older"
            data = response(
                [bar(20261130093100), bar(20261130093200), bar(20261130093300)], locator="oldest"
            )
        return httpx.Response(200, json=data)

    provider = gx.provider.Provider(client=make_client(gx, handler))
    try:
        frames = list(
            provider.iter_minute(
                ["600519.SH"], datetime(2026, 11, 30, 9, 31), datetime(2026, 11, 30, 9, 33)
            )
        )
        rows = [r for f in frames for r in f.to_dicts()]
        assert len(rows) == 3
        assert {r["datetime"].minute for r in rows} == {31, 32, 33}
    finally:
        provider.close()


def test_60m_uses_safe_page_size_and_locator_for_older_history(gx):
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        p = request.url.params
        assert p["klinetype"] == "567"
        assert p["567.count"] == "-1000"
        if calls == 1:
            assert "567.locator" not in p
            data = response(
                [bar(20261130103000), bar(20261130113000)],
                key="Min60KLine",
                locator="older",
            )
        else:
            assert p["567.locator"] == "older"
            data = response(
                [bar(20261129143000), bar(20261130103000)],
                key="Min60KLine",
                locator="oldest",
            )
        return httpx.Response(200, json=data)

    provider = gx.provider.Provider(client=make_client(gx, handler))
    try:
        frame = provider.get_minute(
            ["600519.SH"],
            datetime(2026, 11, 29, 14, 30),
            datetime(2026, 11, 30, 11, 30),
            freq="60m",
        )
        assert frame["datetime"].to_list() == [
            datetime(2026, 11, 29, 14, 30),
            datetime(2026, 11, 30, 10, 30),
            datetime(2026, 11, 30, 11, 30),
        ]
    finally:
        provider.close()


def test_minute_page_before_requested_range_is_not_empty_success(gx):
    provider = gx.provider.Provider(
        client=make_client(
            gx,
            lambda request: httpx.Response(
                200,
                json=response([bar(20261030103000)], key="Min60KLine"),
            ),
        )
    )
    try:
        with pytest.raises(Exception, match=r"range|范围|coverage|覆盖"):
            provider.get_minute(
                ["600519.SH"],
                datetime(2026, 11, 30, 10, 30),
                datetime(2026, 11, 30, 11, 30),
                freq="60m",
            )
    finally:
        provider.close()


def test_minute_repeated_locator_fails_and_preserves_first_frame(gx):
    provider = gx.provider.Provider(
        client=make_client(
            gx, lambda r: httpx.Response(200, json=response([bar()], locator="same"))
        )
    )
    stream = provider.iter_minute(["600519.SH"], datetime(2026, 11, 1), datetime(2026, 11, 30, 15))
    try:
        assert next(stream).height == 1
        with pytest.raises(Exception, match=r"progress|locator|覆盖|进展"):
            list(stream)
    finally:
        stream.close()
        provider.close()


def test_minute_missing_coverage_is_failure_not_success(gx):
    provider = gx.provider.Provider(
        client=make_client(gx, lambda r: httpx.Response(200, json=response([bar()])))
    )
    try:
        with pytest.raises(Exception, match=r"coverage|覆盖|历史"):
            provider.get_minute(["600519.SH"], datetime(2026, 11, 1), datetime(2026, 11, 30, 15))
    finally:
        provider.close()


def test_wrong_security_response_rejected(gx):
    provider = gx.provider.Provider(
        client=make_client(
            gx,
            lambda r: httpx.Response(
                200, json=response([bar()], key="DayKLine", code="000001", market=1)
            ),
        )
    )
    allow_daily_symbols(provider, "000001.SZ")
    try:
        with pytest.raises(Exception, match=r"symbol|标的|证券"):
            provider.get_daily(["000001.SZ"], datetime(2026, 11, 30), datetime(2026, 11, 30))
    finally:
        provider.close()


def test_cancel_callback_propagates(gx):
    provider = gx.provider.Provider(
        client=make_client(
            gx, lambda r: httpx.Response(200, json=response([bar()], key="DayKLine"))
        )
    )
    allow_daily_symbols(provider, "600519.SH")

    def cancel(*_):
        raise RuntimeError("cancel requested")

    try:
        with pytest.raises(RuntimeError, match="cancel requested"):
            provider.get_daily(
                ["600519.SH"], datetime(2026, 11, 30), datetime(2026, 11, 30), on_chunk_done=cancel
            )
    finally:
        provider.close()


def test_universe_uses_code_order_and_checks_total(gx):
    universe = importlib.import_module("gxquotes_test_plugin.universe")

    def handler(request):
        p = request.url.params
        assert p["sort"] == "0" and p["direction"] == "0"
        offset = int(p["start"])
        data = dict(
            max="3",
            start=str(offset),
            StockCode=["000001", "600519"] if offset == 0 else ["920001"],
            MarketSN=[0, 1] if offset == 0 else [103],
            StockName=["A", "B"] if offset == 0 else ["C"],
        )
        return httpx.Response(200, json=data)

    with make_client(gx, handler) as client:
        pool = universe.Universe(client, batch_size=2)
        assert pool.symbols() == ("000001.SZ", "600519.SH", "920001.BJ")


def test_stock_instrument_catalog_preserves_names_and_asset_identity(gx):
    def handler(request):
        p = request.url.params
        assert p["Action"] == "10006"
        assert p["markettype"] == "JHSASH"
        assert p["routemarkets"] == "0,1,103"
        return httpx.Response(
            200,
            json={
                "max": "3",
                "start": "0",
                "StockCode": ["000001", "600519", "920001"],
                "MarketSN": [0, 1, 103],
                "StockName": ["平安银行", "贵州茅台", "北交样本"],
            },
        )

    provider = gx.provider.Provider(client=make_client(gx, handler))
    try:
        assert provider.get_instruments("stock") == [
            {
                "symbol": "000001.SZ",
                "name": "平安银行",
                "code": "000001",
                "exchange": "SZ",
                "asset_type": "stock",
                "type": "stock",
                "region": "CN",
                "ext": {},
            },
            {
                "symbol": "600519.SH",
                "name": "贵州茅台",
                "code": "600519",
                "exchange": "SH",
                "asset_type": "stock",
                "type": "stock",
                "region": "CN",
                "ext": {},
            },
            {
                "symbol": "920001.BJ",
                "name": "北交样本",
                "code": "920001",
                "exchange": "BJ",
                "asset_type": "stock",
                "type": "stock",
                "region": "CN",
                "ext": {},
            },
        ]
    finally:
        provider.close()


def test_instrument_catalog_can_be_checked_from_data_source_settings(gx):
    provider = gx.provider.Provider(
        client=make_client(
            gx,
            lambda request: httpx.Response(
                200,
                json={
                    "max": "1",
                    "start": "0",
                    "StockCode": ["600519"],
                    "MarketSN": [1],
                    "StockName": ["贵州茅台"],
                },
            ),
        )
    )
    try:
        result = provider.test_dataset("instruments", ["600519.SH"])
        assert result["rows"] == 1
        assert result["preview"][0]["asset_type"] == "stock"
        assert "error" not in result
    finally:
        provider.close()


def test_etf_catalog_uses_hsefund_and_keeps_asset_type_separate(gx):
    def handler(request):
        p = request.url.params
        assert p["Action"] == "10006"
        assert p["markettype"] == "HSEFUND"
        assert p["routemarkets"] == "0,1"
        offset = int(p["start"])
        return httpx.Response(
            200,
            json={
                "max": "3",
                "start": str(offset),
                "StockCode": ["159001", "510300"] if offset == 0 else ["588000"],
                "MarketSN": [0, 1] if offset == 0 else [1],
                "StockName": ["货币ETF", "沪深300ETF"] if offset == 0 else ["科创50ETF"],
            },
        )

    provider = gx.provider.Provider(client=make_client(gx, handler), batch_size=2)
    try:
        rows = provider.get_instruments("etf")
        assert [row["symbol"] for row in rows] == [
            "159001.SZ",
            "510300.SH",
            "588000.SH",
        ]
        assert {row["asset_type"] for row in rows} == {"etf"}
        assert {row["type"] for row in rows} == {"etf"}
    finally:
        provider.close()


def test_index_catalog_uses_jhsind_and_preserves_exchange_identity(gx):
    def handler(request):
        p = request.url.params
        assert p["Action"] == "10006"
        assert p["markettype"] == "JHSIND"
        assert p["routemarkets"] == "0,1,103"
        return httpx.Response(
            200,
            json={
                "max": "4",
                "start": "0",
                "StockCode": ["000001", "399001", "899050", "CES100"],
                "MarketSN": [1, 0, 103, 1],
                "StockName": ["上证指数", "深证成指", "北证50", "中华港股通精选100"],
            },
        )

    provider = gx.provider.Provider(client=make_client(gx, handler))
    try:
        rows = provider.get_instruments("index")
        assert [row["symbol"] for row in rows] == [
            "000001.SH",
            "399001.SZ",
            "899050.BJ",
        ]
        assert {row["asset_type"] for row in rows} == {"index"}
        assert rows[0]["code"] == "000001"
        assert rows[0]["exchange"] == "SH"
    finally:
        provider.close()


@pytest.mark.parametrize(
    ("category", "subtype"),
    [("industry", "0"), ("concept", "1"), ("region", "2"), ("style", "3")],
)
def test_board_catalog_keeps_market_44_identity_and_category(gx, category, subtype):
    def handler(request):
        p = request.url.params
        assert p["Action"] == "10007"
        assert p["market"] == "44"
        assert p["routemarkets"] == "44"
        assert p["subtype"] == subtype
        assert p["props"] == "0|1|2|514|906"
        assert p["906.props"] == "0|1|2"
        return httpx.Response(
            200,
            json={
                "max": "1",
                "start": "0",
                "StockCode": ["991002"],
                "MarketSN": [44],
                "StockName": ["工程咨询服务"],
                "PxChgPct": [3196],
                "CoLeadStock": [
                    {
                        "StockCode": ["600667"],
                        "MarketSN": [1],
                        "StockName": ["太极实业"],
                    }
                ],
            },
        )

    provider = gx.provider.Provider(client=make_client(gx, handler))
    try:
        assert provider.get_board_catalog(category) == [
            {
                "board_id": f"gxquotes:{category}:991002",
                "provider": "gxquotes",
                "category": category,
                "code": "991002",
                "market": 44,
                "name": "工程咨询服务",
                "change_pct": 0.03196,
                "leader_symbol": "600667.SH",
                "leader_name": "太极实业",
            }
        ]
    finally:
        provider.close()


@pytest.mark.parametrize("category", ["industry", "concept", "region", "style"])
def test_only_style_catalog_accepts_explicit_empty_snapshot(gx, category):
    def handler(request):
        return httpx.Response(200, json={
            "max": 0, "start": 0, "StockCode": [], "MarketSN": [],
            "StockName": [], "PxChgPct": [], "CoLeadStock": [],
        })

    provider = gx.provider.Provider(client=make_client(gx, handler))
    try:
        if category == "style":
            assert provider.get_board_catalog(category) == []
        else:
            with pytest.raises(gx.provider.ProviderRequestError, match="changed during pagination"):
                provider.get_board_catalog(category)
    finally:
        provider.close()


@pytest.mark.parametrize("payload", [
    {"max": 0, "start": 0},
    {"max": 0, "start": 0, "StockCode": ["993001"], "MarketSN": [44],
     "StockName": ["低价股"], "PxChgPct": [0], "CoLeadStock": [{}]},
])
def test_style_board_catalog_rejects_malformed_empty_snapshot(gx, payload):
    provider = gx.provider.Provider(client=make_client(
        gx, lambda request: httpx.Response(200, json=payload)
    ))
    try:
        with pytest.raises(gx.provider.ProviderRequestError, match="Incomplete board catalog page"):
            provider.get_board_catalog("style")
    finally:
        provider.close()


def test_board_catalog_rejects_changing_pagination(gx):
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        offset = int(request.url.params["start"])
        return httpx.Response(
            200,
            json={
                "max": "3" if calls == 1 else "4",
                "start": str(offset),
                "StockCode": ["990001", "990002"] if calls == 1 else ["990003"],
                "MarketSN": [44, 44] if calls == 1 else [44],
                "StockName": ["A", "B"] if calls == 1 else ["C"],
                "PxChgPct": [1, 2] if calls == 1 else [3],
                "CoLeadStock": [{}, {}] if calls == 1 else [{}],
            },
        )

    provider = gx.provider.Provider(client=make_client(gx, handler), batch_size=2)
    try:
        with pytest.raises(Exception, match=r"changed|变化|pagination|分页"):
            provider.get_board_catalog("concept")
    finally:
        provider.close()


def test_board_members_exclude_board_itself_and_page_stably(gx):
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        p = request.url.params
        assert p["Action"] == "10005"
        assert p["block"] == "991002"
        assert p["block.type"] == "1"
        assert p["block.include"] == "0"
        assert p["routemarkets"] == "0,1,103"
        offset = int(p["start"])
        return httpx.Response(
            200,
            json={
                "max": "3",
                "start": str(offset),
                "StockCode": ["000779", "002811"] if calls == 1 else ["600667"],
                "MarketSN": [0, 0] if calls == 1 else [1],
                "StockName": ["甘咨询", "郑中设计"] if calls == 1 else ["太极实业"],
            },
        )

    provider = gx.provider.Provider(client=make_client(gx, handler), batch_size=2)
    provider.get_board_catalog = lambda category: (
        [{"code": "991002", "name": "工程咨询服务"}]
        if category == "industry"
        else []
    )
    try:
        rows = provider.get_board_members("industry", "991002")
        assert [row["symbol"] for row in rows] == [
            "000779.SZ",
            "002811.SZ",
            "600667.SH",
        ]
        assert {row["board_id"] for row in rows} == {"gxquotes:industry:991002"}
        assert all(row["code"] != "991002" for row in rows)
    finally:
        provider.close()


def test_board_members_accept_empty_full_snapshot(gx):
    def handler(request):
        return httpx.Response(
            200,
            json={
                "max": "0",
                "start": "0",
                "StockCode": [],
                "MarketSN": [],
                "StockName": [],
            },
        )

    provider = gx.provider.Provider(client=make_client(gx, handler))
    provider.get_board_catalog = lambda category: (
        [{"code": "991002", "name": "工程咨询服务"}]
        if category == "industry"
        else []
    )
    try:
        assert provider.get_board_members("industry", "991002") == []
    finally:
        provider.close()


def test_board_members_reject_code_from_a_different_category_before_request(gx):
    called = False

    def handler(request):
        nonlocal called
        called = True
        return httpx.Response(
            200,
            json={
                "max": "0",
                "start": "0",
                "StockCode": [],
                "MarketSN": [],
                "StockName": [],
            },
        )

    provider = gx.provider.Provider(client=make_client(gx, handler))
    provider.get_board_catalog = lambda category: (
        [{"code": "993583", "name": "光伏概念"}]
        if category == "concept"
        else []
    )
    try:
        with pytest.raises(Exception, match=r"catalog|目录|category|分类"):
            provider.get_board_members("concept", "991002")
        assert not called
    finally:
        provider.close()


@pytest.mark.parametrize("bad_total", [False, -0.9, 0.2, "-1", "0.2"])
def test_board_members_reject_malformed_empty_snapshot_counts(gx, bad_total):
    def handler(request):
        return httpx.Response(
            200,
            json={
                "max": bad_total,
                "start": "0",
                "StockCode": [],
                "MarketSN": [],
                "StockName": [],
            },
        )

    provider = gx.provider.Provider(client=make_client(gx, handler))
    provider.get_board_catalog = lambda category: (
        [{"code": "991002", "name": "工程咨询服务"}]
        if category == "industry"
        else []
    )
    try:
        with pytest.raises(Exception, match=r"pagination|分页"):
            provider.get_board_members("industry", "991002")
    finally:
        provider.close()


def test_board_members_reject_cross_category_code_collision(gx):
    requested = False

    def handler(request):
        nonlocal requested
        requested = True
        return httpx.Response(200, json={})

    provider = gx.provider.Provider(client=make_client(gx, handler))
    provider.get_board_catalog = lambda category: (
        [{"code": "991002", "name": category}]
        if category in {"industry", "concept"}
        else []
    )
    try:
        with pytest.raises(Exception, match=r"ambiguous|冲突|多个分类"):
            provider.get_board_members("industry", "991002")
        assert not requested
    finally:
        provider.close()


@pytest.mark.parametrize("asset_type", ["stock", "bond"])
def test_daily_rejects_symbol_outside_requested_asset_catalog(gx, asset_type):
    requested = False

    def handler(request):
        nonlocal requested
        requested = True
        return httpx.Response(200, json={})

    provider = gx.provider.Provider(client=make_client(gx, handler))
    provider._catalogs[asset_type] = type(
        "Catalog", (), {"symbols": lambda self: ("600519.SH",)}
    )() if asset_type == "stock" else provider._catalogs.get(asset_type)
    try:
        with pytest.raises(Exception, match=r"asset|catalog|资产|目录"):
            provider.get_daily(
                ["510300.SH"], datetime(2026, 11, 30), datetime(2026, 11, 30), asset_type
            )
        assert not requested
    finally:
        provider.close()


def test_stock_board_reverse_links_merge_900_901_923_without_duplicates(gx):
    def handler(request):
        p = request.url.params
        assert p["Action"] == "10000"
        assert p["props"] == "0|1|2|900|901|923"
        assert p["900.props"] == p["901.props"] == p["923.props"] == "0|1|2"
        return httpx.Response(
            200,
            json={
                "StockCode": ["600667"],
                "MarketSN": [1],
                "StockName": ["太极实业"],
                "CoIndBlkIdx": [
                    {"StockCode": ["991002"], "MarketSN": [44], "StockName": ["工程咨询服务"]}
                ],
                "CoBlkIdx": [
                    {
                        "StockCode": ["991002", "993583"],
                        "MarketSN": [44, 44],
                        "StockName": ["工程咨询服务", "光伏概念"],
                    }
                ],
                "RegionBlkIdx": [
                    {"StockCode": ["992014"], "MarketSN": [44], "StockName": ["江苏"]}
                ],
            },
        )

    provider = gx.provider.Provider(client=make_client(gx, handler))
    provider.get_board_catalog = lambda category: {
        "industry": [{"code": "991002", "name": "工程咨询服务"}],
        "concept": [{"code": "993583", "name": "光伏概念"}],
        "region": [{"code": "992014", "name": "江苏"}],
        "style": [],
    }[category]
    try:
        rows = provider.get_stock_boards(["600667.SH"])
        assert rows == [
            {
                "symbol": "600667.SH",
                "stock_name": "太极实业",
                "board_id": "gxquotes:concept:993583",
                "category": "concept",
                "code": "993583",
                "name": "光伏概念",
                "source_props": [901],
            },
            {
                "symbol": "600667.SH",
                "stock_name": "太极实业",
                "board_id": "gxquotes:industry:991002",
                "category": "industry",
                "code": "991002",
                "name": "工程咨询服务",
                "source_props": [900, 901],
            },
            {
                "symbol": "600667.SH",
                "stock_name": "太极实业",
                "board_id": "gxquotes:region:992014",
                "category": "region",
                "code": "992014",
                "name": "江苏",
                "source_props": [923],
            },
        ]
    finally:
        provider.close()


def test_universe_rejects_duplicate_or_changing_pages(gx):
    universe = importlib.import_module("gxquotes_test_plugin.universe")
    with (
        make_client(
            gx,
            lambda r: httpx.Response(
                200,
                json=dict(
                    max=3,
                    start=int(r.url.params["start"]),
                    StockCode=["000001", "000001"],
                    MarketSN=[0, 0],
                    StockName=["A", "A"],
                ),
            ),
        ) as client,
        pytest.raises(gx.normalize.DataError),
    ):
        universe.Universe(client, batch_size=2).symbols()


def test_snapshot_partial_failure_is_not_published(gx):
    from app.data_providers.base import ProviderRequestError

    def handler(request):
        if request.url.params["codes"] == "600519|1":
            return httpx.Response(200, json=quote())
        return httpx.Response(503)

    provider = gx.provider.Provider(client=make_client(gx, handler), batch_size=1)
    provider._universe = types.SimpleNamespace(symbols=lambda: ("600519.SH", "000001.SZ"))
    try:
        with pytest.raises(ProviderRequestError):
            provider.get_realtime()
    finally:
        provider.close()


def test_snapshot_validates_returned_set_and_quote_timestamp(gx):
    provider = gx.provider.Provider(
        client=make_client(gx, lambda r: httpx.Response(200, json=quote()))
    )
    try:
        assert provider.get_realtime_symbols(["600519.SH"])[0]["timestamp"] == 1796002260000
        assert provider.get_realtime_indices(["000001.SH"]) is None
    finally:
        provider.close()


def test_depth5_requests_gear10_and_normalizes_first_five_levels(gx):
    def handler(request):
        props = set(request.url.params["props"].split("|"))
        assert {"0", "1", "2", "24", "595"} <= props
        data = quote()
        data["Gear10"] = [gear10()]
        return httpx.Response(200, json=data)

    provider = gx.provider.Provider(client=make_client(gx, handler))
    try:
        result = provider.get_depth_batch(["600519.SH"])
    finally:
        provider.close()

    assert result == {
        "600519.SH": {
            "bid_prices": [1465.5, 1465.49, 1465.48, 1465.47, 1465.46],
            "bid_volumes": [25.51, 2.0, 3.0, 4.0, 5.0],
            "ask_prices": [1465.81, 1465.82, 1465.83, 1465.84, 1465.85],
            "ask_volumes": [1.0, 2.0, 3.0, 4.0, 5.0],
            "timestamp": 1796002260000,
        }
    }


@pytest.mark.parametrize("malformed", ["wrong_identity", "short_book"])
def test_depth5_rejects_incomplete_security_or_book(gx, malformed):
    data = quote()
    if malformed == "wrong_identity":
        data["StockCode"] = ["000001"]
    data["Gear10"] = [gear10(4 if malformed == "short_book" else 10)]
    provider = gx.provider.Provider(
        client=make_client(gx, lambda request: httpx.Response(200, json=data))
    )
    try:
        with pytest.raises(Exception, match=r"security|证券|Gear|档"):
            provider.get_depth_batch(["600519.SH"])
    finally:
        provider.close()


def test_trade_detail_requests_action_10003_and_normalizes_l1_aggregates(gx, monkeypatch):
    def handler(request):
        params = request.url.params
        assert params["Action"] == "10003"
        assert params["code"] == "600519" and params["market"] == "1"
        assert params["detailtypes"] == "504" and params["504.count"] == "-2"
        assert set(params["props"].split("|")) == {"0", "1", "2", "25", "595"}
        return httpx.Response(200, json=trade_details())

    monkeypatch.setattr(gx.provider, "trading_date", lambda: datetime(2026, 11, 30).date())
    provider = gx.provider.Provider(client=make_client(gx, handler))
    try:
        rows = provider.get_trade_details("600519.SH", count=2)
    finally:
        provider.close()

    assert rows == [
        {
            "symbol": "600519.SH",
            "sequence": 4395,
            "timestamp": 1796021810000,
            "price": 1465.01,
            "volume_shares": 700,
            "cumulative_volume_shares": 4_479_557,
            "trade_count": 7,
            "sign": 2,
        },
        {
            "symbol": "600519.SH",
            "sequence": 4396,
            "timestamp": 1796022000000,
            "price": 1465.5,
            "volume_shares": 292_349,
            "cumulative_volume_shares": 4_775_406,
            "trade_count": 516,
            "sign": 1,
        },
    ]


@pytest.mark.parametrize("count", [0, 1501])
def test_trade_detail_rejects_count_outside_protocol_limit_before_request(gx, count):
    provider = gx.provider.Provider(
        client=make_client(
            gx,
            lambda request: (_ for _ in ()).throw(AssertionError("network must not be called")),
        )
    )
    try:
        with pytest.raises(Exception, match=r"count|数量|1.*1500"):
            provider.get_trade_details("600519.SH", count=count)
    finally:
        provider.close()


@pytest.mark.parametrize(
    ("malformed", "message"),
    [
        ("wrong_identity", r"identity|security|证券"),
        ("date_mismatch", r"date|日期"),
        ("missing_list", r"Missing.*detail|缺少.*明细"),
        ("negative_price", r"price|价格|numeric"),
    ],
)
def test_trade_detail_rejects_malformed_or_misattributed_rows(
    gx, monkeypatch, malformed, message
):
    data = trade_details()
    if malformed == "wrong_identity":
        data["StockCode"] = ["000001"]
    elif malformed == "date_mismatch":
        data["MarketDate"] = [20261129]
    elif malformed == "missing_list":
        del data["DetailsOp"]
    else:
        data["DetailsOp"][0][0]["Price"] = -1
    monkeypatch.setattr(gx.provider, "trading_date", lambda: datetime(2026, 11, 30).date())
    provider = gx.provider.Provider(
        client=make_client(gx, lambda request: httpx.Response(200, json=data))
    )
    try:
        with pytest.raises(Exception, match=message):
            provider.get_trade_details("600519.SH", count=2)
    finally:
        provider.close()


def test_trade_detail_rejects_response_outside_expected_session(gx, monkeypatch):
    monkeypatch.setattr(gx.provider, "trading_date", lambda: datetime(2026, 12, 1).date())
    provider = gx.provider.Provider(
        client=make_client(
            gx,
            lambda request: httpx.Response(200, json=trade_details()),
        )
    )
    try:
        with pytest.raises(Exception, match=r"session|date|日期|交易日"):
            provider.get_trade_details("600519.SH", count=2)
    finally:
        provider.close()


def test_trade_detail_accepts_previous_friday_during_weekend(gx, monkeypatch):
    data = trade_details()
    data["MarketDate"] = [20261204]
    data["HQDateTime"] = [20261204153059]
    monkeypatch.setattr(gx.provider, "trading_date", lambda: datetime(2026, 12, 6).date())
    provider = gx.provider.Provider(
        client=make_client(
            gx,
            lambda request: httpx.Response(200, json=data),
        )
    )
    try:
        rows = provider.get_trade_details("600519.SH", count=2)
        assert len(rows) == 2
        assert datetime.fromtimestamp(
            rows[0]["timestamp"] / 1000, tz=gx.normalize.SHANGHAI
        ).date() == datetime(2026, 12, 4).date()
    finally:
        provider.close()


def test_batch_minutes_are_raw_today_only_and_identity_matched(gx, monkeypatch):
    def handler(request):
        p = request.url.params
        assert p["Action"] == "10000" and p["cqtype"] == "0" and p["501.count"] == "-3"
        data = response([bar(20261127150000), bar(20261130093100)])
        return httpx.Response(200, json=data)

    provider = gx.provider.Provider(client=make_client(gx, handler))
    monkeypatch.setattr(gx.provider, "trading_date", lambda: datetime(2026, 11, 30).date())
    try:
        frame = provider.get_intraday_latest(["600519.SH"], count=3)
        assert frame.height == 1 and frame["datetime"].item() == datetime(2026, 11, 30, 9, 31)
        assert frame["volume"].item() == 100.0
    finally:
        provider.close()


def test_none_minute_start_fetches_bounded_latest_page(gx):
    provider = gx.provider.Provider(
        client=make_client(gx, lambda r: httpx.Response(200, json=response([bar()])))
    )
    try:
        result = provider.get_minute(["600519.SH"], None, datetime(2026, 11, 30, 15))
        assert result.height == 1
    finally:
        provider.close()


def test_gateway_retry_is_bounded_and_does_not_retry_business_errors(gx):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(503) if len(calls) < 2 else httpx.Response(200, json={"ok": True})

    with gx.client.Client(
        "http://gateway.invalid", transport=httpx.MockTransport(handler), interval=0, retries=1
    ) as client:
        assert client.request({"Action": 10000}) == {"ok": True}
    assert len(calls) == 2


def test_batch_minutes_reject_missing_symbol_before_returning_partial(gx):
    from app.data_providers.base import ProviderRequestError

    provider = gx.provider.Provider(
        client=make_client(gx, lambda r: httpx.Response(200, json=response()))
    )
    try:
        with pytest.raises(ProviderRequestError):
            provider.get_intraday_batch(["600519.SH", "000001.SZ"])
    finally:
        provider.close()


def test_package_installs_and_serves_all_declared_datasets_from_zip(gx, tmp_path, monkeypatch):
    import subprocess

    from app import secrets_store
    from app.data_providers.custom import loader, packages
    from app.services import preferences

    monkeypatch.setattr(packages.settings, "data_dir", tmp_path)
    monkeypatch.setattr(loader, "plugins_dir", lambda: tmp_path / "builtins")
    monkeypatch.setattr(loader, "_PROVIDERS", {})
    monkeypatch.setattr(loader, "_PLUGIN_STATUS", {})
    monkeypatch.setattr(packages, "_started", set())
    for module in (preferences, secrets_store):
        monkeypatch.setattr(module, "_cache", None)
        monkeypatch.setattr(module, "_cache_sig", None)
    monkeypatch.setenv("KLINE_API_BASE_URL", "http://gateway.invalid")
    out = tmp_path / "gxquotes.zip"
    subprocess.run([sys.executable, str(REPO / "scripts/build_gxquotes_plugin.py"),
                    "--output", str(out)], check=True)
    preview, _ = packages.inspect_archive(out.read_bytes())
    assert not preview["errors"]
    packages.install(out.read_bytes(), preview["digest"])
    provider = loader.get_provider("gxquotes")
    assert provider is not None
    assert all(
        loader.provider_has_dataset("gxquotes", dataset)
        for dataset in (
            "instruments",
            "daily",
            "minute",
            "realtime",
            "full_minute",
            "depth5",
            "trade_detail",
        )
    )
    assert not loader.provider_has_dataset("gxquotes", "adj_factor")
    module = sys.modules[type(provider._current[0]).__module__]
    monkeypatch.setattr(module, "trading_date", lambda: datetime(2026, 11, 30).date())
    actions = []

    def handle(self, request, *args, **kwargs):
        params = request.url.params
        actions.append(params["Action"])
        if params["Action"] == "10006":
            payload = {**quote(), "max": 1, "start": 0}
        elif params["Action"] == "10000":
            payload = quote()
            if "501" in params["props"].split("|"):
                payload["Min1KLine"] = [[bar()]]
            if "24" in params["props"].split("|"):
                payload["Gear10"] = [gear10()]
        elif params["Action"] == "10003":
            payload = trade_details()
        else:
            key = "DayKLine" if params["klinetype"] == "500" else "Min1KLine"
            payload = response([bar()], key=key)
        return httpx.Response(200, json=payload, request=request)

    monkeypatch.setattr(httpx.Client, "send", handle)
    try:
        instruments = provider.get_instruments("stock")
        assert instruments[0]["name"] == "sample"
        frame = provider.get_daily(["600519.SH"], datetime(2026, 11, 30), datetime(2026, 11, 30))
        assert frame.height == 1 and frame["volume"].item() == 100.0
        frame = provider.get_minute(
            ["600519.SH"], datetime(2026, 11, 30), datetime(2026, 11, 30, 15)
        )
        assert frame.height == 1 and frame["close"].item() == 10.5
        snapshots = provider.get_realtime()
        assert len(snapshots) == 1 and snapshots[0]["symbol"] == "600519.SH"
        assert snapshots[0]["last_price"] == 10.5
        frame = provider.get_intraday_batch(["600519.SH"], count=3)
        assert frame.height == 1 and frame["volume"].item() == 100.0
        depth = provider.get_depth_batch(["600519.SH"])
        assert depth["600519.SH"]["bid_volumes"][0] == 25.51
        details = provider.get_trade_details("600519.SH", count=2)
        assert len(details) == 2 and details[0]["symbol"] == "600519.SH"
        assert actions == ["10006", "10002", "10002", "10000", "10000", "10000", "10003"]
    finally:
        provider.close()
    assert provider._client._http.is_closed


def test_recent_daily_without_start_is_bounded_and_filters_end(gx):
    def handler(request):
        assert request.url.params["500.count"] == "-1500"
        return httpx.Response(
            200, json=response([bar(20261127000000), bar(20261130000000)], key="DayKLine")
        )

    provider = gx.provider.Provider(client=make_client(gx, handler))
    allow_daily_symbols(provider, "600519.SH")
    try:
        frame = provider.get_daily(["600519.SH"], None, datetime(2026, 11, 27))
        assert frame.height == 1
    finally:
        provider.close()


def test_confirmed_halted_sentinel_is_null_not_negative_or_fake_candle(gx):
    from app.services.quote_service import QuoteService

    data = quote()
    data["NowTrdPhase"] = [4]
    data["SuspFlag"] = [2]
    for key in ("Open", "High", "Low", "Volume", "Turnover"):
        data[key] = [-999999]
    row = gx.normalize.quotes(data)[0]
    assert row["last_price"] == 10.5 and row["volume"] is None and row["open"] is None
    assert row["amount"] is None
    assert QuoteService._build_daily([row]).is_empty()


def test_probe_missing_gateway_reports_only_sanitized_error(monkeypatch, capsys):
    import runpy

    monkeypatch.delenv("KLINE_API_BASE_URL", raising=False)
    probe = runpy.run_path(str(REPO / "scripts" / "probe_gxquotes.py"))
    assert probe["main"]([]) == 2
    output = capsys.readouterr().out
    assert "KLINE_API_BASE_URL" in output and "Traceback" not in output


def test_batch_minute_matches_identity_order_and_deduplicates(gx, monkeypatch):
    data = {
        "StockCode": ["000001", "600519"],
        "MarketSN": [0, 1],
        "Min1KLine": [[bar(close=10_200_000)], [bar(), bar()]],
    }
    provider = gx.provider.Provider(
        client=make_client(gx, lambda r: httpx.Response(200, json=data))
    )
    monkeypatch.setattr(gx.provider, "trading_date", lambda: datetime(2026, 11, 30).date())
    try:
        frame = provider.get_intraday_latest(["600519.SH", "000001.SZ"])
        assert frame.height == 2
        assert dict(zip(frame["symbol"], frame["close"], strict=True)) == {
            "600519.SH": 10.5,
            "000001.SZ": 10.2,
        }
    finally:
        provider.close()


def test_request_logs_do_not_disclose_gateway_but_keep_other_threads(gx, caplog):
    import logging
    import threading

    caplog.set_level(logging.DEBUG)

    def handler(request):
        logging.getLogger("httpcore.connection").debug("private-gateway connect")
        t = threading.Thread(target=lambda: logging.getLogger("httpx").info("unrelated request"))
        t.start()
        t.join()
        return httpx.Response(200, json={"ok": True})

    with gx.client.Client(
        "http://private-gateway.invalid/secret-path",
        transport=httpx.MockTransport(handler),
        interval=0,
    ) as client:
        assert client.request({"Action": 10000})["ok"]
    assert "private-gateway" not in caplog.text and "secret-path" not in caplog.text
    assert "unrelated request" in caplog.text


def test_untimed_snapshot_cannot_reach_host_daily_writer(gx):
    from app.data_providers.base import ProviderRequestError
    from app.services.quote_service import QuoteService

    data = quote()
    del data["HQDateTime"]
    provider = gx.provider.Provider(
        client=make_client(gx, lambda r: httpx.Response(200, json=data))
    )
    provider._universe = types.SimpleNamespace(symbols=lambda: ("600519.SH",))
    try:
        with pytest.raises(ProviderRequestError, match=r"time|时间"):
            QuoteService._build_daily(provider.get_realtime())
    finally:
        provider.close()


@pytest.mark.parametrize("halted", [False, True])
def test_active_minute_omission_fails_but_confirmed_halt_is_allowed(gx, monkeypatch, halted):
    from app.data_providers.base import ProviderRequestError

    data = {
        "StockCode": ["600519", "000001"],
        "MarketSN": [1, 0],
        "Min1KLine": [[bar()], []],
        "HQDateTime": [20261130093100] * 2,
        "Volume": [10000, -999999 if halted else 5000],
        "NowTrdPhase": [3, 4 if halted else 3],
        "SuspFlag": [1, 2 if halted else 1],
    }
    provider = gx.provider.Provider(
        client=make_client(gx, lambda r: httpx.Response(200, json=data))
    )
    monkeypatch.setattr(gx.provider, "trading_date", lambda: datetime(2026, 11, 30).date())
    try:
        if halted:
            assert provider.get_intraday_batch(["600519.SH", "000001.SZ"]).height == 1
        else:
            with pytest.raises(ProviderRequestError, match=r"minute|分钟"):
                provider.get_intraday_batch(["600519.SH", "000001.SZ"])
    finally:
        provider.close()


def test_minute_history_before_confirmed_ipo_does_not_block_next_symbol(gx):
    def handler(request):
        code = request.url.params["code"]
        data = response(
            [bar(20261130093100)] if code == "600519" else [bar(20261120093100)],
            code=code,
            market=1 if code == "600519" else 0,
        )
        data["ListDate"] = ["20261130" if code == "600519" else "19910403"]
        return httpx.Response(200, json=data)

    provider = gx.provider.Provider(client=make_client(gx, handler))
    try:
        result = provider.get_minute(
            ["600519.SH", "000001.SZ"], datetime(2026, 11, 20), datetime(2026, 11, 30, 15)
        )
        assert result["symbol"].n_unique() == 2
    finally:
        provider.close()


def test_minute_cancellation_checked_before_another_page(gx):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json=response([bar()], locator="older"))

    def cancel(*_):
        raise RuntimeError("cancel checkpoint")

    provider = gx.provider.Provider(client=make_client(gx, handler))
    try:
        with pytest.raises(RuntimeError, match="cancel checkpoint"):
            list(
                provider.iter_minute(
                    ["600519.SH"],
                    datetime(2026, 10, 1),
                    datetime(2026, 10, 15),
                    on_chunk_done=cancel,
                )
            )
        assert len(requests) == 1
    finally:
        provider.close()


def test_probe_honors_every_requested_sample(monkeypatch, capsys, gx):
    import json
    import runpy
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    seen = set()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            from urllib.parse import parse_qs, urlsplit

            p = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
            if p["Action"] == "10006":
                catalogs = {
                    "JHSASH": (
                        ["000001", "600519", "920001"],
                        [0, 1, 103],
                        ["平安银行", "贵州茅台", "北证样本"],
                    ),
                    "HSEFUND": (["510300"], [1], ["沪深300ETF"]),
                    "JHSIND": (["000001"], [1], ["上证指数"]),
                }
                codes, markets, names = catalogs[p["markettype"]]
                data = {
                    "max": str(len(codes)),
                    "start": p["start"],
                    "StockCode": codes,
                    "MarketSN": markets,
                    "StockName": names,
                }
            elif p["Action"] == "10000":
                codes, markets = zip(
                    *(token.split("|") for token in p["codes"].split(",")), strict=True
                )
                markets = tuple(map(int, markets))
                seen.update(zip(codes, markets, strict=True))
                data = quote(codes, markets)
                if "501" in p["props"].split("|"):
                    data["Min1KLine"] = [[bar()] for _ in codes]
            else:
                seen.add((p["code"], int(p["market"])))
                data = response(
                    [bar()],
                    key="DayKLine" if p["klinetype"] == "500" else "Min1KLine",
                    code=p["code"],
                    market=int(p["market"]),
                )
            payload = json.dumps(data).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("KLINE_API_BASE_URL", f"http://127.0.0.1:{server.server_port}")
    try:
        probe = runpy.run_path(str(REPO / "scripts" / "probe_gxquotes.py"))
        assert probe["main"]([]) == 0
        assert {("510300", 1), ("920001", 103)} <= seen
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_auction_capability_rejects_unverified_live_semantics(gx, tmp_path, monkeypatch):
    from app.data_providers import custom
    from app.extensions.market_access import CoreMarketAccess
    from app.services import preferences

    provider = object.__new__(gx.provider.Provider)
    monkeypatch.setattr(provider, "get_realtime", lambda: pytest.fail("unverified realtime fallback"))
    monkeypatch.setattr(preferences, "get_realtime_data_provider", lambda: "gxquotes")
    monkeypatch.setattr(custom, "provider_has_dataset", lambda *a: True)
    monkeypatch.setattr(custom, "get_provider", lambda *a: provider)
    with pytest.raises(RuntimeError, match='现场验收'):
        CoreMarketAccess(tmp_path).get_auction_stocks()
