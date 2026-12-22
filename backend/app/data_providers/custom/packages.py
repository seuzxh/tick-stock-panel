"""External provider packages. Static inspection never imports uploaded code.

The existing loader owns provider instances. This module owns immutable package
versions and activation state only; it never installs into the host environment.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import re
import shutil
import sqlite3
import sys
import tempfile
import types
from contextlib import contextmanager
from pathlib import Path

import yaml
from packaging.version import Version

from app.config import settings
from app.services.fs_utils import atomic_write_text
from app.services.legacy_market import (
    RETIRED_SECRETS,
    RetiredSourceError,
    is_retired,
    is_retired_url,
)
from app.services.package_archive import MAX_EXPANDED as MAX_EXPANDED
from app.services.package_archive import MAX_UPLOAD as MAX_UPLOAD
from app.services.package_archive import compatibility, read_code_archive

NAME = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
VERSION = re.compile(r"\d+\.\d+\.\d+(?:[a-zA-Z0-9.+-]*)\Z")
ENTRY = re.compile(r"[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*:[a-zA-Z_]\w*\Z")
DATASETS = {
    "instruments",
    "daily",
    "adj_factor",
    "minute",
    "full_minute",
    "realtime",
    "depth5",
    "financial",
    "trade_detail",
}
# Once per process: never activate a staged update during a settings reload.
_started: set[str] = set()


def root() -> Path:
    return settings.data_dir / "plugins"


def directory(name: str) -> Path:
    if not NAME.fullmatch(name):
        raise ValueError("插件标识非法")
    path = root() / name
    if path.is_symlink() or root().is_symlink():
        raise ValueError("插件目录不能是符号链接")
    return path


@contextmanager
def mutation():
    root().mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(root() / ".management.sqlite", timeout=5)
    try:
        conn.execute("BEGIN EXCLUSIVE")
        yield
    finally:
        conn.rollback()
        conn.close()


def read_state(name: str) -> dict | None:
    if not NAME.fullmatch(name):
        return None
    path = directory(name) / "state.json"
    if not path.exists():
        return None
    state = json.loads(path.read_text(encoding="utf-8"))
    if state.get("schema") != 1:
        raise ValueError("不支持的插件安装状态版本")
    return state


def write_state(name: str, state: dict):
    directory(name).mkdir(parents=True, exist_ok=True)
    atomic_write_text(directory(name) / "state.json", json.dumps(state, ensure_ascii=False))


def version_dir(name: str, version: str) -> Path:
    if not VERSION.fullmatch(version):
        raise ValueError("插件版本非法")
    path = directory(name) / "versions" / version
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("插件版本目录不能是符号链接")
    return path


def manifest(name: str, version: str | None = None) -> dict | None:
    state = read_state(name)
    if state is None:
        return None
    version = version or state["active"]
    doc = yaml.safe_load((version_dir(name, version) / "plugin.yaml").read_text("utf-8"))
    validate_manifest(doc)
    if doc["name"] != name or doc["version"] != version:
        raise ValueError("插件清单与安装记录不一致")
    return doc


def existing_ifind_manifest() -> dict | None:
    """Recognize a legacy installation without importing code or altering its state."""
    from . import loader

    if loader.ifind_http_config_path() is not None:
        return None
    try:
        if (directory("ifind") / "state.json").is_symlink():
            return None
        state = read_state("ifind")
        if not state or state.get("remove") or type(state.get("enabled", True)) is not bool:
            return None
        active, hashes = state["active"], state.get("hashes")
        if not isinstance(active, str) or not isinstance(hashes, dict) or active not in hashes:
            return None
        if (version_dir("ifind", active) / "plugin.yaml").is_symlink():
            return None
        return manifest("ifind", active)
    except (AttributeError, KeyError, OSError, TypeError, ValueError, yaml.YAMLError):
        return None


def validate_manifest(doc: dict):
    if isinstance(doc, dict) and is_retired(doc.get("name")):
        raise RetiredSourceError("行情源名称已停用")
    if not isinstance(doc, dict):
        raise ValueError("plugin.yaml 必须是对象")
    if not NAME.fullmatch(str(doc.get("name", ""))):
        raise ValueError("name 必须是小写字母开头的字母、数字、下划线")
    if not VERSION.fullmatch(str(doc.get("version", ""))):
        raise ValueError("version 必须是有效版本，例如 1.0.0")
    Version(doc["version"])
    if type(doc.get("plugin_api_version")) is not int or doc["plugin_api_version"] != 1:
        raise ValueError("仅支持 plugin_api_version: 1")
    for field in ("entry", "check"):
        if (field == "entry" or doc.get(field)) and not ENTRY.fullmatch(str(doc.get(field, ""))):
            raise ValueError(f"{field} 应使用包内相对模块引用，例如 provider:MyProvider")
    datasets = doc.get("datasets")
    if not isinstance(datasets, list) or not datasets or any(not isinstance(x, str) or x not in DATASETS for x in datasets):
        raise ValueError("datasets 必须声明已支持的数据集")
    for key in ("display_name", "description", "api_key_env", "homepage", "key_manage_url", "register_url", "author", "billing", "billing_note", "install_hint"):
        if key in doc and (not isinstance(doc[key], str) or len(doc[key]) > 4000):
            raise ValueError(f"{key} 必须是文本且不超过 4000 字符")
    for key in ("homepage_label", "key_manage_label"):
        if key in doc and (not isinstance(doc[key], str) or len(doc[key]) > 200):
            raise ValueError(f"{key} 必须是文本且不超过 200 字符")
    if doc.get("api_key_env") and not re.fullmatch(r"[A-Z][A-Z0-9_]{0,127}", doc["api_key_env"]):
        raise ValueError("api_key_env 必须是大写环境变量名")
    if doc.get("api_key_env", "").casefold() in RETIRED_SECRETS:
        raise RetiredSourceError("行情源凭据已停用")
    for key in ("homepage", "key_manage_url", "register_url"):
        if doc.get(key) and is_retired_url(doc[key]):
            raise RetiredSourceError("行情源地址已停用")
        if doc.get(key) and not doc[key].startswith("https://"):
            raise ValueError(f"{key} 必须使用 HTTPS")
    if "usage_notes" in doc and (not isinstance(doc["usage_notes"], list) or any(not isinstance(x, str) for x in doc["usage_notes"])):
        raise ValueError("usage_notes 必须是文本列表")
    if doc.get("runtime", "none") not in ("none", "python"):
        raise ValueError("外部安装暂只支持 none/python 运行时，不安装额外运行时")
    if doc.get("hidden"):
        raise ValueError("外部安装的插件不能隐藏卡片")


def inspect_archive(data: bytes) -> tuple[dict, dict[str, bytes]]:
    files = read_code_archive(data)
    if "plugin.yaml" not in files or len(files["plugin.yaml"]) > 64 * 1024:
        raise ValueError("包根目录需要 plugin.yaml（最大 64 KiB）")
    doc = yaml.safe_load(files["plugin.yaml"])
    validate_manifest(doc)
    for field in ("entry", "check"):
        if doc.get(field):
            module = doc[field].split(":")[0].replace(".", "/")
            if f"{module}.py" not in files and f"{module}/__init__.py" not in files:
                raise ValueError(f"{field} 指定的模块不存在")
    for name, payload in files.items():
        if name.endswith(".py"):
            try:
                compile(payload, name, "exec")
            except (SyntaxError, ValueError) as exc:
                raise ValueError(f"Python 文件语法错误: {name}") from exc
    errors = compatibility(doc)
    from . import loader
    name = doc["name"]
    builtin_dir = loader.plugins_dir() / name
    legacy_ifind = name == "ifind" and (builtin_dir / "plugin.yaml").is_file() and existing_ifind_manifest() is not None
    if (builtin_dir.exists() and not legacy_ifind) or is_retired(name) or any(
        (loader.data_sources_dir() / f"{name}{suffix}").exists() for suffix in (".yaml", ".yml")
    ):
        raise ValueError("插件名称与内置插件或 HTTP 数据源冲突")
    state = read_state(doc["name"])
    digest = hashlib.sha256(data).hexdigest()
    if state and doc["version"] in state["hashes"] and state["hashes"][doc["version"]] != digest:
        raise ValueError("相同版本已有不同内容，请提升版本号")
    return {"manifest": doc, "digest": digest, "errors": errors,
            "pending_version": state.get("pending") if state else None,
            "revision": hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest(),
            "installed_version": state["active"] if state else None}, files


def import_module(doc: dict, module: str):
    path = version_dir(doc["name"], doc["version"])
    # Root-specific namespace keeps different installations and tests independent.
    contents = b"".join(file.read_bytes() for file in sorted(path.rglob("*.py")))
    digest = hashlib.sha256(str(path.resolve()).encode() + contents).hexdigest()[:20]
    namespace = f"_tsp_provider_{digest}"
    if namespace not in sys.modules:
        package = types.ModuleType(namespace)
        package.__path__ = [str(path)]
        package.__package__ = namespace
        sys.modules[namespace] = package
    return importlib.import_module(f"{namespace}.{module}")


def load_entry(doc: dict, entry: str):
    module, attr = entry.split(":")
    return getattr(import_module(doc, module), attr)


def build_provider(doc: dict):
    if is_retired(doc.get("name")):
        raise RetiredSourceError("行情源名称已停用")
    issues = compatibility(doc)
    if issues:
        raise ValueError("；".join(issues))
    factory = load_entry(doc, doc["entry"])
    if not callable(factory):
        raise ValueError("entry 必须指向 Provider 类或工厂")
    if doc.get("api_key_env"):
        module = import_module(doc, doc["entry"].split(":")[0])
        if not callable(getattr(module, "probe_api_key", None)):
            raise ValueError("声明 API Key 的插件必须提供 probe_api_key")
    from app import secrets_store
    if doc.get("api_key_env") and not secrets_store.get_env_backed_secret(f"{doc['name']}_api_key", doc["api_key_env"]):
        return None, "待配置 API Key"
    if doc.get("check"):
        check = load_entry(doc, doc["check"])()
        ok, reason = check if isinstance(check, tuple) else (check, "不可用")
        if not ok:
            key = secrets_store.get_env_backed_secret(f"{doc['name']}_api_key", doc.get("api_key_env", ""))
            return None, str(reason).replace(key, "[已隐藏]") if key else str(reason)
    provider = factory()
    try:
        if provider.name != doc["name"] or set(provider.config.datasets) != set(doc["datasets"]):
            raise ValueError("Provider 名称/能力声明与清单不一致")
        required = {
            "instruments": "get_instruments",
            "daily": "get_daily",
            "adj_factor": "get_adj_factors",
            "minute": "get_minute",
            "realtime": "get_realtime",
            "depth5": "get_depth_batch",
            "financial": "get_financials",
            "trade_detail": "get_trade_details",
        }
        for dataset in doc["datasets"]:
            methods = ("get_intraday_batch", "get_minute") if dataset == "full_minute" else (required[dataset],)
            if not any(callable(getattr(provider, method, None)) for method in methods):
                raise ValueError(f"缺少 {dataset} 数据方法")
        if not callable(getattr(provider, "close", None)):
            raise ValueError("Provider 缺少 close 方法")
    except Exception:
        close = getattr(provider, "close", None)
        if callable(close):
            close()
        raise
    return provider, "已就绪"


def install(data: bytes, digest: str, revision: str | None = None) -> dict:
    from . import loader
    with mutation():
        preview, files = inspect_archive(data)
        if preview["digest"] != digest:
            raise ValueError("插件包与预览不一致，请重新预览")
        if revision is not None and preview["revision"] != revision:
            raise ValueError("插件状态已变化，请重新预览")
        if preview["errors"]:
            raise ValueError("；".join(preview["errors"]))
        doc = preview["manifest"]
        name, version = doc["name"], doc["version"]
        state = read_state(name)
        if state and state.get("remove"):
            raise ValueError("插件正在等待卸载，请先重启")
        if state and version == state["active"]:
            return {"name": name, "message": "此版本已安装"}
        if state and Version(version) <= Version(state["active"]):
            raise ValueError("升级需要更高版本；退回旧版本请使用回退操作")
        target = version_dir(name, version)
        if target.exists() and any(not (target / filename).is_file() or (target / filename).read_bytes() != payload for filename, payload in files.items()):
            raise ValueError("该版本目录已有其他内容，请提升版本号")
        created = not target.exists()
        if created:
            target.parent.mkdir(parents=True, exist_ok=True)
            staging = Path(tempfile.mkdtemp(prefix=".stage-", dir=target.parent))
            try:
                for filename, payload in files.items():
                    dest = staging / filename
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(payload)
                staging.rename(target)
            finally:
                if staging.exists():
                    shutil.rmtree(staging)
        if state:
            state["hashes"][version] = digest
            state["pending"] = version
            write_state(name, state)
            loader.refresh_external_metadata(name)
            return {"name": name, "message": "新版本已暂存，重启后生效"}
        # No live version exists: validate before publishing the installation record.
        try:
            provider, reason = build_provider(doc)
        except Exception as exc:
            raise ValueError("插件加载失败，请检查开发文档中的 Provider 契约") from exc
        try:
            write_state(name, {"schema": 1, "active": version, "hashes": {version: digest}, "enabled": True})
        except OSError:
            if provider is not None:
                provider.close()
            if created:
                shutil.rmtree(target)
            raise
        _started.add(str(directory(name).resolve()))
        loader.publish_external(doc, provider, reason)
        return {"name": name, "message": "安装完成，请配置并选择启用能力"}


def referenced_by(name: str) -> list[str]:
    from app.data_providers.capabilities import CAPABILITY_REGISTRY
    from app.services import preferences
    prefs = preferences.load()
    return [cap["label"] for cap in CAPABILITY_REGISTRY if cap["field"] and str(prefs.get(cap["field"], "")).lower() == name]


def manage(name: str, action: str, *, reset_routes: bool = False) -> dict:
    from app.data_providers.capabilities import CAPABILITY_REGISTRY
    from app.services import preferences, provider_routing

    from . import loader
    bundled = NAME.fullmatch(name) and (loader.plugins_dir() / name / "plugin.yaml").is_file()
    if bundled and name != "ifind":
        raise ValueError("内置插件不能通过外部插件管理")
    with provider_routing.routing_lock, mutation(), preferences.mutation():
        if bundled and existing_ifind_manifest() is None:
            raise ValueError("内置插件不能通过外部插件管理")
        state = read_state(name)
        if not state:
            raise ValueError("外部插件不存在")
        original_state = state.copy()
        original_routes = {}
        route_updates = {}
        if reset_routes and action != "remove":
            raise ValueError("只有卸载操作可以同时恢复能力的默认来源")
        if action in ("disable", "remove"):
            refs = referenced_by(name)
            if refs and not reset_routes:
                raise ValueError(f"请先切换这些能力的数据源：{'、'.join(refs)}")
        if reset_routes:
            prefs = preferences.load()
            for cap in CAPABILITY_REGISTRY:
                field = cap["field"]
                if field and str(prefs.get(field, "")).lower() == name:
                    original_routes[field] = prefs[field]
                    route_updates[field] = cap["default"]
            if provider_routing.factor_switch_requires_migration(settings.data_dir, route_updates):
                raise ValueError("本机已有复权历史，请先在数据源设置中切换复权因子来源，再卸载插件")
        if action == "rollback":
            if not state.get("previous"):
                raise ValueError("没有可回退版本")
            state["pending"] = state["previous"]
        elif action == "cancel-update":
            state.pop("pending", None)
        elif action == "remove":
            state["remove"] = True
            state["enabled"] = False
        elif action in ("enable", "disable"):
            if state.get("remove"):
                raise ValueError("插件正在等待卸载，请先重启")
            state["enabled"] = action == "enable"
        else:
            raise ValueError("不支持的插件操作")
        write_state(name, state)
        try:
            if route_updates:
                preferences.save(route_updates)
        except Exception:
            # Do not stop the live provider if the routing change cannot persist.
            write_state(name, original_state)
            raise
        if action in ("enable", "disable", "remove"):
            try:
                loader.refresh_plugin(name)
            except Exception:
                write_state(name, original_state)
                if original_routes:
                    preferences.save(original_routes)
                loader.refresh_plugin(name)
                raise
        else:
            loader.refresh_external_metadata(name)
        if action == "remove":
            if name == "ifind" and bundled:
                message = "插件已停用，保留同名插件文件和已保存的 Key"
            else:
                message = "插件已停用，重启后删除插件文件；已保存的 Key 保留"
            if route_updates:
                message = "引用此插件的能力已恢复默认来源。" + message
            return {"name": name, "message": message}
        return {"name": name, "message": "操作完成" + ("，重启后生效" if action == "rollback" else "")}


# Canonical 0.5.0 full and desktop-compat archives. Hash extracted content
# because ZIP metadata varies and the editable state.json is not proof of identity.
_GX_FILES = ("README.md", "boards.py", "client.py", "normalize.py", "plugin.yaml", "provider.py", "universe.py")
_GX_DIGESTS = {
    "3baa27bfa4979d409e41b20cc7878afcdda925a401fe46d86803d6154aab2d95",
    "0057f6668c78198a12a2760c1ad7220afde946ed4154b5c0617504a3004d2136",
    "d082274f5c6e3ebf7d8f49244643c9dc9d767c4cc37026503fb89a4251d7436e",
    "59b8fac88fbd3140c0ba2dae77decea2d1c035753c80d6be2b4d452f7248572c",
    "7a154fb7d58f37fd7cdefd8573bb6cfe157d1d5b00660675fb4644e7cd7b8f0b",
    "98697d93c800474a3cfaf4b3873d0211927e1daf60fbaf0d4747e9369da2c460",
    "87ac8f616799c88d5afacf91aeb3b69650a9d530cd4500d22139c4f4c9c045e2",
}


def gxquotes_block_reason() -> str:
    """Keep installed files intact. Never import an external copy to identify it."""
    conflict = "同名 GXQuotes 外部插件冲突，请备份并移出旧插件目录后重试"
    try:
        base = directory("gxquotes")
        if not base.exists():
            return ""
        state = read_state("gxquotes")
        if not state or state.get("pending") or state.get("active") != "0.5.0":
            return conflict
        folder = version_dir("gxquotes", state["active"])
        if {p.name for p in folder.iterdir() if p.name != "__pycache__"} != set(_GX_FILES):
            return conflict
        digest = hashlib.sha256()
        for name in _GX_FILES:
            item = folder / name
            if item.is_symlink() or not item.is_file() or item.stat().st_size > 128 * 1024:
                return conflict
            digest.update(hashlib.sha256(item.read_bytes()).digest())
        if digest.hexdigest() not in _GX_DIGESTS:
            return conflict
        if state.get("enabled", True) is not True or state.get("remove"):
            return "旧版 GXQuotes 已停用，保留原状态"
    except (OSError, ValueError, TypeError, AttributeError):
        return conflict
    return ""


def discover():
    """Apply pending versions once at cold discovery, before capability detection."""
    if not root().exists():
        return
    from . import loader
    for path in sorted(root().iterdir()):
        if not path.is_dir() or not NAME.fullmatch(path.name) or path.is_symlink():
            continue
        name = path.name
        # Reserve bundled names before applying external lifecycle changes.
        bundled = (loader.plugins_dir() / name / "plugin.yaml").is_file()
        if bundled and name != "ifind":
            continue
        try:
            with mutation():
                if bundled and existing_ifind_manifest() is None:
                    continue
                state = read_state(name)
                if state is None:
                    continue
                identity = str(path.resolve())
                cold = identity not in _started
                if cold and state.get("remove"):
                    shutil.rmtree(directory(name))
                    continue
                if cold:
                    _started.add(identity)
                    if state.get("pending") and state.get("enabled", True):
                        pending = state["pending"]
                        try:
                            candidate = manifest(name, pending)
                            provider, _ = build_provider(candidate)
                            if provider:
                                provider.close()
                            state["previous"], state["active"] = state["active"], pending
                            state.pop("error", None)
                        except Exception:  # noqa: BLE001 — retain the last working version
                            state["error"] = "新版本加载失败，已保留原版本"
                        state.pop("pending", None)
                        write_state(name, state)
                doc = manifest(name)
                # Only a confirmed legacy iFinD installation can keep a bundled name.
                if ((loader.plugins_dir() / name).exists() and not bundled) or is_retired(name) or any(
                    (loader.data_sources_dir() / f"{name}{suffix}").exists() for suffix in (".yaml", ".yml")
                ):
                    raise ValueError("插件名称冲突")
                loader.refresh_plugin(name, manifest_doc=doc)
        except Exception:  # noqa: BLE001 — one malformed package must not block startup
            loader.record_external_error(name)
