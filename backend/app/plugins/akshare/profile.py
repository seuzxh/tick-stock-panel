"""CNInfo company profile and independently dated Eastmoney business segments."""

from .financials import as_date, number


def _text(value) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def fetch_profile(symbol: str) -> dict:
    import akshare as ak

    code, exchange = symbol.split(".")
    records = ak.stock_profile_cninfo(symbol=code).to_dict("records")
    if not records:
        return {}
    (row,) = records
    market = {"SH": "上交所", "SZ": "深交所", "BJ": "北交所"}[exchange]
    if row.get("A股代码") != code or market not in str(row.get("所属市场")):
        raise ValueError("公司资料与证券身份不一致")
    segments = []
    for item in ak.stock_zygc_em(symbol=exchange + code).to_dict("records"):
        if item.get("股票代码") != code:
            raise ValueError("主营构成与证券身份不一致")
        day = as_date(item.get("报告日期"))
        if day:
            segments.append(
                {
                    "period_end": day,
                    "category": _text(item.get("分类类型")),
                    "name": _text(item.get("主营构成")),
                    "revenue": number(item.get("主营收入")),
                    "revenue_ratio": number(item.get("收入比例")),
                }
            )
    return {
        "symbol": symbol,
        "asset_type": "stock",
        "listing_date": as_date(row.get("上市日期")),
        "company_name": _text(row.get("公司名称")),
        "main_business": _text(row.get("主营业务")),
        "business_segments": segments,
    }
