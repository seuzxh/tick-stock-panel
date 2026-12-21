import asyncio
import json

import pytest

from app.services import ifind_migration as migration
from app.services.ext_data import ExtConfigStore
from app.services.ext_presets import _legacy_fuyao_pull, get_preset


@pytest.fixture(autouse=True)
def available(monkeypatch):
    monkeypatch.setenv("IFIND_API_KEY", "fixture")


def write_prefs(root, **updates):
    path = root / "user_data" / "preferences.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(updates), encoding="utf-8")
    return path.read_bytes()


def install_legacy_fuyao_board(root, config_id, *, mutate=None):
    """安装退役前的 fuyao HTTP 出厂板块配置 (当前预设已切到 ifind.boards)。"""
    config = get_preset(config_id)
    config.pull = _legacy_fuyao_pull(config_id)
    if mutate:
        mutate(config)
    ExtConfigStore(root).upsert(config)
    return (root / "ext_data" / config_id / "config.json").read_bytes()


def test_preview_is_read_only_and_separates_retained_dependencies(tmp_path):
    original = write_prefs(
        tmp_path, adj_factor_provider="fuyao", financial_data_provider="tdxquant",
        daily_data_provider="fuyao", minute_data_provider="tdxquant",
        custom_setting={"keep": True},
    )
    industry = install_legacy_fuyao_board(tmp_path, "ext_hy_ths")

    def change_concept(config):
        config.pull.url = "https://example.com/my-own-concepts"

    concept = install_legacy_fuyao_board(tmp_path, "ext_gn_ths", mutate=change_concept)
    before = {p: p.read_bytes() for p in [
        tmp_path / "user_data/preferences.json",
        tmp_path / "ext_data/ext_hy_ths" / "config.json",
        tmp_path / "ext_data/ext_gn_ths" / "config.json",
    ]}

    preview = migration.build_preview(tmp_path)

    assert {(a["type"], a.get("key") or a.get("config_id"), a.get("to")) for a in preview["actions"]} == {
        ("preference", "adj_factor_provider", "ifind"),
        ("preference", "financial_data_provider", "ifind"),
        ("preference", "daily_data_provider", "gxquotes"),
        ("ext_pull", "ext_hy_ths", "ifind.boards"),
    }
    # tdxquant 仍是受支持在线源, 行情路由不迁移; 自定义 URL 的板块配方保留。
    assert any(
        item["key"] == "minute_data_provider" and item["reason"] == "supported_source_not_retired"
        for item in preview["retained"]
    )
    assert any(item.get("config_id") == "ext_gn_ths" and item["reason"] == "custom_or_changed_recipe" for item in preview["retained"])
    assert preview["blockers"] == []
    assert all(path.read_bytes() == content for path, content in before.items())
    assert original == before[tmp_path / "user_data/preferences.json"]
    assert industry == before[tmp_path / "ext_data/ext_hy_ths" / "config.json"]
    assert concept == before[tmp_path / "ext_data/ext_gn_ths" / "config.json"]


def test_apply_preserves_schedule_and_is_idempotent_for_same_revision(tmp_path):
    write_prefs(tmp_path, adj_factor_provider="fuyao", unrelated="keep")

    def schedule(config):
        config.pull.enabled = False
        config.pull.schedule_time = "18:30"
        config.pull.schedule_period = "daily"

    install_legacy_fuyao_board(tmp_path, "ext_hy_ths", mutate=schedule)
    first = migration.build_preview(tmp_path)

    result = migration.apply_migration(tmp_path, first["revision"])
    assert result["status"] == "applied"
    prefs = json.loads((tmp_path / "user_data/preferences.json").read_text())
    assert prefs["adj_factor_provider"] == "ifind"
    assert prefs["unrelated"] == "keep"
    saved = ExtConfigStore(tmp_path).get("ext_hy_ths")
    assert saved.pull.collector == "ifind.boards"
    assert saved.pull.collector_params == {"board_type": "industry"}
    assert saved.pull.timeout_seconds == 120
    assert saved.pull.url == ""
    assert saved.pull.enabled is False
    assert saved.pull.schedule_time == "18:30"
    assert (tmp_path / "ifind_migrations").is_dir()

    again = migration.apply_migration(tmp_path, first["revision"])
    assert again["status"] == "already_applied"
    assert migration.build_preview(tmp_path)["actions"] == []


def test_stale_revision_is_rejected(tmp_path):
    write_prefs(tmp_path, adj_factor_provider="fuyao")
    preview = migration.build_preview(tmp_path)
    write_prefs(tmp_path, adj_factor_provider="akshare", changed=True)

    with pytest.raises(migration.MigrationBlockedError, match="变更"):
        migration.apply_migration(tmp_path, preview["revision"])


def test_gx_concept_and_deleted_preset_are_not_migrated_or_revived(tmp_path):
    write_prefs(tmp_path)
    install_legacy_fuyao_board(tmp_path, "ext_hy_ths")
    gx_dir = tmp_path / "ext_data" / "ext_gn_gx"
    gx_dir.mkdir(parents=True)
    (gx_dir / "config.json").write_text("{}")

    preview = migration.build_preview(tmp_path)
    assert not any(a.get("config_id") == "ext_gn_ths" for a in preview["actions"])
    assert not (tmp_path / "ext_data" / "ext_gn_ths").exists()
    assert any(item.get("config_id") == "ext_gn_ths" for item in preview["retained"])


def test_running_pull_blocks_apply(tmp_path):
    write_prefs(tmp_path, adj_factor_provider="fuyao")

    def running(config):
        config.pull.last_status = "running"

    install_legacy_fuyao_board(tmp_path, "ext_hy_ths", mutate=running)
    preview = migration.build_preview(tmp_path)
    assert any("运行" in blocker for blocker in preview["blockers"])
    with pytest.raises(migration.MigrationBlockedError):
        migration.apply_migration(tmp_path, preview["revision"])


def test_partial_write_failure_restores_preferences_and_board_files(tmp_path, monkeypatch):
    original_prefs = write_prefs(tmp_path, adj_factor_provider="fuyao")
    industry = install_legacy_fuyao_board(tmp_path, "ext_hy_ths")
    concept = install_legacy_fuyao_board(tmp_path, "ext_gn_ths")
    preview = migration.build_preview(tmp_path)
    write = migration.atomic_write_text

    def fail_second(path, text, **kwargs):
        if path == tmp_path / "ext_data/ext_gn_ths/config.json":
            raise OSError("fixture write failure")
        write(path, text, **kwargs)

    monkeypatch.setattr(migration, "atomic_write_text", fail_second)
    with pytest.raises(migration.MigrationBlockedError, match="恢复"):
        migration.apply_migration(tmp_path, preview["revision"])

    assert _prefs_bytes(tmp_path) == original_prefs
    assert (tmp_path / "ext_data/ext_hy_ths/config.json").read_bytes() == industry
    assert (tmp_path / "ext_data/ext_gn_ths/config.json").read_bytes() == concept


def test_replayed_old_revision_does_not_ignore_later_changes(tmp_path):
    write_prefs(tmp_path, adj_factor_provider="fuyao")
    preview = migration.build_preview(tmp_path)
    migration.apply_migration(tmp_path, preview["revision"])
    path = tmp_path / "ext_data/ext_hy_ths/config.json"
    if path.exists():
        config = ExtConfigStore(tmp_path).get("ext_hy_ths")
        config.pull.schedule_time = "19:00"
        ExtConfigStore(tmp_path).upsert(config)
    else:
        write_prefs(tmp_path, adj_factor_provider="akshare")

    with pytest.raises(migration.MigrationBlockedError, match="变更"):
        migration.apply_migration(tmp_path, preview["revision"])


def _prefs_bytes(root):
    return (root / "user_data/preferences.json").read_bytes()


def test_internal_id_cannot_redirect_write(tmp_path):
    raw = json.loads(install_legacy_fuyao_board(tmp_path, "ext_hy_ths"))
    raw["id"] = "other"
    path = tmp_path / "ext_data/ext_hy_ths/config.json"
    path.write_text(json.dumps(raw))
    other = tmp_path / "ext_data/other/config.json"
    other.parent.mkdir()
    other.write_text("{}")
    preview = migration.build_preview(tmp_path)
    assert preview["blockers"]
    with pytest.raises(migration.MigrationBlockedError):
        migration.apply_migration(tmp_path, preview["revision"])
    assert other.read_bytes() == b"{}"


@pytest.mark.parametrize("name", [
    "user_data", "user_data/preferences.json", "user_data/preferences.json.tmp",
    "ext_data", "ext_data/ext_hy_ths", "ext_data/ext_hy_ths/config.json",
    "ext_data/ext_gn_gx", "ifind_migrations", "ifind_migrations/last.json",
])
def test_reject_links_before_writing(tmp_path, name):
    root = tmp_path / "workspace"
    write_prefs(root, financial_data_provider="fuyao")
    install_legacy_fuyao_board(root, "ext_hy_ths")
    revision = migration.build_preview(root)["revision"]
    path = root / name
    outside = tmp_path / "outside"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.rename(outside)
    path.symlink_to(outside, target_is_directory=outside.is_dir())
    with pytest.raises(migration.MigrationBlockedError):
        migration.apply_migration(root, revision)
    assert path.is_symlink()


@pytest.mark.parametrize("change", ["workspace", "gx", "preferences"])
def test_revision_binds_workspace_gx_and_unrelated_preferences(tmp_path, change):
    import shutil

    root = tmp_path / "workspace"
    write_prefs(root, financial_data_provider="fuyao")
    install_legacy_fuyao_board(root, "ext_gn_ths")
    revision = migration.build_preview(root)["revision"]
    if change == "workspace":
        root = shutil.copytree(root, tmp_path / "copy")
    elif change == "gx":
        gx = root / "ext_data/ext_gn_gx/config.json"
        gx.parent.mkdir()
        gx.write_text("{}")
    else:
        write_prefs(root, financial_data_provider="fuyao", unrelated=2)
    with pytest.raises(migration.MigrationBlockedError, match="变更"):
        migration.apply_migration(root, revision)


@pytest.mark.parametrize("table", ["metrics", "income", "balance_sheet", "cash_flow", "shares"])
def test_running_financial_state_blocks_apply(tmp_path, table):
    write_prefs(tmp_path, financial_data_provider="fuyao")
    status = tmp_path / "financial_versions" / table / "status.json"
    status.parent.mkdir(parents=True)
    status.write_text('{"state":"running"}')
    preview = migration.build_preview(tmp_path)
    assert any("运行" in reason for reason in preview["blockers"])
    with pytest.raises(migration.MigrationBlockedError):
        migration.apply_migration(tmp_path, preview["revision"])


@pytest.mark.parametrize("field", ["fields", "symbol_map", "code_map", "market_level", "mode",
                                  "pull.since_param", "pull.timeout_seconds", "pull.future"])
def test_custom_raw_recipe_is_retained(tmp_path, field):
    raw = json.loads(install_legacy_fuyao_board(tmp_path, "ext_hy_ths"))
    target = raw["pull"] if field.startswith("pull.") else raw
    target[field.split(".")[-1]] = {
        "fields": [], "market_level": True, "mode": "timeseries", "pull.timeout_seconds": 11,
    }.get(field, "custom")
    path = tmp_path / "ext_data/ext_hy_ths/config.json"
    path.write_text(json.dumps(raw))
    assert migration.build_preview(tmp_path)["actions"] == []
    from app.services.ext_presets import ensure_builtin_presets

    before = path.read_bytes()
    asyncio.run(ensure_builtin_presets(tmp_path))
    assert path.read_bytes() == before


def test_offline_retirement_cleans_only_obsolete_key_after_confirmation(tmp_path, monkeypatch):
    monkeypatch.delenv("IFIND_API_KEY")
    write_prefs(tmp_path, daily_data_provider=" FuYao ")
    path = tmp_path / "user_data/secrets.json"
    path.write_text(json.dumps({"fuyao_api_key": "sensitive-old", "other": "sensitive-other"}))
    preview = migration.build_preview(tmp_path)
    assert not preview["blockers"] and "sensitive" not in json.dumps(preview)
    assert "fuyao_api_key" in json.loads(path.read_text())
    assert migration.apply_migration(tmp_path, preview["revision"])["status"] == "applied"
    assert json.loads(path.read_text()) == {"other": "sensitive-other"}
    assert json.loads((tmp_path / "user_data/preferences.json").read_text())["daily_data_provider"] == "gxquotes"
    assert all(b"sensitive" not in p.read_bytes() for p in (tmp_path / "ifind_migrations").rglob("*.json"))
    assert migration.apply_migration(tmp_path, preview["revision"])["status"] == "already_applied"


def test_cleanup_failure_after_commit_can_be_retried_without_rewriting_routes(tmp_path, monkeypatch):
    write_prefs(tmp_path, daily_data_provider="fuyao")
    path = tmp_path / "user_data/secrets.json"
    path.write_text('{"fuyao_api_key":"obsolete"}')
    preview = migration.build_preview(tmp_path)
    with monkeypatch.context() as patch:
        def fail(*args):
            raise OSError("fixture")

        patch.setattr(migration, "_cleanup_key", fail)
        with pytest.raises(migration.MigrationBlockedError, match="路由已迁移"):
            migration.apply_migration(tmp_path, preview["revision"])
    assert json.loads(_prefs_bytes(tmp_path))["daily_data_provider"] == "gxquotes"
    retry = migration.build_preview(tmp_path)
    assert not retry["actions"] and retry["remove_retired_key"]
    migration.apply_migration(tmp_path, retry["revision"])
    assert json.loads(path.read_text()) == {}


def test_key_cleanup_requires_current_confirmation_and_preserves_other_secrets(tmp_path):
    folder = tmp_path / "user_data"
    folder.mkdir()
    path = folder / "secrets.json"
    path.write_text('{"fuyao_api_key":"prior"}')
    old = migration.build_preview(tmp_path)
    assert old["remove_retired_key"] and old["requires_confirmation"]
    path.write_text('{"fuyao_api_key":"new", "ifind_api_key":"keep"}')
    with pytest.raises(migration.MigrationBlockedError):
        migration.apply_migration(tmp_path, old["revision"])
    assert json.loads(path.read_text())["fuyao_api_key"] == "new"
    migration.apply_migration(tmp_path, migration.build_preview(tmp_path)["revision"])
    assert json.loads(path.read_text()) == {"ifind_api_key": "keep"}
    assert not migration.build_preview(tmp_path)["requires_confirmation"]


@pytest.mark.parametrize("startup", [True, False])
def test_unknown_metadata_survives_apply(tmp_path, startup):
    raw = json.loads(install_legacy_fuyao_board(tmp_path, "ext_hy_ths"))
    raw["extra"] = {"custom": True}
    path = tmp_path / "ext_data/ext_hy_ths/config.json"
    path.write_text(json.dumps(raw))
    if startup:
        from app.services.ext_presets import ensure_builtin_presets

        asyncio.run(ensure_builtin_presets(tmp_path))
    else:
        migration.apply_migration(tmp_path, migration.build_preview(tmp_path)["revision"])
    assert json.loads(path.read_bytes())["extra"] == {"custom": True}
    assert ExtConfigStore(tmp_path).get("ext_hy_ths").pull.collector == "ifind.boards"


def test_preview_does_not_create_directories_or_consult_global_secret_cache(tmp_path, monkeypatch):
    from app import secrets_store

    monkeypatch.delenv("IFIND_API_KEY")
    monkeypatch.setattr(secrets_store, "load", lambda: pytest.fail("global credentials accessed"))
    install_legacy_fuyao_board(tmp_path, "ext_hy_ths")
    assert migration.build_preview(tmp_path)["blockers"]
    assert not (tmp_path / "user_data").exists()
    directory = tmp_path / "user_data"
    directory.mkdir()
    (directory / "secrets.json").write_text('{"ifind_api_key":"fixture"}')
    assert not migration.build_preview(tmp_path)["blockers"]


@pytest.mark.parametrize("conflict", ["plugins/ifind/state.json", "data_sources/ifind.yaml",
                                      "data_sources/other.yml"])
def test_same_name_provider_blocks_apply(tmp_path, conflict):
    write_prefs(tmp_path, financial_data_provider="fuyao")
    revision = migration.build_preview(tmp_path)["revision"]
    path = tmp_path / conflict
    path.parent.mkdir(parents=True)
    path.write_text('{"enabled":false}' if conflict.endswith("json") else "name: ifind")
    with pytest.raises(migration.MigrationBlockedError):
        migration.apply_migration(tmp_path, revision)


@pytest.mark.parametrize("field", ["minute_data_provider", "full_minute_data_provider"])
def test_unverified_minute_history_requires_settings(tmp_path, field):
    original = write_prefs(tmp_path, provider_routes_version=3, **{field: "fuyao"})
    table = tmp_path / "kline_minute"
    table.mkdir()
    (table / "part.parquet").write_bytes(b"existing")
    preview = migration.build_preview(tmp_path)
    with pytest.raises(migration.MigrationBlockedError, match="分钟"):
        migration.apply_migration(tmp_path, preview["revision"])
    assert _prefs_bytes(tmp_path) == original


def test_factor_history_requires_settings(tmp_path):
    original = write_prefs(tmp_path, adj_factor_provider="fuyao")
    path = tmp_path / "kline_etf_enriched/part.parquet"
    path.parent.mkdir()
    path.touch()
    preview = migration.build_preview(tmp_path)
    with pytest.raises(migration.MigrationBlockedError, match="设置"):
        migration.apply_migration(tmp_path, preview["revision"])
    assert _prefs_bytes(tmp_path) == original


@pytest.mark.parametrize("failure", ["last.json", "status.json"])
def test_manifest_failure_rolls_back(tmp_path, monkeypatch, failure):
    original = write_prefs(tmp_path, financial_data_provider="fuyao")
    industry = install_legacy_fuyao_board(tmp_path, "ext_hy_ths")
    revision = migration.build_preview(tmp_path)["revision"]
    write = migration.atomic_write_text

    def fail(path, text, **kwargs):
        if path.name == failure and json.loads(text).get("status") == "complete":
            raise OSError("fixture")
        write(path, text, **kwargs)

    monkeypatch.setattr(migration, "atomic_write_text", fail)
    with pytest.raises(migration.MigrationBlockedError):
        migration.apply_migration(tmp_path, revision)
    assert _prefs_bytes(tmp_path) == original
    assert (tmp_path / "ext_data/ext_hy_ths/config.json").read_bytes() == industry


@pytest.mark.parametrize("change", [None, "user", "backup_link", "stale_temp", "metrics", "board"])
def test_interrupted_migration_recovery(tmp_path, monkeypatch, change):
    original = write_prefs(tmp_path, financial_data_provider="fuyao")
    install_legacy_fuyao_board(tmp_path, "ext_hy_ths")
    revision = migration.build_preview(tmp_path)["revision"]
    write = migration.atomic_write_text

    def interrupt(path, text, **kwargs):
        if path == tmp_path / "ext_data/ext_hy_ths/config.json":
            raise SystemExit
        write(path, text, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(migration, "atomic_write_text", interrupt)
        with pytest.raises(SystemExit):
            migration.apply_migration(tmp_path, revision)
    assert json.loads(_prefs_bytes(tmp_path))["financial_data_provider"] == "ifind"
    assert migration.build_preview(tmp_path)["blockers"]
    if change in {None, "stale_temp"}:
        if change == "stale_temp":
            (tmp_path / "ifind_migrations/last.json.tmp").write_text("{")
        assert migration.apply_migration(tmp_path, revision)["status"] == "rolled_back"
        assert _prefs_bytes(tmp_path) == original
        if change is None:
            assert migration.apply_migration(tmp_path, revision)["status"] == "applied"
    else:
        if change == "user":
            write_prefs(tmp_path, financial_data_provider="akshare")
        elif change == "backup_link":
            backup = next((tmp_path / "ifind_migrations").glob("*/previous/preferences.json"))
            backup.rename(tmp_path / "outside")
            backup.symlink_to(tmp_path / "outside")
        elif change == "metrics":
            status = tmp_path / "financial_versions/metrics/status.json"
            status.parent.mkdir(parents=True)
            status.write_text('{"state":"running"}')
        elif change == "board":
            install_legacy_fuyao_board(tmp_path, "ext_gn_ths", mutate=lambda config: setattr(config.pull, "last_status", "running"))
        before = _prefs_bytes(tmp_path)
        with pytest.raises(migration.MigrationBlockedError, match="运行" if change in {"metrics", "board"} else None):
            migration.apply_migration(tmp_path, revision)
        assert _prefs_bytes(tmp_path) == before


@pytest.mark.parametrize("change", ["user", "credential", "conflict"])
def test_post_write_drift_prevents_commit(tmp_path, monkeypatch, change):
    original = write_prefs(tmp_path, financial_data_provider="fuyao")
    revision = migration.build_preview(tmp_path)["revision"]
    write = migration.atomic_write_text

    def drift(path, text, **kwargs):
        write(path, text, **kwargs)
        if path == tmp_path / "user_data/preferences.json":
            if change == "user":
                write_prefs(tmp_path, financial_data_provider="akshare", edited=True)
            elif change == "credential":
                monkeypatch.delenv("IFIND_API_KEY")
            else:
                (tmp_path / "plugins/ifind").mkdir(parents=True)

    monkeypatch.setattr(migration, "atomic_write_text", drift)
    with pytest.raises(migration.MigrationBlockedError):
        migration.apply_migration(tmp_path, revision)
    assert json.loads((tmp_path / "ifind_migrations/last.json").read_bytes())["status"] != "complete"
    if change == "user":
        assert json.loads(_prefs_bytes(tmp_path)) == {"financial_data_provider": "akshare", "edited": True}
    else:
        assert _prefs_bytes(tmp_path) == original


def test_missing_or_linked_workspace_rejected(tmp_path):
    missing = tmp_path / "missing"
    with pytest.raises(migration.MigrationBlockedError):
        migration.build_preview(missing)
    assert not missing.exists()
    link = tmp_path / "link"
    link.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(migration.MigrationBlockedError):
        migration.build_preview(link)


def test_corrupt_route_does_not_emit_traceback(tmp_path, capsys):
    write_prefs(tmp_path, adj_factor_provider=["fuyao"])
    assert migration.main(["--data-dir", str(tmp_path)]) != 0
    assert "fuyao" not in capsys.readouterr().err
