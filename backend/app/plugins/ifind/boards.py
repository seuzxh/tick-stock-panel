"""Complete iFinD industry and concept-index labels for ExtCollector snapshots."""

import re
from datetime import date, datetime
from typing import ClassVar

from app.data_providers import custom
from app.data_providers.base import ProviderRequestError
from app.data_providers.rate_limits import chunked, sleep_between_batches
from app.extensions import ExtCollector, ExtCollectorResult

from .client import IFindClient, IFindError
from .financials import _RPM

COLLECTOR_ID = "ifind.boards"
_PARENTS = {
    "industry": "081001109001001",
    "concept": "081001109008",
}
_SPECIAL_INDICES = "081001109004"
_ALL_A = "001005010"
_SH_SZ = "001005345"
_BEIJING = "001005343"
_INDEX = re.compile(r"[0-9]{6}\.TI")
_VALUE_COLUMNS = {"industry": "所属同花顺行业", "concept": "所属概念"}
_SEPARATORS = {"industry": "-", "concept": ";"}
_INDICATORS = {
    "industry": (
        "ths_the_ths_industry_stock", "ths_royalflush_industry_index_code_stock", "2",
    ),
    "concept": (
        "ths_the_ths_concept_index_stock", "ths_the_ths_concept_index_code_stock", None,
    ),
}
_BATCH_SIZE = 100
_SYMBOL = re.compile(r"(?:60|68)[0-9]{4}\.SH|(?:00|30)[0-9]{4}\.SZ|92[0-9]{4}\.BJ")


class BoardCollector(ExtCollector):
    default_mode = "snapshot"
    default_fields = tuple(
        {"name": name, "dtype": "string", "label": name}
        for name in ("symbol", "code", "股票代码", "股票简称", *_VALUE_COLUMNS.values())
    )
    params_schema: ClassVar = {
        "board_type": {"type": "string", "label": "板块类型（industry 行业 / concept 概念）", "default": "industry"},
    }
    label = "iFinD 同花顺板块"
    description = "按股票目录生成同花顺二级行业或概念指数标签，整批成功后替换当日快照。"

    def __init__(self, client: IFindClient | None = None):
        self._client = client

    def _request(self, client, endpoint: str, body: dict) -> dict:
        sleep_between_batches(1, _RPM)
        return client.request(endpoint, body)

    def _directory(self, client, parent: str, target_date: date) -> dict[str, str]:
        payload = self._request(client, "data_pool", {
            "reportname": "p03291",
            "functionpara": {
                "date": target_date.strftime("%Y%m%d"),
                "blockname": parent,
                "iv_type": "allcontract",
            },
            "outputpara": "p03291_f001,p03291_f002,p03291_f003,p03291_f004",
        })
        tables = payload.get("tables")
        if not isinstance(tables, list) or len(tables) != 1 or not isinstance(tables[0], dict):
            raise IFindError("response")
        table = tables[0].get("table")
        if not isinstance(table, dict):
            raise IFindError("response")
        columns = []
        for field in ("p03291_f001", "p03291_f002", "p03291_f003", "p03291_f004"):
            values = table.get(field)
            if not isinstance(values, list) or not values:
                raise IFindError("response")
            columns.append(values)
        dates, codes, names, aliases = columns
        if not len(dates) == len(codes) == len(names) == len(aliases):
            raise IFindError("response")
        pattern = _SYMBOL if parent in {_ALL_A, _SH_SZ, _BEIJING} else _INDEX
        result = {}
        for observed, code, name in zip(dates, codes, names, strict=True):
            try:
                observed_day = datetime.strptime(observed, "%Y/%m/%d").date()
            except (TypeError, ValueError):
                raise IFindError("response") from None
            if observed_day != target_date or not isinstance(code, str) or not isinstance(name, str) or not name:
                raise IFindError("response")
            code = code.upper()
            if not pattern.fullmatch(code) or code in result or not name.strip():
                raise IFindError("response")
            result[code] = name
        if not result:
            raise IFindError("response")
        return result

    def _active_stocks(self, client, day: date, local: set[str]) -> set[str]:
        active = set(self._directory(client, _ALL_A, day))
        if not active.intersection(local):
            raise IFindError("response")
        if local - active:
            mainland = set(self._directory(client, _SH_SZ, day))
            beijing = set(self._directory(client, _BEIJING, day))
            if mainland != {code for code in active if code.endswith((".SH", ".SZ"))} or (
                beijing != {code for code in active if code.endswith(".BJ")}
            ):
                raise IFindError("response")
        return active

    def _groups(self, payload: dict, symbols: list[str]) -> dict[str, dict]:
        tables = payload.get("tables")
        if not isinstance(tables, list):
            raise IFindError("response")
        requested = set(symbols)
        result = {}
        for group in tables:
            symbol = group.get("thscode") if isinstance(group, dict) else None
            if not isinstance(symbol, str) or symbol not in requested or symbol in result:
                raise IFindError("response")
            table = group.get("table")
            if not isinstance(table, dict):
                raise IFindError("response")
            result[symbol] = table
        if set(result) != requested:
            raise IFindError("response")
        return result

    def _texts(self, table: dict, indicator: str) -> list[str]:
        values = table.get(indicator)
        if not isinstance(values, list) or len(values) != 1:
            raise IFindError("response")
        value = values[0]
        if value == "":
            return []
        if not isinstance(value, str):
            raise IFindError("response")
        parts = [part.strip() for part in value.split(",")]
        if not all(parts):
            raise IFindError("response")
        return parts

    @staticmethod
    def _source():
        try:
            provider = custom.get_bundled_provider("ifind")
        except ValueError:
            raise ProviderRequestError("内置 iFinD 不可用，请检查数据源设置") from None
        return provider, provider.generation

    def collect(self, context) -> ExtCollectorResult:
        board_type = context.params.get("board_type")
        if board_type not in _PARENTS:
            raise ProviderRequestError("iFinD 板块类型必须为 industry 或 concept")
        market = context.market
        symbols = set(market.get_stock_symbols()) - set(market.get_excluded_non_stock_symbols())
        symbols = {symbol.upper() for symbol in symbols if symbol}
        if not symbols or any(not _SYMBOL.fullmatch(symbol) for symbol in symbols):
            raise ProviderRequestError("iFinD 板块采集需要有效的沪深北 A 股目录")
        owned = self._client is None
        source = self._source() if owned else None
        client = self._client or IFindClient()
        try:
            active = self._active_stocks(client, context.target_date, symbols)
            local_only, official_only = len(symbols - active), len(active - symbols)
            symbols &= active
            names = market.get_name_map(sorted(symbols))
            if any(not str(names.get(symbol) or "").strip() for symbol in symbols):
                raise ProviderRequestError("本地股票简称不完整，已停止板块快照")
            directory_names = self._directory(client, _PARENTS[board_type], context.target_date)
            special = None
            name_indicator, code_indicator, level = _INDICATORS[board_type]
            labels = {}
            for batch in chunked(sorted(symbols), _BATCH_SIZE):
                if owned and self._source() != source:
                    raise ProviderRequestError("iFinD 数据源已变更，请重新采集")
                params = [context.target_date.isoformat()]
                if level:
                    params.insert(0, level)
                indicators = [{"indicator": code, "indiparams": params} for code in (name_indicator, code_indicator)]
                payload = self._request(client, "basic_data_service", {
                    "codes": ",".join(batch), "indipara": indicators,
                })
                groups = self._groups(payload, batch)
                for symbol in batch:
                    raw_names = self._texts(groups[symbol], name_indicator)
                    raw_codes = self._texts(groups[symbol], code_indicator)
                    if len(raw_names) != len(raw_codes):
                        raise IFindError("response")
                    selected = set()
                    for raw_name, raw_code in zip(raw_names, raw_codes, strict=True):
                        code = raw_code.upper() if raw_code.upper().endswith(".TI") else raw_code.upper() + ".TI"
                        if board_type == "concept" and code not in directory_names:
                            if special is None:
                                special = self._directory(client, _SPECIAL_INDICES, context.target_date)
                            if special.get(code) == raw_name:
                                continue
                        if directory_names.get(code) != raw_name:
                            raise IFindError("response")
                        selected.add(code)
                    labels[symbol] = selected

            value_column = _VALUE_COLUMNS[board_type]
            separator = _SEPARATORS[board_type]
            rows = []
            for symbol in sorted(labels):
                selected = labels[symbol]
                if not selected:
                    continue
                value = separator.join(dict.fromkeys(name for code, name in directory_names.items() if code in selected))
                rows.append({
                    "股票代码": symbol,
                    "股票简称": str(names[symbol]).strip(),
                    "symbol": symbol,
                    "code": symbol.split(".", 1)[0],
                    value_column: value,
                })
            if owned and self._source() != source:
                raise ProviderRequestError("iFinD 数据源已变更，请重新采集")
            return ExtCollectorResult(
                rows=tuple(rows),
                allow_empty=True,
                replace_partition=True,
                message=(f"iFinD 板块标签覆盖 {len(rows)} 只股票，交集 {len(symbols)}，"
                         f"本地独有 {local_only}，官方独有 {official_only}"),
            )
        except (IFindError, TypeError, ValueError, KeyError):
            raise ProviderRequestError("iFinD 板块目录或成员响应不完整，本轮快照未发布") from None
        finally:
            if owned:
                client.close()
