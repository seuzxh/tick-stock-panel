"""Offline, confirmed migration from remaining Fuyao/TDX routes to iFinD."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import uuid
from contextlib import contextmanager
from pathlib import Path

from app.data_providers.capabilities import DEFAULT_ROUTES
from app.plugins.ifind.provider import availability as ifind_availability
from app.services import preferences
from app.services.ext_data import ExtConfigStore, PullConfig
from app.services.ext_presets import get_preset
from app.services.fs_utils import atomic_write_text

CALENDAR_KEY = "trading_calendar_provider"
_MIGRATABLE = {"adj_factor_provider", "financial_data_provider"}
_OLD = {"fuyao", "tdxquant"}
_BOARDS = {"ext_hy_ths": "industry", "ext_gn_ths": "concept"}
_NON_RECIPE = {
    "enabled", "schedule_minutes", "schedule_seconds", "schedule_time",
    "schedule_period", "schedule_day", "schedule_trading_only", "timeout_seconds",
    "last_run", "last_status", "last_message", "last_rows", "next_run",
    "time_window_start", "time_window_end",
}


class MigrationBlockedError(Exception):
    pass


def ifind_available() -> bool:
    return ifind_availability()[0]


def _prefs_path(root: Path) -> Path:
    return root / "user_data" / "preferences.json"


def _read_prefs(root: Path) -> dict:
    try:
        value = json.loads(_prefs_path(root).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise MigrationBlockedError("偏好配置损坏，已停止迁移") from None
    if not isinstance(value, dict):
        raise MigrationBlockedError("偏好配置格式无效，已停止迁移")
    return value


@contextmanager
def _workspace(root: Path):
    from app.config import settings

    previous = settings.data_dir
    settings.data_dir = root
    preferences._invalidate_cache()
    try:
        yield
    finally:
        settings.data_dir = previous
        preferences._invalidate_cache()


def _recipe(pull: PullConfig) -> dict:
    values = pull.to_dict()
    for key in _NON_RECIPE:
        values.pop(key, None)
    return values


def _factory_recipe(config_id: str) -> dict:
    preset = get_preset(config_id)
    if preset is None or preset.pull is None:
        return {}
    return _recipe(preset.pull)


def _revision(prefs: dict, root: Path) -> str:
    route_keys = [*DEFAULT_ROUTES, CALENDAR_KEY]
    state = {
        "routes": {key: prefs.get(key) for key in route_keys},
        "boards": {
            config_id: (root / "ext_data" / config_id / "config.json").read_text(encoding="utf-8")
            if (root / "ext_data" / config_id / "config.json").is_file() else None
            for config_id in _BOARDS
        },
    }
    return hashlib.sha256(json.dumps(state, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def build_preview(root: Path) -> dict:
    root = root.resolve()
    prefs = _read_prefs(root)
    actions = []
    retained = []
    blockers = []

    for key, old in prefs.items():
        if key in _MIGRATABLE and old in _OLD:
            actions.append({"type": "preference", "key": key, "from": old, "to": "ifind"})
        elif key in DEFAULT_ROUTES and old in _OLD:
            retained.append({"key": key, "from": old, "reason": "no_ifind_replacement"})

    if CALENDAR_KEY not in prefs:
        retained.append({"key": CALENDAR_KEY, "reason": "implicit_calendar_requires_explicit_choice"})
    elif prefs.get(CALENDAR_KEY) in _OLD:
        actions.append({
            "type": "preference", "key": CALENDAR_KEY,
            "from": prefs[CALENDAR_KEY], "to": "ifind",
        })

    store = ExtConfigStore(root)
    for config_id, board_type in _BOARDS.items():
        path = root / "ext_data" / config_id / "config.json"
        if not path.exists():
            retained.append({"config_id": config_id, "reason": "deleted_or_not_created"})
            continue
        config = store.get(config_id)
        if config is None or config.pull is None:
            blockers.append(f"扩展配置 {config_id} 损坏或缺少拉取配置")
            continue
        if config_id == "ext_gn_ths" and (root / "ext_data" / "ext_gn_gx" / "config.json").is_file():
            retained.append({"config_id": config_id, "reason": "gx_concept_retired"})
            continue
        if config.pull.last_status == "running":
            blockers.append(f"扩展表 {config_id} 正在运行，请完成后再迁移")
        if config.pull.collector == "ifind.boards":
            continue
        if _recipe(config.pull) == _factory_recipe(config_id):
            actions.append({
                "type": "ext_pull", "config_id": config_id,
                "from": "fuyao_factory", "to": "ifind.boards", "board_type": board_type,
            })
        else:
            retained.append({"config_id": config_id, "reason": "custom_or_changed_recipe"})

    financial_status = root / "financial_versions" / "income" / "status.json"
    if financial_status.is_file():
        try:
            if json.loads(financial_status.read_text(encoding="utf-8")).get("status") == "running":
                blockers.append("财务同步正在运行，请完成后再迁移")
        except (OSError, ValueError):
            blockers.append("财务同步状态损坏，无法确认是否有任务运行")

    if actions:
        with _workspace(root):
            if not ifind_available():
                blockers.append("iFinD refresh token 未配置或当前不可用")

    revision = _revision(prefs, root)
    return {
        "revision": revision,
        "actions": actions,
        "retained": retained,
        "blockers": blockers,
        "requires_confirmation": bool(actions),
        "scope": "offline workspace only; no historical research or market data rewrite",
    }


def _last_job(root: Path) -> dict | None:
    path = root / "ifind_migrations" / "last.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, ValueError):
        return None


def apply_migration(root: Path, expected_revision: str) -> dict:
    root = root.resolve()
    last = _last_job(root)
    current_revision = _revision(_read_prefs(root), root)
    if (
        last and last.get("status") == "complete"
        and last.get("previous_revision") == expected_revision
        and last.get("revision") == current_revision
    ):
        return {"status": "already_applied", "job_id": last.get("job_id")}

    preview = build_preview(root)
    if preview["blockers"]:
        raise MigrationBlockedError("；".join(preview["blockers"]))
    if expected_revision != preview["revision"]:
        raise MigrationBlockedError("配置已变更，请重新生成迁移预览")
    if not preview["actions"]:
        return {"status": "no_changes", "revision": preview["revision"]}

    job_id = uuid.uuid4().hex
    job_dir = root / "ifind_migrations" / job_id
    previous = job_dir / "previous"
    previous.mkdir(parents=True)
    prefs_path = _prefs_path(root)
    if prefs_path.exists():
        (previous / "preferences.json").write_bytes(prefs_path.read_bytes())
    board_paths = {
        action["config_id"]: root / "ext_data" / action["config_id"] / "config.json"
        for action in preview["actions"] if action["type"] == "ext_pull"
    }
    for config_id, path in board_paths.items():
        (previous / f"{config_id}.json").write_bytes(path.read_bytes())
    atomic_write_text(job_dir / "plan.json", json.dumps(preview, ensure_ascii=False, indent=2))

    try:
        with _workspace(root), preferences.mutation():
            updates = {
                action["key"]: "ifind"
                for action in preview["actions"] if action["type"] == "preference"
            }
            if updates:
                preferences.save(updates)
            store = ExtConfigStore(root)
            for action in preview["actions"]:
                if action["type"] != "ext_pull":
                    continue
                config = store.get(action["config_id"])
                if config is None or config.pull is None:
                    raise MigrationBlockedError("迁移期间扩展配置消失或损坏")
                old_pull = config.pull
                new_pull = copy.deepcopy(old_pull)
                defaults = PullConfig()
                for key in _recipe(old_pull):
                    setattr(new_pull, key, getattr(defaults, key))
                new_pull.collector = "ifind.boards"
                new_pull.collector_params = {"board_type": action["board_type"]}
                config.pull = new_pull
                store.upsert(config)
    except Exception:  # noqa: BLE001 - restore any partial migration write before reporting failure
        if prefs_path.exists() and (previous / "preferences.json").exists():
            prefs_path.write_bytes((previous / "preferences.json").read_bytes())
        for config_id, path in board_paths.items():
            path.write_bytes((previous / f"{config_id}.json").read_bytes())
        preferences._invalidate_cache()
        atomic_write_text(job_dir / "status.json", json.dumps({"status": "rolled_back"}))
        raise MigrationBlockedError("迁移执行失败，已恢复备份配置") from None

    current = build_preview(root)
    manifest = {
        "job_id": job_id,
        "status": "complete",
        "previous_revision": expected_revision,
        "revision": current["revision"],
        "action_count": len(preview["actions"]),
    }
    atomic_write_text(job_dir / "status.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    atomic_write_text(root / "ifind_migrations" / "last.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return {
        "status": "applied", "job_id": job_id,
        "previous_revision": expected_revision, "revision": current["revision"],
        "action_count": len(preview["actions"]),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="iFinD 定向迁移预览与离线执行")
    parser.add_argument("--data-dir", required=True, type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--expected-revision")
    args = parser.parse_args(argv)
    if args.apply and not args.expected_revision:
        parser.error("--apply 必须同时提供 --expected-revision")
    if args.apply:
        result = apply_migration(args.data_dir, args.expected_revision)
    else:
        result = build_preview(args.data_dir)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
