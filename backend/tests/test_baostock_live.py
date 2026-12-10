"""Opt-in read-only comparison against unadjusted exchange reference prices."""

import os
from datetime import date
from decimal import Decimal

import pytest

from app.plugins.baostock.provider import Provider
from app.plugins.sdk_worker import run_isolated

pytestmark = pytest.mark.skipif(os.getenv("RUN_BAOSTOCK_LIVE") != "1", reason="requires anonymous BaoStock access")


def _raw_references(code):
    import baostock as bs

    assert bs.login().error_code == "0"
    try:
        result = bs.query_history_k_data_plus(
            code, "date,close,preclose,tradestatus", start_date="2024-01-01", end_date="2025-12-31",
            frequency="d", adjustflag="3",
        )
        assert result.error_code == "0"
        previous = None
        references = {}
        while result.next():
            day, close, preclose, status = result.get_row_data()
            if status == "1":
                if previous is not None:
                    references[date.fromisoformat(day)] = (previous, Decimal(preclose))
                previous = Decimal(close)
        assert result.error_code == "0"
        return references
    finally:
        bs.logout()


@pytest.mark.parametrize(("symbol", "code", "dates"), [
    ("600519.SH", "sh.600519", ["2024-06-19", "2024-12-20", "2025-06-26", "2025-12-19"]),
    ("000001.SZ", "sz.000001", ["2024-06-14", "2024-10-10", "2025-06-12", "2025-10-15"]),
])
def test_live_adjusted_previous_close_matches_raw_reference(symbol, code, dates):
    provider = Provider()
    events = provider.get_adj_factors([symbol], date(2024, 1, 1), date(2025, 12, 31))
    assert events["trade_date"].to_list() == [date.fromisoformat(day) for day in dates]
    prices = run_isolated(_raw_references, code)
    for _, day, factor in events.iter_rows():
        close, reference = prices[day]
        assert abs(close / Decimal(str(factor)) - reference) <= Decimal("0.01"), (symbol, day)
    first = events["trade_date"][0]
    for _ in range(2):
        assert provider.get_adj_factors([symbol], first, first).equals(events.head(1))
    assert provider.get_adj_factors([symbol], date(2025, 1, 1), date(2025, 1, 31)).is_empty()
