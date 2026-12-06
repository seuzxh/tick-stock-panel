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
        known = select_known(matching, datetime.now(UTC))
        if not known.is_empty():
            local = known.row(-1, named=True)

    status = "matched"
    if any(local.get(key) is not None and local[key] != reference[key] for key in _FIELDS):
        status = "conflict"
    elif any(local.get(key) is None for key in _FIELDS):
        status = "missing"
    check = {**reference, "status": status, **{f"akshare_{key}": local.get(key) for key in _FIELDS}}
    publish_versions(root / "reference_checks", "shares", "baostock", pl.DataFrame([check]))
    return check
