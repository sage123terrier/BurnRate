"""SQLite storage. One file, lives in ./data (git-ignored)."""
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id TEXT PRIMARY KEY,                    -- Plaid item_id (one bank login)
    institution TEXT NOT NULL,
    token_encrypted TEXT NOT NULL,
    cursor TEXT,                            -- /transactions/sync position
    status TEXT NOT NULL DEFAULT 'ok',      -- ok | error
    status_detail TEXT,
    last_synced_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    item_id TEXT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    type TEXT,
    subtype TEXT,
    last_four TEXT,
    institution TEXT
);
CREATE TABLE IF NOT EXISTS transactions (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    date TEXT NOT NULL,
    description TEXT NOT NULL,
    merchant TEXT NOT NULL,
    amount REAL NOT NULL,                   -- negative = money out
    status TEXT,                            -- posted | pending
    bank_category TEXT,                     -- Plaid's category, e.g. FOOD_AND_DRINK_RESTAURANT
    auto_category TEXT NOT NULL,
    user_category TEXT                      -- set when you change it by hand
);
CREATE INDEX IF NOT EXISTS idx_tx_date ON transactions(date);
CREATE TABLE IF NOT EXISTS merchant_rules (
    merchant TEXT PRIMARY KEY,
    category TEXT NOT NULL
);
"""


def connect(db_path: str) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    try:
        Path(db_path).chmod(0o600)  # only your user can read the file
    except OSError:
        pass
    return conn
