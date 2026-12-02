"""竞价基准入口：GXQuotes 对应能力未核验，禁止调用旧源或读取旧缓存。"""

from datetime import date
from pathlib import Path

_UNAVAILABLE_MESSAGE = "GXQuotes 竞价基准能力未核验，当前不可用。"


def get_auction_benchmark(data_dir: Path, target: date | None = None) -> dict:
    """保留调用契约；待接口、字段及授权核验后再接入。"""
    return {"state": "source_unavailable", "message": _UNAVAILABLE_MESSAGE}


def build_recap_context(data_dir: Path) -> str:
    """让复盘明确说明缺口，避免把旧源缓存作为当前行情。"""
    return _UNAVAILABLE_MESSAGE
