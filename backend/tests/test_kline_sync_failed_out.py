"""回归: sync_and_persist_daily_batch 必须接受 failed_out 并透出失败标的。

daily_pipeline (#514) 的修复/定向分支传 failed_out=repair_failed_symbols,
但本函数签名漏接该参数 → TypeError, 数据修正/boot 自检修复路径必炸
(v0.3.21/v0.3.22 用户同步失败截图: "got an unexpected keyword argument
'failed_out'")。
"""
from __future__ import annotations

from types import SimpleNamespace

import polars as pl
import pytest

from app.services import kline_sync
from app.market_repository import DataStore, KlineRepository


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.preferences.get_daily_data_provider", lambda: "gxquotes")
    return KlineRepository(DataStore(tmp_path))


def test_accepts_failed_out_and_surfaces_failed_symbols(monkeypatch, repo):
    monkeypatch.setattr("app.data_providers.custom.provider_has_dataset", lambda name, ds: False)
    failed: list[str] = []
    with pytest.raises(kline_sync.DailySourceUnavailableError):
        kline_sync.sync_and_persist_daily_batch(
            ["600519.SH", "000001.SZ"], repo, SimpleNamespace(), failed_out=failed)
    assert failed == ["600519.SH", "000001.SZ"]


def test_failed_out_omitted_still_works(monkeypatch, repo):
    monkeypatch.setattr("app.data_providers.custom.provider_has_dataset", lambda name, ds: ds == "daily")
    monkeypatch.setattr("app.data_providers.custom.get_provider", lambda name: SimpleNamespace(
        get_daily=lambda symbols, **kwargs: pl.DataFrame()))
    assert kline_sync.sync_and_persist_daily_batch(["600519.SH"], repo, SimpleNamespace()) == 0
