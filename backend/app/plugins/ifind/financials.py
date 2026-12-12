"""Verified iFinD ordinary consolidated statements, in original RMB units."""

import logging
import math
import re
from collections.abc import Iterator
from datetime import date

import polars as pl

from app.data_providers.rate_limits import apply_safety_rpm, chunked, sleep_between_batches

from .client import IFindClient, IFindError

logger = logging.getLogger(__name__)

# Mapping and parameter order verified in docs/development/ifind-financial-mapping.md.
_FIELDS = {
    "income": {
        "ths_revenue_stock": "revenue",
        "ths_operating_cost_stock": "operating_cost",
        "ths_sales_fee_stock": "selling_expense",
        "ths_manage_fee_stock": "admin_expense",
        "ths_rad_cost_sum_stock": "rd_expense",
        "ths_op_stock": "operating_profit",
        "ths_total_profit_stock": "total_profit",
        "ths_income_tax_cost_stock": "income_tax",
        "ths_np_stock": "net_income",
        "ths_np_atoopc_stock": "net_income_attributable",
        "ths_basic_eps_stock": "basic_eps",
    },
    "balance_sheet": {
        "ths_total_assets_stock": "total_assets",
        "ths_total_current_assets_stock": "total_current_assets",
        "ths_total_noncurrent_assets_stock": "total_non_current_assets",
        "ths_currency_fund_stock": "cash_and_equivalents",
        "ths_account_receivable_stock": "accounts_receivable",
        "ths_total_liab_stock": "total_liabilities",
        "ths_total_owner_equity_stock": "total_equity",
    },
    "cash_flow": {
        "ths_ncf_from_oa_stock": "net_operating_cash_flow",
        "ths_ncf_from_ia_stock": "net_investing_cash_flow",
        "ths_ncf_from_fa_stock": "net_financing_cash_flow",
        "ths_cash_paid_for_assets_stock": "capex",
        "ths_net_increase_in_cce_stock": "net_cash_change",
    },
}
_INCOME_ORDER = (
    "revenue", "operating_cost", "selling_expense", "admin_expense", "rd_expense",
    "operating_profit", "financial_expense", "total_profit", "income_tax",
    "net_income", "net_income_attributable", "basic_eps",
)
_STATEMENT_FORMAT = "ths_statement_format_stock"
_INTEREST_BY_FORMAT = {
    "一般企业": "ths_finance_cost_interest_fee_stock",
    "商业银行": "ths_interest_payout_stock",
}
_INTEREST_CODES = tuple(_INTEREST_BY_FORMAT.values())
_DISCLOSURE = "ths_regular_report_actual_dd_stock"
_SH_SZ_STOCK = re.compile(r"(?:60|68)[0-9]{4}\.SH|(?:00|30)[0-9]{4}\.SZ")
_CURRENT_BJ_STOCK = re.compile(r"92[0-9]{4}\.BJ")
_QUARTER_ENDS = ((3, 31), (6, 30), (9, 30), (12, 31))
_MAX_QUARTERS = 20
_BATCH_SIZE = 50
_RPM = apply_safety_rpm(10 * 60)  # Trial BD function limit, with process-local headroom.


def _completed_quarters(as_of: date) -> Iterator[date]:
    current = as_of.year * 4 + (as_of.month - 1) // 3
    for offset in range(1, _MAX_QUARTERS + 1):
        year, quarter = divmod(current - offset, 4)
        yield date(year, *_QUARTER_ENDS[quarter])


def _request_period(
    client: IFindClient, symbols: list[str], period: date, fields: dict[str, str], table: str,
) -> dict:
    report_date = period.strftime("%Y%m%d")
    # Size the request around a single period. iFinD reuses the same response keys
    # for indicators with different parameters and would overwrite earlier periods.
    indicators = list(fields)
    if table == "income":
        indicators.extend((*_INTEREST_CODES, _STATEMENT_FORMAT))
    body = {
        "codes": ",".join(symbols),
        "indipara": [
            {
                "indicator": code,
                "indiparams": [report_date] if code in {_STATEMENT_FORMAT, _DISCLOSURE} else [report_date, "1"],
            }
            for code in [*indicators, _DISCLOSURE]
        ],
    }
    # Wait on the shared process-local schedule even at the start of a new call.
    sleep_between_batches(1, _RPM)
    groups = client.request("basic_data_service", body).get("tables")
    if not isinstance(groups, list):
        raise IFindError("response")
    requested = set(symbols)
    by_symbol = {}
    for group in groups:
        symbol = group.get("thscode") if isinstance(group, dict) else None
        if not isinstance(symbol, str) or symbol not in requested:
            raise IFindError("response")
        by_symbol[symbol] = None if symbol in by_symbol else group.get("table")
    return by_symbol


def _single_value(table: dict, code: str):
    values = table.get(code)
    if not isinstance(values, list) or len(values) != 1:
        raise IFindError("response")
    return values[0]


def _amount(value) -> float | None:
    if value is None:
        return None
    if type(value) in (int, float):
        try:
            amount = float(value)
        except OverflowError:
            pass
        else:
            if math.isfinite(amount):
                return amount
    raise IFindError("response")


def _report(
    symbol: str, table, period: date, fields: dict[str, str], as_of: date, statement_table: str,
) -> dict | None:
    if not isinstance(table, dict):
        raise IFindError("response")
    amounts = {field: _amount(_single_value(table, code)) for code, field in fields.items()}
    interest = {}
    statement_format = None
    if statement_table == "income":
        interest = {code: _amount(_single_value(table, code)) for code in _INTEREST_CODES}
        statement_format = _single_value(table, _STATEMENT_FORMAT)
        if statement_format is not None and not isinstance(statement_format, str):
            raise IFindError("response")
    disclosed = _single_value(table, _DISCLOSURE)
    all_amounts = [*amounts.values(), *interest.values()]
    if all(value is None for value in all_amounts):
        if disclosed is None:
            return None
        raise IFindError("response")
    if not isinstance(disclosed, str) or not re.fullmatch(r"[0-9]{8}", disclosed):
        raise IFindError("response")
    try:
        announced = date.fromisoformat(disclosed)
    except ValueError:
        raise IFindError("response") from None
    if not period <= announced <= as_of:
        raise IFindError("response")
    if statement_table == "income":
        interest_code = _INTEREST_BY_FORMAT.get(statement_format)
        amounts["financial_expense"] = interest.get(interest_code) if interest_code else None
        amounts = {name: amounts[name] for name in _INCOME_ORDER}
    return {
        "symbol": symbol, "period_end": period.isoformat(), "announce_date": announced.isoformat(),
        **amounts,
    }


def fetch_financials(
    client: IFindClient, table: str, symbols: list[str], *, latest_only: bool, as_of: date,
) -> pl.DataFrame:
    if table not in _FIELDS:
        raise ValueError("iFinD 暂不支持该财务表")
    if any(
        not isinstance(symbol, str)
        or not (_SH_SZ_STOCK.fullmatch(symbol) or _CURRENT_BJ_STOCK.fullmatch(symbol))
        for symbol in symbols
    ):
        raise ValueError("iFinD 财务暂不支持已验证沪深北代码之外的标的")
    fields = _FIELDS[table]
    required = 1 if latest_only else 8
    active: dict[str, list[dict]] = {symbol: [] for symbol in symbols}
    completed: list[dict] = []
    failure = None
    scan_finished = False
    try:
        for period in _completed_quarters(as_of):
            if not active:
                break
            for batch in chunked(list(active), _BATCH_SIZE):
                try:
                    tables = _request_period(client, batch, period, fields, table)
                except IFindError as error:
                    if (
                        error.kind in ("business", "configuration")
                        or error.status_code in (401, 403, 429)
                    ):
                        # Without documented recovery for a rejection, stop this fetch.
                        raise
                    failure = error
                    for symbol in batch:
                        del active[symbol]
                    continue
                for symbol in batch:
                    try:
                        row = _report(symbol, tables.get(symbol), period, fields, as_of, table)
                    except IFindError as error:
                        failure = error
                        # An unverified newer period invalidates this whole symbol snapshot.
                        del active[symbol]
                        continue
                    if row is not None:
                        active[symbol].append(row)
                        if len(active[symbol]) == required:
                            completed.extend(active.pop(symbol))
        scan_finished = True
    except IFindError as error:
        failure = error
    if scan_finished:
        for rows in active.values():
            completed.extend(rows)
    if failure is not None:
        if not completed:
            raise failure
        logger.warning("iFinD 财务 %s 部分标的待补（%s）", table, failure)
    if not completed:
        return pl.DataFrame()
    output_fields = _INCOME_ORDER if table == "income" else tuple(fields.values())
    return pl.DataFrame(completed, schema_overrides=dict.fromkeys(output_fields, pl.Float64))
