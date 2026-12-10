"""CNInfo company profile and independently dated Eastmoney business segments."""

from .financials import as_date, number, request_json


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
    # stock_zygc_em raises KeyError on a successful empty list. Inspect the
    # upstream array so a missing key or transport error still fails the request.
    items = request_json(
        "https://emweb.securities.eastmoney.com/PC_HSF10/BusinessAnalysis/PageAjax",
        {"code": exchange + code},
    )["zygcfx"]
    if not isinstance(items, list):
        raise ValueError("主营构成数据格式错误")
    categories = {"1": "按行业分类", "2": "按产品分类", "3": "按地区分类"}
    for item in items:
        if item.get("SECURITY_CODE") != code:
            raise ValueError("主营构成与证券身份不一致")
        day = as_date(item.get("REPORT_DATE"))
        if day:
            segments.append(
                {
                    "period_end": day,
                    "category": categories.get(str(item.get("MAINOP_TYPE"))),
                    "name": _text(item.get("ITEM_NAME")),
                    "revenue": number(item.get("MAIN_BUSINESS_INCOME")),
                    "revenue_ratio": number(item.get("MBI_RATIO")),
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
