"""指数/ETF 日K同步的自定义数据源路由 (#502)。

修复前 sync_and_persist_index_daily / sync_and_persist_etf_daily 经
指数和 ETF 日 K 应遵守已选日线源。
修复后与个股 sync_and_persist_daily_batch 同一路由语义:
声明了 daily 数据集的自定义源接管 (asset_type=index/etf), 空手而归保留本地数据。
"""
from types import SimpleNamespace

import polars as pl
import pytest

from app.services import index_sync, kline_sync, preferences


class _Caps:
    """能力集替身，has() 恒返回配置值。"""

    def __init__(self, ok: bool) -> None:
        self.ok = ok

    def has(self, cap) -> bool:
        return self.ok


class _FakeProvider:
    """自定义源替身: iter_daily 记录入参并产出预置帧; frames 为空模拟「仅服务股票」。"""

    def __init__(self, frames: list[pl.DataFrame] | None = None, use_get_daily: bool = False) -> None:
        self.frames = frames or []
        self.use_get_daily = use_get_daily
        self.iter_calls: list[dict] = []

    def iter_daily(self, symbols, start_time=None, end_time=None, asset_type="stock", on_chunk_done=None):
        self.iter_calls.append({
            "symbols": list(symbols), "asset_type": asset_type,
            "start_time": start_time, "end_time": end_time,
        })
        yield from self.frames

    def get_daily(self, symbols, start_time=None, end_time=None, asset_type="stock", on_chunk_done=None):
        self.iter_calls.append({
            "symbols": list(symbols), "asset_type": asset_type,
            "start_time": start_time, "end_time": end_time,
        })
        return pl.concat(self.frames, how="diagonal_relaxed") if self.frames else pl.DataFrame()


class _FakeRepo:
    def __init__(self, tmp_path) -> None:
        self.tmp = tmp_path
        self.index_rows: list[pl.DataFrame] = []
        self.index_enriched: list[pl.DataFrame] = []
        self.etf_rows: list[pl.DataFrame] = []
        self.etf_enriched: list[pl.DataFrame] = []
        self.refreshed = 0

    @property
    def store(self):
        return SimpleNamespace(data_dir=self.tmp)

    def get_index_instruments(self):
        return pl.DataFrame({"symbol": ["000001.SH", "399001.SZ"]})

    def get_etf_instruments(self):
        return pl.DataFrame({"symbol": ["510300.SH"]})

    def append_index_daily(self, df):
        self.index_rows.append(df)

    def append_index_enriched(self, df):
        self.index_enriched.append(df)

    def append_etf_daily(self, df):
        self.etf_rows.append(df)

    def append_etf_enriched(self, df):
        self.etf_enriched.append(df)

    def refresh_index_views(self):
        self.refreshed += 1


@pytest.fixture
def harness(tmp_path, monkeypatch):
    """路由到 fake_src 并记录打开的提供方。"""
    monkeypatch.setattr(preferences, "get_daily_data_provider", lambda: "fake_src")
    opened = []
    monkeypatch.setattr(index_sync, "compute_enriched", lambda df, factors=None, instruments=None: df)
    return SimpleNamespace(tmp_path=tmp_path, monkeypatch=monkeypatch, opened=opened)


def _route(harness, provider):
    from app.data_providers import custom as custom_sources

    harness.monkeypatch.setattr(custom_sources, "provider_has_dataset", lambda name, ds: name == "fake_src" and ds == "daily")
    harness.monkeypatch.setattr(custom_sources, "get_provider", lambda name: harness.opened.append(name) or provider)


def _index_df() -> pl.DataFrame:
    return pl.DataFrame({
        "symbol": ["000001.SH", "399001.SZ"],
        "date": ["2026-10-20", "2026-10-20"],
        "close": [3813.79, 13118.62],
    })


def _etf_df() -> pl.DataFrame:
    return pl.DataFrame({"symbol": ["510300.SH"], "date": ["2026-10-20"], "close": [4.236]})


@pytest.mark.parametrize("asset", ["index", "etf"])
def test_inflight_route_change_discards_daily_frame(harness, asset):
    from app.data_providers.base import ProviderRequestError

    def fetch(*args, **kwargs):
        harness.monkeypatch.setattr(preferences, "get_daily_data_provider", lambda: "changed")
        yield _index_df() if asset == "index" else _etf_df()

    _route(harness, SimpleNamespace(iter_daily=fetch))
    repo = _FakeRepo(harness.tmp_path)
    sync = index_sync.sync_and_persist_index_daily if asset == "index" else index_sync.sync_and_persist_etf_daily
    with pytest.raises(ProviderRequestError, match="变化"):
        sync(repo, _Caps(ok=True))
    assert not repo.index_rows and not repo.etf_rows


# ---------------------------------------------------------------- 指数日K
def test_custom_provider_takes_over_index_daily(harness):
    provider = _FakeProvider(frames=[_index_df()])
    _route(harness, provider)
    repo = _FakeRepo(harness.tmp_path)

    # 插件声明可用时无需外部权限缓存。
    rows = index_sync.sync_and_persist_index_daily(repo, _Caps(ok=False))

    assert rows == 2
    assert provider.iter_calls[0]["asset_type"] == "index"
    assert provider.iter_calls[0]["symbols"] == ["000001.SH", "399001.SZ"]
    assert repo.index_rows and repo.index_rows[0].height == 2
    assert repo.index_enriched and repo.index_enriched[0].height == 2
    assert repo.refreshed == 1
    assert all(name == "fake_src" for name in harness.opened)


def test_index_sync_reports_provider_rejected_rows(harness):
    class RejectingProvider(_FakeProvider):
        reports_index_daily_rejections = True

        def iter_daily(self, symbols, start_time=None, end_time=None,
                       asset_type="stock", on_chunk_done=None, on_rejected=None):
            assert asset_type == "index"
            on_rejected({"symbol": "000013.SH", "date": "2025-12-11"})
            yield _index_df()

    _route(harness, RejectingProvider())
    repo = _FakeRepo(harness.tmp_path)
    rejected = []
    rows = index_sync.sync_and_persist_index_daily(
        repo, _Caps(ok=True), rejected_out=rejected,
    )

    assert rows == 2
    assert rejected == [{"symbol": "000013.SH", "date": "2025-12-11"}]
    assert repo.index_rows[0].height == 2


def test_custom_index_daily_via_get_daily_only_provider(harness):
    """仅实现 get_daily (无 iter_daily) 的源: 包装为单帧, 同样接管。"""
    provider = _FakeProvider(frames=[_index_df()], use_get_daily=True)
    _route(harness, provider)
    provider.iter_daily = None  # 摘掉 iter_daily, 强制走 get_daily 分支
    repo = _FakeRepo(harness.tmp_path)

    rows = index_sync.sync_and_persist_index_daily(repo, _Caps(ok=True))

    assert rows == 2
    assert provider.iter_calls[0]["asset_type"] == "index"
    assert all(name == "fake_src" for name in harness.opened)


def test_custom_provider_stock_only_does_not_fall_back(harness):
    """源对 asset_type=index 空手而归 (fuyao/tdxquant/amber 均如此) → 保留原数据。"""
    provider = _FakeProvider(frames=[])
    _route(harness, provider)
    repo = _FakeRepo(harness.tmp_path)

    rows = index_sync.sync_and_persist_index_daily(repo, _Caps(ok=True))

    assert rows == 0
    assert repo.index_rows == []
    assert all(name == "fake_src" for name in harness.opened)
    assert repo.refreshed == 0


def test_provider_without_daily_dataset_does_not_fall_back(harness):
    from app.data_providers import custom as custom_sources

    harness.monkeypatch.setattr(custom_sources, "provider_has_dataset", lambda name, ds: False)
    repo = _FakeRepo(harness.tmp_path)

    rows = index_sync.sync_and_persist_index_daily(repo, _Caps(ok=True))

    assert rows == 0
    assert all(name == "fake_src" for name in harness.opened)


def test_retired_daily_provider_never_opens(harness):
    harness.monkeypatch.setattr(preferences, "get_daily_data_provider", lambda: "tickflow")
    repo = _FakeRepo(harness.tmp_path)

    rows = index_sync.sync_and_persist_index_daily(repo, _Caps(ok=True))

    assert rows == 0
    assert not harness.opened
    assert repo.index_rows == []


# ---------------------------------------------------------------- ETF 日K
def test_custom_provider_takes_over_etf_daily(harness):
    provider = _FakeProvider(frames=[_etf_df()])
    _route(harness, provider)
    repo = _FakeRepo(harness.tmp_path)

    rows = index_sync.sync_and_persist_etf_daily(repo, _Caps(ok=False))

    assert rows == 1
    assert provider.iter_calls[0]["asset_type"] == "etf"
    assert repo.etf_rows and repo.etf_rows[0].height == 1
    assert repo.etf_enriched and repo.etf_enriched[0].height == 1
    assert all(name == "fake_src" for name in harness.opened)


def test_custom_etf_stock_only_does_not_fall_back(harness):
    provider = _FakeProvider(frames=[])
    _route(harness, provider)
    repo = _FakeRepo(harness.tmp_path)

    rows = index_sync.sync_and_persist_etf_daily(repo, _Caps(ok=True))

    assert rows == 0
    assert all(name == "fake_src" for name in harness.opened)
