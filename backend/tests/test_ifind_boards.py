import asyncio
from datetime import date
from types import SimpleNamespace

import polars as pl
import pytest

from app.data_providers.base import ProviderRequestError
from app.plugins.ifind.boards import BoardCollector


@pytest.fixture(autouse=True)
def no_board_sleep(monkeypatch):
    monkeypatch.setattr("app.plugins.ifind.boards.sleep_between_batches", lambda *args: None)

DAY = date(2026, 12, 10)
SYMBOLS = ["600519.SH", "000713.SZ"]
NAMES = {"600519.SH": "贵州茅台", "000713.SZ": "国投丰乐"}
DIRECTORY = [
    ("881273.TI", "白酒"),
    ("881101.TI", "种植业与林业"),
]


def directory_payload():
    ordered = list(reversed(DIRECTORY))
    return catalog_payload(ordered)


def catalog_payload(ordered):
    return {"errorcode": 0, "tables": [{"table": {
        "p03291_f001": ["2026/12/10"] * len(ordered),
        "p03291_f002": [code for code, _ in ordered],
        "p03291_f003": [name for _, name in ordered],
        "p03291_f004": [name for _, name in ordered],
    }}]}


def bd_payload(*groups):
    return {"errorcode": 0, "tables": list(groups)}


def group(symbol, names, codes):
    return {"thscode": symbol, "table": {
        "ths_the_ths_industry_stock": [names],
        "ths_royalflush_industry_index_code_stock": [codes],
    }}


class FakeClient:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def request(self, endpoint, body):
        self.calls.append((endpoint, body))
        if endpoint == "data_pool":
            stock_lists = {
                "001005010": [*SYMBOLS, "920185.BJ"],
                "001005345": SYMBOLS,
                "001005343": ["920185.BJ"],
            }
            parent = body["functionpara"]["blockname"]
            if parent in stock_lists:
                return catalog_payload([(code, NAMES.get(code, "贝特瑞")) for code in stock_lists[parent]])
        return self.handler(endpoint, body)

    def close(self):
        pass


def context(board_type="industry", symbols=None):
    symbols = SYMBOLS if symbols is None else symbols
    market = SimpleNamespace(
        get_stock_symbols=lambda: set(symbols),
        get_name_map=lambda requested: {symbol: NAMES.get(symbol, symbol) for symbol in symbols},
        get_excluded_non_stock_symbols=lambda: set(),
    )
    return SimpleNamespace(
        target_date=DAY, config_id="ext_hy_ths", params={"board_type": board_type}, market=market,
    )


def test_industry_rows_use_canonical_schema_and_directory_order():
    def handler(endpoint, body):
        if endpoint == "data_pool":
            return directory_payload()
        return bd_payload(
            group("000713.SZ", "种植业与林业", "881101"),
            group("600519.SH", "白酒", "881273"),
        )

    result = BoardCollector(FakeClient(handler)).collect(context())

    assert result.replace_partition is True
    assert result.allow_empty is True
    assert result.rows == (
        {
            "股票代码": "000713.SZ", "股票简称": "国投丰乐", "symbol": "000713.SZ",
            "code": "000713", "所属同花顺行业": "种植业与林业",
        },
        {
            "股票代码": "600519.SH", "股票简称": "贵州茅台", "symbol": "600519.SH",
            "code": "600519", "所属同花顺行业": "白酒",
        },
    )


def test_concept_rows_join_with_semicolon_and_empty_relations_are_omitted():
    def handler(endpoint, body):
        if endpoint == "data_pool":
            payload = directory_payload()
            for column in payload["tables"][0]["table"].values():
                column.reverse()
            return payload
        return bd_payload(
            {"thscode": "600519.SH", "table": {
                "ths_the_ths_concept_index_stock": ["种植业与林业,白酒"],
                "ths_the_ths_concept_index_code_stock": ["881101,881273"],
            }},
            {"thscode": "000713.SZ", "table": {
                "ths_the_ths_concept_index_stock": [""],
                "ths_the_ths_concept_index_code_stock": [""],
            }},
        )

    result = BoardCollector(FakeClient(handler)).collect(context("concept"))

    assert len(result.rows) == 1
    assert result.rows[0]["所属概念"] == "白酒;种植业与林业"


@pytest.mark.parametrize("failure", [
    "missing_group", "duplicate_group", "unknown_code", "name_mismatch", "half_empty",
])
def test_invalid_relationships_fail_without_partial_rows(failure):
    def handler(endpoint, body):
        if endpoint == "data_pool":
            return directory_payload()
        first = group("600519.SH", "白酒", "881273")
        second = group("000713.SZ", "种植业与林业", "881101")
        if failure == "missing_group":
            return bd_payload(first)
        if failure == "duplicate_group":
            return bd_payload(first, first)
        if failure == "unknown_code":
            first["table"]["ths_royalflush_industry_index_code_stock"] = ["999999"]
        if failure == "name_mismatch":
            first["table"]["ths_the_ths_industry_stock"] = ["其他行业"]
        if failure == "half_empty":
            first["table"]["ths_the_ths_industry_stock"] = [None]
        return bd_payload(first, second)

    with pytest.raises(ProviderRequestError):
        BoardCollector(FakeClient(handler)).collect(context())


def test_empty_universe_is_rejected_but_valid_empty_relations_publish_empty():
    with pytest.raises(ProviderRequestError):
        BoardCollector(FakeClient(lambda *_: pytest.fail("network"))).collect(
            context(symbols=[]),
        )

    def handler(endpoint, body):
        if endpoint == "data_pool":
            return directory_payload()
        return bd_payload(
            group("600519.SH", "", ""), group("000713.SZ", "", ""),
        )

    result = BoardCollector(FakeClient(handler)).collect(context())
    assert result.rows == ()
    assert result.allow_empty is True


def test_active_collector_with_empty_url_is_not_retired_factory_shell():
    from app.services.ext_data import PullConfig
    from app.services.ext_presets import get_preset, is_factory_board

    for name in ("ext_hy_ths", "ext_gn_ths"):
        config = get_preset(name)
        config.pull = PullConfig(url="", collector="ifind.boards")
        assert not is_factory_board(name, config.to_dict())
        assert not is_factory_board(name, config.to_dict(), include_current=True)


def test_snapshot_replaces_departed_rows_and_writes_typed_empty(tmp_path):
    from app.services.ext_data import rows_to_parquet
    from app.services.ext_presets import get_preset

    config = get_preset("ext_hy_ths")
    old_rows = [
        {"股票代码": symbol, "股票简称": NAMES[symbol], "所属同花顺行业": "旧行业"}
        for symbol in SYMBOLS
    ]
    rows_to_parquet(old_rows, config, tmp_path, DAY, replace_partition=True)
    rows_to_parquet(old_rows[:1], config, tmp_path, DAY, replace_partition=True)
    files = list(tmp_path.rglob("*.parquet"))
    assert len(files) == 1
    assert pl.read_parquet(files[0])["symbol"].to_list() == [SYMBOLS[0]]

    rows_to_parquet([], config, tmp_path, DAY, allow_empty=True, replace_partition=True)
    empty = pl.read_parquet(files[0])
    assert empty.is_empty()
    assert {"symbol", "code", "股票代码", "股票简称", "所属同花顺行业"} <= set(empty.columns)


def test_builtin_collector_config_survives_startup_without_enabling(tmp_path):
    from app.services.ext_data import ExtConfigStore, PullConfig
    from app.services.ext_presets import ensure_builtin_presets, get_preset

    config = get_preset("ext_hy_ths")
    config.pull = PullConfig(url="", collector="ifind.boards", enabled=False)
    store = ExtConfigStore(tmp_path)
    store.upsert(config)

    asyncio.run(ensure_builtin_presets(tmp_path))
    asyncio.run(ensure_builtin_presets(tmp_path))

    saved = store.get("ext_hy_ths")
    assert saved.pull.collector == "ifind.boards"
    assert saved.pull.url == ""
    assert saved.pull.enabled is False


def test_registered_collector_publishes_only_complete_current_catalog(tmp_path, monkeypatch):
    from fastapi import FastAPI

    from app.data_providers import custom
    from app.extensions import loader
    from app.services.ext_data import PullConfig
    from app.services.ext_presets import get_preset
    from app.services.ext_pull import fetch_and_ingest

    monkeypatch.setattr(loader, "_custom_module_names", lambda: ["app.custom.ifind_boards"])
    registry, failures = loader.configure_backend_extensions(FastAPI())
    assert not failures
    collector = registry.get_ext_collector("ifind.boards").implementation
    assert collector.default_mode == "snapshot"
    assert collector.params_schema["board_type"]["default"] == "industry"
    config = get_preset("ext_hy_ths")
    config.pull = PullConfig(collector="ifind.boards", collector_params={"board_type": "industry"})
    symbols = ["920185.BJ"]
    repo = SimpleNamespace(
        get_instruments=lambda: pl.DataFrame({"symbol": symbols}),
        get_name_map=lambda requested: {symbol: "贝特瑞" for symbol in requested},
    )
    state = SimpleNamespace(extension_registry=registry, repo=repo)
    handle = SimpleNamespace(generation=0)
    monkeypatch.setattr(custom, "get_bundled_provider", lambda name: handle)
    client = FakeClient(lambda endpoint, body: directory_payload() if endpoint == "data_pool" else
                        bd_payload(group(symbols[0], "白酒", "881273")))
    monkeypatch.setattr("app.plugins.ifind.boards.IFindClient", lambda: client)

    def pull():
        return asyncio.run(fetch_and_ingest(config, tmp_path, DAY, app_state=state))

    assert pull().status == "success"
    [snapshot] = tmp_path.rglob("*.parquet")
    original = snapshot.read_bytes()
    symbols[0] = "835185.BJ"
    with pytest.raises(ProviderRequestError):
        pull()
    assert len([call for call in client.calls if call[0] == "basic_data_service"]) == 1
    assert snapshot.read_bytes() == original
    symbols[0] = "920185.BJ"

    def unavailable(name):
        raise ValueError("unavailable")

    monkeypatch.setattr(custom, "get_bundled_provider", unavailable)
    with pytest.raises(ProviderRequestError):
        pull()
    assert len([call for call in client.calls if call[0] == "basic_data_service"]) == 1
    assert snapshot.read_bytes() == original


def test_unknown_nulls_do_not_clear_board_snapshot():
    client = FakeClient(lambda endpoint, body: directory_payload() if endpoint == "data_pool" else
                        bd_payload(*(group(symbol, None, None) for symbol in SYMBOLS)))
    with pytest.raises(ProviderRequestError):
        BoardCollector(client).collect(context())


def test_only_same_day_active_local_stocks_and_target_concepts():
    def handler(endpoint, body):
        if endpoint == "data_pool":
            if body["functionpara"]["blockname"] == "081001109004":
                return catalog_payload([("883436.TI", "周期")])
            return catalog_payload([("885929.TI", "专精特新")])
        assert body["codes"] == "600519.SH"
        return bd_payload({"thscode": "600519.SH", "table": {
            "ths_the_ths_concept_index_stock": ["周期,专精特新"],
            "ths_the_ths_concept_index_code_stock": ["883436.TI,885929.TI"],
        }})

    result = BoardCollector(FakeClient(handler)).collect(context("concept", ["600519.SH", "000004.SZ"]))
    assert [row["所属概念"] for row in result.rows] == ["专精特新"]
    assert "本地独有 1" in result.message and "官方独有 2" in result.message


@pytest.mark.parametrize("omitted", ["000713.SZ", "920185.BJ"])
def test_truncated_active_catalog_does_not_confirm_exits(omitted):
    local = [*SYMBOLS, "920185.BJ"]

    class Truncated(FakeClient):
        def request(self, endpoint, body):
            if endpoint == "data_pool" and body["functionpara"]["blockname"] == "001005010":
                return catalog_payload([(code, NAMES.get(code, "贝特瑞")) for code in local if code != omitted])
            return super().request(endpoint, body)

    client = Truncated(lambda endpoint, body: directory_payload() if endpoint == "data_pool" else
                       pytest.fail("目录截断时不应进入成员请求"))
    with pytest.raises(ProviderRequestError):
        BoardCollector(client).collect(context(symbols=local))


@pytest.mark.parametrize("extra", [[("883436.TI", "错名")], [("883443.TI", "其他")]])
def test_unknown_concept_is_not_assumed_to_be_a_special_index(extra):
    def handler(endpoint, body):
        if endpoint == "data_pool":
            if body["functionpara"]["blockname"] == "081001109004":
                return catalog_payload(extra)
            return directory_payload()
        return bd_payload({"thscode": "600519.SH", "table": {
            "ths_the_ths_concept_index_stock": ["周期"],
            "ths_the_ths_concept_index_code_stock": ["883436.TI"],
        }})

    with pytest.raises(ProviderRequestError):
        BoardCollector(FakeClient(handler)).collect(context("concept", ["600519.SH"]))
