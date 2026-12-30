import sqlite3
from pathlib import Path

DB_PATH = Path("opsledger.db")


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db() -> None:
    conn = get_conn()
    cur = conn.cursor()

    cur.executescript("""
    CREATE TABLE IF NOT EXISTS accounts (
        account_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        tier TEXT NOT NULL CHECK(tier IN ('Standard', 'Pro', 'Enterprise'))
    );

    CREATE TABLE IF NOT EXISTS orders (
        order_id TEXT PRIMARY KEY,
        account_id TEXT NOT NULL,
        item_name TEXT NOT NULL,
        category TEXT NOT NULL,          -- electronics, apparel, accessory, digital
        amount REAL NOT NULL,
        delivered_date TEXT NOT NULL,    -- YYYY-MM-DD
        shipment_status TEXT NOT NULL,   -- delivered, cancelled, in_transit
        is_defective INTEGER NOT NULL DEFAULT 0,
        customer_notes TEXT DEFAULT '',
        FOREIGN KEY (account_id) REFERENCES accounts(account_id)
    );

    CREATE TABLE IF NOT EXISTS refunds (
        refund_id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id TEXT NOT NULL,
        idempotency_key TEXT NOT NULL UNIQUE,
        refund_amount REAL NOT NULL,
        restocking_fee REAL NOT NULL DEFAULT 0,
        reason TEXT NOT NULL,
        status TEXT NOT NULL,            -- COMPLETED, FAILED, COMPENSATED
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (order_id) REFERENCES orders(order_id)
    );

    CREATE TABLE IF NOT EXISTS audit_log (
        log_id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id TEXT,
        idempotency_key TEXT,
        action TEXT NOT NULL,
        status TEXT NOT NULL,            -- EXECUTED, BLOCKED_DUPLICATE, ESCALATED, COMPENSATED, RETRY
        details TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    );
    """)

    conn.commit()
    conn.close()