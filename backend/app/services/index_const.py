"""实时指数核心清单 — 产品级固定契约 (单一权威)。

quote_service / overview / sector_monitor 共用四只核心指数。
侧栏与当期市场总览默认展示这四只，浏览器中的勾选不改变后端行情需求。
风格板块使用独立快照，不进入交易所指数清单。

监控规则的指数标的不受此限 — quote_service 会把启用规则的指数并入显式拉取。
"""

CORE_INDEX_NAMES: dict[str, str] = {
    "000001.SH": "上证指数",
    "399001.SZ": "深证成指",
    "399006.SZ": "创业板指",
    "000680.SH": "科创综指",
}

CORE_INDEX_SYMBOLS: tuple[str, ...] = tuple(CORE_INDEX_NAMES.keys())
