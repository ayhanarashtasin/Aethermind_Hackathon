"""SQLite (WAL) ledger shared by every strategy: orders, trades, decisions, equity marks, incidents and the
serialized policy state used for restart recovery. Writes are idempotent on their natural keys."""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    client_order_id TEXT PRIMARY KEY,
    strategy_id TEXT NOT NULL,
    sleeve TEXT,
    intent TEXT NOT NULL,          -- ENTRY | EXIT
    side TEXT NOT NULL,            -- BUY | SELL
    order_type TEXT NOT NULL,      -- MARKET | LIMIT
    qty REAL,
    target_price REAL,
    fill_price REAL,
    fee REAL,
    liquidity TEXT,                -- MAKER | TAKER
    status TEXT NOT NULL,          -- WORKING | FILLED | CANCELED | SKIPPED
    reason TEXT,
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_orders_strat ON orders(strategy_id, created_ms);
CREATE TABLE IF NOT EXISTS trades (
    trade_id TEXT PRIMARY KEY,
    strategy_id TEXT NOT NULL,
    sleeve TEXT,
    side TEXT NOT NULL,            -- LONG | SHORT
    qty REAL NOT NULL,
    entry_ms INTEGER NOT NULL,
    exit_ms INTEGER NOT NULL,
    entry_px REAL NOT NULL,
    exit_px REAL NOT NULL,
    gross REAL NOT NULL,
    fees REAL NOT NULL,
    funding REAL NOT NULL,
    net REAL NOT NULL,
    net_bp REAL NOT NULL,
    exit_reason TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_trades_strat ON trades(strategy_id, exit_ms);
CREATE TABLE IF NOT EXISTS decisions (
    decision_id TEXT PRIMARY KEY,
    strategy_id TEXT NOT NULL,
    ts_ms INTEGER NOT NULL,
    kind TEXT NOT NULL,            -- ENTER_LONG | ENTER_SHORT | EXIT | SKIPPED
    sleeve TEXT,
    price REAL,
    qty REAL,
    status TEXT NOT NULL,          -- EXECUTED | SKIPPED | WORKING
    detail TEXT
);
CREATE INDEX IF NOT EXISTS ix_dec_strat ON decisions(strategy_id, ts_ms);
CREATE TABLE IF NOT EXISTS equity (
    strategy_id TEXT NOT NULL,
    ts_ms INTEGER NOT NULL,
    equity REAL NOT NULL,
    cash REAL NOT NULL,
    PRIMARY KEY (strategy_id, ts_ms)
);
CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts_ms INTEGER NOT NULL,
    level TEXT NOT NULL,           -- INFO | WARNING | ERROR
    source TEXT NOT NULL,
    message TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_inc_ts ON incidents(ts_ms);
CREATE TABLE IF NOT EXISTS state (
    strategy_id TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    updated_ms INTEGER NOT NULL
);
"""


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.executescript(SCHEMA)

    def close(self):
        with self._lock:
            self._db.close()

    def _exec(self, sql: str, args: tuple = ()):
        with self._lock:
            self._db.execute(sql, args)

    def _query(self, sql: str, args: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, args).fetchall()]

    # --- writes -------------------------------------------------------------------------------------------------
    def upsert_order(self, o: dict):
        self._exec(
            """INSERT INTO orders (client_order_id, strategy_id, sleeve, intent, side, order_type, qty, target_price,
                   fill_price, fee, liquidity, status, reason, created_ms, updated_ms)
               VALUES (:client_order_id, :strategy_id, :sleeve, :intent, :side, :order_type, :qty, :target_price,
                   :fill_price, :fee, :liquidity, :status, :reason, :created_ms, :updated_ms)
               ON CONFLICT(client_order_id) DO UPDATE SET qty=excluded.qty, fill_price=excluded.fill_price,
                   fee=excluded.fee, liquidity=excluded.liquidity, status=excluded.status, reason=excluded.reason,
                   order_type=excluded.order_type, target_price=excluded.target_price,
                   updated_ms=excluded.updated_ms""",
            {"sleeve": None, "qty": None, "target_price": None, "fill_price": None, "fee": None, "liquidity": None,
             "reason": None, **o},
        )

    def insert_trade(self, t: dict):
        self._exec(
            """INSERT OR IGNORE INTO trades (trade_id, strategy_id, sleeve, side, qty, entry_ms, exit_ms, entry_px,
                   exit_px, gross, fees, funding, net, net_bp, exit_reason)
               VALUES (:trade_id, :strategy_id, :sleeve, :side, :qty, :entry_ms, :exit_ms, :entry_px, :exit_px,
                   :gross, :fees, :funding, :net, :net_bp, :exit_reason)""", t)

    def insert_decision(self, d: dict):
        self._exec(
            """INSERT OR REPLACE INTO decisions (decision_id, strategy_id, ts_ms, kind, sleeve, price, qty, status, detail)
               VALUES (:decision_id, :strategy_id, :ts_ms, :kind, :sleeve, :price, :qty, :status, :detail)""",
            {"sleeve": None, "price": None, "qty": None, "detail": None, **d})

    def mark_equity(self, strategy_id: str, ts_ms: int, equity: float, cash: float):
        self._exec("INSERT OR REPLACE INTO equity (strategy_id, ts_ms, equity, cash) VALUES (?, ?, ?, ?)",
                   (strategy_id, ts_ms, equity, cash))

    def incident(self, ts_ms: int, level: str, source: str, message: str):
        self._exec("INSERT INTO incidents (ts_ms, level, source, message) VALUES (?, ?, ?, ?)",
                   (ts_ms, level, source, message[:2000]))

    def save_state(self, strategy_id: str, payload: dict, ts_ms: int):
        self._exec("INSERT OR REPLACE INTO state (strategy_id, payload, updated_ms) VALUES (?, ?, ?)",
                   (strategy_id, json.dumps(payload), ts_ms))

    def reset_strategy(self, strategy_id: str):
        """Drop every ledger row of one strategy (used only when it has no trades and no open positions)."""
        with self._lock:
            for table in ("orders", "trades", "decisions", "equity", "state"):
                self._db.execute(f"DELETE FROM {table} WHERE strategy_id = ?", (strategy_id,))

    def first_equity(self, strategy_id: str) -> float | None:
        rows = self._query("SELECT equity FROM equity WHERE strategy_id = ? ORDER BY ts_ms LIMIT 1", (strategy_id,))
        return rows[0]["equity"] if rows else None

    # --- reads --------------------------------------------------------------------------------------------------
    def load_state(self, strategy_id: str) -> dict | None:
        rows = self._query("SELECT payload FROM state WHERE strategy_id = ?", (strategy_id,))
        return json.loads(rows[0]["payload"]) if rows else None

    def orders(self, strategy_id: str, limit: int = 100) -> list[dict]:
        return self._query("SELECT * FROM orders WHERE strategy_id = ? ORDER BY created_ms DESC, updated_ms DESC "
                           "LIMIT ?", (strategy_id, limit))

    def filled_orders_since(self, strategy_id: str, since_ms: int) -> list[dict]:
        return self._query("SELECT * FROM orders WHERE strategy_id = ? AND status = 'FILLED' AND updated_ms >= ? "
                           "ORDER BY updated_ms", (strategy_id, since_ms))

    def trades(self, strategy_id: str | None = None, limit: int | None = None) -> list[dict]:
        sql, args = "SELECT * FROM trades", ()
        if strategy_id:
            sql, args = sql + " WHERE strategy_id = ?", (strategy_id,)
        sql += " ORDER BY exit_ms DESC"
        if limit:
            sql += f" LIMIT {int(limit)}"
        return self._query(sql, args)

    def decisions(self, strategy_id: str, limit: int = 50) -> list[dict]:
        return self._query("SELECT * FROM decisions WHERE strategy_id = ? ORDER BY ts_ms DESC LIMIT ?",
                           (strategy_id, limit))

    def equity_curve(self, strategy_id: str, since_ms: int = 0, every_ms: int = 0) -> list[dict]:
        rows = self._query("SELECT ts_ms, equity FROM equity WHERE strategy_id = ? AND ts_ms >= ? ORDER BY ts_ms",
                           (strategy_id, since_ms))
        if every_ms > 0 and rows:
            out, last = [], None
            for r in rows:
                b = r["ts_ms"] // every_ms
                if b != last:
                    out.append(r)
                    last = b
                else:
                    out[-1] = r
            return out
        return rows

    def incidents(self, since_ms: int = 0, limit: int = 50) -> list[dict]:
        return self._query("SELECT * FROM incidents WHERE ts_ms >= ? ORDER BY ts_ms DESC LIMIT ?", (since_ms, limit))

    def incident_counts(self, since_ms: int) -> dict:
        rows = self._query("SELECT level, COUNT(*) AS n FROM incidents WHERE ts_ms >= ? GROUP BY level", (since_ms,))
        return {r["level"]: r["n"] for r in rows}
