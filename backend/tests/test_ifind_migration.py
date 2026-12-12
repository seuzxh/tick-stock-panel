import json

import pytest

from app.services import ifind_migration as migration
from app.services.ext_data import ExtConfigStore
from app.services.ext_presets import get_preset


@pytest.fixture(autouse=True)
def available(monkeypatch):
    monkeypatch.setattr(migration, "ifind_available", lambda: True)


def write_prefs(root, **updates):
    path = root / "user_data" / "preferences.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(updates), encoding="utf-8")
    return path.read_bytes()


def install_config(root, config_id, *, mutate=None):
    config = get_preset(config_id)
    if mutate:
        mutate(config)
    ExtConfigStore(root).upsert(config)
    return (root / "ext_data" / config_id / "config.json").read_bytes()


def test_preview_is_read_only_and_separates_retained_dependencies(tmp_path):
    original = write_prefs(
        tmp_path, adj_factor_provider="fuyao", financial_data_provider="tdxquant",
        daily_data_provider="fuyao", custom_setting={"keep": True},
    )
    industry = install_config(tmp_path, "ext_hy_ths")

    def change_concept(config):
        config.pull.fanout["retries"] = 9

    concept = install_config(tmp_path, "ext_gn_ths", mutate=change_concept)
    before = {p: p.read_bytes() for p in [
        tmp_path / "user_data/preferences.json",
        tmp_path / "ext_data/ext_hy_ths/config.json",
        tmp_path / "ext_data/ext_gn_ths/config.json",
    ]}

    preview = migration.build_preview(tmp_path)

    assert {(a["type"], a.get("key") or a.get("config_id")) for a in preview["actions"]} == {
        ("preference", "adj_factor_provider"),
        ("preference", "financial_data_provider"),
        ("ext_pull", "ext_hy_ths"),
    }
    assert any(item["key"] == "daily_data_provider" for item in preview["retained"])
    assert any(item.get("config_id") == "ext_gn_ths" and item["reason"] == "custom_or_changed_recipe" for item in preview["retained"])
    assert preview["blockers"] == []
    assert all(path.read_bytes() == content for path, content in before.items())
    assert original == before[tmp_path / "user_data/preferences.json"]
    assert industry == before[tmp_path / "ext_data/ext_hy_ths/config.json"]
    assert concept == before[tmp_path / "ext_data/ext_gn_ths/config.json"]


def test_apply_preserves_schedule_and_is_idempotent_for_same_revision(tmp_path):
    write_prefs(tmp_path, adj_factor_provider="fuyao", unrelated="keep")

    def schedule(config):
        config.pull.enabled = False
        config.pull.schedule_time = "18:30"
        config.pull.schedule_period = "daily"

    install_config(tmp_path, "ext_hy_ths", mutate=schedule)
    first = migration.build_preview(tmp_path)

    result = migration.apply_migration(tmp_path, first["revision"])
    assert result["status"] == "applied"
    prefs = json.loads((tmp_path / "user_data/preferences.json").read_text())
    assert prefs["adj_factor_provider"] == "ifind"
    assert prefs["unrelated"] == "keep"
    saved = ExtConfigStore(tmp_path).get("ext_hy_ths")
    assert saved.pull.collector == "ifind.boards"
    assert saved.pull.collector_params == {"board_type": "industry"}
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
    install_config(tmp_path, "ext_hy_ths")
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

    install_config(tmp_path, "ext_hy_ths", mutate=running)
    preview = migration.build_preview(tmp_path)
    assert any("运行" in blocker for blocker in preview["blockers"])
    with pytest.raises(migration.MigrationBlockedError):
        migration.apply_migration(tmp_path, preview["revision"])


def test_partial_write_failure_restores_preferences_and_board_files(tmp_path, monkeypatch):
    original_prefs = write_prefs(tmp_path, adj_factor_provider="fuyao")
    industry = install_config(tmp_path, "ext_hy_ths")
    concept = install_config(tmp_path, "ext_gn_ths")
    preview = migration.build_preview(tmp_path)
    original_upsert = ExtConfigStore.upsert
    calls = 0

    def fail_second(self, config, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("fixture write failure")
        return original_upsert(self, config, **kwargs)

    monkeypatch.setattr(ExtConfigStore, "upsert", fail_second)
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
