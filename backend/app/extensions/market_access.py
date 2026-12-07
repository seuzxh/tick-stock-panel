"""Stable read-only market data facade exposed to extensions and ExtCollectors."""
from __future__ import annotations

import contextlib
import logging
import math
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import polars as pl

logger = logging.getLogger(__name__)


def _to_finite_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


class CoreMarketAccess:
    """Default ``MarketAccess`` backed by capability routing and local kline store."""

    def __init__(self, data_dir: Path, repository: Any = None) -> None:
        self._data_dir = Path(data_dir)
        self._repository = repository

    def get_auction_stocks(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Explicit, verified auction fields; ordinary realtime is never a fallback.

        Returns rows (auction_price in yuan, auction_volume in lots, timestamp in
        epoch milliseconds) and batch provenance from the same provider call.
        """
        from app.data_providers import custom
        from app.services import preferences

        source = preferences.get_realtime_data_provider()
        if not custom.provider_has_dataset(source, "realtime"):
            raise RuntimeError("竞价行情来源不可用")
        provider = custom.get_provider(source)
        method = getattr(provider, "get_auction_snapshots", None)
        if not callable(method):
            raise RuntimeError("当前来源未完成竞价价量现场验收")
        try:
            rows, metadata = method()
        except Exception:  # noqa: BLE001 — sanitize third-party errors
            # Vendor exceptions may include credentials or gateway addresses.
            raise RuntimeError("竞价价量未完成现场验收或批量请求失败，未发布") from None
        return rows, {**metadata, "source": source}

    def get_stock_symbols(self) -> set[str]:
        """Local stock catalog denominator, independent of returned quote rows."""
        if self._repository is None or not hasattr(self._repository, "get_instruments"):
            raise RuntimeError("本地 A 股目录不可用，无法验证覆盖率")
        frame = self._repository.get_instruments()
        if frame.is_empty() or "symbol" not in frame.columns:
            raise RuntimeError("本地 A 股目录为空，无法验证覆盖率")
        return {str(s).upper() for s in frame["symbol"].to_list() if s}

    def get_realtime_stocks(self) -> tuple[list[dict[str, Any]], tuple[str, ...]]:
        """Fetch full-market realtime snapshots via the active realtime provider."""
        from app.services import preferences

        provider_name = preferences.get_realtime_data_provider()
        from app.data_providers import custom as custom_sources

        if not custom_sources.provider_has_dataset(provider_name, "realtime"):
            raise RuntimeError(
                f"当前实时数据源 '{provider_name}' 不可用或未声明 realtime 能力"
            )
        provider = custom_sources.get_provider(provider_name)
        records = provider.get_realtime() or []
        meta = getattr(provider, "last_realtime_meta", None)
        partial_errors: tuple[str, ...] = ()
        if isinstance(meta, dict) and meta.get("failed_batches"):
            raw_errors = [str(e) for e in (meta.get("errors") or []) if e]
            if not raw_errors:
                raw_errors = [
                    f"{meta['failed_batches']}/{meta.get('total_batches', '?')} 批快照拉取失败"
                ]
            partial_errors = tuple(raw_errors)
            if not records:
                raise RuntimeError(
                    f"全市场实时快照拉取失败: {'; '.join(partial_errors[:3])}"
                )
        if not records:
            raise RuntimeError(f"实时数据源 '{provider_name}' 未返回任何行情快照")
        return records, partial_errors

    def get_vol_ma5_baseline(
        self, target_date: date, *, lookback_days: int = 5,
    ) -> dict[str, float]:
        """Load average daily volume (in lots/手) strictly before ``target_date``."""
        if lookback_days < 1:
            return {}
        from app.market_time import CN_TZ
        from app.services.trading_day import is_trading_day

        # A local data gap is not a holiday. Confirm the previous sessions using
        # the selected calendar, then require one valid daily volume per session.
        recent_dates = []
        day = target_date
        for _ in range(lookback_days * 4 + 60):
            day -= timedelta(days=1)
            verdict = is_trading_day(datetime.combine(day, time(12), CN_TZ))
            if verdict is None:
                return {}
            if verdict:
                recent_dates.append(day)
            if len(recent_dates) == lookback_days:
                break
        if len(recent_dates) != lookback_days:
            return {}
        if self._repository is not None and hasattr(self._repository, "execute_all"):
            try:
                rows = self._repository.execute_all(
                    """
                    WITH daily AS (
                        SELECT symbol, date, MAX(volume) AS volume
                        FROM kline_daily
                        WHERE date IN (SELECT unnest(?::DATE[]))
                          AND volume IS NOT NULL AND volume > 0 AND isfinite(volume)
                        GROUP BY symbol, date
                        HAVING COUNT(DISTINCT volume) = 1
                    )
                    SELECT symbol, AVG(volume) AS vol_ma5
                    FROM daily
                    GROUP BY symbol
                    HAVING COUNT(*) = ?
                    """,
                    [recent_dates, lookback_days],
                )
                return {
                    str(sym).upper(): float(avg_v)
                    for sym, avg_v in rows
                    if sym and avg_v is not None and math.isfinite(float(avg_v)) and float(avg_v) > 0
                }
            except Exception as exc:  # noqa: BLE001 — fallback to direct parquet scan
                logger.debug("CoreMarketAccess DuckDB vol_ma5 回退 Polars: %s", exc)

        daily_dir = self._data_dir / "kline_daily"
        if not daily_dir.exists():
            return {}
        parquet_files = sorted(daily_dir.rglob("*.parquet"))
        if not parquet_files:
            return {}
        try:
            lf = pl.scan_parquet([str(p) for p in parquet_files])
            df = (
                lf.select(["symbol", "date", "volume"])
                .with_columns(
                    pl.col("symbol").cast(pl.Utf8).str.to_uppercase(),
                    pl.col("date").cast(pl.Date),
                    pl.col("volume").cast(pl.Float64),
                )
                .filter(
                    pl.col("date").is_in(recent_dates)
                    & pl.col("volume").is_not_null()
                    & (pl.col("volume") > 0)
                    & pl.col("volume").is_finite()
                )
                .group_by(["symbol", "date"])
                .agg(pl.col("volume").first(), pl.col("volume").n_unique().alias("versions"))
                .filter(pl.col("versions") == 1)
                .sort(["symbol", "date"])
                .group_by("symbol")
                .agg(pl.col("volume").tail(lookback_days).mean().alias("vol_ma5"),
                     pl.len().alias("days"))
                .filter(pl.col("days") >= lookback_days)
                .collect()
            )
            return {
                row["symbol"]: float(row["vol_ma5"])
                for row in df.to_dicts()
                if row["symbol"] and row["vol_ma5"] is not None
                and math.isfinite(float(row["vol_ma5"])) and float(row["vol_ma5"]) > 0
            }
        except Exception as exc:  # noqa: BLE001
            logger.warning("CoreMarketAccess 读取本地日K基准量失败: %s", exc)
            return {}

    def get_name_map(self, symbols: list[str] | None = None) -> dict[str, str]:
        if self._repository is None or not hasattr(self._repository, "get_name_map"):
            return {}
        try:
            return self._repository.get_name_map(symbols) or {}
        except TypeError:
            try:
                return self._repository.get_name_map() or {}
            except Exception:  # noqa: BLE001
                return {}
        except Exception:  # noqa: BLE001
            return {}

    def get_excluded_non_stock_symbols(self) -> set[str]:
        excluded: set[str] = set()
        if self._repository is None:
            return excluded
        if hasattr(self._repository, "get_index_symbol_set"):
            with contextlib.suppress(Exception):
                excluded.update(
                    str(s).upper() for s in self._repository.get_index_symbol_set() if s
                )
        if hasattr(self._repository, "get_etf_instruments"):
            with contextlib.suppress(Exception):
                etf_df = self._repository.get_etf_instruments()
                if etf_df is not None and not etf_df.is_empty() and "symbol" in etf_df.columns:
                    excluded.update(
                        str(s).upper() for s in etf_df["symbol"].cast(pl.Utf8).to_list() if s
                    )
        return excluded
