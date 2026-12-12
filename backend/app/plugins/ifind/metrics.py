"""Latest verified iFinD financial indicators and valuation-derived BPS."""

import logging
import math
from datetime import date

import polars as pl

from app.data_providers.rate_limits import chunked, sleep_between_batches

from .client import IFindError
from .factors import _previous_day
from .financials import _BATCH_SIZE, _RPM, _amount, _single_value, fetch_financials

logger = logging.getLogger(__name__)

_METRICS = {
    "ths_roe_wgt_stock": ("roe", True),
    "ths_net_interest_of_ta_stock": ("roa", False),
    "ths_gross_selling_rate_stock": ("gross_margin", False),
    "ths_net_sales_rate_stock": ("net_margin", False),
    "ths_asset_liab_ratio_stock": ("debt_to_asset_ratio", False),
    "ths_or_yoy_stock": ("revenue_yoy", False),
    "ths_np_atsopc_yoy_stock": ("net_income_yoy", False),
    "ths_ncf_from_oa_to_revenue_stock": ("operating_cash_to_revenue", False),
    "ths_inventory_turnover_stock": ("inventory_turnover", False),
}
_OUTPUT_ORDER = (
    "symbol", "period_end", "announce_date", "eps_basic", "bps", "bps_valuation_date",
    *(field for field, _ in _METRICS.values()),
)
_FLOAT_COLUMNS = (
    "eps_basic", "bps", *(field for field, _ in _METRICS.values()),
)
_CLOSE = "ths_close_price_stock"
_PB = "ths_pb_mrq_stock"


def _rejected(error: IFindError) -> bool:
    return error.kind in {"business", "configuration"} or error.status_code in {401, 403, 429}


def _groups(payload: dict, symbols: list[str]) -> dict[str, dict]:
    groups = payload.get("tables")
    if not isinstance(groups, list):
        raise IFindError("response")
    requested = set(symbols)
    result = {}
    for group in groups:
        symbol = group.get("thscode") if isinstance(group, dict) else None
        if not isinstance(symbol, str) or symbol not in requested or symbol in result:
            raise IFindError("response")
        result[symbol] = group.get("table")
    return result


def _request_metrics(client, symbols: list[str], period: date) -> dict[str, dict]:
    report_date = period.strftime("%Y%m%d")
    body = {
        "codes": ",".join(symbols),
        "indipara": [
            {"indicator": code, "indiparams": [report_date, "1"] if consolidated else [report_date]}
            for code, (_, consolidated) in _METRICS.items()
        ],
    }
    sleep_between_batches(1, _RPM)
    return _groups(client.request("basic_data_service", body), symbols)


def _request_bps(client, symbols: list[str], valuation_day: date) -> dict[str, dict]:
    day = valuation_day.strftime("%Y%m%d")
    body = {
        "codes": ",".join(symbols),
        "indipara": [
            {"indicator": _CLOSE, "indiparams": [day, "0", day]},
            {"indicator": _PB, "indiparams": [day]},
        ],
    }
    sleep_between_batches(1, _RPM)
    return _groups(client.request("basic_data_service", body), symbols)


def fetch_metrics(client, symbols: list[str], *, as_of: date, trading_days) -> pl.DataFrame:
    income = fetch_financials(client, "income", symbols, latest_only=True, as_of=as_of)
    if income.is_empty():
        return pl.DataFrame()
    latest = {row["symbol"]: row for row in income.to_dicts()}
    rows = {}
    by_period = {}
    for symbol, report in latest.items():
        by_period.setdefault(report["period_end"], []).append(symbol)

    for period_text, period_symbols in by_period.items():
        period = date.fromisoformat(period_text)
        for batch in chunked(period_symbols, _BATCH_SIZE):
            try:
                groups = _request_metrics(client, batch, period)
            except IFindError as error:
                if _rejected(error):
                    raise
                logger.warning("iFinD 指标批次失败，保留待重试证券")
                continue
            for symbol in batch:
                table = groups.get(symbol)
                if not isinstance(table, dict):
                    continue
                try:
                    values = {
                        field: _amount(_single_value(table, code))
                        for code, (field, _) in _METRICS.items()
                    }
                except IFindError:
                    continue
                report = latest[symbol]
                rows[symbol] = {
                    "symbol": symbol,
                    "period_end": report["period_end"],
                    "announce_date": report["announce_date"],
                    "eps_basic": report["basic_eps"],
                    "bps": None,
                    "bps_valuation_date": None,
                    **values,
                }

    if not rows:
        return pl.DataFrame()
    try:
        valuation_day = _previous_day(trading_days, as_of)
    except IFindError as error:
        if _rejected(error):
            raise
        valuation_day = None
    if valuation_day is not None:
        for batch in chunked(list(rows), _BATCH_SIZE):
            for symbol in batch:
                rows[symbol]["bps_valuation_date"] = valuation_day.isoformat()
            try:
                groups = _request_bps(client, batch, valuation_day)
            except IFindError as error:
                if _rejected(error):
                    raise
                logger.warning("iFinD BPS 估值批次失败，仅将 BPS 留空")
                continue
            for symbol in batch:
                try:
                    table = groups.get(symbol)
                    if not isinstance(table, dict):
                        raise IFindError("response")
                    close = _amount(_single_value(table, _CLOSE))
                    pb = _amount(_single_value(table, _PB))
                    if close is None or close <= 0 or pb is None or pb == 0:
                        continue
                    bps = close / pb
                    if math.isfinite(bps):
                        rows[symbol]["bps"] = bps
                except (IFindError, OverflowError):
                    continue

    output = [
        {name: row.get(name) for name in _OUTPUT_ORDER}
        for _, row in sorted(rows.items())
    ]
    return pl.DataFrame(
        output,
        schema_overrides={name: pl.Float64 for name in _FLOAT_COLUMNS},
    )
