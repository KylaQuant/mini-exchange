"""SQLite storage for orders and trades.

The engine keeps the live order book in memory for speed; every change is
also written here, so the book can be rebuilt after a restart.
"""

from __future__ import annotations

import sqlite3

from .engine import Order, Trade

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    id          INTEGER PRIMARY KEY,
    symbol      TEXT    NOT NULL,
    side        TEXT    NOT NULL CHECK (side IN ('buy', 'sell')),
    type        TEXT    NOT NULL CHECK (type IN ('limit', 'market')),
    price_ticks INTEGER,
    quantity    INTEGER NOT NULL CHECK (quantity > 0),
    remaining   INTEGER NOT NULL CHECK (remaining >= 0),
    status      TEXT    NOT NULL,
    created_at  TEXT    NOT NULL
);
CREATE TABLE IF NOT EXISTS trades (
    id            INTEGER PRIMARY KEY,
    symbol        TEXT    NOT NULL,
    price_ticks   INTEGER NOT NULL,
    quantity      INTEGER NOT NULL CHECK (quantity > 0),
    buy_order_id  INTEGER NOT NULL REFERENCES orders (id),
    sell_order_id INTEGER NOT NULL REFERENCES orders (id),
    aggressor     TEXT    NOT NULL,
    created_at    TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_orders_open   ON orders (status, id);
CREATE INDEX IF NOT EXISTS idx_trades_symbol ON trades (symbol, id DESC);
"""


class Storage:
    def __init__(self, path: str):
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)

    def save(self, orders: list[Order], trades: list[Trade]) -> None:
        """Insert or update orders and insert trades in one transaction."""
        with self.conn:
            self.conn.executemany(
                """INSERT INTO orders (id, symbol, side, type, price_ticks, quantity, remaining, status, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT (id) DO UPDATE SET remaining = excluded.remaining, status = excluded.status""",
                [(o.id, o.symbol, o.side, o.type, o.price, o.quantity, o.remaining, o.status, o.created_at)
                 for o in orders],
            )
            self.conn.executemany(
                """INSERT INTO trades (id, symbol, price_ticks, quantity, buy_order_id, sell_order_id, aggressor, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                [(t.id, t.symbol, t.price, t.quantity, t.buy_order_id, t.sell_order_id, t.aggressor, t.created_at)
                 for t in trades],
            )

    def open_orders(self) -> list[Order]:
        rows = self.conn.execute(
            "SELECT * FROM orders WHERE status IN ('open', 'partially_filled') ORDER BY id"
        ).fetchall()
        return [Order(r["id"], r["symbol"], r["side"], r["type"], r["price_ticks"], r["quantity"],
                      r["remaining"], r["status"], r["created_at"]) for r in rows]

    def get_order(self, order_id: int) -> Order | None:
        r = self.conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        if r is None:
            return None
        return Order(r["id"], r["symbol"], r["side"], r["type"], r["price_ticks"], r["quantity"],
                     r["remaining"], r["status"], r["created_at"])

    def recent_trades(self, symbol: str, limit: int) -> list[Trade]:
        rows = self.conn.execute(
            "SELECT * FROM trades WHERE symbol = ? ORDER BY id DESC LIMIT ?", (symbol, limit)
        ).fetchall()
        return [Trade(r["id"], r["symbol"], r["price_ticks"], r["quantity"], r["buy_order_id"],
                      r["sell_order_id"], r["aggressor"], r["created_at"]) for r in rows]

    def next_ids(self) -> tuple[int, int]:
        max_order = self.conn.execute("SELECT COALESCE(MAX(id), 0) FROM orders").fetchone()[0]
        max_trade = self.conn.execute("SELECT COALESCE(MAX(id), 0) FROM trades").fetchone()[0]
        return max_order + 1, max_trade + 1

    def count_orders(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
