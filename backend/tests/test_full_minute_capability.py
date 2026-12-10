"""全量分钟归档必须具备独立的 full_minute 数据集。"""
from pathlib import Path
from types import SimpleNamespace

import polars as pl

from app.services.minute_refresh import MinuteRefreshService
from app.data_providers.runtime import Cap, CapabilityLimits, CapabilitySet


def test_capability_enum_value():
    assert Cap("intraday.universe") is Cap.INTRADAY_UNIVERSE


def test_service_gate_requires_universe_not_batch_alone(monkeypatch):
    monkeypatch.setattr("app.services.preferences.get_full_minute_data_provider", lambda: "gxquotes")
    monkeypatch.setattr("app.data_providers.custom.get_provider", lambda _: SimpleNamespace(
        config=SimpleNamespace(datasets={"full_minute": {}})
    ))
    class _Repo:
        store = SimpleNamespace(data_dir=Path("."))

        def get_instruments(self) -> pl.DataFrame:
            return pl.DataFrame({"symbol": []})

    def _svc_with(caps: dict) -> MinuteRefreshService:
        svc = MinuteRefreshService(_Repo())
        svc.set_app_state(SimpleNamespace(capabilities=CapabilitySet(caps)))
        return svc

    universe = {Cap.INTRADAY_UNIVERSE: CapabilityLimits(rpm=20)}
    batch_only = {Cap.INTRADAY_BATCH: CapabilityLimits(rpm=60, batch=200)}

    assert _svc_with(universe).capability_ok() is True
    assert _svc_with(batch_only).capability_ok() is False       # 仅有 intraday.batch 不放行
    assert _svc_with({}).capability_ok() is False
