"""交割单 SQLite 存储：真实记录的事实层，独立于模拟账户目录。"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS delivery_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS delivery_accounts (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS delivery_imports (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES delivery_accounts(id),
    file_name TEXT NOT NULL,
    file_digest TEXT NOT NULL,
    sheet_name TEXT NOT NULL,
    status TEXT NOT NULL,
    total_rows INTEGER NOT NULL,
    accepted_rows INTEGER NOT NULL,
    duplicate_rows INTEGER NOT NULL,
    review_rows INTEGER NOT NULL,
    error_message TEXT,
    created_at TEXT NOT NULL,
    committed_at TEXT
);
CREATE TABLE IF NOT EXISTS delivery_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id TEXT NOT NULL REFERENCES delivery_accounts(id),
    import_id TEXT NOT NULL REFERENCES delivery_imports(id),
    source_row INTEGER NOT NULL,
    broker_event_id TEXT,
    event_type TEXT NOT NULL,
    raw_action TEXT NOT NULL,
    symbol TEXT,
    symbol_name TEXT,
    market TEXT,
    asset_type TEXT,
    currency TEXT,
    quantity REAL,
    quantity_unit TEXT,
    price REAL,
    amount REAL,
    net_cash REAL,
    fees TEXT,
    event_date TEXT NOT NULL,
    trade_time TEXT,
    settle_date TEXT,
    review_status TEXT NOT NULL,
    correction_of INTEGER REFERENCES delivery_events(id),
    raw_json TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_delivery_event_identity
    ON delivery_events(account_id, broker_event_id) WHERE broker_event_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_delivery_events_import ON delivery_events(import_id);
CREATE INDEX IF NOT EXISTS idx_delivery_events_account_date ON delivery_events(account_id, event_date);
"""


class DeliveryStore:
    """单文件 SQLite；所有写入按事务提交，读取使用不可变快照。"""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.path = root / "delivery.sqlite"
        self._lock = threading.RLock()
        self.root.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    @contextmanager
    def _read(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self._connect()
            try:
                yield conn
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS delivery_meta ("
                    "key TEXT PRIMARY KEY, value TEXT NOT NULL)"
                )
                row = conn.execute(
                    "SELECT value FROM delivery_meta WHERE key='schema_version'"
                ).fetchone()
                if row is not None and int(row["value"]) > SCHEMA_VERSION:
                    raise RuntimeError(
                        f"交割单数据版本 {row['value']} 高于当前支持的 {SCHEMA_VERSION}，请升级程序"
                    )
                # executescript 会隐式提交，因此不放进 _tx；DDL 本身是幂等的。
                conn.executescript(_SCHEMA)
                if row is None:
                    conn.execute(
                        "INSERT INTO delivery_meta(key, value) VALUES('schema_version', ?)",
                        (str(SCHEMA_VERSION),),
                    )
            finally:
                conn.close()

    # ---- accounts ----

    def list_accounts(self) -> list[dict]:
        with self._read() as conn:
            rows = conn.execute(
                """SELECT a.id, a.name, a.created_at,
                          (SELECT COUNT(*) FROM delivery_events e WHERE e.account_id=a.id) AS event_count,
                          (SELECT MIN(event_date) FROM delivery_events e WHERE e.account_id=a.id) AS first_date,
                          (SELECT MAX(event_date) FROM delivery_events e WHERE e.account_id=a.id) AS last_date
                   FROM delivery_accounts a ORDER BY a.created_at"""
            ).fetchall()
            return [dict(r) for r in rows]

    def get_account(self, account_id: str) -> dict | None:
        with self._read() as conn:
            row = conn.execute("SELECT * FROM delivery_accounts WHERE id=?", (account_id,)).fetchone()
            return dict(row) if row else None

    def create_account(self, account_id: str, name: str) -> dict:
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO delivery_accounts(id, name, created_at) VALUES(?,?,?)",
                (account_id, name, _now()),
            )
        return {"id": account_id, "name": name}

    # ---- imports & events ----

    def create_import(self, record: dict) -> None:
        with self._tx() as conn:
            conn.execute(
                """INSERT INTO delivery_imports(id, account_id, file_name, file_digest, sheet_name, status,
                       total_rows, accepted_rows, duplicate_rows, review_rows, created_at)
                   VALUES(:id, :account_id, :file_name, :file_digest, :sheet_name, :status,
                          :total_rows, :accepted_rows, :duplicate_rows, :review_rows, :created_at)""",
                record,
            )

    def get_import(self, import_id: str) -> dict | None:
        with self._read() as conn:
            row = conn.execute("SELECT * FROM delivery_imports WHERE id=?", (import_id,)).fetchone()
            return dict(row) if row else None

    def list_imports(self, account_id: str | None = None) -> list[dict]:
        with self._read() as conn:
            if account_id:
                rows = conn.execute(
                    "SELECT * FROM delivery_imports WHERE account_id=? ORDER BY created_at DESC",
                    (account_id,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM delivery_imports ORDER BY created_at DESC").fetchall()
            return [dict(r) for r in rows]

    @staticmethod
    def _revision(conn, account_id: str) -> int:
        return conn.execute(
            "SELECT COALESCE(MAX(id),0) FROM delivery_events WHERE account_id=?", (account_id,)
        ).fetchone()[0]

    def history(self, account_id: str, rows: list[dict], digest: str, sheet: str) -> tuple:
        dates = sorted({row["event_date"] for row in rows})
        ids = [row["broker_event_id"] for row in rows if row.get("broker_event_id")]
        with self._read() as conn:
            conn.execute("BEGIN")
            revision = self._revision(conn, account_id)
            history = conn.execute(
                """SELECT broker_event_id, event_type, symbol, event_date, quantity, price,
                          amount, fees, raw_json FROM delivery_events
                   WHERE account_id=? AND (event_date IN (SELECT value FROM json_each(?))
                   OR broker_event_id IN (SELECT value FROM json_each(?)))""",
                (account_id, json.dumps(dates), json.dumps(ids)),
            )
            replay = conn.execute(
                """SELECT 1 FROM delivery_imports WHERE account_id=? AND file_digest=?
                   AND sheet_name=? AND status='committed' AND total_rows=? LIMIT 1""",
                (account_id, digest, sheet, len(rows)),
            ).fetchone()
            return revision, [dict(item) for item in history], bool(replay)

    def commit_batch(self, record: dict, revision: int, events: list[dict], skipped: int) -> None:
        columns = [
            "account_id", "import_id", "source_row", "broker_event_id", "event_type", "raw_action",
            "symbol", "symbol_name", "market", "asset_type", "currency", "quantity", "quantity_unit",
            "price", "amount", "net_cash", "fees", "event_date", "trade_time", "settle_date",
            "review_status", "correction_of", "raw_json",
        ]
        placeholders = ", ".join(f":{c}" for c in columns)
        names = ", ".join(columns)
        with self._tx() as conn:
            if self._revision(conn, record["account_id"]) != revision:
                raise ValueError("账户记录已更新，请重新预览")
            conn.executemany(
                f"INSERT INTO delivery_events({names}) VALUES({placeholders})",
                ({column: event.get(column) for column in columns} for event in events),
            )
            updated = conn.execute(
                """UPDATE delivery_imports SET status='committed', committed_at=?,
                   accepted_rows=?, duplicate_rows=?, review_rows=0
                   WHERE id=? AND account_id=? AND status='preview'""",
                (_now(), len(events), skipped, record["id"], record["account_id"]),
            )
            if updated.rowcount != 1:
                raise ValueError("批次已处理，请刷新记录")

    def ledger(self, account_id: str) -> dict:
        with self._read() as conn:
            conn.execute("BEGIN")
            cash = conn.execute(
                "SELECT SUM(net_cash) FROM delivery_events WHERE account_id=?", (account_id,)
            ).fetchone()[0]
            positions = conn.execute(
                """SELECT symbol, MAX(symbol_name) AS name,
                   SUM(CASE event_type WHEN 'buy' THEN quantity ELSE -quantity END) AS qty
                   FROM delivery_events WHERE account_id=? AND event_type IN ('buy','sell')
                   AND symbol IS NOT NULL GROUP BY symbol HAVING qty != 0""", (account_id,)
            )
            return {
                "cash": round(cash or 0, 2),
                "positions": {item["symbol"]: {"quantity": item["qty"], "name": item["name"]}
                              for item in positions},
                "basis": "仅按已入账事件累计变动，不代表账户余额或实际持仓",
            }

    def list_events(
        self,
        account_id: str,
        *,
        import_id: str | None = None,
        review_status: str | None = None,
        limit: int = 500,
        offset: int = 0,
    ) -> tuple[list[dict], int]:
        clauses = ["account_id=?"]
        params: list = [account_id]
        if import_id:
            clauses.append("import_id=?")
            params.append(import_id)
        if review_status:
            clauses.append("review_status=?")
            params.append(review_status)
        where = " AND ".join(clauses)
        with self._read() as conn:
            total = conn.execute(
                f"SELECT COUNT(*) AS n FROM delivery_events WHERE {where}", params
            ).fetchone()["n"]
            rows = conn.execute(
                f"""SELECT * FROM delivery_events WHERE {where}
                    ORDER BY event_date DESC, import_id DESC, source_row LIMIT ? OFFSET ?""",
                (*params, limit, offset),
            ).fetchall()
            return [dict(r) for r in rows], total

    def completeness(self, account_id: str) -> dict:
        """按指标给出可用范围；完整性不是一个布尔值。"""
        with self._read() as conn:
            counts = {
                r["review_status"]: r["n"]
                for r in conn.execute(
                    "SELECT review_status, COUNT(*) AS n FROM delivery_events WHERE account_id=? GROUP BY review_status",
                    (account_id,),
                )
            }
            dates = conn.execute(
                "SELECT MIN(event_date) AS lo, MAX(event_date) AS hi FROM delivery_events WHERE account_id=? AND review_status='accepted'",
                (account_id,),
            ).fetchone()
            fee_unknown = conn.execute(
                "SELECT COUNT(*) AS n FROM delivery_events WHERE account_id=? AND fees IS NULL AND event_type IN ('buy','sell')",
                (account_id,),
            ).fetchone()["n"]
            opening = conn.execute(
                "SELECT COUNT(*) AS n FROM delivery_events WHERE account_id=? AND event_type='opening_balance'",
                (account_id,),
            ).fetchone()["n"]
            committed = conn.execute(
                "SELECT COUNT(*) AS n FROM delivery_imports WHERE account_id=? AND status='committed'",
                (account_id,),
            ).fetchone()["n"]
        accepted = counts.get("accepted", 0)
        return {
            "event_counts": counts,
            "observed_range": {"first_date": dates["lo"], "last_date": dates["hi"]} if dates["lo"] else None,
            "has_opening_balance": opening > 0,
            "unknown_fee_trades": fee_unknown,
            "committed_imports": committed,
            "metrics": {
                "trade_facts": "available" if accepted else "unavailable",
                "buy_feature_profile": "available" if accepted else "unavailable",
                "realized_pnl": "available" if opening > 0 else "partial",
                "account_return": "unavailable" if committed == 0 else "partial",
                "max_drawdown": "unavailable" if committed == 0 else "partial",
            },
        }


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def dump_json(value) -> str | None:
    return json.dumps(value, ensure_ascii=False) if value is not None else None
