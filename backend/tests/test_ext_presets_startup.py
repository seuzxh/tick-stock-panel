"""内置概念/行业 preset 启动契约。

出厂即带【完整可用的采集器配方】(绑定内置 ifind.boards ExtCollector), 不是空壳 —
「数据」页展开表 → 拉取 即可由采集器生成标签, 复用同一套调度与存储链路。

ensure_builtin_presets 的契约:
  - 只创建/补齐 config.json, 不拉取数据 (数据由调度器或用户手动触发)
  - 创建仅发生在首次安装 (播种标记缺失); 已播种后删除的内置表不复活
  - 空壳 / 历代出厂 HTTP 配方 (含旧 fuyao fanout 配方) → 替换为采集器配方,
    同时保留启用状态与调度时刻 (不受播种标记限制)
  - 用户自定义过 pull (非出厂 URL、非采集器) 或 description → 一律不碰
  - 失败只记 warning, 不阻断启动
"""
from __future__ import annotations

import asyncio
from pathlib import Path

from app.services.ext_data import ExtConfigStore, PullConfig
from app.services.ext_presets import (
    _RETIRED_FACTORY_PULLS,
    _concept_preset,
    _industry_preset,
    _legacy_fuyao_pull,
    ensure_builtin_presets,
)

_PRESET_IDS = ("ext_gn_ths", "ext_hy_ths")


def test_builtin_presets_ship_with_collector_recipe() -> None:
    """出厂 preset 绑定 ifind.boards 采集器, 不再内嵌任何 HTTP URL / 鉴权。"""
    for preset in (_concept_preset(), _industry_preset()):
        pull = preset.pull
        assert pull is not None, f"{preset.id} 出厂未带拉取配方"
        assert pull.collector == "ifind.boards", f"{preset.id} 未绑定 ifind.boards 采集器"
        assert pull.collector_params and pull.collector_params.get("board_type") in {
            "industry", "concept"
        }, f"{preset.id} 缺少板块类型参数"
        assert not pull.url, f"{preset.id} 采集器配方不应带 HTTP URL"
        assert not pull.auth, f"{preset.id} 采集器复用 iFinD 凭据, 不应内嵌鉴权"
        assert not pull.fanout, f"{preset.id} 采集器配方不应带 fanout"


def test_ensure_builtin_presets_writes_complete_configs(tmp_path: Path) -> None:
    """全新数据目录: 启动即落完整配方, 两张表都带 fanout。"""
    asyncio.run(ensure_builtin_presets(tmp_path))

    store = ExtConfigStore(tmp_path)
    for cid in _PRESET_IDS:
        config = store.get(cid)
        assert config is not None, f"{cid} 配置未创建"
        assert config.pull is not None, f"{cid} 出厂配方未写入"
        assert config.pull.collector == "ifind.boards", f"{cid} 采集器配方未写入"


# ------------------------------------------------------- 只播种一次 (不复活)
def test_seed_marker_written_on_first_install_and_survives_delete(tmp_path: Path) -> None:
    """首次安装写播种标记; 标记在 ext_data 根下, 删除单表目录不会误清。"""
    asyncio.run(ensure_builtin_presets(tmp_path))
    marker = tmp_path / "ext_data" / ".builtin_presets_seeded"
    assert marker.exists(), "首次安装未写播种标记"

    assert ExtConfigStore(tmp_path).delete("ext_gn_ths") is True
    assert marker.exists(), "删除单表误清了播种标记"


def test_deleted_builtin_preset_is_not_resurrected(tmp_path: Path) -> None:
    """已播种后删除内置表 → 重启不复活 (用户可能已接自有概念/行业源)。

    复活会让两套表并存, 内置表每天再拉 710 次成分股调用。
    """
    asyncio.run(ensure_builtin_presets(tmp_path))
    store = ExtConfigStore(tmp_path)
    assert store.delete("ext_gn_ths") is True

    asyncio.run(ensure_builtin_presets(tmp_path))

    assert store.get("ext_gn_ths") is None, "已播种后被删除的内置表又被复活"
    assert store.get("ext_hy_ths") is not None, "存活的另一张表不应受影响"


def test_partial_install_fills_missing_once_then_stops(tmp_path: Path) -> None:
    """老库升级形态: 目录里已有部分预设但无标记 → 补齐缺失 + 落标记 (仅此一次)。"""
    store = ExtConfigStore(tmp_path)
    store.upsert(_industry_preset())

    asyncio.run(ensure_builtin_presets(tmp_path))

    refreshed = ExtConfigStore(tmp_path)
    assert refreshed.get("ext_gn_ths") is not None, "缺的预设未被补齐"
    assert refreshed.delete("ext_gn_ths") is True
    asyncio.run(ensure_builtin_presets(tmp_path))
    assert refreshed.get("ext_gn_ths") is None, "播种后再次删除仍被复活"


def test_ensure_builtin_presets_fills_empty_shell(tmp_path: Path) -> None:
    """空壳配置 (无 pull) → 补齐为采集器配方。"""
    asyncio.run(ensure_builtin_presets(tmp_path))
    store = ExtConfigStore(tmp_path)
    config = store.get("ext_gn_ths")
    assert config is not None
    config.pull = None
    store.upsert(config)

    asyncio.run(ensure_builtin_presets(tmp_path))

    refreshed = ExtConfigStore(tmp_path).get("ext_gn_ths")
    assert refreshed is not None and refreshed.pull is not None
    assert refreshed.pull.collector == "ifind.boards", "空壳配置未被补齐为采集器配方"


def test_ensure_builtin_presets_keeps_custom_user_pull(tmp_path: Path) -> None:
    """用户自定义过 pull (URL 不等于历代出厂值) → 一律不动, 即使 enabled=True。"""
    asyncio.run(ensure_builtin_presets(tmp_path))
    store = ExtConfigStore(tmp_path)
    config = store.get("ext_gn_ths")
    assert config is not None

    config.pull = PullConfig(
        url="https://example.com/my-own-concepts", enabled=True
    )
    store.upsert(config)

    asyncio.run(ensure_builtin_presets(tmp_path))

    refreshed = ExtConfigStore(tmp_path).get("ext_gn_ths")
    assert refreshed is not None and refreshed.pull is not None
    assert refreshed.pull.url == "https://example.com/my-own-concepts"
    assert refreshed.pull.enabled is True, "自定义拉取配置被静默改写, 违反「绝不覆盖」原则"


def test_ensure_builtin_presets_replaces_retired_factory_pulls(tmp_path: Path) -> None:
    """历代出厂 HTTP 配方 (含旧 fuyao fanout 配方) → 替换为采集器配方。"""
    asyncio.run(ensure_builtin_presets(tmp_path))
    store = ExtConfigStore(tmp_path)

    for cid in _PRESET_IDS:
        config = store.get(cid)
        assert config is not None
        for retired_url in _RETIRED_FACTORY_PULLS[cid]:
            config.pull = PullConfig(url=retired_url, enabled=True)
            store.upsert(config)

            asyncio.run(ensure_builtin_presets(tmp_path))

            refreshed = ExtConfigStore(tmp_path).get(cid)
            assert refreshed is not None and refreshed.pull is not None
            assert refreshed.pull.collector == "ifind.boards", (
                f"{cid} 旧出厂配方 {retired_url} 未替换为采集器配方"
            )


def test_legacy_fuyao_fanout_recipe_is_replaced(tmp_path: Path) -> None:
    """带完整 fanout 的 fuyao 出厂配方同样退役, 升级为采集器配方。"""
    asyncio.run(ensure_builtin_presets(tmp_path))
    store = ExtConfigStore(tmp_path)
    config = store.get("ext_gn_ths")
    assert config is not None
    config.pull = _legacy_fuyao_pull(config.id)
    store.upsert(config)

    asyncio.run(ensure_builtin_presets(tmp_path))

    refreshed = ExtConfigStore(tmp_path).get("ext_gn_ths")
    assert refreshed is not None and refreshed.pull is not None
    assert refreshed.pull.collector == "ifind.boards"
    assert not refreshed.pull.fanout and not refreshed.pull.auth


def test_factory_upgrade_preserves_enabled_state_and_schedule(tmp_path: Path) -> None:
    """出厂配方升级为采集器时保留用户/扩展设定的停用状态与调度时刻。"""
    asyncio.run(ensure_builtin_presets(tmp_path))
    store = ExtConfigStore(tmp_path)
    config = store.get("ext_gn_ths")
    assert config is not None
    config.pull = PullConfig(
        url=_RETIRED_FACTORY_PULLS["ext_gn_ths"][0],
        enabled=False,
        schedule_time="18:30",
        schedule_period="daily",
    )
    store.upsert(config)

    asyncio.run(ensure_builtin_presets(tmp_path))

    refreshed = ExtConfigStore(tmp_path).get("ext_gn_ths")
    assert refreshed is not None and refreshed.pull is not None
    assert refreshed.pull.collector == "ifind.boards"
    assert refreshed.pull.enabled is False, "升级不应重新启用被 gx 扩展停用的概念预设"
    assert refreshed.pull.schedule_time == "18:30"
    assert refreshed.pull.schedule_period == "daily"


def test_ensure_builtin_presets_syncs_retired_factory_description(tmp_path: Path) -> None:
    """description 命中出厂前缀 → 同步为当前文案; 用户自定义描述不动。"""
    asyncio.run(ensure_builtin_presets(tmp_path))
    store = ExtConfigStore(tmp_path)

    config = store.get("ext_gn_ths")
    assert config is not None
    old_factory_desc = "同花顺概念分类 (首次启动自动拉取, 可在扩展数据页手动更新)"
    config.description = old_factory_desc
    store.upsert(config)

    asyncio.run(ensure_builtin_presets(tmp_path))

    refreshed = ExtConfigStore(tmp_path).get("ext_gn_ths")
    assert refreshed is not None
    assert refreshed.description == _concept_preset().description, "旧出厂文案未同步"

    # 用户自定义描述 (非出厂前缀) → 不动
    refreshed.description = "我自己的概念表, 别动"
    store.upsert(refreshed)
    asyncio.run(ensure_builtin_presets(tmp_path))
    final = ExtConfigStore(tmp_path).get("ext_gn_ths")
    assert final is not None
    assert final.description == "我自己的概念表, 别动"
