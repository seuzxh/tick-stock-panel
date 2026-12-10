"""本地目录与指定日期的指数成分池。"""
from __future__ import annotations

from typing import Literal

import polars as pl

from app.config import settings
from app.market_time import cn_today
from app.services.fs_utils import atomic_write_parquet

PoolId = Literal["CSI300", "CSI500", "SSE50", "CN_Equity_A", "CN_Index", "watchlist"]


def _constituents(pool_id, day):
    from app.plugins.baostock.reference import constituents

    return constituents(pool_id, day)


def get_pool(pool_id: PoolId, refresh: bool = False) -> list[str]:
    if pool_id == "watchlist":
        return _load_watchlist()
    if pool_id in ("CN_Equity_A", "CN_Index"):
        table = "instruments" if pool_id == "CN_Equity_A" else "instruments_index"
        path = settings.data_dir / table / f"{table}.parquet"
        if not path.is_file():
            return []
        frame = pl.read_parquet(path, glob=False)
        if "asset_type" in frame.columns:
            frame = frame.filter(pl.col("asset_type") == ("stock" if table == "instruments" else "index"))
        return sorted(set(frame["symbol"].drop_nulls().to_list()))
    if pool_id not in ("CSI300", "CSI500", "SSE50"):
        raise ValueError("不支持的股票池")

    day = cn_today()
    path = settings.data_dir / "pools" / f"{pool_id}.parquet"
    if path.is_file() and not refresh:
        frame = pl.read_parquet(path, glob=False)
        if {"symbol", "as_of", "source"} <= set(frame.columns) and not frame.is_empty():
            if frame.filter((pl.col("source") == "baostock") & (pl.col("as_of") == day)).height == frame.height:
                return frame["symbol"].to_list()
    from app.services.provider_routing import ensure_market_ready

    ensure_market_ready()
    symbols = sorted(set(_constituents(pool_id, day)))
    if symbols:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_parquet(pl.DataFrame({"symbol": symbols, "as_of": day, "source": "baostock"}), path)
    return symbols


def _load_watchlist() -> list[str]:
    """读取用户自选(由 watchlist service 维护)。"""
    path = settings.data_dir / "user_data" / "watchlist.parquet"
    if not path.exists():
        return []
    df = pl.read_parquet(path, glob=False)
    if df.is_empty() or "symbol" not in df.columns:
        return []
    return df["symbol"].to_list()
