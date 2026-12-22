"""GXQuotes 中焯概念外部后端扩展入口（extension.yaml -> backend.extension）。

职责：
1. 注册 /api/extensions/gxquotes.concept/* 路由（目录、成分、概念指数 K 线、未支持能力显式拒绝）。
2. 注册 ExtCollector("gxquotes.concept.members") 复用 TSP 既有 ext_data Parquet 存储与 PullScheduler。
3. 启动时初始化默认关闭的 ext_gn_gx 快照表，并停用同花顺概念出厂预设 ext_gn_ths 的自动拉取，
   防止同花顺概念与中焯概念在轮动、总览与板块监控中静默混源。
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from app.extensions import (
    BACKEND_EXTENSION_API_VERSION,
    BackendExtensionRegistrar,
    ExtensionContext,
)
from app.services.ext_data import ExtConfig, ExtConfigStore, ExtField, PullConfig
from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse

from .client import (
    GXQuotesAPIError,
    GXQuotesConfigError,
    GXQuotesError,
    GXQuotesPayloadError,
    GXQuotesTransportError,
    GXQuotesUnsupportedError,
    is_gateway_configured,
)
from .service import (
    COLLECTOR_ID,
    EXT_CONCEPT_FIELDS,
    EXT_CONFIG_ID,
    GXQuotesConceptMembersCollector,
    Requester,
    fetch_concept_catalog,
    fetch_concept_kline,
    fetch_concept_members,
    reject_concept_history_members,
    reject_concept_trend,
)

logger = logging.getLogger(__name__)

EXTENSION_ID = "gxquotes.concept"
EXTENSION_API_VERSION = BACKEND_EXTENSION_API_VERSION
ROUTE_PREFIX = f"/api/extensions/{EXTENSION_ID}"

THS_PRESET_ID = "ext_gn_ths"
_THS_DISABLED_NOTE = (
    "已由 gxquotes.concept 停用同花顺概念自动拉取（避免与中焯概念混源；中焯概念请使用 ext_gn_gx 或 /gxquotes-concepts）"
)


def _error_response(exc: Exception) -> JSONResponse:
    if isinstance(exc, GXQuotesUnsupportedError):
        return JSONResponse(
            status_code=501,
            content={"detail": str(exc), "code": exc.code, "source": "gxquotes"},
        )
    if isinstance(exc, GXQuotesConfigError):
        return JSONResponse(
            status_code=503,
            content={"detail": str(exc), "code": exc.code, "source": "gxquotes"},
        )
    if isinstance(exc, ValueError):
        return JSONResponse(
            status_code=400,
            content={"detail": str(exc), "code": "invalid_argument", "source": "gxquotes"},
        )
    if isinstance(exc, GXQuotesAPIError):
        status = 404 if exc.error_no in ("-200608", "-206008") else 502
        return JSONResponse(
            status_code=status,
            content={
                "detail": str(exc),
                "code": exc.code,
                "error_no": exc.error_no,
                "source": "gxquotes",
            },
        )
    if isinstance(exc, (GXQuotesTransportError, GXQuotesPayloadError, GXQuotesError)):
        return JSONResponse(
            status_code=502,
            content={"detail": str(exc), "code": exc.code, "source": "gxquotes"},
        )
    raise exc


def _resolve_requester(request: Request) -> Requester | None:
    """支持测试通过 app.state.gxquotes_concept_requester 注入假协议层，生产走真实 HTTP 客户端。"""
    return getattr(request.app.state, "gxquotes_concept_requester", None)


def build_default_gx_concept_config() -> ExtConfig:
    """构造默认关闭的中焯概念当前成分扩展表配置（snapshot 模式，不伪装时序历史）。"""
    return ExtConfig(
        id=EXT_CONFIG_ID,
        label="中焯概念（GXQuotes 当前成分）",
        mode="snapshot",
        description=(
            "GXQuotes 中焯概念分类（10007 目录 + 10005 当前成分，已剔除 market=44 板块自身行）；"
            "非同花顺概念，仅代表查询时点当前成分，不支持历史时点成分回补或回测样本构造"
        ),
        fields=[ExtField(f["name"], f["dtype"], f["label"]) for f in EXT_CONCEPT_FIELDS],
        symbol_map={"type": "mapped", "col": "股票代码"},
        code_map={"type": "computed", "from": "symbol", "method": "strip_exchange"},
        pull=PullConfig(
            url="",
            collector=COLLECTOR_ID,
            enabled=False,
            schedule_minutes=1440,
            timeout_seconds=300,
        ),
    )


def ensure_gx_concept_config(data_dir: Path) -> ExtConfig:
    """启动时创建 ext_gn_gx 配置（已存在则保留用户配置不覆盖）。"""
    store = ExtConfigStore(data_dir)
    existing = store.get(EXT_CONFIG_ID)
    if existing is not None:
        return existing
    config = build_default_gx_concept_config()
    try:
        store.create(config)
    except FileExistsError:
        return store.get(EXT_CONFIG_ID) or config
    return config


def disable_ths_concept_preset(data_dir: Path) -> dict[str, Any]:
    """按 QUANT-119 §6.1 第 8 项决策停用同花顺概念出厂预设 ext_gn_ths 的自动拉取。

    注意 main.py 启动顺序：start_managed_extensions 运行在 ensure_builtin_presets 之前。
    - 若为首次安装（.builtin_presets_seeded 尚不存在且 ext_gn_ths 未创建）：预写入带完整出厂
      fanout 配方但 enabled=False 的 ext_gn_ths（不写 .builtin_presets_seeded，确保后续
      ensure_builtin_presets 仍正常创建 ext_hy_ths 且因 fanout 非空而保留 enabled=False）。
    - 若已播种后用户主动删除过 ext_gn_ths：不复活。
    - 若 ext_gn_ths 存在且为出厂同花顺配方：将 pull.enabled 设为 False 并清空 next_run；
      用户自定义过非同花顺 URL 的配置绝不覆盖。
    - 不删除已有本地 Parquet 数据（遵守数据安全边界），但返回 has_legacy_parquet 供入口提示。
    """
    store = ExtConfigStore(data_dir)
    seed_marker = data_dir / "ext_data" / ".builtin_presets_seeded"
    existing = store.get(THS_PRESET_ID)
    parquet_files = list((data_dir / "ext_data" / THS_PRESET_ID).glob("*.parquet"))

    if existing is None:
        if not seed_marker.exists():
            try:
                from app.services.ext_presets import _concept_preset

                preset = _concept_preset()
                if preset.pull is not None:
                    preset.pull.enabled = False
                    preset.pull.next_run = None
                    preset.pull.last_status = "skipped"
                    preset.pull.last_message = _THS_DISABLED_NOTE
                store.upsert(preset)
                return {
                    "preset_id": THS_PRESET_ID,
                    "status": "preseeded_disabled",
                    "enabled": False,
                    "has_legacy_parquet": bool(parquet_files),
                }
            except Exception as exc:  # noqa: BLE001
                logger.warning("预停用 ext_gn_ths 失败: %s", exc)
                return {
                    "preset_id": THS_PRESET_ID,
                    "status": "error",
                    "enabled": None,
                    "has_legacy_parquet": bool(parquet_files),
                }
        return {
            "preset_id": THS_PRESET_ID,
            "status": "absent",
            "enabled": False,
            "has_legacy_parquet": bool(parquet_files),
        }

    pull = existing.pull
    if pull is None:
        return {
            "preset_id": THS_PRESET_ID,
            "status": "no_pull",
            "enabled": False,
            "has_legacy_parquet": bool(parquet_files),
        }

    from app.services import ext_presets

    raw = None
    if hasattr(ext_presets, "is_factory_board"):
        raw = store.get_raw(THS_PRESET_ID)
        factory = ext_presets.is_factory_board(THS_PRESET_ID, raw or {}, include_current=True)
    else:
        # 旧宿主只在完整配方匹配时停用，不能按 URL 猜测归属。
        factory = pull.to_dict() == ext_presets._concept_preset().pull.to_dict()
    if not factory:
        return {
            "preset_id": THS_PRESET_ID,
            "status": "custom_preserved",
            "enabled": bool(pull.enabled),
            "has_legacy_parquet": bool(parquet_files),
        }

    if pull.enabled or pull.next_run is not None:
        pull.enabled = False
        pull.next_run = None
        pull.last_status = "skipped"
        pull.last_message = _THS_DISABLED_NOTE
        if raw is not None:
            store.upsert(existing, original=raw)
        else:
            store.upsert(existing)

    return {
        "preset_id": THS_PRESET_ID,
        "status": "disabled",
        "enabled": False,
        "has_legacy_parquet": bool(parquet_files),
    }


def _inspect_ths_status(data_dir: Path) -> dict[str, Any]:
    store = ExtConfigStore(data_dir)
    ths = store.get(THS_PRESET_ID)
    parquet_files = list((data_dir / "ext_data" / THS_PRESET_ID).glob("*.parquet"))
    return {
        "preset_id": THS_PRESET_ID,
        "exists": ths is not None,
        "pull_enabled": bool(ths.pull.enabled) if (ths and ths.pull) else False,
        "has_legacy_parquet": bool(parquet_files),
        "warning": (
            "检测到 data/ext_data/ext_gn_ths 下仍有旧同花顺概念 Parquet 文件，"
            "旧文件仅作存档；须同时安装本任务宿主保护代码以阻止旧入口读取"
            if parquet_files
            else None
        ),
    }


def _inspect_gx_ext_status(data_dir: Path) -> dict[str, Any]:
    store = ExtConfigStore(data_dir)
    cfg = store.get(EXT_CONFIG_ID)
    parquet_files = list((data_dir / "ext_data" / EXT_CONFIG_ID).glob("*.parquet"))
    return {
        "config_id": EXT_CONFIG_ID,
        "collector_id": COLLECTOR_ID,
        "exists": cfg is not None,
        "mode": cfg.mode if cfg else None,
        "pull_enabled": bool(cfg.pull.enabled) if (cfg and cfg.pull) else False,
        "last_run": cfg.pull.last_run if (cfg and cfg.pull) else None,
        "last_status": cfg.pull.last_status if (cfg and cfg.pull) else None,
        "last_rows": cfg.pull.last_rows if (cfg and cfg.pull) else None,
        "last_message": cfg.pull.last_message if (cfg and cfg.pull) else None,
        "has_parquet": bool(parquet_files),
    }


def build_router() -> APIRouter:
    router = APIRouter(prefix=ROUTE_PREFIX, tags=["gxquotes.concept"])

    @router.get("/status")
    def get_status(request: Request):
        repo = getattr(request.app.state, "repo", None)
        data_dir = Path(repo.store.data_dir) if (repo and getattr(repo, "store", None)) else None
        custom_requester = _resolve_requester(request) is not None
        gateway_ready = custom_requester or is_gateway_configured()
        return {
            "extension_id": EXTENSION_ID,
            "source": "gxquotes",
            "taxonomy": "zhongzhuo_concept",
            "gateway_configured": gateway_ready,
            "fallback_policy": "none",
            "capabilities": {
                "catalog": {"usable": gateway_ready, "action": 10007, "note": "中焯概念目录与板块指数快照（market=44, subtype=1）"},
                "members_current": {"usable": gateway_ready, "action": 10005, "note": "当前成分（剔除 market=44 自身行并去重，无历史版本）"},
                "index_daily": {"usable": gateway_ready, "action": 10002, "klinetype": 500, "note": "概念指数日 K（不复权点数）"},
                "index_1m": {"usable": gateway_ready, "action": 10002, "klinetype": 501, "note": "概念指数 1 分钟 K（北京墙钟，locator 翻页）"},
                "index_trend": {
                    "usable": False,
                    "action": 10001,
                    "reason": "概念分时（10001, market=44）未经实测核验，明确不可用",
                },
                "members_historical": {
                    "usable": False,
                    "reason": "GXQuotes 无历史时点概念成分，明确不可用，禁止用于历史回测",
                },
            },
            "ext_table": _inspect_gx_ext_status(data_dir) if data_dir else None,
            "ths_isolation": _inspect_ths_status(data_dir) if data_dir else None,
        }

    @router.get("/catalog")
    def get_catalog(
        request: Request,
        limit: int | None = Query(None, ge=1, le=2000),
        page_size: int = Query(100, ge=1, le=100),
        sort_by: str = Query("change_pct"),
        direction: str = Query("desc"),
    ):
        try:
            return fetch_concept_catalog(
                requester=_resolve_requester(request),
                limit=limit,
                page_size=page_size,
                sort_by=sort_by,
                direction=direction,
            )
        except Exception as exc:  # noqa: BLE001
            return _error_response(exc)

    @router.get("/plates/{plate_code}/members")
    def get_members(
        request: Request,
        plate_code: str,
        page_size: int = Query(100, ge=1, le=100),
        sort_by: str = Query("change_pct"),
        direction: str = Query("desc"),
        as_of: str | None = Query(None, description="历史时点参数（不支持，传入即明确拒绝）"),
        date: str | None = Query(None, description="历史日期参数（不支持，传入即明确拒绝）"),
    ):
        try:
            return fetch_concept_members(
                plate_code,
                requester=_resolve_requester(request),
                page_size=page_size,
                sort_by=sort_by,
                direction=direction,
                as_of=as_of if as_of is not None else date,
            )
        except Exception as exc:  # noqa: BLE001
            return _error_response(exc)

    @router.get("/plates/{plate_code}/kline")
    def get_plate_kline(
        request: Request,
        plate_code: str,
        period: str = Query("daily", description="K 线周期：daily 或 1m"),
        count: int = Query(120, ge=1, le=1500),
        pages: int = Query(1, ge=1, le=20),
        begin_date: str | None = Query(None),
        end_date: str | None = Query(None),
        adjust: str = Query("none"),
    ):
        try:
            return fetch_concept_kline(
                plate_code,
                period=period,
                count=count,
                pages=pages,
                begin_date=begin_date,
                end_date=end_date,
                adjust=adjust,
                requester=_resolve_requester(request),
            )
        except Exception as exc:  # noqa: BLE001
            return _error_response(exc)

    @router.get("/plates/{plate_code}/trend")
    def get_plate_trend(plate_code: str):
        try:
            reject_concept_trend(plate_code)
        except Exception as exc:  # noqa: BLE001
            return _error_response(exc)

    @router.get("/plates/{plate_code}/history-members")
    def get_plate_history_members(plate_code: str):
        try:
            reject_concept_history_members(plate_code)
        except Exception as exc:  # noqa: BLE001
            return _error_response(exc)

    return router


def setup(registrar: BackendExtensionRegistrar) -> None:
    registrar.include_router(build_router())
    registrar.register_ext_collector(COLLECTOR_ID, GXQuotesConceptMembersCollector())


def startup(context: ExtensionContext) -> None:
    ensure_gx_concept_config(context.data_dir)
    disable_ths_concept_preset(context.data_dir)
