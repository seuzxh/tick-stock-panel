"""Persistence contracts for five-level depth data."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import polars as pl

from app.services.depth_service import DepthService


def test_fractional_lot_depth_volume_is_persisted_without_truncation(tmp_path):
    service = DepthService()
    service.set_repo(SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path)))
    service._sealed_cache = {
        "600519.SH": {
            "sealed_up": True,
            "sealed_down": None,
            "ask1_vol": 25.51,
            "bid1_vol": 1.25,
            "status": "limit_up",
            "fetched_ts": 1_796_002_260.0,
        }
    }

    service._persist(date(2026, 11, 30))

    saved = pl.read_parquet(tmp_path / "depth5" / "date=2026-11-30" / "part.parquet").row(
        0, named=True
    )
    assert saved["ask1_vol"] == 25.51
    assert saved["bid1_vol"] == 1.25
