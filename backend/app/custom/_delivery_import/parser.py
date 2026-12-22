"""Excel 交割单解析与标准化：保留原值，不猜单位、不猜类型。"""

from __future__ import annotations

import hashlib
import re
import shutil
import tempfile
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import fastexcel
import polars as pl
from fastapi import HTTPException

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_ROWS = 50_000

# 标准字段 → 各券商常见表头别名（含首尾空白与全角差异的归一化）
COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "event_date": ("成交日期", "发生日期", "交易日期", "日期", "成交时间", "发生时间"),
    "trade_time": ("成交时间", "发生时间", "时间"),
    "broker_event_id": ("成交编号", "流水号", "成交序号"),
    "symbol": ("证券代码", "证券代码(股)", "股票代码", "基金代码", "代码"),
    "symbol_name": ("证券名称", "股票名称", "名称"),
    "raw_action": ("操作", "业务名称", "摘要", "交易类型", "操作类型"),
    "quantity": ("成交数量", "发生数量", "数量", "成交量"),
    "quantity_unit": ("数量单位",),
    "price": ("成交价格", "成交均价", "价格", "均价"),
    "amount": ("成交金额", "发生金额", "金额"),
    "fees": ("手续费", "佣金", "费用"),
    "net_cash": ("发生金额", "资金余额", "净额"),
    "currency": ("币种", "货币"),
    "settle_date": ("交收日期", "结算日期"),
    "market": ("市场", "交易市场", "股东代码", "股东账户"),
}

REQUIRED_COLUMNS = ("event_date", "raw_action")

# 操作文本 → 标准事件类型。未匹配的进入 review，不默认为买卖或入金。
ACTION_RULES: tuple[tuple[str, str], ...] = (
    ("买入", "buy"),
    ("卖出", "sell"),
    ("红利", "dividend"),
    ("分红", "dividend"),
    ("利息", "interest"),
    ("认购", "subscription"),
    ("登记", "registration"),
    ("手续费", "fee"),
    ("佣金", "fee"),
    ("印花税", "fee"),
    ("过户费", "fee"),
    ("经手费", "fee"),
    ("证管费", "fee"),
    ("银行转入", "deposit"),
    ("银行转出", "withdrawal"),
    ("转入", "deposit"),
    ("转出", "withdrawal"),
    ("期初", "opening_balance"),
    ("冲正", "reversal"),
    ("撤单", "cancellation"),
)

# 费用类事件的“金额”列是费用本身；买卖事件若有独立费用列则记录之
FEE_EVENTS = {"fee"}
CASH_EVENTS = {"deposit", "withdrawal", "fee", "interest", "dividend"}

_WHITESPACE = re.compile(r"[\s\u3000]+")


def normalize_header(value: object) -> str:
    text = "" if value is None else str(value)
    return _WHITESPACE.sub("", text).replace("（", "(").replace("）", ")").strip()


def digest_file(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            sha.update(chunk)
    return sha.hexdigest()


def save_upload_capped(content: bytes, suffix: str, dest_dir: Path) -> Path:
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, f"文件过大（上限 {MAX_UPLOAD_BYTES // (1024 * 1024)}MB）")
    dest = dest_dir / f"upload{suffix}"
    dest.write_bytes(content)
    return dest


def detect_format(path: Path) -> str:
    """按魔数识别实际格式；扩展名不可信。"""
    head = path.read_bytes()[:8]
    if head.startswith(b"PK\x03\x04"):
        return "xlsx"
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "xls"
    raise HTTPException(400, "无法识别的文件格式：仅支持真正的 Excel 工作簿（.xlsx / .xls）")


def list_sheets(path: Path) -> list[str]:
    try:
        return fastexcel.read_excel(path).sheet_names
    except Exception as exc:
        raise HTTPException(400, "Excel 文件无法读取，请检查格式、密码或文件完整性") from exc


def read_sheet(path: Path, sheet: str, header_row: int = 0) -> pl.DataFrame:
    try:
        frame = pl.read_excel(
            path, sheet_name=sheet, infer_schema_length=0, has_header=False, drop_empty_rows=False
        )
    except Exception as exc:
        raise HTTPException(400, "无法读取所选工作表，请检查表名和内容") from exc
    if frame.height <= header_row:
        raise HTTPException(400, f"工作表“{sheet}”没有数据行")
    columns = [normalize_header(v) for v in frame.row(header_row)]
    body = frame.slice(header_row + 1)
    # 列名去重：重名时保留首个，其余加后缀，避免 polars 报错
    seen: dict[str, int] = {}
    unique: list[str] = []
    for col in columns:
        if col in seen:
            seen[col] += 1
            unique.append(f"{col}__{seen[col]}")
        else:
            seen[col] = 0
            unique.append(col)
    body.columns = unique
    return body


def map_columns(frame: pl.DataFrame) -> dict[str, str]:
    """标准字段 → 实际列名。同一列只能映射到一个标准字段。"""
    available = list(frame.columns)
    mapping: dict[str, str] = {}
    used: set[str] = set()
    for field, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            # 精确匹配优先；其次匹配“别名(后缀)”形式（如“成交日期(北京时间)”）。
            candidate = next((c for c in available if c == alias and c not in used), None)
            if candidate is None and alias not in ("日期", "时间", "编号"):
                candidate = next(
                    (c for c in available if c.startswith(alias + "(") and c not in used), None
                )
            if candidate:
                mapping[field] = candidate
                used.add(candidate)
                break
    return mapping


def _to_decimal(value: object) -> Decimal | None:
    if value is None:
        return None
    text = str(value).strip().replace(",", "").replace("，", "")
    if text in ("", "-", "--", "—", "无", "N/A", "n/a"):
        return None
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1]
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    return -number if negative else number


def _parse_date(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, (datetime, date)):
        return value.date().isoformat() if isinstance(value, datetime) else value.isoformat()
    text = str(value).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    # Excel 序列号日期（1900 系统），仅当列为数值形态且落在合理区间
    try:
        serial = float(text)
    except ValueError:
        return None
    if 20000 <= serial <= 80000:
        return (datetime(1899, 12, 30) + _days(serial)).date().isoformat()
    return None


def _days(n: float):
    from datetime import timedelta

    return timedelta(days=n)


def classify_action(raw_action: str) -> str | None:
    text = _WHITESPACE.sub("", raw_action or "")
    for keyword, event_type in ACTION_RULES:
        if keyword in text:
            return event_type
    return None


def _trade_time(value: object) -> tuple[str | None, str]:
    """返回 (trade_time, precision)。仅有日期时不补造时间。"""
    if value is None:
        return None, "date"
    text = str(value).strip()
    if " " in text or "T" in text:
        _, _, clock = text.replace("T", " ").rpartition(" ")
        if ":" in clock:
            return clock[:8], "minute" if len(clock) >= 5 else "hour"
    if ":" in text:
        return text[:8], "minute" if len(text) >= 5 else "hour"
    return None, "date"


def normalize_rows(frame: pl.DataFrame, mapping: dict[str, str], *, account_id: str, import_id: str,
                   header_row: int = 0) -> list[dict]:
    rows: list[dict] = []
    for idx, row in enumerate(frame.iter_rows(named=True), start=header_row + 2):
        raw = {k: ("" if v is None else str(v)) for k, v in row.items()}
        action_col = mapping.get("raw_action")
        date_col = mapping.get("event_date")
        action = raw.get(action_col, "") if action_col else ""
        event_date = _parse_date(raw.get(date_col)) if date_col else None
        row_values = {
            "account_id": account_id,
            "import_id": import_id,
            "source_row": idx,
            "raw_json": _dump(raw),
            "event_type": "unknown",
            "raw_action": action.strip(),
            "review_status": "review",
        }
        if not _has_content(raw):
            continue  # 纯空行不计入
        if not event_date:
            rows.append({**row_values, "event_date": "", "review_status": "review", "event_type": "invalid_date"})
            continue
        row_values["event_date"] = event_date
        row_values["event_type"] = classify_action(action) or "unknown"
        if row_values["event_type"] == "unknown":
            rows.append(row_values)
            continue
        for field in ("symbol", "symbol_name", "market", "currency", "quantity_unit"):
            col = mapping.get(field)
            row_values[field] = _clean(raw.get(col)) if col else None
        row_values["broker_event_id"] = _clean(raw.get(mapping["broker_event_id"])) if "broker_event_id" in mapping else None
        row_values["quantity"] = _decimal_to_float(_to_decimal(raw.get(mapping["quantity"])) if "quantity" in mapping else None)
        row_values["price"] = _decimal_to_float(_to_decimal(raw.get(mapping["price"])) if "price" in mapping else None)
        amount = _to_decimal(raw.get(mapping["amount"])) if "amount" in mapping else None
        fees = _to_decimal(raw.get(mapping["fees"])) if "fees" in mapping else None
        row_values["amount"] = _decimal_to_float(amount)
        row_values["fees"] = _dump({"total": float(fees)}) if fees is not None else None
        if row_values["event_type"] in CASH_EVENTS and amount is not None:
            row_values["net_cash"] = _decimal_to_float(amount)
        elif row_values["event_type"] == "buy" and amount is not None:
            row_values["net_cash"] = _decimal_to_float(-(amount + (fees or Decimal(0))))
        elif row_values["event_type"] == "sell" and amount is not None and fees is not None:
            row_values["net_cash"] = _decimal_to_float(amount - fees)
        elif row_values["event_type"] == "sell" and amount is not None:
            row_values["net_cash"] = _decimal_to_float(amount)  # 费用未知，net_cash 仅含成交额
        trade_time, precision = _trade_time(raw.get(mapping.get("trade_time")) if "trade_time" in mapping else None)
        row_values["trade_time"] = trade_time
        row_values["raw_time_precision"] = precision
        row_values["settle_date"] = _parse_date(raw.get(mapping["settle_date"])) if "settle_date" in mapping else None
        row_values["review_status"] = _review_status(row_values)
        rows.append(row_values)
    return rows


def _review_status(values: dict) -> str:
    et = values["event_type"]
    if et in ("buy", "sell"):
        if values.get("symbol") is None:
            return "review"
        if values.get("quantity") is None or values.get("price") is None:
            return "review"
        return "accepted"
    if et in ("fee", "interest", "dividend"):
        return "accepted" if values.get("net_cash") is not None else "review"
    if et in ("deposit", "withdrawal"):
        return "accepted" if values.get("net_cash") is not None else "review"
    if et == "opening_balance":
        return "accepted"
    return "review"


def _has_content(raw: dict) -> bool:
    return any(v.strip() for v in raw.values())


def _clean(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _decimal_to_float(value: Decimal | None) -> float | None:
    if value is None:
        return None
    # 数量和金额用 float 存储，保留两位小数以上的精度交给 Decimal 计算链；这里只做序列化
    return float(value)


def _dump(value) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, default=str)


def with_duplicates(rows: list[dict], history: list[dict], replay: bool = False) -> list[dict]:
    by_id = {item["broker_event_id"]: item for item in history if item.get("broker_event_id")}
    seen = {_fingerprint(item) for item in history}
    unidentified = {_fingerprint(item) for item in history if not item.get("broker_event_id")}
    for row in rows:
        if row["review_status"] != "accepted":
            continue
        bid = row.get("broker_event_id")
        fp = _fingerprint(row)
        if bid and bid in by_id:
            previous = by_id[bid]
            if previous["raw_json"] == row["raw_json"]:
                row["review_status"] = "duplicate"
            else:
                row["review_status"] = "review"
                row["reason"] = f"编号 {bid} 内容冲突，请核对原记录和本次更正"
                row["previous"] = {key: previous.get(key) for key in ("quantity", "price", "amount", "fees")}
        elif replay:
            row["review_status"] = "duplicate"
        elif fp in (unidentified if bid else seen):
            row["review_status"] = "suspected_duplicate"
        seen.add(fp)
        if bid:
            by_id.setdefault(bid, row)
        else:
            unidentified.add(fp)
    return rows


def _fingerprint(row: dict) -> str:
    key = "|".join(
        str(row.get(k, ""))
        for k in ("event_type", "symbol", "event_date", "quantity", "price", "amount")
    )
    return hashlib.sha1(key.encode()).hexdigest()


def summarize(rows: list[dict]) -> dict:
    counts = {"accepted": 0, "duplicate": 0, "suspected_duplicate": 0, "review": 0, "ignored": 0}
    for row in rows:
        counts[row["review_status"]] = counts.get(row["review_status"], 0) + 1
    return counts


def cleanup_dir(directory: Path) -> None:
    shutil.rmtree(directory, ignore_errors=True)


def make_temp_dir() -> Path:
    return Path(tempfile.mkdtemp(prefix="delivery-import-"))
