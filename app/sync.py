"""Pull accounts and transactions from Plaid into SQLite."""
import logging
import sqlite3
from datetime import datetime, timezone

from .categorize import clean_merchant, guess
from .plaid import PlaidClient, PlaidError
from .security import TokenVault

log = logging.getLogger("burnrate.sync")


def normalize_amount(plaid_amount: float) -> float:
    """Plaid: positive = money out. BurnRate stores negative = money out."""
    return -float(plaid_amount)


def ensure_card_category(conn: sqlite3.Connection, account_id: str, name: str, mask: str | None) -> None:
    """Every credit card gets a payment category in the system "Credit Card Payments" group."""
    if conn.execute("SELECT 1 FROM categories WHERE account_id = ?", (account_id,)).fetchone():
        return
    g = conn.execute("SELECT id FROM groups WHERE system = 1").fetchone()
    gid = g["id"] if g else conn.execute("INSERT INTO groups (name, sort, system) VALUES ('Credit Card Payments', -1, 1)").lastrowid
    label = f"{name} ··{mask}" if mask else name
    conn.execute("INSERT INTO categories (group_id, name, kind, account_id) VALUES (?, ?, 'ccpay', ?)", (gid, label, account_id))


def save_item(conn: sqlite3.Connection, vault: TokenVault, item_id: str, institution: str, access_token: str) -> None:
    conn.execute(
        """INSERT INTO items (id, institution, token_encrypted, status) VALUES (?, ?, ?, 'ok')
           ON CONFLICT(id) DO UPDATE SET token_encrypted=excluded.token_encrypted,
               institution=excluded.institution, status='ok', status_detail=NULL""",
        (item_id, institution, vault.encrypt(access_token)),
    )
    conn.commit()


def _upsert_tx(conn: sqlite3.Connection, t: dict, notify_new: bool) -> None:
    pfc = t.get("personal_finance_category") or {}
    description = t.get("original_description") or t.get("name") or t.get("merchant_name") or ""
    key, unsure = guess(description, pfc.get("primary"), pfc.get("detailed"), pfc.get("confidence_level"))
    conn.execute(
        """INSERT INTO transactions (id, account_id, date, description, merchant, amount, status,
                                     bank_category, auto_key, needs_review, notified, first_seen)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
           ON CONFLICT(id) DO UPDATE SET date=excluded.date, description=excluded.description,
               merchant=excluded.merchant, amount=excluded.amount, status=excluded.status,
               bank_category=excluded.bank_category, auto_key=excluded.auto_key""",
        (t["transaction_id"], t["account_id"], t["date"], description,
         clean_merchant(description, t.get("merchant_name")), normalize_amount(t["amount"]),
         "pending" if t.get("pending") else "posted", pfc.get("detailed") or pfc.get("primary"),
         key, int(unsure), 0 if notify_new else 1),
    )


def sync_item(conn: sqlite3.Connection, vault: TokenVault, client: PlaidClient, item_id: str) -> int:
    row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
    if row is None:
        raise KeyError(item_id)
    token = vault.decrypt(row["token_encrypted"])
    try:
        for acct in client.accounts(token):
            conn.execute(
                """INSERT INTO accounts (id, item_id, name, type, subtype, last_four, institution, balance)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET name=excluded.name, type=excluded.type,
                       subtype=excluded.subtype, last_four=excluded.last_four, balance=excluded.balance""",
                (acct["account_id"], item_id, acct.get("name") or acct.get("official_name") or "Account",
                 acct.get("type"), acct.get("subtype"), acct.get("mask"), row["institution"],
                 (acct.get("balances") or {}).get("current")),
            )
            if acct.get("type") == "credit":
                ensure_card_category(conn, acct["account_id"], acct.get("name") or "Credit card", acct.get("mask"))
        added, modified, removed, cursor = client.sync_transactions(token, row["cursor"])
        # the first pull after linking brings in a year of history: never notify for that
        first_pull = row["cursor"] is None
        for t in added + modified:
            _upsert_tx(conn, t, notify_new=not first_pull)
        for r in removed:  # e.g. a pending charge that has now posted under a new id
            conn.execute("DELETE FROM transactions WHERE id = ? OR split_of = ?", (r["transaction_id"], r["transaction_id"]))
        try:
            bank_at = client.transactions_updated_at(token)
        except PlaidError:
            bank_at = None
        conn.execute(
            "UPDATE items SET cursor=?, status='ok', status_detail=NULL, last_synced_at=?, "
            "bank_updated_at=COALESCE(?, bank_updated_at) WHERE id=?",
            (cursor or row["cursor"], datetime.now(timezone.utc).isoformat(timespec="seconds"), bank_at, item_id),
        )
        conn.commit()
    except PlaidError as exc:
        conn.rollback()
        if exc.item_broken:
            conn.execute("UPDATE items SET status='error', status_detail=? WHERE id=?",
                         (f"Bank link needs to be reconnected ({exc.code})", item_id))
            conn.commit()
            log.warning("Item %s needs reconnecting: %s", item_id, exc.code)
        raise
    count = len(added) + len(modified)
    log.info("Synced item %s: %d new/updated, %d removed", item_id, count, len(removed))
    return count


def sync_all(conn: sqlite3.Connection, vault: TokenVault, client: PlaidClient) -> dict:
    results = {}
    for (item_id,) in conn.execute("SELECT id FROM items").fetchall():
        try:
            results[item_id] = sync_item(conn, vault, client, item_id)
        except PlaidError as exc:
            results[item_id] = f"error: {exc.code}"
    return results
