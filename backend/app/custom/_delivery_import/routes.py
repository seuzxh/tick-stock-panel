"""交割单导入 API：预览不入账，确认时原子写入。"""

from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from . import parser
from .store import DeliveryStore


class CommitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    import_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    decisions: dict[int, Literal["keep", "skip"]] = Field(default_factory=dict)


def build_router(
    store_factory: Callable[[], DeliveryStore],
    work_root_factory: Callable[[], Path],
) -> APIRouter:
    router = APIRouter(prefix="/api/custom/delivery-import", tags=["custom-delivery-import"])

    def _store() -> DeliveryStore:
        try:
            return store_factory()
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from exc

    def _work_root() -> Path:
        try:
            return work_root_factory()
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from exc

    def _require_account(account_id: str) -> dict:
        account = _store().get_account(account_id)
        if not account:
            raise HTTPException(404, "真实记录账户不存在")
        return account

    @router.get("/accounts")
    def list_accounts() -> dict:
        return {"accounts": _store().list_accounts()}

    @router.post("/accounts", status_code=201)
    def create_account(body: dict) -> dict:
        name = str(body.get("name", "")).strip()
        if not 1 <= len(name) <= 40:
            raise HTTPException(422, "账户名称长度需为 1–40 个字符")
        account_id = uuid.uuid4().hex[:12]
        try:
            return _store().create_account(account_id, name)
        except Exception as exc:
            raise HTTPException(409, "账户名称已存在") from exc

    @router.post("/preview")
    def preview(
        file: UploadFile = File(...),  # noqa: B008 — FastAPI 参数声明惯例
        account_id: str = Query(...),
        sheet: str | None = None,
        header_row: int = Query(0, ge=0, le=50),
    ) -> dict:
        _require_account(account_id)
        content = file.file.read(parser.MAX_UPLOAD_BYTES + 1)
        if not content:
            raise HTTPException(422, "文件为空")
        temp_dir = parser.make_temp_dir()
        try:
            suffix = ".xlsx"
            upload_path = parser.save_upload_capped(content, suffix, temp_dir)
            fmt = parser.detect_format(upload_path)
            if sheet is None:
                sheets = parser.list_sheets(upload_path)
                if not sheets:
                    raise HTTPException(422, "没有可用工作表")
                if len(sheets) > 1:
                    return {"sheets": sheets}
                sheet = sheets[0]
            frame = parser.read_sheet(upload_path, sheet, header_row=header_row)
            if frame.height > parser.MAX_ROWS:
                raise HTTPException(413, f"行数超过上限 {parser.MAX_ROWS}")
            mapping = parser.map_columns(frame)
            missing = [c for c in parser.REQUIRED_COLUMNS if c not in mapping]
            if missing:
                raise HTTPException(422, f"缺少必需表头：{'、'.join(missing)}；请核对表头行或文件模板")
            import_id = uuid.uuid4().hex
            rows = parser.normalize_rows(
                frame, mapping, account_id=account_id, import_id=import_id, header_row=header_row
            )
            if not rows:
                raise HTTPException(422, "工作表没有业务记录")
            digest = parser.digest_file(upload_path)
            revision, history, replay = _store().history(account_id, rows, digest, sheet)
            parser.with_duplicates(rows, history, replay)
            counts = parser.summarize(rows)
            _store().create_import(
                {
                    "id": import_id,
                    "account_id": account_id,
                    "file_name": _safe_file_name(file.filename),
                    "file_digest": digest,
                    "sheet_name": sheet,
                    "status": "preview",
                    "total_rows": len(rows),
                    "accepted_rows": counts["accepted"],
                    "duplicate_rows": counts["duplicate"],
                    "review_rows": counts["review"] + counts["suspected_duplicate"],
                    "created_at": _now(),
                }
            )
            _write_preview_rows(_work_root(), import_id, {"revision": revision, "rows": rows})
        finally:
            parser.cleanup_dir(temp_dir)
        return {
            "import_id": import_id,
            "sheet_name": sheet,
            "format": fmt,
            "counts": counts,
            "rows": [{key: value for key, value in row.items() if key != "raw_json"} for row in rows],
            "rows_total": len(rows),
        }

    @router.post("/commit")
    def commit(body: CommitRequest) -> dict:
        store = _store()
        record = store.get_import(body.import_id)
        if not record:
            raise HTTPException(404, "导入批次不存在")
        if record["status"] == "committed":
            raise HTTPException(409, "该批次已入账，请勿重复提交")
        if record["status"] != "preview":
            raise HTTPException(409, "该批次不可入账")
        snapshot = _read_preview_rows(_work_root(), body.import_id)
        if not isinstance(snapshot, dict):
            raise HTTPException(409, "预览已过期，请重新上传")
        rows = snapshot["rows"]
        pending = {row["source_row"] for row in rows if row["review_status"] == "suspected_duplicate"}
        if pending != body.decisions.keys() or any(row["review_status"] == "review" for row in rows):
            raise HTTPException(409, "存在待核对记录或核对选择无效，请先处理后再入账")
        to_insert = []
        for row in rows:
            if row["account_id"] != record["account_id"] or row["import_id"] != body.import_id:
                raise HTTPException(409, "预览不匹配，请重新上传")
            if body.decisions.get(row["source_row"]) == "keep":
                row["review_status"] = "accepted"
            if row["review_status"] == "accepted":
                to_insert.append(row)
        skipped = record["duplicate_rows"] + list(body.decisions.values()).count("skip")
        try:
            store.commit_batch(record, snapshot["revision"], to_insert, skipped)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except sqlite3.IntegrityError as exc:
            raise HTTPException(409, "入账失败：与现有记录冲突，请重新预览") from exc
        _delete_preview_rows(_work_root(), body.import_id)
        return {"import_id": body.import_id, "inserted": len(to_insert), "duplicates_skipped": skipped}

    @router.get("/imports")
    def list_imports(account_id: str | None = None) -> dict:
        return {"imports": _store().list_imports(account_id)}

    @router.get("/accounts/{account_id}/events")
    def list_events(
        account_id: str,
        review_status: str | None = None,
        limit: int = Query(500, ge=1, le=2000),
        offset: int = Query(0, ge=0),
    ) -> dict:
        _require_account(account_id)
        rows, total = _store().list_events(
            account_id, review_status=review_status, limit=limit, offset=offset
        )
        return {"events": rows, "total": total}

    @router.get("/accounts/{account_id}/ledger")
    def ledger(account_id: str) -> dict:
        _require_account(account_id)
        return _store().ledger(account_id)

    @router.get("/accounts/{account_id}/completeness")
    def completeness(account_id: str) -> dict:
        _require_account(account_id)
        return _store().completeness(account_id)


    return router


def _safe_file_name(name: str | None) -> str:
    if not name:
        return "未命名"
    return Path(name).name[:120] or "未命名"


def _now() -> str:
    from datetime import datetime

    return datetime.now().isoformat(timespec="seconds")


# ---- 预览行暂存：进程内临时目录，提交时读取后删除 ----

def _preview_path(work_root: Path, import_id: str) -> Path:
    return work_root / f"delivery-preview-{import_id}.json"


def _write_preview_rows(work_root: Path, import_id: str, rows: dict) -> None:
    import json

    work_root.mkdir(parents=True, exist_ok=True)
    _preview_path(work_root, import_id).write_text(
        json.dumps(rows, ensure_ascii=False, default=str), encoding="utf-8"
    )


def _read_preview_rows(work_root: Path, import_id: str) -> dict | None:
    import json

    path = _preview_path(work_root, import_id)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def _delete_preview_rows(work_root: Path, import_id: str) -> None:
    _preview_path(work_root, import_id).unlink(missing_ok=True)
