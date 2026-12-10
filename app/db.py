"""SQLite storage (one file in ./data, git-ignored)."""
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
  id TEXT PRIMARY KEY, institution TEXT NOT NULL, token_encrypted TEXT NOT NULL, cursor TEXT,
  status TEXT NOT NULL DEFAULT 'ok', status_detail TEXT, last_synced_at TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now')));
CREATE TABLE IF NOT EXISTS accounts (
  id TEXT PRIMARY KEY, item_id TEXT REFERENCES items(id) ON DELETE CASCADE, name TEXT NOT NULL,
  type TEXT, subtype TEXT, last_four TEXT, institution TEXT, balance REAL);
CREATE TABLE IF NOT EXISTS groups (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, sort INTEGER NOT NULL DEFAULT 0, hidden INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS categories (
  id INTEGER PRIMARY KEY, group_id INTEGER REFERENCES groups(id), name TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'budget',          -- budget | income | transfer
  sort INTEGER NOT NULL DEFAULT 0, hidden INTEGER NOT NULL DEFAULT 0,
  target_type TEXT, target_amount REAL, target_date TEXT);  -- monthly | by_date | balance
CREATE TABLE IF NOT EXISTS category_keys (key TEXT PRIMARY KEY, category_id INTEGER NOT NULL REFERENCES categories(id));
CREATE TABLE IF NOT EXISTS transactions (
  id TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  date TEXT NOT NULL, description TEXT NOT NULL, merchant TEXT NOT NULL,
  amount REAL NOT NULL,                         -- negative = money out
  status TEXT, bank_category TEXT, auto_key TEXT NOT NULL,
  category_id INTEGER REFERENCES categories(id),  -- set when you pick one by hand
  memo TEXT, manual INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS idx_tx_date ON transactions(date);
CREATE TABLE IF NOT EXISTS merchant_rules (merchant TEXT PRIMARY KEY, category_id INTEGER NOT NULL REFERENCES categories(id));
CREATE TABLE IF NOT EXISTS assignments (
  month TEXT NOT NULL, category_id INTEGER NOT NULL REFERENCES categories(id), amount REAL NOT NULL,
  PRIMARY KEY (month, category_id));
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS scheduled (
  id INTEGER PRIMARY KEY, payee TEXT NOT NULL, amount REAL NOT NULL, category_id INTEGER REFERENCES categories(id),
  next_date TEXT NOT NULL, frequency TEXT NOT NULL DEFAULT 'monthly', memo TEXT);
CREATE TABLE IF NOT EXISTS reserve_releases (
  month TEXT NOT NULL, category_id INTEGER NOT NULL REFERENCES categories(id), amount REAL NOT NULL, PRIMARY KEY (month, category_id));
CREATE TABLE IF NOT EXISTS ious (                   -- money friends owe you, from a charge you paid
  id INTEGER PRIMARY KEY, tx_id TEXT NOT NULL, person TEXT NOT NULL, amount REAL NOT NULL,
  back_to INTEGER, created_at TEXT NOT NULL DEFAULT (datetime('now')), settled_at TEXT, settled_tx TEXT);
CREATE TABLE IF NOT EXISTS payee_names (merchant TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS month_notes (month TEXT PRIMARY KEY, note TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS moves (                  -- assignment history for undo/redo and "Recent moves"
  id INTEGER PRIMARY KEY, batch INTEGER NOT NULL, at TEXT NOT NULL DEFAULT (datetime('now')), label TEXT NOT NULL,
  month TEXT NOT NULL, category_id INTEGER NOT NULL, before REAL NOT NULL, after REAL NOT NULL,
  undone INTEGER NOT NULL DEFAULT 0);
"""

# Columns added after the first release; added in place so existing databases keep their data.
MIGRATIONS = {
    "categories": [("note", "TEXT"), ("snoozed", "TEXT"), ("account_id", "TEXT"), ("reserve", "INTEGER NOT NULL DEFAULT 0"),
                   ("release_amount", "REAL"), ("release_mode", "TEXT")],
    "groups": [("collapsed", "INTEGER NOT NULL DEFAULT 0"), ("system", "INTEGER NOT NULL DEFAULT 0")],
    "items": [("bank_updated_at", "TEXT")],
    "accounts": [("nickname", "TEXT"), ("tracking", "INTEGER NOT NULL DEFAULT 0"), ("reconciled_at", "TEXT")],
    "transactions": [("needs_review", "INTEGER NOT NULL DEFAULT 0"), ("notified", "INTEGER NOT NULL DEFAULT 1"),
                     ("first_seen", "TEXT"), ("is_split", "INTEGER NOT NULL DEFAULT 0"), ("split_of", "TEXT"),
                     ("reconciled", "INTEGER NOT NULL DEFAULT 0")],
}


def _migrate(conn: sqlite3.Connection) -> None:
    for table, cols in MIGRATIONS.items():
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for name, decl in cols:
            if name not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
    conn.commit()

DEFAULTS = [  # group, [(name, key)]
    ("Bills", [("Bills & Utilities", "bills"), ("Subscriptions", "subscriptions")]),
    ("Everyday", [("Groceries", "groceries"), ("Dining Out", "dining"), ("Gas & Transit", "transport"), ("Health", "health")]),
    ("Fun", [("Shopping", "shopping"), ("Entertainment", "fun"), ("Travel", "travel")]),
    ("Other", [("Education", "education"), ("Everything Else", "other")]),
]


def _seed(conn: sqlite3.Connection) -> None:
    if conn.execute("SELECT 1 FROM categories LIMIT 1").fetchone():
        return
    for gi, (gname, cats) in enumerate(DEFAULTS):
        gid = conn.execute("INSERT INTO groups (name, sort) VALUES (?, ?)", (gname, gi)).lastrowid
        for ci, (name, key) in enumerate(cats):
            cid = conn.execute("INSERT INTO categories (group_id, name, sort) VALUES (?, ?, ?)", (gid, name, ci)).lastrowid
            conn.execute("INSERT INTO category_keys VALUES (?, ?)", (key, cid))
    for name, kind in (("Ready to Assign", "income"), ("Transfers", "transfer")):
        cid = conn.execute("INSERT INTO categories (name, kind) VALUES (?, ?)", (name, kind)).lastrowid
        conn.execute("INSERT INTO category_keys VALUES (?, ?)", (kind, cid))
    conn.execute("INSERT INTO accounts (id, name, type, institution) VALUES ('manual', 'Cash', 'depository', 'Manual')")
    conn.commit()


def connect(db_path: str) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    _migrate(conn)
    _seed(conn)
    try:
        Path(db_path).chmod(0o600)
    except OSError:
        pass
    return conn
