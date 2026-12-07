"""Issue #589: 9:25 全市场竞价扫描扩展测试。

覆盖：
- 扩展发现注册、默认关闭配置初始化、不覆盖用户配置、不伪造历史
- 筛选精确边界 (高开 == 5% 且量比 == 10 命中；低于任一阈值不命中；含浮点精度边界)
- 停牌/无量/缺失昨收/异常快照/非正股代码/无基准量容错
- 非交易日、缺时间戳或窗口外快照 fail-closed 拒绝
- 缺少本地日K基准 fail-closed 报错
- 部分批次失败不写分区，保留最后完整成功结果
- 同日重复触发幂等 + 多日历史倒序查询 (最新日 & 指定日)
- 来源必须提供已核验竞价契约；未验收或异源不发布
"""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

import polars as pl
import pytest
from fastapi import FastAPI

from app.custom import auction_scan
from app.extensions.contracts import (
    BACKEND_EXTENSION_API_VERSION,
    ExtCollectorContext,
    ExtensionContext,
)
from app.extensions.loader import configure_backend_extensions, start_backend_extensions
from app.market_time import CN_TZ
from app.services import ext_pull
from app.services.ext_data import ExtConfigStore


def _ts_ms(d: date, hh: int = 9, mm: int = 25, ss: int = 1) -> int:
    return int(datetime(d.year, d.month, d.day, hh, mm, ss, tzinfo=CN_TZ).timestamp() * 1000)


def _seed_kline_daily(data_dir: Path, rows: list[dict]) -> None:
    out_dir = data_dir / "kline_daily"
    out_dir.mkdir(parents=True, exist_ok=True)
    pl.DataFrame(rows).with_columns(
        pl.col("date").cast(pl.Date),
        pl.col("volume").cast(pl.Float64),
    ).write_parquet(out_dir / "part.parquet")


@pytest.fixture(autouse=True)
def _auction_clock(monkeypatch):
    from app.services import trading_day
    monkeypatch.setattr(auction_scan, "cn_now", lambda: datetime(2026, 4, 15, 9, 25, 5, tzinfo=CN_TZ))
    monkeypatch.setattr(trading_day, "is_trading_day", lambda now=None: now.weekday() < 5)

# ── 1. 筛选边界与容错 (纯函数) ────────────────────────────────────────────

def test_scan_boundaries_exact_5pct_and_10x_and_fault_tolerance():
    target = date(2026, 4, 15)
    collected_at = "2026-04-15T09:25:05+08:00"
    # vol_ma5 = 24000 手/日 → 1分钟均量 = 100 手 → 竞价量 1000 手 => 量比恰好 10.0
    vol_ma5_map = {
        "000001.SZ": 24_000.0,  # 恰好 5% + 恰好 10x -> 命中
        "000002.SZ": 24_000.0,  # 浮点边界: 3.15 / 3.0 - 1 = 0.04999999999999997 (数学 5%) + 10x -> 命中
        "000003.SZ": 24_000.0,  # 4.99% + 15x -> 不命中
        "000004.SZ": 24_000.0,  # 6.00% + 9.99x -> 不命中
        "600519.SH": 12_000.0,  # 8.00% + 20x -> 命中且排第一
        "300750.SZ": 24_000.0,  # 停牌 volume=0 -> 跳过
        "688001.SH": 24_000.0,  # 缺失昨收 -> 跳过
        "000005.SZ": 24_000.0,  # NaN 价格 -> 跳过
    }
    name_map = {
        "000001.SZ": "平安银行",
        "000002.SZ": "万科A",
        "600519.SH": "贵州茅台",
    }
    snapshots = [
        # 恰好 5% & 恰好 10x
        {"symbol": "000001.SZ", "open": 10.50, "last_price": 10.50, "prev_close": 10.00, "volume": 1000},
        # 浮点精度边界: 3.15 / 3.0 - 1
        {"symbol": "000002.SZ", "open": 3.15, "last_price": 3.15, "prev_close": 3.00, "volume": 1000},
        # 低于高开阈值
        {"symbol": "000003.SZ", "open": 10.499, "last_price": 10.499, "prev_close": 10.00, "volume": 1500},
        # 低于量比阈值
        {"symbol": "000004.SZ", "open": 10.60, "last_price": 10.60, "prev_close": 10.00, "volume": 999},
        # 强命中 (应排在最前)
        {"symbol": "600519.SH", "open": 108.0, "last_price": 108.0, "prev_close": 100.0, "volume": 1000},
        # 停牌/无竞价成交
        {"symbol": "300750.SZ", "open": 220.0, "last_price": 220.0, "prev_close": 200.0, "volume": 0},
        # 缺失昨收
        {"symbol": "688001.SH", "open": 25.0, "last_price": 25.0, "prev_close": None, "volume": 2000},
        # 异常 NaN
        {"symbol": "000005.SZ", "open": float("nan"), "last_price": float("nan"), "prev_close": 10.0, "volume": 2000},
        # 缺少基准量
        {"symbol": "000999.SZ", "open": 11.0, "last_price": 11.0, "prev_close": 10.0, "volume": 5000},
        # 指数与 ETF (应被过滤)
        {"symbol": "000001.SH", "open": 3500.0, "last_price": 3500.0, "prev_close": 3000.0, "volume": 999999},
        {"symbol": "510300.SH", "open": 5.0, "last_price": 5.0, "prev_close": 4.0, "volume": 999999},
        # 畸形数据
        None,  # type: ignore[list-item]
        {"symbol": ""},
    ]

    for item in snapshots:
        if isinstance(item, dict):
            item.update(auction_price=item.get("open"), auction_volume=item.get("volume"),
                        auction_volume_unit="lots", timestamp=_ts_ms(target))
    matched, stats = auction_scan.scan_auction_snapshots(
        snapshots,
        vol_ma5_map,
        name_map,
        target_date=target,
        collected_at=collected_at,
    )

    assert [r["symbol"] for r in matched] == ["600519.SH", "000001.SZ", "000002.SZ"]
    assert stats.matched == 3
    assert stats.evaluated == 5
    assert stats.skipped_missing_baseline == 1
    assert stats.skipped_invalid >= 4

    top = matched[0]
    assert top["trade_date"] == "2026-04-15"
    assert top["name"] == "贵州茅台"
    assert top["open_gap_pct"] == pytest.approx(0.08)
    assert top["auction_vol_ratio"] == pytest.approx(20.0)
    assert top["collected_at"] == collected_at

    exact = matched[1]
    assert exact["open_gap_pct"] == pytest.approx(0.05)
    assert exact["auction_vol_ratio"] == pytest.approx(10.0)


# ── 2. 扩展加载、默认关闭配置、重启不覆盖 ─────────────────────────────────

def test_extension_loads_and_seeds_disabled_config_without_history(tmp_path):
    app = FastAPI()
    registry, errors = configure_backend_extensions(app)
    assert not any("auction_scan" in e.module for e in errors)
    assert auction_scan.EXTENSION_ID in registry.extension_ids()
    assert registry.get_ext_collector(auction_scan.COLLECTOR_ID) is not None

    ctx = ExtensionContext(
        api_version=BACKEND_EXTENSION_API_VERSION,
        data_dir=tmp_path,
        repository=SimpleNamespace(get_name_map=lambda _s=None: {}),
    )
    start_backend_extensions(ctx, registry)

    store = ExtConfigStore(tmp_path)
    cfg = store.get(auction_scan.EXT_CONFIG_ID)
    assert cfg is not None
    assert cfg.mode == "timeseries"
    assert cfg.pull is not None
    assert cfg.pull.enabled is False
    assert cfg.pull.collector == auction_scan.COLLECTOR_ID
    assert cfg.pull.schedule_time == "09:25"
    assert cfg.pull.time_window_end == "09:30"
    assert cfg.pull.schedule_trading_only is True
    # 不得预写/伪造任何历史分区
    assert not (tmp_path / "ext_data" / auction_scan.EXT_CONFIG_ID / "timeseries").exists()

    # 用户开启后，再次 startup 不得覆盖用户配置
    cfg.pull.enabled = True
    store.upsert(cfg)
    start_backend_extensions(ctx, registry)
    assert store.get(auction_scan.EXT_CONFIG_ID).pull.enabled is True


# ── 3. 非交易日陈旧快照 & 缺失日K基准 fail-closed ──────────────────────────

class _StubMarket:
    def __init__(self, snapshots, vol_ma5=None, names=None, excluded=None, partial_errors=()):
        self._snapshots = [dict(r, auction_price=r.get("open"), auction_volume=r.get("volume"),
                                auction_volume_unit="lots") for r in snapshots]
        self._vol_ma5 = vol_ma5 or {}
        self._names = names or {}
        self._excluded = excluded or set()
        self._partial_errors = tuple(partial_errors)

    def get_auction_stocks(self):
        return self._snapshots, {"source": "gxquotes", "semantics_verified": True,
                                 "failed_batches": len(self._partial_errors), "total_batches": 1}

    def get_stock_symbols(self):
        return {r["symbol"] for r in self._snapshots}

    def get_realtime_stocks(self):
        return self._snapshots, self._partial_errors

    def get_vol_ma5_baseline(self, _target_date, *, lookback_days=5):
        del lookback_days
        return self._vol_ma5

    def get_name_map(self, _symbols=None):
        return self._names

    def get_excluded_non_stock_symbols(self):
        return self._excluded


def test_collector_skips_stale_non_trading_day_snapshots(tmp_path):
    stale_snaps = [
        {
            "symbol": "000001.SZ",
            "open": 11.0,
            "last_price": 11.0,
            "prev_close": 10.0,
            "volume": 2000,
            "timestamp": _ts_ms(date(2026, 4, 14), 15, 0, 0),  # 昨日收盘旧快照
        }
    ]
    collector = auction_scan.AuctionScanCollector()
    with pytest.raises(RuntimeError, match=r"时间|窗口"):
        collector.collect(ExtCollectorContext(
            api_version=BACKEND_EXTENSION_API_VERSION, data_dir=tmp_path,
            target_date=date(2026, 4, 15), config_id=auction_scan.EXT_CONFIG_ID,
            market=_StubMarket(stale_snaps, vol_ma5={"000001.SZ": 24_000.0}),
        ))



def test_collector_fails_closed_when_local_kline_baseline_missing(tmp_path):
    snaps = [
        {
            "symbol": "000001.SZ",
            "open": 11.0,
            "last_price": 11.0,
            "prev_close": 10.0,
            "volume": 2000,
            "timestamp": _ts_ms(date(2026, 4, 15), 9, 25, 1),
        }
    ]
    collector = auction_scan.AuctionScanCollector()
    with pytest.raises(RuntimeError, match="基准"):
        collector.collect(ExtCollectorContext(
            api_version=BACKEND_EXTENSION_API_VERSION,
            data_dir=tmp_path,
            target_date=date(2026, 4, 15),
            config_id=auction_scan.EXT_CONFIG_ID,
            market=_StubMarket(snaps, vol_ma5={}),
        ))


def test_collector_supports_custom_threshold_params(tmp_path):
    """同一采集器可通过 collector_params 复用不同高开/量比阈值方案。"""
    target = date(2026, 4, 15)
    # 4% 高开 + 6x 量比：默认阈值 (5%, 10x) 不命中，放宽参数 (3%, 5x) 命中
    snaps = [
        {
            "symbol": "000001.SZ",
            "open": 10.40,
            "last_price": 10.40,
            "prev_close": 10.00,
            "volume": 600,
            "timestamp": _ts_ms(target, 9, 25, 2),
        }
    ]
    market = _StubMarket(snaps, vol_ma5={"000001.SZ": 24_000.0}, names={"000001.SZ": "平安银行"})
    collector = auction_scan.AuctionScanCollector()

    default_res = collector.collect(ExtCollectorContext(
        api_version=BACKEND_EXTENSION_API_VERSION,
        data_dir=tmp_path,
        target_date=target,
        config_id="ext_default",
        market=market,
    ))
    assert default_res.rows == ()

    relaxed_res = collector.collect(ExtCollectorContext(
        api_version=BACKEND_EXTENSION_API_VERSION,
        data_dir=tmp_path,
        target_date=target,
        config_id="ext_relaxed",
        params={"min_open_gap_pct": 0.03, "min_auction_vol_ratio": 5.0},
        market=market,
    ))
    assert len(relaxed_res.rows) == 1
    assert relaxed_res.rows[0]["symbol"] == "000001.SZ"
    assert relaxed_res.rows[0]["open_gap_pct"] == pytest.approx(0.04)
    assert relaxed_res.rows[0]["auction_vol_ratio"] == pytest.approx(6.0)


# ── 4. 端到端: 部分批次失败保留结果 + 重复触发幂等 + 多日倒序积累 ───────────

@pytest.mark.parametrize('count', [1, 2, 3, 4])
def test_ma5_requires_five_distinct_prior_days(tmp_path, count):
    from app.extensions.market_access import CoreMarketAccess
    _seed_kline_daily(tmp_path, [
        {'symbol': '000001.SZ', 'date': date(2026, 4, day), 'volume': 24000.0}
        for day in [7, 8, 9, 10, 13][:count]
    ] + [{'symbol': '000001.SZ', 'date': date(2026, 4, 14), 'volume': 90000.0}])
    assert CoreMarketAccess(tmp_path).get_vol_ma5_baseline(date(2026, 4, 14)) == {}


def test_scan_never_substitutes_final_open_for_auction_price():
    rows, _ = auction_scan.scan_auction_snapshots(
        [{'symbol': '000001.SZ', 'open': 20, 'last_price': 20, 'volume': 100000,
          'auction_price': 10.5, 'auction_volume': 1000, 'auction_volume_unit': 'lots',
          'prev_close': 10, 'timestamp': _ts_ms(date(2026, 4, 15))}],
        {'000001.SZ': 24000}, {}, target_date=date(2026, 4, 15), collected_at='test',
    )
    assert rows[0]['auction_price'] == 10.5
    assert rows[0]['auction_volume'] == 1000


@pytest.mark.parametrize('stamp', [None, _ts_ms(date(2026, 4, 14)),
                                   _ts_ms(date(2026, 4, 15), 9, 24),
                                   _ts_ms(date(2026, 4, 15), 9, 30),
                                   _ts_ms(date(2026, 4, 15), 15, 0)])
def test_scan_rejects_each_invalid_timestamp(stamp):
    rows, stats = auction_scan.scan_auction_snapshots(
        [{'symbol': '000001.SZ', 'open': 11, 'volume': 1000, 'prev_close': 10,
          'auction_price': 11, 'auction_volume': 1000, 'auction_volume_unit': 'lots',
          'timestamp': stamp}], {'000001.SZ': 24000}, {},
        target_date=date(2026, 4, 15), collected_at='test',
    )
    assert rows == []
    assert stats.skipped_invalid == 1


def test_scan_rejects_shares_without_normalization():
    rows, _ = auction_scan.scan_auction_snapshots(
        [{'symbol': '000001.SZ', 'open': 11, 'volume': 100000, 'prev_close': 10,
          'auction_price': 11, 'auction_volume': 100000, 'auction_volume_unit': 'shares',
          'timestamp': _ts_ms(date(2026, 4, 15))}], {'000001.SZ': 24000}, {},
        target_date=date(2026, 4, 15), collected_at='test',
    )
    assert rows == []


@pytest.mark.parametrize("failure", ["partial", "coverage", "baseline", "duplicate", "unverified", "source"])
def test_incomplete_scan_never_returns_publishable_result(tmp_path, failure):
    target = date(2026, 4, 15)
    snaps = [{"symbol": "000001.SZ", "open": 11, "volume": 1000,
              "prev_close": 10, "timestamp": _ts_ms(target)}]
    market = _StubMarket(snaps, vol_ma5={"000001.SZ": 24000})
    if failure == "partial":
        market._partial_errors = ("failed",)
    elif failure == "coverage":
        market.get_stock_symbols = lambda: {"000001.SZ", "600519.SH"}
    elif failure == "baseline":
        market._vol_ma5 = {}
    elif failure == "duplicate":
        market._snapshots *= 2
    else:
        meta = {"source": "other" if failure == "source" else "gxquotes",
                "semantics_verified": failure != "unverified", "failed_batches": 0, "total_batches": 1}
        market.get_auction_stocks = lambda: (market._snapshots, meta)
    with pytest.raises(RuntimeError):
        auction_scan.AuctionScanCollector().collect(ExtCollectorContext(
            BACKEND_EXTENSION_API_VERSION, tmp_path, target, auction_scan.EXT_CONFIG_ID, market=market))


@pytest.mark.parametrize("now", [datetime(2026, 4, 15, 9, 24, tzinfo=CN_TZ),
                                 datetime(2026, 4, 15, 9, 30, tzinfo=CN_TZ),
                                 datetime(2026, 4, 16, 9, 25, tzinfo=CN_TZ)])
def test_manual_collection_cannot_bypass_window(tmp_path, monkeypatch, now):
    monkeypatch.setattr(auction_scan, "cn_now", lambda: now)
    market = _StubMarket([{"symbol": "000001.SZ", "open": 11, "volume": 1000,
                           "prev_close": 10, "timestamp": _ts_ms(date(2026, 4, 15))}],
                         vol_ma5={"000001.SZ": 24000})
    with pytest.raises(RuntimeError, match="窗口"):
        auction_scan.AuctionScanCollector().collect(ExtCollectorContext(
            BACKEND_EXTENSION_API_VERSION, tmp_path, date(2026, 4, 15),
            auction_scan.EXT_CONFIG_ID, market=market))


def test_ma5_ignores_duplicates_and_target_day_in_both_engines(tmp_path):
    import duckdb

    from app.extensions.market_access import CoreMarketAccess
    rows = [{'symbol': '000001.SZ', 'date': date(2026, 4, d), 'volume': 24000.0}
            for d in [7, 8, 9, 10, 13]]
    rows += [rows[0], {'symbol': '000001.SZ', 'date': date(2026, 4, 14), 'volume': 999999.0}]
    _seed_kline_daily(tmp_path, rows)
    assert CoreMarketAccess(tmp_path).get_vol_ma5_baseline(date(2026, 4, 14)) == {'000001.SZ': 24000.0}
    conn = duckdb.connect()
    try:
        frame = pl.DataFrame(rows)
        conn.register('kline_daily', frame)
        repo = SimpleNamespace(execute_all=lambda sql, params: conn.execute(sql, params).fetchall())
        assert CoreMarketAccess(tmp_path, repo).get_vol_ma5_baseline(date(2026, 4, 14)) == {'000001.SZ': 24000.0}
    finally:
        conn.close()


async def test_ext_pull_publishes_marker_and_failure_retains_success(tmp_path, monkeypatch):
    from app.extensions.market_access import CoreMarketAccess
    from app.services import auction_scan_context as svc
    target = date(2026, 4, 15)
    monkeypatch.setattr(svc, 'cn_now', lambda: datetime(2026, 4, 15, 9, 25, 10, tzinfo=CN_TZ))
    market = _StubMarket([{'symbol': '000001.SZ', 'open': 10.5, 'volume': 1000,
                           'prev_close': 10, 'timestamp': _ts_ms(target)}],
                         vol_ma5={'000001.SZ': 24000})
    for method in ['get_auction_stocks', 'get_stock_symbols', 'get_vol_ma5_baseline',
                   'get_name_map', 'get_excluded_non_stock_symbols']:
        monkeypatch.setattr(CoreMarketAccess, method, lambda self, *a, _method=method, **kw: getattr(market, _method)(*a, **kw))
    cfg = auction_scan.ensure_auction_scan_config(tmp_path)
    state = SimpleNamespace(extension_registry=SimpleNamespace(
        get_ext_collector=lambda _: SimpleNamespace(implementation=auction_scan.AuctionScanCollector())))
    first = await ext_pull.fetch_and_ingest(cfg, tmp_path, target, app_state=state)
    assert first.status == 'success'
    assert svc.get_auction_scan(tmp_path)['rows'][0]['auction_price'] == 10.5
    await ext_pull.fetch_and_ingest(cfg, tmp_path, target, app_state=state)
    assert len(svc.get_auction_scan(tmp_path)['rows']) == 1
    market._partial_errors = ('failed',)
    with pytest.raises(RuntimeError):
        await ext_pull.fetch_and_ingest(cfg, tmp_path, target, app_state=state)
    assert len(svc.get_auction_scan(tmp_path)['rows']) == 1
    market._partial_errors = ()
    market._snapshots[0]['auction_price'] = 10.1
    await ext_pull.fetch_and_ingest(cfg, tmp_path, target, app_state=state)
    assert svc.get_auction_scan(tmp_path)['state'] == 'empty'


@pytest.mark.parametrize('repository', [False, True])
def test_ma5_does_not_fill_missing_recent_day_with_older_volume(tmp_path, repository):
    import duckdb

    from app.extensions.market_access import CoreMarketAccess
    rows = [{'symbol': '000001.SZ', 'date': date(2026, 4, d), 'volume': 24000.0}
            for d in [6, 7, 8, 9, 10]]
    # Latest trading day exists, but this security has no valid volume on it.
    rows += [{'symbol': '600519.SH', 'date': date(2026, 4, 13), 'volume': 12000.0}]
    _seed_kline_daily(tmp_path, rows)
    if not repository:
        actual = CoreMarketAccess(tmp_path).get_vol_ma5_baseline(date(2026, 4, 14))
    else:
        conn = duckdb.connect()
        try:
            frame = pl.DataFrame(rows)
            conn.register('kline_daily', frame)
            repo = SimpleNamespace(execute_all=lambda sql, params: conn.execute(sql, params).fetchall())
            actual = CoreMarketAccess(tmp_path / 'no-fallback', repo).get_vol_ma5_baseline(date(2026, 4, 14))
        finally:
            conn.close()
    assert actual == {}


def test_ma5_rejects_stale_history_even_when_five_old_dates_exist(tmp_path):
    from app.extensions.market_access import CoreMarketAccess
    _seed_kline_daily(tmp_path, [
        {'symbol': '000001.SZ', 'date': date(2026, 4, d), 'volume': 24000.0}
        for d in [6, 7, 8, 9, 10]
    ])
    assert CoreMarketAccess(tmp_path).get_vol_ma5_baseline(date(2026, 4, 14)) == {}


def test_public_volume_baseline_accepts_sixty_sessions(tmp_path):
    from datetime import timedelta

    from app.extensions.market_access import CoreMarketAccess
    target = date(2026, 4, 15)
    dates = [target - timedelta(days=n) for n in range(1, 100)
             if (target - timedelta(days=n)).weekday() < 5][:60]
    _seed_kline_daily(tmp_path, [{'symbol': '000001.SZ', 'date': day, 'volume': 24000.0} for day in dates])
    assert CoreMarketAccess(tmp_path).get_vol_ma5_baseline(target, lookback_days=60) == {'000001.SZ': 24000.0}
