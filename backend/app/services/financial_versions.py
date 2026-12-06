"""Immutable financial evidence. The latest-view footer commits its version partitions."""

from __future__ import annotations

import hashlib
import json
import re
import threading
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import polars as pl

from app.market_time import CN_TZ
from app.services.fs_utils import atomic_write_parquet

FINANCIAL_TABLES = ("metrics", "income", "balance_sheet", "cash_flow", "shares")
_PERCENT_FIELDS = (
    "roe", "roa", "gross_margin", "net_margin", "debt_to_asset_ratio",
    "revenue_yoy", "net_income_yoy", "operating_cash_to_revenue",
)
_PUBLISH_LOCK = threading.Lock()
_PARTITIONS = "financial_versions"
_UTC = pl.Datetime("us", "UTC")


def _time(frame: pl.DataFrame, name: str) -> pl.Expr:
    """Date-only disclosures take effect at the following Beijing midnight."""
    dtype = frame.schema.get(name)
    value = pl.col(name)
    if dtype == pl.Date:
        return value.cast(pl.Datetime).dt.offset_by("1d").dt.replace_time_zone("Asia/Shanghai").dt.convert_time_zone("UTC")
    if isinstance(dtype, pl.Datetime):
        if dtype.time_zone is None:
            value = value.dt.replace_time_zone("Asia/Shanghai")
        return value.cast(_UTC)
    if dtype != pl.String:
        return pl.lit(None, _UTC)
    text = value.str.strip_chars().str.replace("T", " ")
    day = text.str.to_date("%Y-%m-%d", strict=False).cast(pl.Datetime).dt.offset_by("1d")
    local = text.str.to_datetime("%Y-%m-%d %H:%M:%S%.f", strict=False)
    return pl.coalesce(
        text.str.to_datetime("%Y-%m-%d %H:%M:%S%.f%#z", strict=False, time_zone="UTC"),
        pl.coalesce(day, local).dt.replace_time_zone("Asia/Shanghai").dt.convert_time_zone("UTC"),
    )


def revision_order(frame: pl.DataFrame) -> pl.Expr:
    """A new observation of an older revision does not make that revision newer."""
    announced = _time(frame, "announce_date")
    if "revision_date" in frame.columns:
        return pl.coalesce(_time(frame, "revision_date"), announced)
    return announced


def _timed(frame: pl.DataFrame) -> pl.DataFrame:
    required = {"symbol", "period_end", "announce_date", "observed_at"}
    if frame.is_empty() or not required.issubset(frame.columns):
        return frame.clear().with_columns(pl.Series("_known_at", [], dtype=_UTC))
    times = [_time(frame, col) for col in ("period_end", "announce_date", "observed_at")]
    valid = pl.all_horizontal([expr.is_not_null() for expr in times]) & pl.col("symbol").is_not_null()
    if "asset_type" in frame.columns:
        valid &= pl.col("asset_type") == "stock"
    if "revision_date" in frame.columns:
        revision = _time(frame, "revision_date")
        valid &= pl.col("revision_date").is_null() | revision.is_not_null()
        times.append(revision)
    return (
        frame.filter(valid)
        .with_columns(pl.max_horizontal(times).alias("_known_at"), revision_order(frame).alias("_revision"))
        .sort(["symbol", "_known_at", "period_end", "_revision", "observed_at"], maintain_order=True)
    )


def select_known(frame: pl.DataFrame, as_of: datetime) -> pl.DataFrame:
    """Latest proven version of each security and period at the requested instant."""
    if as_of.tzinfo is None:
        as_of = as_of.replace(tzinfo=CN_TZ)
    known = _timed(frame).filter(pl.col("_known_at") <= as_of.astimezone(UTC))
    if known.is_empty():
        return frame.clear()
    return (known.sort(["symbol", "period_end", "_revision", "_known_at"], maintain_order=True)
            .unique(["symbol", "period_end"], keep="last", maintain_order=True)
            .drop("_known_at", "_revision"))


def daily_versions(frame: pl.DataFrame) -> pl.DataFrame:
    """One event per effective date. A late correction cannot displace a newer period."""
    timed = _timed(frame)
    if timed.is_empty():
        return timed
    local = pl.col("_known_at").dt.convert_time_zone("Asia/Shanghai")
    # Daily panels have no intraday cutoff. Round up to the first proven midnight.
    return (
        timed.with_columns(
            (local.dt.date() + pl.duration(days=(local.dt.time() != pl.time(0)).cast(pl.Int32))).alias("_effective"),
            _time(timed, "period_end").alias("_period"),
        )
        .filter(pl.col("_period") == pl.col("_period").cum_max().over("symbol"))
        .filter(pl.col("_revision") == pl.col("_revision").cum_max().over("symbol", "period_end"))
        .unique(["symbol", "_effective"], keep="last", maintain_order=True)
        .drop("_period", "_known_at", "_revision")
    )


def _paths(root: Path, table: str) -> tuple[Path, Path, list[str]]:
    if table not in FINANCIAL_TABLES:
        raise ValueError("未知财务表")
    view = root / "financials" / table / "part.parquet"
    versions = root / "financial_versions" / table
    metadata = pl.read_parquet_metadata(view) if view.exists() else {}
    parts = json.loads(metadata.get(_PARTITIONS, "[]"))
    if not isinstance(parts, list) or any(
        not isinstance(part, str) or not re.fullmatch("[0-9a-f]{32}", part) for part in parts
    ):
        raise ValueError("财务版本目录损坏")
    return view, versions, parts


def load_versions(root: Path, table: str) -> pl.DataFrame:
    """Read only committed partitions. Legacy latest rows without evidence stay display-only."""
    view, directory, parts = _paths(root, table)
    if not parts:
        # Early imports may be standalone evidence files. Pin one generation for
        # the footer and payload so an atomic first publication cannot slip in.
        try:
            with view.open("rb") as handle:
                if _PARTITIONS in pl.read_parquet_metadata(handle):
                    return pl.DataFrame()
                handle.seek(0)
                if "observed_at" in pl.read_parquet_schema(handle):
                    handle.seek(0)
                    return pl.read_parquet(handle)
        except FileNotFoundError:
            pass
        return pl.DataFrame()
    frames = [pl.read_parquet(directory / f"{part}.parquet", glob=False) for part in parts]
    return pl.concat(frames, how="diagonal_relaxed")


def _ratio_scale(frame: pl.DataFrame, multiplier: float) -> pl.DataFrame:
    return frame.with_columns(
        (pl.col(col) * multiplier).alias(col) for col in _PERCENT_FIELDS if col in frame.columns
    )


def legacy_metrics(frame: pl.DataFrame) -> pl.DataFrame:
    """AKShare stores ratios as fractions. Existing UI and factor thresholds use percent points."""
    if "_ratios_decimal" in frame.columns:
        return _ratio_scale(frame.drop("_ratios_decimal"), 100)
    if "source" not in frame.columns:
        return frame
    return frame.with_columns(
        pl.when(pl.col("source") == "akshare").then(pl.col(col) * 100).otherwise(pl.col(col)).alias(col)
        for col in _PERCENT_FIELDS if col in frame.columns
    )


def _evidence(frame: pl.DataFrame, source: str) -> pl.DataFrame:
    fields = sorted(set(frame.columns) - {"observed_at", "source", "content_digest"})
    observed = _time(frame, "observed_at") if "observed_at" in frame.columns else pl.lit(datetime.now(UTC))
    return (
        frame.with_columns(
            pl.lit(source).alias("source"),
            observed.alias("observed_at"),
            pl.struct(fields).struct.json_encode().map_elements(
                lambda row: hashlib.sha256(row.encode()).hexdigest(), return_dtype=pl.String
            ).alias("content_digest"),
        )
        .sort("observed_at", nulls_last=True, maintain_order=True)
        .unique("content_digest", keep="first", maintain_order=True)
    )


def publish_versions(root: Path, table: str, source: str, frame: pl.DataFrame, *, guard=nullcontext, whole_rows=False) -> int:
    """Commit new revisions and the compatible latest view together. Return latest row count."""
    from app.market_repository import replace_with_retry
    from app.services.financial_sync import _merge_report_history

    if frame.is_empty() or not {"symbol", "period_end"} <= set(frame.columns):
        return 0
    batch = _evidence(frame, source)
    with _PUBLISH_LOCK:
        view, directory, parts = _paths(root, table)
        previous = pl.read_parquet(view, glob=False) if view.exists() else pl.DataFrame()
        revisions = batch
        if parts:
            digests = pl.concat([
                pl.read_parquet(directory / f"{part}.parquet", columns=["source", "content_digest", "observed_at"], glob=False)
                for part in parts
            ])
            keys = ["source", "content_digest"]
            revisions = batch.join(digests, on=keys, how="anti")
            batch = (
                batch.join(digests, on=keys, how="left", suffix="_first", maintain_order="left")
                .with_columns(pl.coalesce("observed_at_first", "observed_at").alias("observed_at"))
                .drop("observed_at_first")
            )
        current = batch.drop("content_digest")
        if table == "metrics":
            # Older latest views and plugin contracts use percentage points.
            # Normalize before coalescing individual fields across sources.
            if "_ratios_decimal" not in previous.columns:
                previous = _ratio_scale(previous, .01)
            if source != "akshare":
                current = _ratio_scale(current, .01)
            current = current.with_columns(pl.lit(True).alias("_ratios_decimal"))
        if whole_rows:
            latest = pl.concat([previous, current], how="diagonal_relaxed").unique(
                ["symbol", "period_end"], keep="last", maintain_order=True,
            )
        else:
            latest = _merge_report_history(previous, current)
        partition = None
        if not revisions.is_empty():
            directory.mkdir(parents=True, exist_ok=True)
            part = uuid4().hex
            partition = directory / f"{part}.parquet"
            atomic_write_parquet(revisions, partition)
            parts.append(part)
        view.parent.mkdir(parents=True, exist_ok=True)
        staged = view.with_suffix(".parquet.tmp")
        try:
            latest.write_parquet(staged, metadata={_PARTITIONS: json.dumps(parts)})
            with guard():
                replace_with_retry(staged, view)
        except BaseException:
            staged.unlink(missing_ok=True)
            if partition is not None:
                partition.unlink(missing_ok=True)
            raise
        return latest.height
