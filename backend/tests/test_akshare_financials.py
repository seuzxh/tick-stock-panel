"""Offline tests of AKShare field semantics and worker boundaries."""

from datetime import UTC, date, datetime

import polars as pl
import pytest

from app.data_providers.base import ProviderRequestError
from app.plugins.akshare.financials import normalize
from app.plugins.akshare.provider import Provider


def test_bank_and_industrial_columns():
    for field in ("归属于母公司的净利润", "归属于母公司所有者的净利润"):
        r = normalize(
            "income",
            "000001.SZ",
            {"报告日": "20240930", "公告日期": "20241030", field: 45, "净利润": 51},
        )
        assert (r["net_income_attributable"], r["net_income"]) == (45, 51)


def test_shares_unit_and_dates():
    r = normalize(
        "shares",
        "000001.SZ",
        {
            "变动日期": "2024-12-31",
            "公告日期": "2025-03-15",
            "总股本": "1940591.8198",
            "已流通股份": "1940557.1850",
            "境外上市外资股-H股": 0,
            "境内上市外资股-B股": 0,
        },
    )
    assert (r["total_shares"], r["float_shares"]) == (19405918198, 19405571850)
    assert str(r["period_end"]) == "2024-12-31" and str(r["announce_date"]) == "2025-03-15"


def test_metrics_percentage_levels_and_update_precision():
    before = datetime.now(UTC)
    r = normalize(
        "metrics",
        "600519.SH",
        {
            "REPORT_DATE": "2025-09-30 00:00:00",
            "NOTICE_DATE": "2025-10-30",
            "UPDATE_DATE": "2026-10-31 18:42:13",
            "ROEJQ": 0.5,
            "PARENTNETPROFITTZ": -5,
            "BPS": 200.5,
            "JYXJLYYSR": 0.62,
            "XSMLL": float("nan"),
        },
    )
    assert r["period_end"] == date(2025, 9, 30)
    assert r["announce_date"] == date(2025, 10, 30)
    assert r["revision_date"] == "2026-10-31 18:42:13"
    assert before <= r["observed_at"] <= datetime.now(UTC)
    assert (r["roe"], r["net_income_yoy"], r["bps"]) == (0.005, -0.05, 200.5)
    assert r["operating_cash_to_revenue"] == 0.62
    assert r["gross_margin"] is None and r["roa"] is None


def test_statement_does_not_backdate_revised_values():
    r = normalize(
        "income",
        "600519.SH",
        {
            "报告日": "20250930",
            "公告日期": "20261031",
            "更新日期": "2026-10-30T21:10:04",
            "NOTICE_DATE": "2025-10-30",
            "营业收入": 234.50,
            "营业总收入": 300,
            "净利润": 0,
        },
    )
    assert r["announce_date"] == date(2026, 10, 31)
    assert r["revision_date"] == "2026-10-30T21:10:04"
    assert (r["revenue"], r["net_income"], r["net_income_attributable"]) == (234.50, 0, None)


@pytest.mark.parametrize("amount", ["1.00001", "NaN", "-1", None, "Infinity"])
def test_uncertain_shares_are_not_rounded_or_assumed_to_be_a_shares(amount):
    r = normalize("shares", "000001.SZ", {"总股本": amount, "已流通股份": 100})
    assert r["total_shares"] is None and r["float_shares"] is None
    assert r["period_end"] is None and r["announce_date"] is None


@pytest.fixture
def sdk(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(tmp_path))
    (tmp_path / "akshare.py").write_text(
        """
class Frame(list):
    def to_dict(self, orient):
        assert orient == "records"
        return list(self)

def stock_financial_analysis_indicator_em(symbol, indicator):
    assert indicator == "按报告期"
    if symbol == "601001.SH":
        return Frame([{"REPORT_DATE": "20240930", "BPS": 3}] * 200)
    if symbol == "601002.SH":
        return Frame([{"REPORT_DATE": "20240930", "BPS": 3, "SECUCODE": "600519.SH"}])
    if symbol == "600000.SH":
        raise RuntimeError("secret")
    if symbol == "920001.BJ":
        return Frame()
    latest = "20241231" if symbol == "600519.SH" else "20240930"
    return Frame([
        {"REPORT_DATE": "20240630", "NOTICE_DATE": "20240801", "BPS": 12},
        {"REPORT_DATE": "not-a-date", "BPS": 60},
        {"REPORT_DATE": latest, "NOTICE_DATE": "20250115", "BPS": 20},
        {"REPORT_DATE": "20250331", "BPS": float("nan")},
    ])

def stock_financial_report_sina(symbol, indicator):
    assert symbol == "sh600519"
    return Frame([{"报告日":"20240930","公告日期":"20241030", **{
        "利润表": {"营业收入": 8000},
        "资产负债表": {"资产总计": 200000, "所有者权益(或股东权益)合计": 120000},
        "现金流量表": {"经营活动产生的现金流量净额": -230},
    }[indicator]}])

def stock_share_change_cninfo(symbol, start_date, end_date):
    if symbol == "600519":
        return Frame([{"变动日期": "20241231", "总股本": 100, "已流通股份": 80}])
    assert symbol == "000001" and start_date <= "20240930" and end_date >= "20241231"
    return Frame([{"证券代码":symbol, "变动日期": day, "公告日期":"20250315",
        "总股本":100, "已流通股份":90, "境外上市外资股-H股":30}
        for day in ("20240930", "20241231")])

def stock_zh_a_gbjg_em(symbol):
    if symbol == "600519.SH":
        return Frame([{"变更日期": "20241231", "已上市流通A股": 1100000}])
    assert symbol == "000001.SZ"
    return Frame([{"变更日期":"20241231", "已上市流通A股":600000},
                  {"变更日期":"20240929", "已上市流通A股":500000}])

def stock_profile_cninfo(symbol):
    assert symbol == "000001"
    return Frame([{"A股代码":symbol,"所属市场":"深交所主板","公司名称":"样本银行",
                   "上市日期":"1991-04-03","主营业务":"零售金融"}])

def stock_zygc_em(symbol):
    assert symbol == "SZ000001"
    return Frame([{"股票代码":"000001","报告日期":"20240630","分类类型":"按产品分类",
                   "主营构成":"零售","主营收入":250,"收入比例":0.35}])
""",
        encoding="utf-8",
    )
    return Provider()


def test_latest_valid_period_is_per_security_and_full_history_is_sorted(sdk):
    symbols = ["000001.SZ", "600519.SH"]
    latest = sdk.get_financials("metrics", symbols, latest_only=True)
    assert dict(latest.select("symbol", "period_end").rows()) == {
        "000001.SZ": date(2024, 9, 30),
        "600519.SH": date(2024, 12, 31),
    }
    history = sdk.get_financials("metrics", symbols[:1], latest_only=False)
    assert history["period_end"].to_list() == [date(2024, 9, 30), date(2024, 6, 30)]
    assert latest["asset_type"].to_list() == ["stock", "stock"]


@pytest.mark.parametrize(
    ("table", "field", "amount"),
    [
        ("income", "revenue", 8000),
        ("balance_sheet", "total_equity", 120000),
        ("cash_flow", "net_operating_cash_flow", -230),
    ],
)
def test_sina_statement_units_and_routing(sdk, table, field, amount):
    df = sdk.get_financials(table, ["600519.SH"], latest_only=True)
    assert df[field].item() == amount
    assert df.schema == sdk.get_financials(table, [], latest_only=False).schema


def test_mixed_share_classes_require_same_date_listed_a_evidence(sdk):
    df = sdk.get_financials("shares", ["000001.SZ"], latest_only=False)
    assert df["total_shares"].to_list() == [1000000, 1000000]
    assert df["float_shares"].to_list() == [600000, None]
    assert df.schema["float_shares"] == pl.Int64
    assert df.schema["announce_date"] == pl.Date


def test_profile_includes_dated_segments_and_checks_market(sdk):
    profile = sdk.get_profile("000001.SZ")
    assert profile["listing_date"] == date(1991, 4, 3)
    assert (profile["company_name"], profile["main_business"]) == ("样本银行", "零售金融")
    (segment,) = profile["business_segments"]
    assert (segment["period_end"], segment["revenue_ratio"]) == (date(2024, 6, 30), 0.35)
    with pytest.raises(ProviderRequestError, match=r"000001\.SH"):
        sdk.get_profile("000001.SH")


def test_typed_empty_error_and_cancel(sdk):
    empty = sdk.get_financials("metrics", [], latest_only=True)
    assert empty.is_empty() and empty.schema["roe"] == pl.Float64
    assert sdk.get_financials("metrics", ["920001.BJ"], latest_only=True).schema == empty.schema
    with pytest.raises(ValueError):
        sdk.get_financials("unknown", [], latest_only=True)
    with pytest.raises(ProviderRequestError, match=r"metrics.*600000\.SH") as exc:
        sdk.get_financials("metrics", ["600000.SH"], latest_only=True)
    assert "secret" not in str(exc.value)
    sdk.close()
    with pytest.raises(ProviderRequestError, match="取消"):
        sdk.get_profile("000001.SZ")
    with pytest.raises(ProviderRequestError, match="取消"):
        sdk.get_financials("income", ["600519.SH"], latest_only=False)


@pytest.mark.parametrize("symbol", ["601001.SH", "601002.SH"])
def test_history_rejects_capped_response_and_mismatched_symbol(sdk, symbol):
    with pytest.raises(ProviderRequestError, match="metrics"):
        sdk.get_financials("metrics", [symbol], latest_only=False)


def test_conflicting_share_evidence_is_never_used(sdk):
    df = sdk.get_financials("shares", ["600519.SH"], latest_only=False)
    assert df["float_shares"].item() is None
    r = normalize(
        "shares",
        "000001.SZ",
        {
            "总股本": 90,
            "已流通股份": 100,
            "境外上市外资股-H股": 0,
            "境内上市外资股-B股": 0,
        },
    )
    assert r["float_shares"] is None


def test_listed_a_shares_take_precedence_over_mixed_total():
    r = normalize(
        "shares",
        "600519.SH",
        {
            "总股本": 100,
            "人民币普通股": 30,
            "已流通股份": 90,
            "境外上市外资股-H股": 60,
        },
    )
    assert r["float_shares"] == 300000


def test_missing_update_is_not_a_verified_revision_date():
    r = normalize("cash_flow", "600519.SH", {"报告日": "20240930", "公告日期": "20241030"})
    assert r["revision_date"] is None
