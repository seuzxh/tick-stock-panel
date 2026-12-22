"""交割单导入（M0）：解析、重复、缺失与原子提交的业务结果。"""

from __future__ import annotations

import io
import sqlite3

import openpyxl
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.custom._delivery_import import parser
from app.custom._delivery_import.parser import normalize_rows, summarize, with_duplicates
from app.custom._delivery_import.routes import build_router
from app.custom._delivery_import.store import DeliveryStore

HEADERS = ["成交日期", "证券代码", "证券名称", "操作", "成交数量", "成交价格", "成交金额", "手续费", "成交编号"]


def workbook(rows: list[list], *, headers=HEADERS, sheet: str = "交割单") -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


BASE_ROWS = [
    ["2026-01-05", "000001", "平安银行", "证券买入", 100, 10.5, 1050, 5, "A1"],
    ["2026-01-06", "000001", "平安银行", "证券卖出", 100, 11, 1100, 5, "A2"],
]


@pytest.fixture
def client(tmp_path):
    store = DeliveryStore(tmp_path)
    store.create_account("acc1", "主账户")
    app = FastAPI()
    app.include_router(build_router(lambda: store, lambda: tmp_path))
    with TestClient(app) as c:
        c.store = store
        yield c


def upload(client, data: bytes, *, sheet="交割单", account="acc1"):
    return client.post(
        "/api/custom/delivery-import/preview",
        params={"account_id": account, "sheet": sheet},
        files={"file": ("交割单.xlsx", data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )


URL = "/api/custom/delivery-import"


def commit(client, preview, **options):
    return client.post(URL + "/commit", json={"import_id": preview["import_id"], **options})


def test_browser_upload_discovers_real_sheet_names(client):
    def post(content):
        return client.post(URL + "/preview?account_id=acc1", files={"file": ("demo.xlsx", content)})

    content = workbook(BASE_ROWS)
    assert post(content).json()["sheet_name"] == "交割单"
    book = openpyxl.load_workbook(io.BytesIO(content))
    book.create_sheet("说明")
    output = io.BytesIO()
    book.save(output)
    assert post(output.getvalue()).json() == {"sheets": ["交割单", "说明"]}
    assert upload(client, output.getvalue()).json()["counts"]["accepted"] == 2


def test_unidentified_fills_require_decision_and_replay_is_safe(client):
    row = [*BASE_ROWS[0][:-1], None]
    content = workbook([row, row])
    preview = upload(client, content).json()
    assert commit(client, preview).status_code == 409
    assert commit(client, preview, decisions={"3": "keep"}).json()["inserted"] == 2
    assert commit(client, upload(client, content).json()).json()["inserted"] == 0
    overlap = upload(client, workbook([row, BASE_ROWS[1]])).json()
    assert overlap["counts"]["suspected_duplicate"] == 1
    assert commit(client, overlap, decisions={"2": "skip"}).json()["inserted"] == 1
    assert client.store.list_events("acc1")[1] == 3


def test_contract_number_does_not_prove_same_fill(client):
    row = BASE_ROWS[0]
    preview = upload(client, workbook([row, row], headers=[*HEADERS[:-1], "合同编号"])).json()
    assert preview["counts"]["suspected_duplicate"] == 1
    assert commit(client, preview).status_code == 409
    assert commit(client, preview, decisions={"3": "keep"}).json()["inserted"] == 2


def test_changed_fee_is_conflict_not_duplicate(client):
    assert commit(client, upload(client, workbook(BASE_ROWS)).json()).is_success
    changed = [*BASE_ROWS[0][:-2], 8, "A1"]
    preview = upload(client, workbook([changed])).json()
    assert preview["counts"]["review"] == 1
    assert "冲突" in preview["rows"][0]["reason"]
    assert commit(client, preview).status_code == 409
    assert client.get(URL + "/accounts/acc1/ledger").json()["cash"] == 40


def test_failed_batch_update_rolls_back_events_and_allows_retry(client):
    preview = upload(client, workbook(BASE_ROWS)).json()
    with sqlite3.connect(client.store.path) as db:
        db.execute("""CREATE TRIGGER fail_status BEFORE UPDATE ON delivery_imports
                      BEGIN SELECT RAISE(ABORT, 'test failure'); END""")
        assert commit(client, preview).is_error
        assert client.store.list_events("acc1")[1] == 0
        assert client.store.get_import(preview["import_id"])["status"] == "preview"
        db.execute("DROP TRIGGER fail_status")
    assert commit(client, preview).json()["inserted"] == 2


def test_concurrent_previews_without_ids_cannot_double_book(client):
    content = workbook([[*BASE_ROWS[0][:-1], None]])
    first = upload(client, content).json()
    stale = upload(client, content).json()
    assert commit(client, first).is_success
    assert commit(client, stale).status_code == 409
    assert client.store.list_events("acc1")[1] == 1


def test_ledger_not_truncated_at_page_boundary(client):
    content = workbook([[*BASE_ROWS[0][:-1], str(index)] for index in range(2001)])
    assert commit(client, upload(client, content).json()).json()["inserted"] == 2001
    ledger = client.get(URL + "/accounts/acc1/ledger").json()
    assert ledger["cash"] == -2111055
    assert ledger["positions"]["000001"]["quantity"] == 200100


def test_preview_keeps_leading_zero_and_two_identical_fills(client):
    data = workbook([
        ["2026-01-05", "000001", "平安银行", "证券买入", 100, 10.5, 1050, 5, "A1"],
        ["2026-01-05", "000001", "平安银行", "证券买入", 100, 10.5, 1050, 5, "A2"],
    ])
    res = upload(client, data)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["counts"] == {"accepted": 2, "duplicate": 0, "suspected_duplicate": 0, "review": 0, "ignored": 0}
    rows = body["rows"]
    assert all(r["symbol"] == "000001" for r in rows)
    assert rows[0]["net_cash"] == -1055.0
    assert rows[1]["net_cash"] == -1055.0


def test_preview_rejects_disguised_file_and_missing_columns(client):
    res = upload(client, b"not an excel")
    assert res.status_code == 400
    assert "无法识别" in res.json()["detail"]

    data = workbook([["000001", "平安银行", "证券买入", 100, 10.5, 1050, 5]], headers=["代码", "名称", "操作", "数量", "价格", "金额", "费用"])
    res = upload(client, data)
    assert res.status_code == 422
    assert "缺少必需表头" in res.json()["detail"]


def test_unknown_action_and_missing_fields_go_to_review(client):
    data = workbook([
        ["2026-01-05", "000001", "平安银行", "债券质押式回购", 100, 10.5, 1050, 5, "R1"],
        ["2026-01-06", "000001", "平安银行", "证券买入", None, 10.5, 1050, 5, "R2"],
        ["2026-01-07", None, None, "银行转入", None, None, 5000, None, "R3"],
        ["", None, None, None, None, None, None, None, None],
    ])
    res = upload(client, data)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["counts"]["review"] == 2
    assert body["counts"]["accepted"] == 1  # 银行转入
    assert body["rows_total"] == 3  # 纯空行不计入
    types = {r["event_type"]: r["review_status"] for r in body["rows"]}
    assert types["unknown"] == "review"
    assert types["buy"] == "review"
    assert types["deposit"] == "accepted"


def test_commit_is_atomic_and_blocks_on_review_rows(client):
    data = workbook([
        ["2026-01-05", "000001", "平安银行", "证券买入", 100, 10.5, 1050, 5, "A1"],
        ["2026-01-06", "000001", "平安银行", "神秘操作", 100, 10.5, 1050, 5, "A2"],
    ])
    preview = upload(client, data).json()
    assert preview["counts"]["review"] == 1
    res = client.post("/api/custom/delivery-import/commit", json={"import_id": preview["import_id"]})
    assert res.status_code == 409
    assert "待核对" in res.json()["detail"]
    _, total = client.store.list_events("acc1")
    assert total == 0  # 未入账


def test_duplicate_import_is_idempotent(client):
    data = workbook(BASE_ROWS)
    first = upload(client, data).json()
    assert client.post("/api/custom/delivery-import/commit", json={"import_id": first["import_id"]}).status_code == 200
    second = upload(client, data).json()
    assert second["counts"]["duplicate"] == 2
    assert second["counts"]["accepted"] == 0
    res = client.post("/api/custom/delivery-import/commit", json={"import_id": second["import_id"]})
    assert res.status_code == 200
    body = res.json()
    assert body["inserted"] == 0
    _, total = client.store.list_events("acc1")
    assert total == 2


def test_suspected_duplicate_without_id_is_not_auto_merged(client):
    data = workbook([
        ["2026-01-05", "000001", "平安银行", "证券买入", 100, 10.5, 1050, 5, None],
        ["2026-01-05", "000001", "平安银行", "证券买入", 100, 10.5, 1050, 5, None],
    ], headers=[*HEADERS[:8], "成交编号"])
    preview = upload(client, data).json()
    assert preview["counts"]["accepted"] == 1
    assert preview["counts"]["suspected_duplicate"] == 1


def test_sell_without_fee_records_amount_only(client):
    data = workbook([["2026-01-06", "000001", "平安银行", "证券卖出", 100, 11, 1100, None, "S1"]])
    rows = upload(client, data).json()["rows"]
    assert rows[0]["fees"] is None
    assert rows[0]["net_cash"] == 1100.0


def test_completeness_reports_metric_availability(client):
    data = workbook(BASE_ROWS)
    first = upload(client, data).json()
    client.post("/api/custom/delivery-import/commit", json={"import_id": first["import_id"]})
    res = client.get("/api/custom/delivery-import/accounts/acc1/completeness")
    assert res.status_code == 200
    metrics = res.json()["metrics"]
    assert metrics["trade_facts"] == "available"
    assert metrics["realized_pnl"] == "partial"  # 无期初余额
    assert metrics["account_return"] == "partial"


def test_ledger_cash_and_quantity_match_hand_calculation(client):
    rows = [
        ["2026-01-05", "000001", "平安银行", "证券买入", 100, 10, 1000, 1, "L1"],
        ["2026-01-06", "000001", "平安银行", "证券卖出", 40, 12, 480, 2, "L2"],
    ]
    preview = upload(client, workbook(rows)).json()
    client.post("/api/custom/delivery-import/commit", json={"import_id": preview["import_id"]})
    res = client.get("/api/custom/delivery-import/accounts/acc1/ledger")
    assert res.status_code == 200
    body = res.json()
    assert body["cash"] == -1001 + 478  # 买: -(1000+1); 卖: 480-2
    assert body["positions"]["000001"]["quantity"] == 60


def test_events_not_visible_before_commit(client):
    data = workbook(BASE_ROWS)
    preview = upload(client, data).json()
    _, total = client.store.list_events("acc1")
    assert total == 0
    res = client.get("/api/custom/delivery-import/accounts/acc1/events")
    assert res.status_code == 200
    assert res.json()["total"] == 0
    client.post("/api/custom/delivery-import/commit", json={"import_id": preview["import_id"]})
    assert client.get("/api/custom/delivery-import/accounts/acc1/events").json()["total"] == 2


def test_stale_preview_cannot_be_committed_twice(client):
    preview = upload(client, workbook(BASE_ROWS)).json()
    assert client.post("/api/custom/delivery-import/commit", json={"import_id": preview["import_id"]}).status_code == 200
    res = client.post("/api/custom/delivery-import/commit", json={"import_id": preview["import_id"]})
    assert res.status_code == 409


def test_account_isolation(client):
    client.store.create_account("acc2", "副账户")
    preview = upload(client, workbook(BASE_ROWS), account="acc2").json()
    client.post("/api/custom/delivery-import/commit", json={"import_id": preview["import_id"]})
    assert client.get("/api/custom/delivery-import/accounts/acc1/events").json()["total"] == 0
    assert client.get("/api/custom/delivery-import/accounts/acc2/events").json()["total"] == 2


def test_store_rejects_newer_schema(tmp_path):
    store = DeliveryStore(tmp_path)
    with sqlite3.connect(store.path) as conn:
        conn.execute("UPDATE delivery_meta SET value='99' WHERE key='schema_version'")
    with pytest.raises(RuntimeError, match="高于当前支持"):
        DeliveryStore(tmp_path)


def test_parser_keeps_unknown_unit_and_date_precision():
    frame = _frame([["2026-01-05", "000001", "证券买入", "100", "10.5", "1050", "5"]])
    rows = normalize_rows(frame, _mapping(), account_id="a", import_id="i")
    assert rows[0]["quantity"] == 100.0
    assert rows[0]["quantity_unit"] is None  # 不猜“手”或“股”
    assert rows[0]["trade_time"] is None and rows[0]["raw_time_precision"] == "date"


def _frame(rows):
    import polars as pl

    return pl.DataFrame(
        {"成交日期": [r[0] for r in rows], "证券代码": [r[1] for r in rows], "操作": [r[2] for r in rows],
         "成交数量": [r[3] for r in rows], "成交价格": [r[4] for r in rows], "成交金额": [r[5] for r in rows], "手续费": [r[6] for r in rows]},
        schema={c: pl.String for c in ["成交日期", "证券代码", "操作", "成交数量", "成交价格", "成交金额", "手续费"]},
    )


def _mapping():
    return {"event_date": "成交日期", "symbol": "证券代码", "raw_action": "操作", "quantity": "成交数量", "price": "成交价格", "amount": "成交金额", "fees": "手续费"}


def test_summary_and_duplicate_helpers():
    def row(src, bid=None, day="2026-01-05"):
        return {"review_status": "accepted", "broker_event_id": bid, "event_type": "buy", "symbol": "1", "event_date": day, "quantity": 100, "price": 10, "amount": 1000, "raw_action": "买入", "source_row": src}

    rows = [row(2), row(3), row(4, "X", "2026-01-06")]
    rows[2]["raw_json"] = "{}"
    with_duplicates(rows, [rows[2].copy()])
    assert [r["review_status"] for r in rows] == ["accepted", "suspected_duplicate", "duplicate"]
    assert summarize(rows) == {"accepted": 1, "duplicate": 1, "suspected_duplicate": 1, "review": 0, "ignored": 0}


def test_date_formats_and_excel_serial():
    assert parser._parse_date("2026/1/5") == "2026-01-05"
    assert parser._parse_date("20260105") == "2026-01-05"
    assert parser._parse_date("2026-01-05 09:30:00") == "2026-01-05"
    assert parser._parse_date("46027") == "2026-01-05"
    assert parser._parse_date("abc") is None


def test_format_detection(tmp_path):
    good = tmp_path / "a.xlsx"
    good.write_bytes(workbook(BASE_ROWS)[:8] + b"rest")
    assert parser.detect_format(good) == "xlsx"


def test_extension_registers_through_loader_with_lifespan_startup(tmp_path):
    """走真实加载器：setup 不依赖数据目录，startup 后存储可用。"""
    from types import SimpleNamespace

    from app.custom import delivery_import_extension as ext
    from app.extensions.loader import configure_backend_extensions

    app = FastAPI()
    _, errors = configure_backend_extensions(app)
    assert not errors
    ext.startup(SimpleNamespace(data_dir=tmp_path))
    with TestClient(app) as c:
        res = c.get("/api/custom/delivery-import/accounts")
        assert res.status_code == 200
        assert res.json()["accounts"][0]["name"] == "默认账户"
        # 路由在未入账时返回空状态而非错误
        assert c.get("/api/custom/delivery-import/accounts/default/events").json()["total"] == 0
        completeness = c.get("/api/custom/delivery-import/accounts/default/completeness")
        assert completeness.status_code == 200
        assert completeness.json()["metrics"]["trade_facts"] == "unavailable"


def test_extension_unavailable_before_startup_returns_503():
    from app.custom import delivery_import_extension as ext
    from app.extensions.loader import configure_backend_extensions

    ext._runtime.store = None
    ext._runtime.work_root = None
    app = FastAPI()
    configure_backend_extensions(app)
    with TestClient(app) as c:
        assert c.get("/api/custom/delivery-import/accounts").status_code == 503
