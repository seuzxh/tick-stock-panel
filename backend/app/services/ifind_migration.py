"""Offline, confirmed migration of legacy routes to iFinD and GXQuotes."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import uuid
from pathlib import Path

import yaml

from app.data_providers.capabilities import DEFAULT_ROUTES
from app.plugins.ifind.credentials import REFRESH_TOKEN_ENV, REFRESH_TOKEN_FIELD
from app.services import provider_routing
from app.services.ext_data import PullConfig
from app.services.ext_presets import is_factory_board
from app.services.financial_versions import FINANCIAL_TABLES
from app.services.fs_utils import atomic_write_text
from app.services.legacy_market import CALENDAR_KEY, FUYAO_KEY, IFIND_FIELDS, fuyao_replacement

_BOARDS = {"ext_hy_ths": "industry", "ext_gn_ths": "concept"}
_NON_RECIPE = {
    "enabled", "schedule_minutes", "schedule_seconds", "schedule_time",
    "schedule_period", "schedule_day", "schedule_trading_only",
    "last_run", "last_status", "last_message", "last_rows", "next_run",
    "time_window_start", "time_window_end",
}


class MigrationBlockedError(Exception):
    pass


def _checked(path: Path) -> Path:
    if ".." in path.parts:
        raise MigrationBlockedError("迁移路径不能包含上级目录")
    for entry in (*reversed(path.parents), path):
        if entry.is_symlink() or (hasattr(entry, "is_junction") and entry.is_junction()):
            raise MigrationBlockedError("迁移路径不能使用符号链接")
    return path


def _read(path: Path) -> bytes | None:
    try:
        return _checked(path).read_bytes()
    except FileNotFoundError:
        return None


def _root(path: Path) -> Path:
    root = _checked(path.absolute())
    if not root.is_dir():
        raise MigrationBlockedError("迁移工作区不存在或不可用")
    return root


def _object(data: bytes | None) -> dict:
    if data is None:
        return {}
    try:
        value = json.loads(data.decode("utf-8"))
    except ValueError:
        raise MigrationBlockedError("配置或迁移记录损坏，已停止迁移") from None
    if not isinstance(value, dict):
        raise MigrationBlockedError("配置或迁移记录格式无效，已停止迁移")
    return value


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _provider_blocker(root: Path) -> str:
    if _checked(root / "plugins/ifind").exists():
        return "内置 iFinD 与同名外部插件冲突，请在设置页核对"
    sources = _checked(root / "data_sources")
    for path in sources.iterdir() if sources.exists() else ():
        if path.suffix.lower() not in {".yaml", ".yml"}:
            continue
        try:
            raw = yaml.safe_load(_checked(path).read_text(encoding="utf-8"))
        except (yaml.YAMLError, UnicodeError):
            return "HTTP 数据源配置损坏，无法确认 iFinD 身份"
        if path.stem.lower() == "ifind" or (
            isinstance(raw, dict) and str(raw.get("name", "")).strip().lower() == "ifind"
        ):
            return "内置 iFinD 与同名 HTTP 数据源冲突，请在设置页核对"
    secrets = _object(_read(root / "user_data/secrets.json"))
    token = secrets.get(REFRESH_TOKEN_FIELD) or os.environ.get(REFRESH_TOKEN_ENV)
    if not isinstance(token, str) or not token.strip():
        return "iFinD refresh token 未配置或当前不可用"
    return ""


def _action_needs_ifind(action: dict) -> bool:
    return action.get("to") in ("ifind", "ifind.boards")


def _targets(root: Path) -> dict[str, Path]:
    return {
        "preferences": root / "user_data/preferences.json",
        **{key: root / "ext_data" / key / "config.json" for key in _BOARDS},
    }


def _task_blockers(root: Path, snapshot: dict[str, bytes | None]) -> list[str]:
    blockers = []
    for config_id in _BOARDS:
        pull = _object(snapshot[config_id]).get("pull")
        if isinstance(pull, dict) and pull.get("last_status") == "running":
            blockers.append(f"扩展表 {config_id} 正在运行，请完成后再迁移")
    for table in FINANCIAL_TABLES:
        try:
            status = _object(_read(root / "financial_versions" / table / "status.json"))
            if "running" in (status.get("state"), status.get("status")):
                blockers.append("财务同步正在运行，请完成后再迁移")
        except (OSError, MigrationBlockedError):
            blockers.append("财务同步状态损坏，无法确认是否有任务运行")
    return blockers


def _preview(root: Path, snapshot: dict[str, bytes | None], *, after_cleanup: bool = False) -> dict:
    prefs = _object(snapshot["preferences"])
    credentials = None if after_cleanup else _read(root / "user_data/secrets.json")
    cleanup = FUYAO_KEY in _object(credentials)
    gx = _read(root / "ext_data/ext_gn_gx/config.json")
    actions = []
    retained = []
    blockers = _task_blockers(root, snapshot)

    for key, old in prefs.items():
        if key not in DEFAULT_ROUTES and key != CALENDAR_KEY:
            continue
        if old is not None and not isinstance(old, str):
            raise MigrationBlockedError("数据源偏好格式无效")
        target = fuyao_replacement(key, old)
        if old == "tdxquant":
            if key not in IFIND_FIELDS:
                retained.append({"key": key, "from": old, "reason": "supported_source_not_retired"})
                continue
            target = "ifind"
        if target:
            actions.append({"type": "preference", "key": key, "from": old, "to": target})

    if CALENDAR_KEY not in prefs:
        retained.append({"key": CALENDAR_KEY, "reason": "implicit_calendar_requires_explicit_choice"})

    for config_id, board_type in _BOARDS.items():
        if snapshot[config_id] is None:
            retained.append({"config_id": config_id, "reason": "deleted_or_not_created"})
            continue
        config = _object(snapshot[config_id])
        if config.get("id") != config_id or not isinstance(config.get("pull"), dict):
            blockers.append(f"扩展配置 {config_id} 损坏或缺少拉取配置")
            continue
        if config_id == "ext_gn_ths" and gx is not None:
            retained.append({"config_id": config_id, "reason": "gx_concept_retired"})
            continue
        if config["pull"].get("collector") == "ifind.boards":
            continue
        if is_factory_board(config_id, config):
            actions.append({
                "type": "ext_pull", "config_id": config_id,
                "from": "fuyao_factory", "to": "ifind.boards", "board_type": board_type,
                "timeout_seconds": 120,
            })
        else:
            retained.append({"config_id": config_id, "reason": "custom_or_changed_recipe"})

    if any(action.get("key") in ("minute_data_provider", "full_minute_data_provider") for action in actions):
        for name in provider_routing._MINUTE_TABLES:
            _checked(root / name)
        if provider_routing.needs_minute_migration(root):
            blockers.append("已有未校验的历史分钟数据，请先在设置页完成原价迁移")
    if any(action.get("key") == "adj_factor_provider" for action in actions):
        for name in (*provider_routing._FACTORS, *provider_routing._HISTORY):
            _checked(root / name)
        if provider_routing.factor_history_present(root):
            blockers.append("已有复权历史，请先在设置页执行复权因子切源迁移")
    if any(_action_needs_ifind(action) for action in actions) and (reason := _provider_blocker(root)):
        blockers.append(reason)
    state = {
        "root": str(root), "actions": actions, "retained": retained, "blockers": blockers,
        "files": {name: _digest(data) if data is not None else None
                  for name, data in {**snapshot, "gx": gx}.items()},
    }
    if cleanup:
        state["credential_revision"] = _digest(credentials)
    revision = _digest(json.dumps(state, sort_keys=True).encode())
    return {
        "revision": revision,
        "remove_retired_key": cleanup,
        "actions": actions,
        "retained": retained,
        "blockers": blockers,
        "requires_confirmation": bool(actions) or cleanup,
        "scope": "offline workspace only; no historical research or market data rewrite",
    }


def _snapshot(root: Path) -> dict[str, bytes | None]:
    return {name: _read(path) for name, path in _targets(root).items()}


def build_preview(root: Path) -> dict:
    root = _root(root)
    try:
        last = _object(_read(root / "ifind_migrations/last.json"))
        preview = _preview(root, _snapshot(root))
        if last.get("status") == "running":
            preview["blockers"].append("迁移中断，请停服后使用原 revision 再次执行以恢复备份")
            preview["recovery_revision"] = last.get("previous_revision")
        return preview
    except OSError:
        raise MigrationBlockedError("无法读取迁移工作区") from None


def _changes(snapshot: dict[str, bytes | None], actions: list[dict]) -> dict[str, str]:
    changed = {}
    for action in actions:
        if action["type"] == "preference":
            prefs = changed.setdefault("preferences", _object(snapshot["preferences"]))
            prefs[action["key"]] = action["to"]
        else:
            name = action["config_id"]
            config = _object(snapshot[name])
            pull = PullConfig(
                collector=action["to"], collector_params={"board_type": action["board_type"]},
                timeout_seconds=action["timeout_seconds"],
            ).to_dict()
            config["pull"].update({key: value for key, value in pull.items() if key not in _NON_RECIPE})
            changed[name] = config
    return {name: json.dumps(value, ensure_ascii=False, indent=2) for name, value in changed.items()}


def _replace_bytes(path: Path, data: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=_checked(path.parent), delete=False) as stream:
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        except OSError:
            stream.close()
            Path(stream.name).unlink(missing_ok=True)
            raise
    try:
        os.replace(stream.name, _checked(path))
    finally:
        Path(stream.name).unlink(missing_ok=True)


def _write(path: Path, text: str) -> None:
    _checked(path)
    temporary = _checked(path.with_suffix(path.suffix + ".tmp"))
    if temporary.exists():
        _replace_bytes(path, text.replace("\n", os.linesep).encode())
    else:
        atomic_write_text(path, text, mode=0o600, durable=True)


def _record(path: Path, document: dict) -> None:
    _write(path, json.dumps(document, ensure_ascii=False, indent=2))


def _restore(root: Path, journal: dict) -> dict:
    if blockers := _task_blockers(root, _snapshot(root)):
        raise MigrationBlockedError("；".join(blockers))
    targets = _targets(root)
    job_id = journal.get("job_id")
    files = journal.get("files")
    if (
        not isinstance(job_id, str) or not re.fullmatch("[0-9a-f]{32}", job_id)
        or journal.get("workspace") != _digest(os.fsencode(root))
        or not isinstance(files, dict) or not files or not files.keys() <= targets.keys()
    ):
        raise MigrationBlockedError("迁移恢复记录无效，请人工核对")
    job = _checked(root / "ifind_migrations" / job_id)
    restore = {}
    for name, hashes in files.items():
        backup = _read(job / "previous" / f"{name}.json")
        if backup is None or not isinstance(hashes, dict) or _digest(backup) != hashes.get("before"):
            raise MigrationBlockedError("迁移备份缺失或已变更，请人工核对")
        path = targets[name]
        current = _read(path)
        if current == backup:
            continue
        if current is None or _digest(current) != hashes.get("after"):
            raise MigrationBlockedError("迁移后配置已变更，停止恢复以保留用户修改")
        restore[path] = backup
    for path, backup in restore.items():
        _replace_bytes(path, backup)
    result = {"job_id": job_id, "status": "rolled_back"}
    _record(job / "status.json", result)
    _record(job.parent / "last.json", result)
    return result


def _apply(root: Path, expected_revision: str) -> dict:
    last_path = root / "ifind_migrations/last.json"
    last = _object(_read(last_path))
    if last.get("status") == "running":
        if expected_revision != last.get("previous_revision"):
            raise MigrationBlockedError("存在未完成的迁移，请使用原 revision 恢复")
        return _restore(root, last)

    snapshot = _snapshot(root)
    preview = _preview(root, snapshot)
    if (
        last and last.get("status") == "complete"
        and last.get("previous_revision") == expected_revision
        and last.get("revision") == preview["revision"]
    ):
        return {"status": "already_applied", "job_id": last.get("job_id")}

    if preview["blockers"]:
        raise MigrationBlockedError("；".join(preview["blockers"]))
    if expected_revision != preview["revision"]:
        raise MigrationBlockedError("配置已变更，请重新生成迁移预览")
    secret_path = root / "user_data/secrets.json"
    original_secrets = _read(secret_path) if preview["remove_retired_key"] else None
    if not preview["actions"]:
        if original_secrets is None:
            return {"status": "no_changes", "revision": preview["revision"]}
        if _preview(root, _snapshot(root))["revision"] != expected_revision:
            raise MigrationBlockedError("配置已变更，请重新生成迁移预览")
        _cleanup_key(secret_path, original_secrets)
        return {"status": "applied", "revision": build_preview(root)["revision"], "action_count": 1}

    job_id = uuid.uuid4().hex
    job_dir = _checked(last_path.parent / job_id)
    previous = job_dir / "previous"
    targets = _targets(root)
    changes = _changes(snapshot, preview["actions"])
    job_dir.mkdir(mode=0o700, parents=True)
    previous.mkdir(mode=0o700)
    journal = {
        "job_id": job_id, "status": "running", "previous_revision": expected_revision,
        "workspace": _digest(os.fsencode(root)), "files": {},
    }
    for name, text in changes.items():
        original = snapshot[name]
        if original is None:
            raise MigrationBlockedError("迁移目标缺失")
        with _checked(previous / f"{name}.json").open("xb") as stream:
            stream.write(original)
            stream.flush()
            os.fsync(stream.fileno())
        journal["files"][name] = {
            "before": _digest(original), "after": _digest(text.replace("\n", os.linesep).encode()),
        }
    _record(job_dir / "plan.json", preview)
    _record(last_path, journal)
    try:
        if _preview(root, _snapshot(root))["revision"] != expected_revision:
            raise MigrationBlockedError("迁移期间配置已变更")
        for name, text in changes.items():
            if _read(targets[name]) != snapshot[name]:
                raise MigrationBlockedError("迁移期间配置已变更")
            _write(targets[name], text)
        written = _snapshot(root)
        for name, hashes in journal["files"].items():
            data = written[name]
            if data is None or _digest(data) != hashes["after"]:
                raise MigrationBlockedError("迁移目标已变更，停止提交")
        current = _preview(root, written, after_cleanup=original_secrets is not None)
        ifind_still_required = any(_action_needs_ifind(action) for action in preview["actions"])
        if current["blockers"] or current["actions"] or (
            ifind_still_required and _provider_blocker(root)
        ):
            raise MigrationBlockedError("迁移后核验失败")
        manifest = {
            "job_id": job_id, "status": "complete", "previous_revision": expected_revision,
            "revision": current["revision"], "action_count": len(preview["actions"]) + int(preview["remove_retired_key"]),
        }
        _record(job_dir / "status.json", manifest)
        _record(last_path, manifest)
    except (OSError, MigrationBlockedError, ValueError, RuntimeError):
        _restore(root, journal)
        raise MigrationBlockedError("迁移执行失败，已恢复备份配置") from None
    if original_secrets is not None:
        try:
            _cleanup_key(secret_path, original_secrets)
        except (OSError, MigrationBlockedError) as exc:
            raise MigrationBlockedError("路由已迁移，旧凭据清理未完成，请重新预览后重试") from exc
    return {**manifest, "status": "applied"}


def _cleanup_key(path: Path, original: bytes) -> None:
    # 凭据只在配置提交后清理，不进入迁移备份或恢复日志。
    if _read(path) != original:
        raise MigrationBlockedError("凭据已变更，请重新生成迁移预览")
    values = _object(original)
    values.pop(FUYAO_KEY)
    _record(path, values)


def apply_migration(root: Path, expected_revision: str) -> dict:
    try:
        return _apply(_root(root), expected_revision)
    except OSError:
        raise MigrationBlockedError("迁移读写失败，请保持停服并检查备份及恢复记录") from None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="iFinD 定向迁移，仅限停服后的独占工作区。中断后以原 revision 重试恢复。")
    parser.add_argument("--data-dir", required=True, type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--expected-revision")
    args = parser.parse_args(argv)
    if args.apply and not args.expected_revision:
        parser.error("--apply 必须同时提供 --expected-revision")
    try:
        if args.apply:
            result = apply_migration(args.data_dir, args.expected_revision)
        else:
            result = build_preview(args.data_dir)
    except MigrationBlockedError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
