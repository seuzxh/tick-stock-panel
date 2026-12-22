"""Observed cash, bonus and rights terms from the two original stock suppliers."""

from datetime import date
from decimal import Decimal

import pytest
from tivelo_contracts.errors import ErrorCode, TiveloError

pytest.importorskip("tivelo_market_cn")


def test_cash_bonus_rights_and_half_cent_are_derived_before_ratio_rounding():
    from tivelo_data.adapters.cn_ex_rights import event_ratios, terms

    first, second, third = map(date.fromisoformat, ("2025-07-01", "2025-07-02", "2025-07-03"))
    actions = {
        second: [terms("0.005", 0, 0, 0)],
        third: [terms(0, "0.1", 0, 0), terms(0, 0, "0.1", 4)],
    }
    assert event_ratios("600000.SH", actions, {first: 10, second: 10, third: 9}) == {
        second: Decimal(1),
        third: Decimal("1.153402537486"),
    }


@pytest.mark.parametrize("missing", ["before", "effective"])
def test_known_event_without_observed_raw_price_has_location(missing):
    from tivelo_data.adapters.cn_ex_rights import event_ratios, terms

    a, b = date(2025, 7, 1), date(2025, 7, 2)
    with pytest.raises(TiveloError) as exc:
        event_ratios(
            "600000.SH", {b: [terms(1, 0, 0, 0)]}, {b: 9} if missing == "before" else {a: 10}
        )
    assert exc.value.code == ErrorCode.DATA_COVERAGE_INSUFFICIENT
    assert "600000.SH" in str(exc.value) and b.isoformat() in str(exc.value)


def factor_capture(vendor, symbols):
    return {
        "expected_provider": vendor,
        "representation": "cumulative_forward",
        "baseline_date": "2025-07-01",
        "symbols": [
            {
                "symbol": s,
                "instrument_id": f"stock-{i}",
                "venue_id": "XSHG" if s.endswith(".SH") else "XSHE",
            }
            for i, s in enumerate(symbols)
        ],
        "request": {
            "dataset_id": "factors",
            "market_id": "cn.equity",
            "asset_class": "equity",
            "record_type": "adjustment_factor",
            "instrument_ids": [f"stock-{i}" for i in range(len(symbols))],
            "start": "2025-06-30T16:00:00Z",
            "end": "2025-07-03T16:00:00Z",
        },
    }


@pytest.fixture
def wire(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    from stock_factor_fixture import (
        EMPTY,
        MISSING,
        STOCK,
        tdx_replies,
    )
    from test_stock_history_sources import run

    vendor = "tdxquant"
    config = {"rpm": 60000}
    scope = factor_capture(vendor, (STOCK, EMPTY, MISSING))
    root = tmp_path / "data"
    state = SimpleNamespace(
        calls=[],
        root=root,
        scope=scope,
        config=config,
        vendor=vendor,
        key="local-tdx-a",
    )
    monkeypatch.setenv("TDXQUANT_API_KEY", state.key)
    state.run = lambda op, *rest: run(root, f"{op}-{vendor}-factors", config, scope, *rest)
    pytest.importorskip("tdxaidata")
    from stock_history_fixture import install_tdx_transport

    state.log, state.data = install_tdx_transport(tmp_path, monkeypatch, {})
    state.replies = tdx_replies()
    state.data.write_text(json.dumps(state.replies))
    try:
        yield state
    finally:
        pass


@pytest.mark.parametrize("representation", ["event_ratio", "cumulative_forward"])
def test_independent_plan_import_and_observed_coverage(
    wire, tmp_path, capsys, caplog, representation
):
    import json
    from datetime import UTC, datetime
    from pathlib import Path

    from stock_factor_fixture import STOCK
    from tivelo_contracts.data import HistoryQuery

    from tivelo_data import DataEngine

    w = wire
    w.scope["representation"] = representation
    if representation == "event_ratio":
        w.scope.pop("baseline_date")
    caplog.set_level("INFO", logger="httpx")
    assert w.run("plan") == 0
    plan = capsys.readouterr().out
    assert not w.calls and not w.root.exists() and not w.log.exists()
    assert w.key not in plan and "ex-terms.cent-halfup.ratio-dec12" in plan
    lock = tmp_path / "plan.json"
    lock.write_text(plan)
    before = datetime.now(UTC)
    assert w.run("import", "--locked-plan", str(lock)) == 0
    snapshot = json.loads(capsys.readouterr().out)["snapshot_id"]
    after = datetime.now(UTC)
    with DataEngine(w.root).open_reader(snapshot) as reader:
        ds = reader.datasets[0].contents
        assert ds.knowledge_basis == "latest_reconstruction"
        assert (ds.coverage.status, ds.coverage.completed_units, ds.coverage.requested_units) == (
            "partial",
            2,
            3,
        )
        assert [(i.instrument_id, i.reason) for i in ds.coverage.issues] == [("stock-2", "missing")]
        query = HistoryQuery(
            instrument_ids=("stock-0", "stock-1", "stock-2"),
            effective_at=w.scope["request"]["end"],
            as_of=after,
        )
        assert not reader.factors(query.model_copy(update={"as_of": before}))
        facts = reader.factors(query)
        expected = (
            [2, Decimal("1.25")] if representation == "event_ratio" else [1, 2, Decimal("2.5")]
        )
        assert [f.value for f in facts if f.instrument_id == "stock-0"] == expected
        assert [f.value for f in facts if f.instrument_id == "stock-1"] == (
            [] if representation == "event_ratio" else [1]
        )
        assert all(before <= f.available_at <= after and f.source_id == w.vendor for f in facts)
    calls = [json.loads(line) for line in w.log.read_text().splitlines()]
    assert len({p for p, _, _ in calls}) == 1 and all(not Path(d).exists() for _, d, _ in calls)
    assert calls[0][2] == [STOCK, "2025-07-01 00:00:00", "2025-07-03 00:00:00"]
    assert calls[1][2] == [STOCK, "", "2025-07-03 00:00:00", "1d", "none", 3]
    assert len(calls) == 4


@pytest.mark.parametrize(
    "failure",
    ["credentials", "rate", "price_gap", "wrong_close", "bad_rights", "duplicate", "bad_wire"],
)
def test_source_failure_never_publishes_a_partial_factor_chain(wire, capsys, monkeypatch, failure):
    import json

    from stock_factor_fixture import STOCK

    w = wire
    if failure == "credentials":
        monkeypatch.delenv("TDXQUANT_API_KEY")
    events = w.replies["replies"]["events"]
    data = w.replies["replies"]["history"][STOCK]["Value"]
    if failure == "rate":
        events[STOCK] = {"ErrorId": 429, "Error": "too many requests, local-tdx-a"}
    if failure == "price_gap":
        for k in data:
            data[k] = data[k][1:]
    if failure == "wrong_close":
        for key in ("Open", "High", "Close"):
            data[key][1] = 11
    if failure == "bad_rights":
        events[STOCK]["Value"][-1][1] = 0
    if failure == "duplicate":
        for field in ("Date", "Type", "Value"):
            events[STOCK][field].append(events[STOCK][field][-1])
    if failure == "bad_wire":
        events[STOCK]["Value"] = []
    w.data.write_text(json.dumps(w.replies))
    assert w.run("import") == 1
    error = json.loads(capsys.readouterr().err)
    assert (
        error["code"]
        == {
            "credentials": "AUTHENTICATION_FAILED",
            "rate": "RATE_LIMITED",
            "price_gap": "DATA_COVERAGE_INSUFFICIENT",
            "wrong_close": "DATA_CONFLICT",
            "bad_rights": "CONTRACT_INVALID",
            "duplicate": "DATA_CONFLICT",
            "bad_wire": "CONTRACT_INVALID",
        }[failure]
    )
    if failure == "price_gap":
        assert "2025-07-02" in error["message"] and STOCK in error["message"]
    assert w.key not in str(error) and "synthetic-object-marker" not in str(error)
    assert not list((w.root / "snapshots").glob("*.json"))
    if failure == "credentials":
        assert not w.calls and not w.log.exists()



def test_reconstructed_ratio_is_independent_of_decimal_context_and_allows_consolidation():
    from datetime import date
    from decimal import localcontext

    from tivelo_data.adapters.cn_ex_rights import event_ratios, terms

    a, b = date(2025, 7, 1), date(2025, 7, 2)
    with localcontext() as ctx:
        ctx.prec = 3
        assert event_ratios("600000.SH", {b: [terms("0.025", "-0.5", 0, 0)]}, {a: 10, b: 20})[
            b
        ] == Decimal("0.501253132832")


def test_first_ex_date_can_follow_a_long_halt(wire, capsys):
    import copy
    import json

    from stock_factor_fixture import STOCK

    from tivelo_data import DataEngine

    w = wire
    history = w.replies["replies"]["history"]
    current = history[STOCK]
    earlier = copy.deepcopy(current)
    for key, column in earlier["Value"].items():
        earlier["Value"][key] = [20250401] if key == "Date" else column[:1]
    # The one earlier row in the initial count is a suspended placeholder.
    for key in ("Open", "High", "Volume", "Amount"):
        current["Value"][key][0] = 0
    history[STOCK] = {"by_end": {"2025-07-03": current, "2025-07-01": earlier}}
    w.data.write_text(json.dumps(w.replies))
    assert w.run("import") == 0
    with DataEngine(w.root).open_reader(
        json.loads(capsys.readouterr().out)["snapshot_id"]
    ) as reader:
        assert reader.datasets[0].contents.coverage.row_count == 4
    calls = [json.loads(line) for line in w.log.read_text().splitlines()]
    assert calls[2][2][-2:] == ["none", 2600]
