from types import SimpleNamespace

import polars as pl
import pytest

from app.api import financials


def test_offline_history_is_readable_without_sync(tmp_path, monkeypatch):
    state = SimpleNamespace(repo=SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path)), capabilities=None)
    request = SimpleNamespace(app=SimpleNamespace(state=state))
    path = tmp_path / "financials" / "metrics" / "part.parquet"
    path.parent.mkdir(parents=True)
    pl.DataFrame({"symbol": ["600519.SH"], "eps": [1.0]}).write_parquet(path)
    monkeypatch.setattr(financials, "_financial_allowed", lambda _: False)
    monkeypatch.setattr(financials.ai_reports, "list_reports", lambda: [{"summary": "historical"}])
    assert financials.financial_status(request)["available"]
    assert financials.get_metrics(request, "600519.SH")["data"] == [{"symbol": "600519.SH", "eps": 1.0}]
    assert financials.list_reports(request)["reports"] == [{"summary": "historical"}]
    from app.data_providers.runtime import CapabilityDenied
    with pytest.raises(CapabilityDenied):
        financials.sync_table(request, "metrics")
