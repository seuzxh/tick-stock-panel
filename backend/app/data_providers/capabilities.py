"""Dataset declarations, selected routes and live provider readiness."""
from __future__ import annotations

from pathlib import Path

import yaml

from app.data_providers import custom as custom_sources


def _factor_default() -> str:
    # Only an accepted, bundled contract enables the default. Missing runtime
    # dependencies affect readiness, never a user's selected route.
    path = Path(__file__).resolve().parents[1] / "plugins/baostock/plugin.yaml"
    try:
        manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return ""
    return "baostock" if isinstance(manifest, dict) and "adj_factor" in (manifest.get("datasets") or []) else ""


CAPABILITY_REGISTRY: list[dict] = [
    {
        "id": "instruments",
        "label": "标的目录",
        "desc": "股票、ETF 与指数代码名称清单",
        "field": "instruments_data_provider",
        "default": "gxquotes",
    },
    {
        "id": "daily",
        "label": "日K",
        "desc": "历史K线与实时覆写",
        "field": "daily_data_provider",
        "default": "gxquotes",
    },
    {
        "id": "adj_factor",
        "label": "除权因子",
        "desc": "前复权计算基准",
        "field": "adj_factor_provider",
        "default": _factor_default(),
        # 独立路由 (曾经的「跟随日K」特殊值已下线: 每个能力单独配置,
        # 复权口径一致性改由未来的一致性警示保障, 不做路由耦合)
    },
    {
        "id": "realtime",
        "label": "实时行情",
        "desc": "全市场实时快照",
        "field": "realtime_data_provider",
        "default": "gxquotes",
    },
    {
        "id": "minute",
        "label": "分钟K",
        "desc": "分时图与分钟回测",
        "field": "minute_data_provider",
        "default": "gxquotes",
    },
    {
        "id": "depth5",
        "label": "五档盘口",
        "desc": "连板梯队封单与盘口深度",
        "field": "depth5_data_provider",
        "default": "gxquotes",
    },
    {
        "id": "trade_detail",
        "label": "L1 聚合成交明细",
        "desc": "单证券当前交易日聚合成交记录（非 Level-2 逐笔）",
        "field": "trade_detail_data_provider",
        "default": "gxquotes",
    },
    {
        "id": "financial",
        "label": "财务数据",
        "desc": "财务指标与三大报表",
        "field": "financial_data_provider",
        "default": "akshare",
    },
    {
        "id": "full_minute",
        "label": "全量分钟",
        "desc": "盘中全市场当日分钟落盘 (冷启动全天 + 标的池增量)",
        "field": "full_minute_data_provider",
        "default": "gxquotes",
        # (插件实现 get_intraday_batch / 可选 get_intraday_latest, YAML 仅修复轮)
    },
]

DEFAULT_ROUTES = {cap["field"]: cap["default"] for cap in CAPABILITY_REGISTRY if cap["field"]}

def _declared_sources() -> list[dict]:
    """插件 + 自定义源 → 统一能力声明视图。未注册 (hidden/加载失败) 的源不会出现。"""
    rows: list[dict] = []
    for plugin in custom_sources.list_plugins():
        rows.append({
            "name": plugin["name"],
            "display": plugin.get("display_name") or plugin["name"],
            "datasets": set(plugin.get("datasets") or []),
            "available": bool(plugin.get("available")),
            "status": str(plugin.get("status") or ""),
            "kind": "plugin",
        })
    for source in custom_sources.list_sources():
        rows.append({
            "name": source["name"],
            "display": source.get("display_name") or source["name"],
            "datasets": set(source.get("datasets") or []),
            # 自定义源注册即已通过加载校验, 视为可用
            "available": True,
            "status": "ok",
            "kind": "custom",
        })
    return rows


def _display_of(sources: list[dict], name: str) -> str:
    if not name:
        return "待配置"
    for s in sources:
        if s["name"] == name:
            return s["display"]
    return name


def build_capability_matrix(current: dict[str, str]) -> dict:
    """Read configured identities independently of availability and never substitute a candidate."""
    from app.services.legacy_market import is_retired

    sources = [s for s in _declared_sources() if not is_retired(s["name"])]
    capabilities = []
    for cap in CAPABILITY_REGISTRY:
        effective = current.get(cap["field"], cap["default"])
        if is_retired(effective):
            effective = ""
        candidates: list[dict] = []
        pending: list[dict] = []
        for s in sources:
            if cap["id"] not in s["datasets"]:
                continue
            entry = {
                "name": s["name"],
                "display": s["display"],
                "kind": s["kind"],
                "available": s["available"],
                "status": s["status"],
                "note": None if s["available"] else (s["status"] or "不可用"),
            }
            (candidates if s["available"] else pending).append(entry)
        usable = any(c["name"] == effective for c in candidates)
        capabilities.append({
            "id": cap["id"],
            "label": cap["label"],
            "desc": cap["desc"],
            "field": cap["field"],
            "default": cap["default"],
            "usable": usable,
            "event_details": cap["id"] == "adj_factor" and usable and effective == "ifind"
                             and custom_sources.is_builtin(effective),
            "current": effective,
            "current_display": _display_of(sources, effective),
            "effective": effective,
            "effective_display": _display_of(sources, effective),
            "candidates": candidates,
            "pending": pending,
        })
    return {"capabilities": capabilities}


# ---------------------------------------------------------------------------
# 门禁视角 (面向各服务的启动/调度判断与日志)
# ---------------------------------------------------------------------------

def _cap_specs_by_id() -> dict[str, dict]:
    return {c["id"]: c for c in CAPABILITY_REGISTRY}


def current_routing() -> dict[str, str]:
    """偏好字段 → 当前生效源 (经 preferences getters, 失效源原样保留)。

    与 api/settings.py 的 capability-matrix 端点同一组 getter; 显式列全,
    不用 getattr 拼函数名 (拼错会静默回退, 难排查)。
    """
    from app.services import preferences

    return {
        "instruments_data_provider": preferences.get_instruments_data_provider(),
        "realtime_data_provider": preferences.get_realtime_data_provider(),
        "daily_data_provider": preferences.get_daily_data_provider(),
        "minute_data_provider": preferences.get_minute_data_provider(),
        "full_minute_data_provider": preferences.get_full_minute_data_provider(),
        "depth5_data_provider": preferences.get_depth5_data_provider(),
        "adj_factor_provider": preferences.get_adj_factor_provider(),
        "financial_data_provider": preferences.get_financial_provider(),
        "trade_detail_data_provider": preferences.get_trade_detail_provider(),
    }


def resolve_capability_sources() -> list[dict]:
    from app.services.provider_routing import migration_pending

    pending = migration_pending()
    return [
        {"id": row["id"], "label": row["label"], "field": row["field"],
         "source": row["effective"], "source_display": row["effective_display"],
         "usable": row["usable"] and not pending}
        for row in build_capability_matrix(current_routing())["capabilities"]
    ]


def capability_gate(cap_id: str) -> tuple[bool, str]:
    for row in resolve_capability_sources():
        if row["id"] == cap_id:
            label = f"{row['label']} ← {row['source_display']}"
            if not row["usable"]:
                label += "(当前源不可用)"
            return row["usable"], label
    return False, f"{cap_id}(未知能力)"
