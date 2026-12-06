"""Read only the selected provider's event store in the live workbench."""

import logging
from pathlib import Path

import polars as pl

from app.services import preferences

logger = logging.getLogger(__name__)
PROVIDER_KEY = "tsp.factor_provider"


def matches_provider(path: Path, provider: str) -> bool:
    if not provider or not path.is_file():
        return False
    try:
        return pl.read_parquet_metadata(path).get(PROVIDER_KEY) == provider
    except Exception:  # noqa: BLE001 — corruption must never enable an old projection
        logger.warning("复权因子来源标记读取失败，使用原价")
        return False


def load_selected_factors(path: Path, provider: str | None = None) -> pl.DataFrame:
    if provider is None:
        provider = preferences.get_adj_factor_provider()
    if not provider or not path.is_file():
        return pl.DataFrame()
    try:
        # Pin the same file for the provenance check and read during atomic replacement.
        with path.open("rb") as stream:
            if pl.read_parquet_metadata(stream).get(PROVIDER_KEY) != provider:
                return pl.DataFrame()
            stream.seek(0)
            return pl.read_parquet(stream)
    except Exception:  # noqa: BLE001
        logger.warning("复权因子读取失败，使用原价")
        return pl.DataFrame()
