"""龙虎榜入口：GXQuotes 对应能力未核验，禁止调用旧源或读取旧缓存。"""

import re
from datetime import date
from pathlib import Path

_UNAVAILABLE_MESSAGE = "GXQuotes 龙虎榜能力未核验，当前不可用。"


# 扩展数据历史回填仍复用本地日期扫描，保留其契约。
_DATE_DIR_RE = re.compile(r"^date=(\d{4}-\d{2}-\d{2})$")


def _local_trading_days(data_dir: Path) -> list[date]:
    """本地日K分区日期 = 已知交易日集合 (升序)。扫描失败返回空。"""
    root = data_dir / "kline_daily"
    out: list[date] = []
    try:
        for d in root.iterdir():
            m = _DATE_DIR_RE.match(d.name)
            if d.is_dir() and m:
                try:
                    out.append(date.fromisoformat(m.group(1)))
                except ValueError:
                    continue
    except OSError:
        return []
    return sorted(out)


def get_dragon_tiger(data_dir: Path, target: date | None = None) -> dict:
    """保留调用契约；待接口、字段及授权核验后再接入。"""
    return {"state": "source_unavailable", "message": _UNAVAILABLE_MESSAGE}


def build_recap_context(data_dir: Path, target: date | None = None) -> str:
    """让复盘明确说明缺口，避免把旧源缓存作为当前行情。"""
    return _UNAVAILABLE_MESSAGE
