"""同步股票目录，使用已持久化的公司资料和股本版本补全缺失字段。"""
from __future__ import annotations

import logging
from pathlib import Path

import polars as pl

from app.data_providers import registry
from app.market_time import cn_now, cn_today
from app.services.financial_versions import select_known
from app.services.fs_utils import atomic_write_parquet
from app.share_capital import load_share_history

logger = logging.getLogger(__name__)

_EXCHANGES = ["SH", "SZ", "BJ"]


def _normalize_provider_instrument(item: dict, expected_asset_type: str) -> dict:
    """校验通用 provider 标的身份并转换为宿主维表字段。"""
    if not isinstance(item, dict):
        raise ValueError("instrument row is not an object")
    symbol = item.get("symbol")
    code = item.get("code")
    exchange = item.get("exchange")
    name = item.get("name")
    if item.get("asset_type") != expected_asset_type:
        raise ValueError("instrument asset type mismatch")
    if (
        not isinstance(code, str)
        or len(code) != 6
        or not code.isdigit()
        or exchange not in _EXCHANGES
        or symbol != f"{code}.{exchange}"
        or not isinstance(name, str)
        or not name.strip()
    ):
        raise ValueError("instrument identity is invalid")
    normalized = dict(item)
    normalized.update(
        {
            "symbol": symbol,
            "name": name.strip(),
            "code": code,
            "exchange": exchange,
            "asset_type": expected_asset_type,
            "type": expected_asset_type,
        }
    )
    return normalized


def _flatten_instruments(items: list[dict]) -> list[dict]:
    """合并标准标的与扩展元数据。"""
    rows = []
    for item in items:
        row = {
            "symbol": item.get("symbol"),
            "name": item.get("name"),
            "code": item.get("code"),
            "exchange": item.get("exchange"),
            "region": item.get("region"),
            "type": item.get("type"),
            "asset_type": item.get("asset_type"),
        }
        ext = {**item, **(item.get("ext") or {})}
        row["listing_date"] = ext.get("listing_date")
        row["total_shares"] = ext.get("total_shares")
        row["float_shares"] = ext.get("float_shares")
        row["tick_size"] = ext.get("tick_size")
        row["limit_up"] = ext.get("limit_up")
        row["limit_down"] = ext.get("limit_down")
        rows.append(row)
    return rows


def _fetch_instruments_via_provider() -> list[dict]:
    from app.services import preferences

    provider_name = preferences.configured_instruments_data_provider()
    try:
        provider = registry.require_provider("instruments")
        items = [
            _normalize_provider_instrument(item, "stock")
            for item in (provider.get_instruments("stock") or [])
        ]
        rows = _flatten_instruments(items)
    except Exception as exc:  # noqa: BLE001 - preserve the catalog on plugin failure
        logger.warning("provider %s get_instruments 失败: %s", provider_name, type(exc).__name__)
        return []
    for row in rows:
        row["source"] = provider_name
    logger.info("instruments via %s: %d stocks", provider_name, len(rows))
    return rows


def sync_instruments(data_dir: Path) -> int:
    """全量同步标的维表 → data/instruments/instruments.parquet。

    返回写入的行数。
    """
    all_rows = _fetch_instruments_via_provider()
    if not all_rows:
        return 0

    df = pl.DataFrame(all_rows, infer_schema_length=None)
    df = _fill_financial_fields(df, data_dir)
    df = _preserve_instrument_fields(df, data_dir)
    df = df.with_columns(pl.lit(cn_today()).alias("as_of"))

    out = data_dir / "instruments" / "instruments.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_parquet(df, out)

    logger.info("instruments synced: %d rows → %s", df.height, out)
    return df.height


# 股本与静态交易规则字段: 部分行情源的标的维表只有代码/名称/市场/类型。
# 这些字段缺失会让 enriched 的 turnover_rate / 市值为空, 进而使
# 依赖换手率与流通市值的策略筛不出任何标的 —— 因此绝不能用 null 覆盖已有值。
# 涨跌停价随交易日变化，不从历史维表继承。
_SHARE_FIELDS = (
    "listing_date", "total_shares", "float_shares", "tick_size",
)


def _fill_financial_fields(df: pl.DataFrame, data_dir: Path) -> pl.DataFrame:
    """Only match the exact exchange-qualified stock identity. Never fetch in the catalog job."""
    kind = "asset_type" if "asset_type" in df.columns else "type"
    if kind not in df.columns:
        return df
    profiles = data_dir / "financials" / "profiles" / "part.parquet"
    sources = []
    if profiles.is_file():
        try:
            sources.append(pl.read_parquet(profiles, columns=["symbol", "asset_type", "listing_date"], glob=False))
        except (OSError, pl.exceptions.PolarsError):
            logger.warning("公司资料读取失败，沿用已有上市日")
    shares = select_known(load_share_history(data_dir), cn_now())
    if not shares.is_empty():
        sources.append(shares.sort("period_end").unique("symbol", keep="last"))
    for data in sources:
        if "asset_type" in data.columns:
            data = data.filter(pl.col("asset_type") == "stock")
        fields = [c for c in ("listing_date", "total_shares", "float_shares") if c in data.columns and c in df.columns]
        if not fields:
            continue
        df = df.join(data.select("symbol", *fields), on="symbol", how="left", suffix="_financial")
        df = df.with_columns(
            pl.coalesce(pl.col(c), pl.when(pl.col(kind) == "stock").then(pl.col(f"{c}_financial"))).alias(c)
            for c in fields
        ).drop([f"{c}_financial" for c in fields])
    return df


def _preserve_instrument_fields(df: pl.DataFrame, data_dir: Path) -> pl.DataFrame:
    """用现有维表补全 provider 未提供的名称、股本和交易规则字段。

    新增标的仍保留 null (没有历史值可用, 不伪造); 只在同一 symbol 上把
    provider 的空值替换为既有值, 并在日志里给出补全规模。
    """
    if "name" in df.columns:
        df = df.with_columns(pl.col("name").cast(pl.Utf8).str.strip_chars().replace("", None))
    available = [c for c in ("name", *_SHARE_FIELDS) if c in df.columns]
    if not available:
        return df
    if all(df[c].null_count() == 0 for c in available):
        return df  # provider 已提供全部字段, 无需补全

    path = data_dir / "instruments" / "instruments.parquet"
    if not path.exists():
        logger.warning(
            "instruments provider 缺少标的信息且无历史维表可补全: %s",
            "/".join(c for c in available if df[c].null_count()),
        )
        return df
    try:
        existing = pl.read_parquet(path, glob=False)
    except Exception as e:  # noqa: BLE001
        logger.warning("instruments 历史维表读取失败, 无法补全股本字段: %s", e)
        return df
    if "symbol" not in existing.columns:
        return df

    for kind in ("asset_type", "type"):
        if kind in existing.columns:
            existing = existing.filter(pl.col(kind) == "stock")
    keep = ["symbol", *[c for c in available if c in existing.columns]]
    if len(keep) <= 1:
        return df
    merged = df.join(existing.select(keep), on="symbol", how="left", suffix="_prev")
    filled: list[str] = []
    for col in keep[1:]:
        prev = f"{col}_prev"
        if prev not in merged.columns:
            continue
        # 逐行 coalesce: provider 有值用 provider, 为空才回落历史值。这样
        # 「部分标的缺字段」也能补齐, 而不只处理整列为空的源。
        if merged[col].null_count() and merged[prev].is_not_null().any():
            merged = merged.with_columns(
                pl.coalesce(pl.col(col), pl.col(prev)).alias(col)
            )
            filled.append(col)
    merged = merged.drop([f"{c}_prev" for c in keep[1:] if f"{c}_prev" in merged.columns])
    if filled:
        restored = int(merged.select(
            [pl.col(c).is_not_null().sum() for c in filled]
        ).row(0)[0])
        logger.info(
            "instruments provider 缺 %s, 已逐行从历史维表补全 (首列非空 %d/%d)",
            "/".join(filled), restored, merged.height,
        )
    return merged


def enrich_names_from_quotes(
    data_dir: Path,
    quotes_data: list[dict],
) -> int:
    """从 quotes 响应中提取 name，更新 instruments 维表（兜底补充）。

    盘后 quotes.get(universes) 返回的数据中包含 ext.name，
    用来补充 instruments 中可能缺失的 name。
    """
    if not quotes_data:
        return 0

    # 构建 symbol → name 映射
    name_map: dict[str, str] = {}
    for q in quotes_data:
        symbol = q.get("symbol", "")
        ext = q.get("ext") or {}
        name = ext.get("name") or q.get("name", "")
        if symbol and name:
            name_map[symbol] = name

    if not name_map:
        return 0

    inst_path = data_dir / "instruments" / "instruments.parquet"
    if not inst_path.exists():
        return 0

    df = pl.read_parquet(inst_path, glob=False)

    # 只更新空 name 的行
    updates = pl.DataFrame({
        "symbol": list(name_map.keys()),
        "_new_name": list(name_map.values()),
    })
    df = df.join(updates, on="symbol", how="left")
    df = df.with_columns(
        pl.when(pl.col("name").is_null() | (pl.col("name") == ""))
        .then(pl.col("_new_name"))
        .otherwise(pl.col("name"))
        .alias("name"),
    ).drop("_new_name")

    atomic_write_parquet(df, inst_path)
    logger.info("instruments name enriched from quotes: %d names", len(name_map))
    return len(name_map)
