"""内置扩展数据预设 — 概念/行业。

设计原则:
  - 出厂即写【完整可用的采集配置】: 两张表均绑定内置 ifind.boards 采集器
    (ExtCollector), 复用 ext_data 同一套 PullScheduler 调度与 Parquet 存储,
    不再内嵌任何供应商 HTTP URL / 鉴权配方。
  - 「只播种一次」: 预设仅在首次安装 (ext_data 下无播种标记) 时创建;
    之后缺失 = 用户删除过, 重启不复活 (用户可能已接自有概念/行业源,
    复活会叠加每日重复拉取)。标记独立于表目录, 删表不会误清。
  - 「已存在则跳过」: 绝不覆盖用户已有配置与数据, 老用户零影响。
  - 出厂值变更时定向迁移: 仅当现有配置的 pull 命中历代出厂值 (空壳、旧
    旧版 HTTP 配方、早期种子源) 时整体替换为当前采集器配方, 并保留用户的
    启用状态与调度时刻; 用户自定义过的一律不碰。迁移不受播种标记限制 —
    存活表的出厂配方升级必须继续送达。
  - 拉取失败只记 warning, 不阻断启动 (保持「没数据也能跑」)。

数据来源: iFinD 同花顺二级行业与概念指数标签, 由内置扩展采集器
  ifind.boards 生成 (见 app/plugins/ifind/boards.py), 凭据复用 iFinD
  refresh token。旧同花顺指数 HTTP 配方仅保留指纹用于存量配置识别。

接入点: app.main.lifespan → ensure_builtin_presets(store.data_dir)
"""
from __future__ import annotations

import logging
from pathlib import Path

from app.services.ext_data import (
    ExtConfig,
    ExtConfigStore,
    ExtField,
    PullConfig,
)
from app.services.fs_utils import atomic_write_text

logger = logging.getLogger(__name__)

# 内置 iFinD 板块采集器 (app/plugins/ifind/boards.py 注册)。
_BOARD_COLLECTOR = "ifind.boards"
_BOARD_TIMEOUT_S = 120

# 历代出厂 HTTP 源 — 仅保留 URL 指纹用于识别存量出厂配置, 不再发起请求。
_LEGACY_FUYAO_HOST = "fuyao.aicubes.cn"
_LEGACY_SEED_URLS = (
    "https://shy313.com/api/plugins/market_flow/exports/ths-concepts",
    "https://shy313.com/api/plugins/market_flow/exports/ths-industries",
)

_PRESET_IDS = ("ext_gn_ths", "ext_hy_ths")

# 播种标记: 出厂预设只在标记缺失 (首次安装/老库首次升级到播种机制) 时创建。
_SEED_MARKER = ".builtin_presets_seeded"

# 预设 id → ifind.boards 采集器的板块类型参数。
_BOARD_TYPES = {"ext_gn_ths": "concept", "ext_hy_ths": "industry"}

# 退役同花顺指数接口的路径与固定配方参数 (仅用于存量配置指纹识别)。
_FUYAO_CATALOG_PATH = "/api/a-share-index/catalog/ths-index-list"
_FUYAO_CONSTITUENTS_PATH = "/api/a-share-index/constituents/ths-stock-list"
_FUYAO_CONCURRENCY = 8
_FUYAO_TIMEOUT_S = 20
_FUYAO_BOARD_RETRIES = 1

# 配方指纹比对时排除的运行时/调度字段 (允许用户调整, 不影响出厂身份)。
_RECIPE_NON_FIELDS = (
    "enabled", "schedule_minutes", "schedule_seconds", "schedule_time",
    "schedule_period", "schedule_day", "schedule_trading_only",
    "last_run", "last_status", "last_message", "last_rows", "next_run",
    "time_window_start", "time_window_end",
)


# ---------------------------------------------------------------------------
# 预设定义: 字段结构 + 采集器配方
# ---------------------------------------------------------------------------


def _board_pull(board_type: str) -> PullConfig:
    """绑定 ifind.boards 采集器的拉取配置 (与 url 型 pull 二选一)。"""
    return PullConfig(
        url="",
        collector=_BOARD_COLLECTOR,
        collector_params={"board_type": board_type},
        schedule_minutes=1440,
        enabled=True,
        timeout_seconds=_BOARD_TIMEOUT_S,
    )


def _legacy_fuyao_pull(config_id: str) -> PullConfig:
    """重建退役前的两级 HTTP 出厂配方，仅用于指纹识别。"""
    is_concept = config_id == "ext_gn_ths"
    tag = "cn_concept" if is_concept else "industry"
    value_col = "所属概念" if is_concept else "所属同花顺行业"
    return PullConfig(
        url=f"https://{_LEGACY_FUYAO_HOST}{_FUYAO_CATALOG_PATH}?tag={tag}",
        method="GET",
        response_path="data.item",
        auth={"type": "header", "header": "X-api-key", "key_ref": "fuyao_api_key"},
        timeout_seconds=_FUYAO_TIMEOUT_S,
        schedule_minutes=1440,
        enabled=True,
        fanout={
            "url": f"https://{_LEGACY_FUYAO_HOST}{_FUYAO_CONSTITUENTS_PATH}",
            "param": "thscode",
            "id_field": "thscode",
            "label_field": "name",
            "items_path": "data.item",
            "member_id_field": "thscode",
            "member_label_field": "name",
            "symbol_col": "股票代码",
            "name_col": "股票简称",
            "value_col": value_col,
            "separator": ";" if is_concept else "-",
            "concurrency": _FUYAO_CONCURRENCY,
            "retries": _FUYAO_BOARD_RETRIES,
        },
    )


def _pull_recipe(pull: PullConfig) -> dict:
    """剔除运行时/调度字段后的配方指纹 (JSON 可序列化, 键序固定)。"""
    return {
        key: value
        for key, value in pull.to_dict().items()
        if key not in _RECIPE_NON_FIELDS
    }


def is_legacy_factory_recipe_dict(config_id: str, raw_pull: dict) -> bool:
    """基于原始 config.json 的 pull 字典做严格出厂指纹比对。

    不经过 PullConfig 归一化, 保留 since_param/future 等扩展键; 用户新增或
    修改任何配方键都会使指纹失配, 从而被迁移工具保留而非覆盖。
    """
    if not isinstance(raw_pull, dict) or raw_pull.get("collector"):
        return False
    baseline = _pull_recipe(_legacy_fuyao_pull(config_id))
    actual = {key: value for key, value in raw_pull.items() if key not in _RECIPE_NON_FIELDS}
    return actual == baseline


def _concept_preset() -> ExtConfig:
    """扩展概念 (ext_gn_ths)。

    由 ifind.boards 采集器按股票目录生成同花顺概念指数标签, 反转为
    「股票 → 所属概念」, 多个概念以分号拼接。
    输出 schema: 股票代码 / 股票简称 / 所属概念 / symbol / code
    """
    return ExtConfig(
        id="ext_gn_ths",
        label="扩展概念",
        mode="snapshot",
        fields=[
            ExtField("symbol", "string", "标的代码"),
            ExtField("code", "string", "代码"),
            ExtField("股票代码", "string", "股票代码"),
            ExtField("股票简称", "string", "股票简称"),
            ExtField("所属概念", "string", "所属概念"),
        ],
        description="同花顺概念分类 (iFinD 概念指数标签, 由 ifind.boards 采集器生成)",
        symbol_map={"type": "mapped", "col": "股票代码"},
        code_map={"type": "computed", "from": "symbol", "method": "strip_exchange"},
        pull=_board_pull(_BOARD_TYPES["ext_gn_ths"]),
    )


def _industry_preset() -> ExtConfig:
    """扩展行业 (ext_hy_ths)。

    由 ifind.boards 采集器生成同花顺二级行业标签, 多级行业以 "-" 拼接。
    输出 schema: 股票代码 / 股票简称 / 所属同花顺行业 / symbol / code
    """
    return ExtConfig(
        id="ext_hy_ths",
        label="扩展行业",
        mode="snapshot",
        fields=[
            ExtField("symbol", "string", "标的代码"),
            ExtField("code", "string", "代码"),
            ExtField("股票代码", "string", "股票代码"),
            ExtField("股票简称", "string", "股票简称"),
            ExtField("所属同花顺行业", "string", "所属同花顺行业"),
        ],
        description="同花顺行业分类 (iFinD 二级行业标签, 由 ifind.boards 采集器生成)",
        symbol_map={"type": "mapped", "col": "股票代码"},
        code_map={"type": "computed", "from": "symbol", "method": "strip_exchange"},
        pull=_board_pull(_BOARD_TYPES["ext_hy_ths"]),
    )


def _presets() -> list[ExtConfig]:
    return [_concept_preset(), _industry_preset()]


def get_preset(config_id: str) -> ExtConfig | None:
    """按 id 取预设定义 (供 API 层校验 id 合法性)。"""
    for c in _presets():
        if c.id == config_id:
            return c
    return None


# 早期只有 URL 的出厂配方也必须核对完整参数。
_RETIRED_FACTORY_PULLS: dict[str, tuple[str, ...]] = {
    "ext_gn_ths": (
        "https://shy313.com/api/plugins/market_flow/exports/ths-concepts",
        f"https://{_LEGACY_FUYAO_HOST}/api/a-share-index/catalog/ths-index-list?tag=cn_concept",
    ),
    "ext_hy_ths": (
        "https://shy313.com/api/plugins/market_flow/exports/ths-industries",
        f"https://{_LEGACY_FUYAO_HOST}/api/a-share-index/catalog/ths-index-list?tag=industry",
    ),
}
# 出厂 description 前缀 (历代文案) — 命中则同步为当前文案, 用户自定义描述不动
_FACTORY_DESC_PREFIXES = (
    "同花顺概念分类",
    "同花顺行业分类",
)


def is_factory_board(config_id: str, raw: dict, *, include_current: bool = False) -> bool:
    preset = get_preset(config_id)
    if preset is None:
        return False
    target = preset.to_dict()
    structural = ("id", "mode", "fields", "market_level", "symbol_map", "code_map")
    if any(raw.get(key) != target.get(key) for key in structural):
        return False
    pull = raw.get("pull")
    if pull is None or pull == {}:
        return True
    if not isinstance(pull, dict):
        return False
    if pull.get("collector"):
        return include_current and {k: v for k, v in pull.items() if k not in _RECIPE_NON_FIELDS} == _pull_recipe(preset.pull)
    if is_legacy_factory_recipe_dict(config_id, pull):
        return True
    url = pull.get("url", "")
    if url and url not in _RETIRED_FACTORY_PULLS[config_id]:
        return False
    baseline = _pull_recipe(PullConfig(url=url))
    return all(k in _RECIPE_NON_FIELDS or (k in baseline and baseline[k] == v) for k, v in pull.items())


# 配方升级时必须从旧 pull 保留的运行时/调度字段 (采集配方本身整体替换)。
_PRESERVED_PULL_FIELDS = (
    "enabled", "schedule_minutes", "schedule_seconds", "schedule_time",
    "schedule_period", "schedule_day", "schedule_trading_only",
    "time_window_start", "time_window_end",
    "last_run", "last_status", "last_message", "last_rows", "next_run",
)


def _upgraded_pull(config_id: str, previous: PullConfig | None) -> PullConfig:
    """用当前采集器配方替换旧出厂 pull, 同时保留用户的启用状态与调度时刻。"""
    target = get_preset(config_id)
    if target is None or target.pull is None:  # pragma: no cover - 预设固定存在
        raise RuntimeError(f"内置预设 {config_id} 缺少采集器配方")
    pull = PullConfig.from_dict(target.pull.to_dict())
    if previous is not None:
        for field in _PRESERVED_PULL_FIELDS:
            setattr(pull, field, getattr(previous, field))
    return pull


async def ensure_builtin_presets(data_dir: Path) -> None:
    """启动时: 首次安装创建预设配置, 并把历代出厂空壳/旧配方补齐为当前配方。

    安全保证:
      - 创建仅发生在播种标记缺失时 (全新数据目录, 或老库首次升级到本机制);
        已播种后预设缺失 = 用户删除过, 绝不复活 (用户可能已接自有源,
        复活会叠加每日 710 次成分股调用)
      - 已存在且是用户自定义配置 → 跳过, 绝不覆盖用户数据
      - 仅当 pull 为空 / 命中历代出厂配方指纹时, 用当前完整配方替换
        (配方迁移不受播种标记限制, 存活表的出厂配方升级必须送达)
      - description 仅当命中出厂前缀时同步, 用户自定义描述不动
      - 只写 config.json (不拉数据), 失败只记 warning 不阻断启动

    数据获取: 由拉取调度器按 schedule_minutes 执行, 或用户在数据页点「拉取 → 执行」。
    """
    store = ExtConfigStore(data_dir)
    marker = data_dir / "ext_data" / _SEED_MARKER
    first_install = not marker.exists()
    for config in _presets():
        try:
            raw = store.get_raw(config.id)
            if raw is None:
                if first_install:
                    store.upsert(config)
                    logger.info("内置扩展表 %s 配置已就绪 (含出厂拉取配方)", config.id)
                continue  # 已播种后缺失 = 用户删除过, 不复活

            if not is_factory_board(config.id, raw, include_current=True):
                continue
            existing = ExtConfig.from_dict(raw)
            changed = not (existing.pull and existing.pull.collector)
            if changed:
                existing.pull = _upgraded_pull(config.id, existing.pull)
            description = existing.description or ""
            if (not description.strip() or description.startswith(_FACTORY_DESC_PREFIXES)) \
                    and existing.description != config.description:
                existing.description = config.description
                changed = True

            if changed:
                store.upsert(existing, original=raw)
                logger.info("内置扩展表 %s 出厂配方已更新为当前版本", config.id)
        except Exception as e:  # noqa: BLE001 — 启动契约: 预设写入失败不阻断
            logger.warning("内置扩展表 %s 配置写入失败 (不影响启动): %s", config.id, e)
    if first_install:
        # 先建配置后落标记: 中途失败下次启动幂等重试 (已建的命中「已存在跳过」)
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(marker, "")
        except Exception as e:  # noqa: BLE001 — 启动契约: 标记失败不阻断
            logger.warning("内置预设播种标记写入失败 (下次启动会重试创建): %s", e)
