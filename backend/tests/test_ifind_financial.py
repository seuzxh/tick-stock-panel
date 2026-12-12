"""Exercise unpublished iFinD financial adapters through HTTP and version publication."""

import json
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import httpx
import polars as pl
import pytest

from app.data_providers import rate_limits, registry
from app.data_providers.runtime import CapabilitySet
from app.plugins.ifind import provider
from app.plugins.ifind.client import IFindClient, IFindError
from app.services import financial_sync as sync
from app.services import preferences
from app.services.financial_versions import daily_versions, load_versions, select_known

AS_OF = date(2026, 12, 11)
DISCLOSURE = "ths_regular_report_actual_dd_stock"
BALANCE = {
    "ths_total_assets_stock": ("total_assets", 298944579918.70),
    "ths_total_current_assets_stock": ("total_current_assets", None),
    "ths_total_noncurrent_assets_stock": ("total_non_current_assets", 47217905282.04),
    "ths_currency_fund_stock": ("cash_and_equivalents", 59295822956.89),
    "ths_account_receivable_stock": ("accounts_receivable", None),
    "ths_total_liab_stock": ("total_liabilities", 56933264798.10),
    "ths_total_owner_equity_stock": ("total_equity", 242011315120.60),
}
CASH_FLOW = {
    "ths_ncf_from_oa_stock": ("net_operating_cash_flow", 92463692168.43),
    "ths_ncf_from_ia_stock": ("net_investing_cash_flow", -1785202630.71),
    "ths_ncf_from_fa_stock": ("net_financing_cash_flow", -71067506484.81),
    "ths_cash_paid_for_assets_stock": ("capex", 4678712053.56),
    "ths_net_increase_in_cce_stock": ("net_cash_change", 19609900305.36),
}
INCOME = {
    "ths_revenue_stock": ("revenue", 170899152276.34),
    "ths_operating_cost_stock": ("operating_cost", 13789482367.98),
    "ths_sales_fee_stock": ("selling_expense", 5639300059.49),
    "ths_manage_fee_stock": ("admin_expense", 9315650060.38),
    "ths_rad_cost_sum_stock": ("rd_expense", 218375472.87),
    "ths_op_stock": ("operating_profit", 119688579453.23),
    "ths_total_profit_stock": ("total_profit", 119638578194.46),
    "ths_income_tax_cost_stock": ("income_tax", 30303850168.56),
    "ths_np_stock": ("net_income", 89334728025.90),
    "ths_np_atoopc_stock": ("net_income_attributable", 86228146421.62),
    "ths_basic_eps_stock": ("basic_eps", 68.64),
}
STATEMENT_FORMAT = "ths_statement_format_stock"
BANK_INTEREST = "ths_interest_payout_stock"
GENERAL_INTEREST = "ths_finance_cost_interest_fee_stock"
SH, SZ = "600519.SH", "000001.SZ"


@pytest.fixture
def mock_http(monkeypatch):
    calls = []
    refreshes = []
    clock = SimpleNamespace(today=AS_OF, readings=[], elapsed=0.0, slots=[])

    def snapshot():
        clock.readings.append(clock.today)
        return clock.today

    def sleep(seconds):
        clock.elapsed += seconds

    monkeypatch.setattr(provider, "cn_today", snapshot)
    monkeypatch.setattr(rate_limits, "_next_slot", {})
    monkeypatch.setattr(rate_limits, "time", SimpleNamespace(monotonic=lambda: clock.elapsed, sleep=sleep))

    def connect(respond):
        def handle(request):
            assert request.method == "POST"
            if request.url.path.endswith("/get_access_token"):
                refreshes.append(True)
                return httpx.Response(200, json={"data": {"access_token": "fixture-access"}})
            assert str(request.url) == "https://quantapi.51ifind.com/api/v1/basic_data_service"
            body = json.loads(request.content)
            calls.append(body)
            clock.slots.append(clock.elapsed)
            symbols = body["codes"].split(",")
            period = body["indipara"][0]["indiparams"][0]
            result = respond(request, symbols, period)
            return result if isinstance(result, httpx.Response) else httpx.Response(200, json=result)

        return IFindClient(transport=httpx.MockTransport(handle), refresh_token="fixture-refresh")

    return SimpleNamespace(connect=connect, calls=calls, refreshes=refreshes, clock=clock)


def report(symbol, period, fields=BALANCE, *, absent=False, **overrides):
    values = {indicator: [None if absent else value] for indicator, (_, value) in fields.items()}
    publish_date = date.fromisoformat(period) + timedelta(days=1)
    values[DISCLOSURE] = [None if absent else publish_date.strftime("%Y%m%d")]
    return {"thscode": symbol, "table": {**values, **overrides}}


def response(*groups):
    return {"errorcode": 0, "tables": list(groups)}


def income_report(symbol, period, *, statement_format="一般企业", general=14474584.09, bank=105127802.03):
    group = report(symbol, period, INCOME)
    group["table"].update({
        STATEMENT_FORMAT: [statement_format],
        GENERAL_INTEREST: [general],
        BANK_INTEREST: [bank],
    })
    return group


def requested_periods(mock_http):
    return [body["indipara"][0]["indiparams"][0] for body in mock_http.calls]


@pytest.mark.parametrize(("table", "fields"), [("balance_sheet", BALANCE), ("cash_flow", CASH_FLOW)])
def test_exact_wire_mapping_and_amounts(mock_http, table, fields):
    def respond(_request, symbols, period):
        return response(*(report(s, period, fields) for s in reversed(symbols)))

    with mock_http.connect(respond) as client:
        frame = provider.Provider(client=client).get_financials(table, [SH, SZ, SH])
    assert mock_http.calls == [{
        "codes": f"{SH},{SZ}",
        "indipara": [
            *({"indicator": code, "indiparams": ["20260930", "1"]} for code in fields),
            {"indicator": DISCLOSURE, "indiparams": ["20260930"]},
        ],
    }]
    assert mock_http.refreshes == [True]
    assert frame.to_dicts() == [{
        "symbol": symbol,
        "period_end": "2026-09-30",
        "announce_date": "2026-10-01",
        **dict(fields.values()),
    } for symbol in [SH, SZ]]
    assert all(frame.schema[column] == pl.Float64 for column, _ in fields.values())


def test_latest_skips_only_explicit_absence_and_removes_completed_symbols(mock_http):
    def respond(_request, symbols, period):
        return response(*(report(s, period, absent=s == SH and period == "20260930") for s in symbols))

    with mock_http.connect(respond) as client:
        frame = provider.Provider(client=client).get_financials("balance_sheet", [SH, SZ])
    assert [body["codes"] for body in mock_http.calls] == [f"{SH},{SZ}", SH]
    assert requested_periods(mock_http) == ["20260930", "20260630"]
    assert set(frame.select("symbol", "period_end").iter_rows()) == {
        (SH, "2026-06-30"), (SZ, "2026-09-30"),
    }


def test_history_stops_at_eight_valid_reports_per_symbol(mock_http):
    def respond(_request, symbols, period):
        return response(*(report(s, period, absent=s == SZ and period == "20260630") for s in symbols))

    with mock_http.connect(respond) as client:
        frame = provider.Provider(client=client).get_financials("balance_sheet", [SH, SZ], latest_only=False)
    assert requested_periods(mock_http) == [
        "20260930", "20260630", "20260331", "20251231", "20250930",
        "20250630", "20250331", "20241231", "20240930",
    ]
    assert mock_http.calls[-1]["codes"] == SZ
    assert frame.filter(pl.col("symbol") == SH)["period_end"].to_list() == [
        "2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31", "2025-09-30",
        "2025-06-30", "2025-03-31", "2024-12-31",
    ]
    assert frame.filter(pl.col("symbol") == SZ).height == 8
    assert mock_http.refreshes == [True]


def test_history_returns_one_to_seven_periods_only_after_full_empty_scan(mock_http):
    valid_periods = {"20260930", "20260630", "20260331"}

    def respond(_request, symbols, period):
        return response(report(SH, period, absent=period not in valid_periods))

    with mock_http.connect(respond) as client:
        frame = provider.Provider(client=client).get_financials("balance_sheet", [SH], latest_only=False)

    assert frame.height == 3
    assert set(frame["period_end"]) == {"2026-09-30", "2026-06-30", "2026-03-31"}
    assert len(requested_periods(mock_http)) == 20


def test_history_all_explicitly_empty_reports_returns_empty(mock_http):
    def respond(_request, symbols, period):
        return response(report(SH, period, absent=True))

    with mock_http.connect(respond) as client:
        frame = provider.Provider(client=client).get_financials("balance_sheet", [SH], latest_only=False)

    assert frame.is_empty()
    assert len(requested_periods(mock_http)) == 20


def test_history_missing_disclosure_invalidates_previously_collected_periods(mock_http):
    valid_periods = {"20260930", "20260630", "20260331", "20251231", "20250930", "20250630", "20250331"}

    def respond(_request, symbols, period):
        if period in valid_periods:
            return response(report(SH, period))
        group = report(SH, period)
        group["table"][DISCLOSURE] = [None]
        return response(group)

    with mock_http.connect(respond) as client, pytest.raises(IFindError):
        provider.Provider(client=client).get_financials("balance_sheet", [SH], latest_only=False)

    assert len(requested_periods(mock_http)) == 8


def test_permission_error_does_not_publish_partial_history(mock_http):
    valid_periods = {"20260930", "20260630", "20260331", "20251231", "20250930", "20250630", "20250331"}

    def respond(_request, symbols, period):
        if period in valid_periods:
            return response(report(SH, period))
        return httpx.Response(403, json={"errorcode": 0})

    with mock_http.connect(respond) as client, pytest.raises(IFindError):
        provider.Provider(client=client).get_financials("balance_sheet", [SH], latest_only=False)

    assert len(requested_periods(mock_http)) == 8


@pytest.mark.parametrize(("today", "newest", "oldest"), [
    (date(2026, 9, 30), "20260630", "20210930"),
    (date(2026, 10, 1), "20260930", "20211231"),
    (date(2026, 1, 1), "20251231", "20210331"),
])
def test_snapshot_and_twenty_completed_quarters_bound(mock_http, today, newest, oldest):
    mock_http.clock.today = today

    def respond(_request, symbols, period):
        mock_http.clock.today += timedelta(days=90)
        return response(report(symbols[0], period, absent=True))

    with mock_http.connect(respond) as client:
        assert provider.Provider(client=client).get_financials("balance_sheet", [SH]).is_empty()
    periods = requested_periods(mock_http)
    assert mock_http.clock.readings == [today]
    assert len(periods) == 20
    assert periods == sorted(set(periods), reverse=True)
    assert (periods[0], periods[-1]) == (newest, oldest)


@pytest.mark.parametrize("value", [[], [1, 2], 1, [True], ["1"], [10**400]])
def test_invalid_financial_field_fails_current_symbol(mock_http, value):
    def respond(_request, symbols, period):
        return response(report(symbols[0], period, ths_total_assets_stock=value))

    with mock_http.connect(respond) as client, pytest.raises(IFindError, match="无效响应"):
        provider.Provider(client=client).get_financials("balance_sheet", [SH])
    assert requested_periods(mock_http) == ["20260930"]


@pytest.mark.parametrize("date_value", [None, "2026-10-01", "20261131", "20260929", "20261212", 20261001])
def test_date_must_prove_publication_for_requested_period(mock_http, date_value):
    def respond(_request, symbols, period):
        mock_http.clock.today += timedelta(days=1)
        return response(report(symbols[0], period, **{DISCLOSURE: [date_value]}))

    with mock_http.connect(respond) as client, pytest.raises(IFindError, match="无效响应"):
        provider.Provider(client=client).get_financials("balance_sheet", [SH])
    assert requested_periods(mock_http) == ["20260930"]


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity"])
def test_nonfinite_amounts_are_rejected(mock_http, number):
    def respond(_request, symbols, period):
        payload = response(report(symbols[0], period, ths_total_assets_stock=["nonfinite"]))
        return httpx.Response(200, content=json.dumps(payload).replace('"nonfinite"', number))

    with mock_http.connect(respond) as client, pytest.raises(IFindError, match="无效响应"):
        provider.Provider(client=client).get_financials("balance_sheet", [SH])


@pytest.mark.parametrize("failure", [
    "missing_key", "missing_disclosure", "null_table", "all_values_null_with_date",
    "missing_group", "duplicate_group", "unknown_symbol", "non_list_groups",
])
def test_malformed_response_is_never_report_absence(mock_http, failure):
    def respond(_request, symbols, period):
        group = report(symbols[0], period, absent=True)
        if failure == "missing_key":
            del group["table"]["ths_total_assets_stock"]
        elif failure == "missing_disclosure":
            del group["table"][DISCLOSURE]
        elif failure == "null_table":
            group["table"] = None
        elif failure == "all_values_null_with_date":
            group["table"][DISCLOSURE] = ["20261001"]
        elif failure == "missing_group":
            return response()
        elif failure == "duplicate_group":
            return response(group, group)
        elif failure == "unknown_symbol":
            return response(group, report(SZ, period))
        else:
            return {"errorcode": 0, "tables": group}
        return response(group)

    with mock_http.connect(respond) as client, pytest.raises(IFindError, match="无效响应"):
        provider.Provider(client=client).get_financials("balance_sheet", [SH])
    assert requested_periods(mock_http) == ["20260930"]


@pytest.mark.parametrize("failure", ["absent_group", "duplicate_group", "malformed_group"])
def test_incomplete_symbol_loses_previously_collected_reports(mock_http, failure):
    def respond(_request, symbols, period):
        good = [report(s, period) for s in symbols if s != SH]
        if SH in symbols:
            if period != "20260630":
                good.append(report(SH, period))
            elif failure == "duplicate_group":
                good.extend([report(SH, period)] * 2)
            elif failure == "malformed_group":
                good.append(report(SH, period, ths_total_assets_stock=[True]))
        return response(*good)

    with mock_http.connect(respond) as client:
        frame = provider.Provider(client=client).get_financials("balance_sheet", [SH, SZ], latest_only=False)
    assert frame.height == 8 and set(frame["symbol"]) == {SZ}
    assert all(body["codes"] == SZ for body in mock_http.calls[2:])


def test_timeout_in_one_batch_allows_other_batches_to_complete(mock_http):
    symbols = [f"600{i:03d}.SH" for i in range(51)]

    def respond(request, chunk, period):
        if len(chunk) == 50:
            raise httpx.ReadTimeout("fixture timeout", request=request)
        return response(report(chunk[0], period))

    with mock_http.connect(respond) as client:
        frame = provider.Provider(client=client).get_financials("balance_sheet", symbols)
    assert frame["symbol"].to_list() == symbols[-1:]
    assert [len(body["codes"].split(",")) for body in mock_http.calls] == [50, 1]
    assert mock_http.clock.slots == pytest.approx([0.0, 0.125])


@pytest.mark.parametrize(("status", "errorcode"), [(401, None), (403, None), (429, None), (200, -4400)])
def test_permission_or_quota_stops_later_requests(mock_http, status, errorcode):
    symbols = [f"600{i:03d}.SH" for i in range(51)]

    def respond(_request, _chunk, _period):
        return httpx.Response(status, json={"errorcode": errorcode, "errmsg": "private-vendor-detail"})

    with mock_http.connect(respond) as client, pytest.raises(IFindError) as error:
        provider.Provider(client=client).get_financials("balance_sheet", symbols)
    assert "private-vendor-detail" not in str(error.value)
    assert len(mock_http.calls) == 1


def test_quota_after_completed_batch_stops_fetch(mock_http):
    symbols = [f"600{i:03d}.SH" for i in range(101)]

    def respond(_request, chunk, period):
        if chunk[0] == symbols[50]:
            return {"errorcode": -4400}
        return response(*(report(s, period) for s in chunk))

    with mock_http.connect(respond) as client, pytest.raises(IFindError) as error:
        provider.Provider(client=client).get_financials("balance_sheet", symbols)
    assert error.value.error_code == -4400
    assert len(mock_http.calls) == 2


@pytest.mark.parametrize("symbol", ["835185.BJ", "835185.NQ", "510300.SH", "399001.SZ", "600519.sh", "600519"])
def test_unsupported_symbol_is_rejected_explicitly(mock_http, symbol):
    with (
        mock_http.connect(lambda *_: pytest.fail("unexpected request")) as client,
        pytest.raises(ValueError, match=r"不支持.*标的"),
    ):
        provider.Provider(client=client).get_financials("balance_sheet", [SH, symbol])
    assert mock_http.refreshes == []


def test_current_bj_symbol_uses_same_financial_contract(mock_http):
    bj = "920185.BJ"

    def respond(_request, symbols, period):
        return response(report(SH, period), report(bj, period))

    with mock_http.connect(respond) as client:
        frame = provider.Provider(client=client).get_financials("balance_sheet", [SH, bj])

    assert set(frame["symbol"]) == {SH, bj}
    assert mock_http.calls[0]["codes"] == f"{SH},{bj}"


@pytest.mark.parametrize("table", ["unknown"])
def test_unsupported_table_is_rejected_explicitly(mock_http, table):
    with (
        mock_http.connect(lambda *_: pytest.fail("unexpected request")) as client,
        pytest.raises(ValueError, match=r"不支持.*财务表"),
    ):
        provider.Provider(client=client).get_financials(table, [SH])
    assert mock_http.refreshes == []


def test_shares_returns_empty_and_preserves_existing_storage(mock_http):
    with mock_http.connect(lambda *_: pytest.fail("unexpected request")) as client:
        assert provider.Provider(client=client).get_financials("shares", [SH]).is_empty()
    assert mock_http.refreshes == []


def test_income_mapping_selects_interest_by_statement_format(mock_http):
    def respond(_request, symbols, period):
        return response(
            income_report(SH, period),
            income_report(SZ, period, statement_format="商业银行", general=None),
        )

    with mock_http.connect(respond) as client:
        frame = provider.Provider(client=client).get_financials("income", [SH, SZ])

    rows = {row["symbol"]: row for row in frame.to_dicts()}
    assert rows[SH]["financial_expense"] == 14474584.09
    assert rows[SZ]["financial_expense"] == 105127802.03
    assert rows[SH]["revenue"] == 170899152276.34
    assert rows[SH]["basic_eps"] == 68.64
    indicators = mock_http.calls[0]["indipara"]
    assert {"indicator": STATEMENT_FORMAT, "indiparams": ["20260930"]} in indicators
    assert {"indicator": GENERAL_INTEREST, "indiparams": ["20260930", "1"]} in indicators
    assert {"indicator": BANK_INTEREST, "indiparams": ["20260930", "1"]} in indicators


@pytest.mark.parametrize("statement_format", ["证券公司", "保险公司", None, ""])
def test_unverified_income_format_keeps_other_fields_and_null_interest(mock_http, statement_format):
    def respond(_request, symbols, period):
        return response(income_report(SH, period, statement_format=statement_format))

    with mock_http.connect(respond) as client:
        frame = provider.Provider(client=client).get_financials("income", [SH])

    row = frame.row(0, named=True)
    assert row["financial_expense"] is None
    assert row["net_income"] == 89334728025.90


def test_income_unknown_format_still_validates_interest_shape(mock_http):
    def respond(_request, symbols, period):
        group = income_report(SH, period, statement_format="证券公司")
        group["table"][GENERAL_INTEREST] = ["not-a-number"]
        return response(group)

    with mock_http.connect(respond) as client, pytest.raises(IFindError, match="无效响应"):
        provider.Provider(client=client).get_financials("income", [SH])


def test_empty_input_does_not_request(mock_http):
    with mock_http.connect(lambda *_: pytest.fail("unexpected request")) as client:
        assert provider.Provider(client=client).get_financials("balance_sheet", []).is_empty()
    assert mock_http.refreshes == []


def test_sync_publishes_only_complete_symbols_with_actual_observation(mock_http, tmp_path, monkeypatch):
    complete = False
    observation = datetime(2026, 12, 10, 16, 30, tzinfo=UTC)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return observation.astimezone(tz)

    def respond(_request, symbols, period):
        groups = []
        for symbol in symbols:
            group = report(symbol, period)
            if symbol == SH and not complete and period != "20260930":
                group["table"]["ths_total_assets_stock"] = [True]
            groups.append(group)
        return response(*groups)

    catalog = tmp_path / "instruments" / "instruments.parquet"
    catalog.parent.mkdir()
    pl.DataFrame({"symbol": [SH, SZ]}).write_parquet(catalog)
    monkeypatch.setattr(sync, "datetime", Clock)
    with mock_http.connect(respond) as client:
        adapter = provider.Provider(client=client)
        monkeypatch.setattr(registry, "require_provider", lambda _: adapter)
        monkeypatch.setattr(preferences, "get_financial_provider", lambda: adapter.name)

        assert sync.sync_balance_sheet(tmp_path, CapabilitySet()) == 8
        state = sync.table_coverage(tmp_path, "balance_sheet")
        assert (state["state"], state["missing"], state["succeeded"]) == ("partial", [SH], 1)
        assert len(mock_http.calls) == 8
        first_run_calls = len(mock_http.calls)
        evidence = load_versions(tmp_path, "balance_sheet")
        assert set(evidence["symbol"]) == {SZ}
        assert set(evidence["observed_at"]) == {observation}
        assert select_known(evidence, observation - timedelta(microseconds=1)).is_empty()
        assert select_known(evidence, observation).height == 8
        assert daily_versions(evidence)["_effective"].to_list() == [date(2026, 12, 12)]

        complete = True
        assert sync.sync_balance_sheet(tmp_path, CapabilitySet()) == 16
        state = sync.table_coverage(tmp_path, "balance_sheet")
        assert (state["state"], state["missing"], state["succeeded"]) == ("complete", [], 2)
        assert [call["codes"] for call in mock_http.calls[first_run_calls:]] == [SH] * 8
        assert load_versions(tmp_path, "balance_sheet").height == 16
