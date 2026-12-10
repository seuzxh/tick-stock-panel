"""Explicit quarterly verification. Keep reference results out of historical share inputs."""

from datetime import UTC, datetime
from pathlib import Path

import polars as pl

from app.data_providers import custom
from app.data_providers.base import ProviderRequestError
from app.services.financial_versions import load_versions, publish_versions, select_known
from app.services.provider_routing import ensure_market_ready

_FIELDS = ("announce_date", "total_shares", "float_shares")


def check_quarter_shares(root: Path, symbol: str, year: int, quarter: int) -> dict:
    ensure_market_ready()
    try:
        provider = custom.get_provider("baostock")
    except ValueError as exc:
        raise ProviderRequestError("BaoStock 不可用，请检查数据源设置") from exc
    reference = provider.quarter_shares(symbol, year, quarter)
    if not reference:
        return {"symbol": symbol, "status": "missing"}

    # The display view can combine different sources and revisions column by column.
    evidence = load_versions(root, "shares")
    local = {}
    if {"symbol", "source", "period_end"} <= set(evidence.columns):
        matching = evidence.filter(
            (pl.col("source") == "akshare") & (pl.col("symbol") == symbol)
            & (pl.col("period_end").cast(pl.Date, strict=False) == reference["period_end"])
        )
        now = datetime.now(UTC)
        filings = (matching.filter(pl.col("disclosure_type") == "quarterly_report")
                   if "disclosure_type" in matching.columns else matching.clear())
        known = select_known(filings, now)
        if known.is_empty():
            known = select_known(matching, now)
        if not known.is_empty():
            local = known.row(-1, named=True)

    # A capital change and a quarterly filing may share a date without being the
    # same disclosure. BaoStock liqaShare does not promise an A-only denominator.
    filing = local.get("disclosure_type") == "quarterly_report"
    same_float = bool(reference.get("float_scope")) and local.get("float_scope") == reference.get("float_scope")
    comparison = {}
    for field in _FIELDS:
        if local.get(field) is None:
            comparison[field] = "missing"
        elif not filing or (field == "float_shares" and not same_float):
            comparison[field] = "incomparable"
        else:
            comparison[field] = "matched" if local[field] == reference[field] else "conflict"
    status = next(key for key in ("conflict", "missing", "incomparable", "matched") if key in comparison.values())
    check = {**reference, "status": status, "comparison": comparison,
             **{f"akshare_{key}": local.get(key) for key in _FIELDS}}
    publish_versions(root / "reference_checks", "shares", "baostock", pl.DataFrame([check]), whole_rows=True)
    return check
