"""回归: sync_and_persist_daily_batch 必须接受 failed_out 并透出失败标的。

daily_pipeline (#514) 的修复/定向分支传 failed_out=repair_failed_symbols,
但本函数签名漏接该参数 → TypeError, 数据修正/boot 自检修复路径必炸
(v0.3.21/v0.3.22 用户同步失败截图: "got an unexpected keyword argument
'failed_out'")。
"""
from __future__ import annotations

import pytest

from app.services import kline_sync
from app.tickflow.repository import DataStore, KlineRepository


@pytest.fixture
def repo(tmp_path):
    return KlineRepository(DataStore(tmp_path))


@pytest.mark.parametrize("report_failures", [False, True])
def test_legacy_daily_rejected_without_sdk(monkeypatch, repo, report_failures):
    from unittest.mock import Mock

    from app.data_providers.base import ProviderRequestError
    from app.services import preferences
    monkeypatch.setattr(preferences, "get_daily_data_provider", lambda: "tickflow")
    legacy = Mock(side_effect=AssertionError("legacy SDK called"))
    monkeypatch.setattr(kline_sync, "sync_daily_batch", legacy)
    kwargs = {"failed_out": []} if report_failures else {}
    with pytest.raises(ProviderRequestError, match="GXQuotes"):
        kline_sync.sync_and_persist_daily_batch(["600519.SH"], repo, object(), **kwargs)
    legacy.assert_not_called()
