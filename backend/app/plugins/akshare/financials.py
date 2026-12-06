"""AKShare A-share statements. SDK imports and all requests stay in the worker."""

from datetime import UTC, date, datetime
from decimal import Decimal, DecimalException
from math import isfinite

from app.market_time import cn_today

_STATEMENTS = {"income": "利润表", "balance_sheet": "资产负债表", "cash_flow": "现金流量表"}
_PERCENTAGES = {
    "roe": "ROEJQ",
    "roa": "ZZCJLL",
    "gross_margin": "XSMLL",
    "net_margin": "XSJLL",
    "debt_to_asset_ratio": "ZCFZL",
    "revenue_yoy": "TOTALOPERATEREVETZ",
    "net_income_yoy": "PARENTNETPROFITTZ",
}
FIELDS = {
    "metrics": {
        **_PERCENTAGES,
        "eps_basic": "EPSJB",
        "eps_diluted": "EPSXS",
        "bps": "BPS",
        "ocfps": "MGJYXJJE",
        "operating_cash_to_revenue": "JYXJLYYSR",
        "inventory_turnover": "CHZZL",
    },
    "income": {
        "revenue": "营业收入",
        "operating_cost": "营业成本",
        "selling_expense": "销售费用",
        "admin_expense": "管理费用",
        "rd_expense": "研发费用",
        "operating_profit": "营业利润",
        "financial_expense": "财务费用",
        "total_profit": "利润总额",
        "income_tax": ("所得税费用", "减:所得税"),
        "net_income": "净利润",
        "net_income_attributable": ("归属于母公司所有者的净利润", "归属于母公司的净利润"),
        "basic_eps": "基本每股收益",
        "diluted_eps": "稀释每股收益",
    },
    "balance_sheet": {
        "total_assets": "资产总计",
        "total_current_assets": "流动资产合计",
        "total_non_current_assets": "非流动资产合计",
        "cash_and_equivalents": "货币资金",
        "accounts_receivable": "应收账款",
        "total_liabilities": "负债合计",
        "total_equity": ("所有者权益(或股东权益)合计", "股东权益合计", "所有者权益合计"),
        "equity_attributable": ("归属于母公司股东权益合计", "归属于母公司股东的权益"),
    },
    "cash_flow": {
        "net_operating_cash_flow": "经营活动产生的现金流量净额",
        "net_investing_cash_flow": "投资活动产生的现金流量净额",
        "net_financing_cash_flow": "筹资活动产生的现金流量净额",
        "capex": (
            "购建固定资产、无形资产和其他长期资产所支付的现金",
            "购建固定资产、无形资产和其他长期资产支付的现金",
        ),
        "net_cash_change": "现金及现金等价物净增加额",
    },
    "shares": {"total_shares": "总股本", "float_shares": "人民币普通股"},
}


def as_date(value) -> date | None:
    try:
        return datetime.fromisoformat(str(value).strip()).date()
    except ValueError:
        return None


def number(value) -> float | None:
    try:
        result = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return result if isfinite(result) else None


def _shares(value, multiplier=10_000) -> int | None:
    try:
        amount = Decimal(str(value)) * multiplier
    except DecimalException:
        return None
    if not amount.is_finite() or not 0 <= amount < 2**63 or amount != amount.to_integral_value():
        return None
    return int(amount)


def _valid_float(count: int | None, total: int | None) -> int | None:
    if count is not None and total is not None and count > total:
        return None
    return count


def _float_shares(row: dict) -> int | None:
    listed_a = _shares(row.get("人民币普通股"))
    if listed_a is not None:
        return listed_a
    # 已流通股份 also includes foreign shares. A missing class is not evidence of zero.
    if all(number(row.get(key)) == 0 for key in ("境外上市外资股-H股", "境内上市外资股-B股")):
        return _shares(row.get("已流通股份"))
    return None


def normalize(table: str, symbol: str, row: dict) -> dict:
    if table not in FIELDS:
        raise ValueError("不支持的财务表")
    period_key = {"metrics": "REPORT_DATE", "shares": "变动日期"}.get(table, "报告日")
    announcement = as_date(row.get("NOTICE_DATE" if table == "metrics" else "公告日期"))
    update = row.get("UPDATE_DATE" if table == "metrics" else "更新日期")
    # Sina can republish old reports with a later 公告日期. Never borrow an earlier
    # date from a different dataset to make that version available sooner.
    revision = str(update).strip() if as_date(update) else None
    result = {
        "symbol": symbol,
        "asset_type": "stock",
        "period_end": as_date(row.get(period_key)),
        "announce_date": announcement,
        "revision_date": revision,
        "observed_at": datetime.now(UTC),
    }
    if table == "shares":
        total = _shares(row.get("总股本"))
        result.update(total_shares=total, float_shares=_valid_float(_float_shares(row), total))
        return result
    for field, keys in FIELDS[table].items():
        value = None
        for key in (keys,) if isinstance(keys, str) else keys:
            value = number(row.get(key))
            if value is not None:
                break
        if value is not None and table == "metrics" and field in _PERCENTAGES:
            value /= 100
        result[field] = value
    return result


def _complete_float_shares(ak, symbol: str, rows: list[dict]) -> None:
    missing = [r for r in rows if r["period_end"] and r["float_shares"] is None]
    if not missing:
        return
    # Eastmoney lists shares in units, not 万股. Ambiguous corrections stay null.
    evidence = {}
    for item in ak.stock_zh_a_gbjg_em(symbol=symbol).to_dict("records"):
        day = as_date(item.get("变更日期"))
        count = _shares(item.get("已上市流通A股"), multiplier=1)
        if day and count is not None:
            evidence.setdefault(day, set()).add(count)
    for row in missing:
        counts = evidence.get(row["period_end"], set())
        if len(counts) == 1:
            row["float_shares"] = _valid_float(next(iter(counts)), row["total_shares"])
            row["observed_at"] = datetime.now(UTC)


def fetch_financials(table: str, symbol: str) -> list[dict]:
    import akshare as ak

    code, exchange = symbol.split(".")
    if table == "metrics":
        frame = ak.stock_financial_analysis_indicator_em(symbol=symbol, indicator="按报告期")
        limit = 200
    elif table == "shares":
        frame = ak.stock_share_change_cninfo(
            symbol=code, start_date="19900101", end_date=cn_today().strftime("%Y%m%d")
        )
        limit = None
    else:
        frame = ak.stock_financial_report_sina(
            symbol=exchange.lower() + code, indicator=_STATEMENTS[table]
        )
        limit = 1000
    # The pinned SDK exposes a single history page for indicators and statements.
    # An exact page cannot establish completeness. Never publish a truncated history.
    if limit and len(frame) >= limit:
        raise ValueError("财务历史达到接口上限")
    rows = []
    for raw in frame.to_dict("records"):
        if raw.get("SECUCODE", symbol) != symbol or raw.get("证券代码", code) != code:
            raise ValueError("证券代码不一致")
        if raw.get("CURRENCY", raw.get("币种", "CNY")) != "CNY":
            raise ValueError("财务币种不是人民币")
        rows.append(normalize(table, symbol, raw))
    if table == "shares":
        _complete_float_shares(ak, symbol, rows)
    return rows
