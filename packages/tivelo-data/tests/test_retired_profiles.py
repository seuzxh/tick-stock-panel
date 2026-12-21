import importlib.util
from types import SimpleNamespace

import pytest

from tivelo_contracts.errors import ErrorCode, TiveloError
from tivelo_data.cli import _stock_source, main


def test_only_supported_profiles(capsys):
    with pytest.raises(SystemExit) as result:
        main(["--help"])
    help_text = capsys.readouterr().out
    assert result.value.code == 0 and "tickflow" not in help_text.lower()
    assert "fuyao" not in help_text.lower()
    assert all(x in help_text for x in ("plan-repository", "sync-http", "import-tdxquant"))
    for module in (
        "tickflow_daily", "tickflow_connection", "tickflow_factors",
        "fuyao_daily", "fuyao_factors", "legacy.fuyao_history",
    ):
        assert importlib.util.find_spec("tivelo_data." + module) is None


@pytest.mark.parametrize(
    "profile",
    ["unknown", "tickflow", "tickflow-factors", "fuyao", "fuyao-factors", "fuyao-unknown"],
)
def test_unknown_profiles_do_not_dispatch_to_a_different_adapter(profile):
    with pytest.raises(TiveloError) as error:
        _stock_source(SimpleNamespace(command="plan-" + profile))
    assert error.value.code == ErrorCode.UNSUPPORTED_CAPABILITY


@pytest.mark.parametrize("retired_source", ["tickflow", "fuyao"])
def test_retired_label_remains_readable_without_capture(
    tmp_path, make_bar, make_engine, monkeypatch, retired_source
):
    import socket

    from tivelo_contracts.data import BarQuery
    from tivelo_data import DataEngine

    row = make_bar(source_id=retired_source)
    engine, _, plan = make_engine([row], source_id=row.source_id)
    version = engine.publish(engine.sync(plan))
    snapshot = engine.create_snapshot((version.version_id,))

    def offline(*args, **kwargs):
        pytest.fail("Snapshot replay attempted an online lookup")

    monkeypatch.setattr(socket, "getaddrinfo", offline)
    monkeypatch.setattr(socket.socket, "connect", offline)
    reopened = DataEngine(tmp_path / "store")
    with reopened.open_reader(snapshot.snapshot_id) as reader:
        assert reader.manifest == snapshot
        assert reader.manifest.contents.datasets[0].version_id == version.version_id
        assert reader.bars(BarQuery(
            instrument_ids=(row.instrument_id,), timeframe="1d",
            start="2025-01-01T00:00:00Z", end="2025-02-01T00:00:00Z",
            as_of="2025-01-03T00:00:00Z",
        )) == (row,)
    assert reopened.create_snapshot((version.version_id,)) == snapshot


@pytest.mark.parametrize("clock_regresses", [False, True])
def test_factor_capture_needs_complete_warmup_and_monotonic_clock(clock_regresses):
    from datetime import UTC, date, datetime, timedelta
    from unittest.mock import Mock

    from tivelo_data.adapters.cn_factor_observation import (
        SYMBOL_DAYS_PER_REQUEST,
        CNFactorObservation,
    )

    first = date(2015, 1, 1)
    end = first + timedelta(days=SYMBOL_DAYS_PER_REQUEST + 1)
    observed = datetime(2025, 1, 1, tzinfo=UTC)
    observer = object.__new__(CNFactorObservation)
    observer.observed_at = observed
    observer.now = Mock(side_effect=[observed, observed - timedelta(seconds=int(clock_regresses))])
    observer._read_window = Mock(side_effect=[{}, {"600519.SH": {end - timedelta(days=1): 2}}])
    group = [SimpleNamespace(symbol="600519.SH")]
    if clock_regresses:
        with pytest.raises(TiveloError) as error:
            observer._group(group, first, end, Mock())
        assert error.value.code == ErrorCode.DATA_CONFLICT
    else:
        assert observer._group(group, first, end, Mock()) == {}
    assert observer._read_window.call_count == 2
