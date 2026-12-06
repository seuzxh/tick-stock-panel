"""Point-in-time share capital for daily market data."""
from __future__ import annotations

import logging
from datetime import date
from pathlib import Path

import polars as pl

from app.services.financial_versions import daily_versions, load_versions

logger = logging.getLogger(__name__)


def load_share_history(data_dir: Path) -> pl.DataFrame:
    try:
        return load_versions(data_dir, "shares")
    except (OSError, ValueError, pl.exceptions.PolarsError):
        logger.warning("股本版本读取失败，历史股本留空")
        return pl.DataFrame()


def apply_historical_float_shares(
    rows: pl.DataFrame,
    shares: pl.DataFrame | None,
    *,
    today: date,
) -> pl.DataFrame:
    """Only today's bar may use present-day instrument metadata."""
    if rows.is_empty() or not {"symbol", "date", "float_shares"} <= set(rows.columns):
        return rows
    trade_date = pl.col("date").cast(pl.Date, strict=False)
    current = pl.when(trade_date == today).then(pl.col("float_shares"))
    if shares is None or shares.is_empty() or "float_shares" not in shares.columns:
        return rows.with_columns(current.alias("float_shares"))
    history = daily_versions(shares)
    if history.is_empty():
        return rows.with_columns(current.alias("float_shares"))

    floating = pl.col("float_shares").cast(pl.Float64, strict=False)
    history = history.select(
        "symbol", "_effective",
        pl.when(floating.is_finite() & (floating > 0)).then(floating).alias("_historical"),
    )
    return (
        rows.with_row_index("_share_order")
        .with_columns(trade_date.alias("_trade_day"))
        .sort(["symbol", "_trade_day"])
        .join_asof(
            history, left_on="_trade_day", right_on="_effective",
            by="symbol", strategy="backward", check_sortedness=False,
        )
        .with_columns(current.otherwise(pl.col("_historical")).alias("float_shares"))
        .sort("_share_order")
        .drop("_share_order", "_trade_day", "_effective", "_historical")
    )
