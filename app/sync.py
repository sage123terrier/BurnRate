"""Pull accounts and transactions from Teller into SQLite."""
import logging
import sqlite3
from datetime import date, datetime, timedelta, timezone

from .categorize import auto_category, clean_merchant
from .security import TokenVault
from .teller import TellerClient, TellerError

log = logging.getLogger("budget.sync")


def normalize_amount(raw: str, account_type: str | None) -> float:
    """Store every amount as: negative = money out, positive = money in.

    Teller reports credit-card purchases as positive balances owed, so
    credit-account amounts are flipped. Depository accounts already use
    negative for money out.
    """
    value = float(raw)
    return -value if (account_type or "").lower() == "credit" else value


def save_enrollment(conn: sqlite3.Connection, vault: TokenVault, enrollment_id: str,
                    institution: str, access_token: str) -> None:
    conn.execute(
        """INSERT INTO enrollments (id, institution, token_encrypted, status)
           VALUES (?, ?, ?, 'ok')
           ON CONFLICT(id) DO UPDATE SET token_encrypted=excluded.token_encrypted,
               institution=excluded.institution, status='ok', status_detail=NULL""",
        (enrollment_id, institution, vault.encrypt(access_token)),
    )
    conn.commit()


def sync_enrollment(conn: sqlite3.Connection, vault: TokenVault, client: TellerClient,
                    enrollment_id: str, history_days: int = 365) -> int:
    row = conn.execute("SELECT * FROM enrollments WHERE id = ?", (enrollment_id,)).fetchone()
    if row is None:
        raise KeyError(enrollment_id)
    token = vault.decrypt(row["token_encrypted"])
    start = date.today() - timedelta(days=history_days)
    count = 0
    try:
        for acct in client.accounts(token):
            conn.execute(
                """INSERT INTO accounts (id, enrollment_id, name, type, subtype, last_four, institution)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET name=excluded.name, type=excluded.type,
                       subtype=excluded.subtype, last_four=excluded.last_four""",
                (acct["id"], enrollment_id, acct.get("name", "Account"), acct.get("type"),
                 acct.get("subtype"), acct.get("last_four"),
                 (acct.get("institution") or {}).get("name", row["institution"])),
            )
            txns = client.transactions(token, acct["id"], start)
            # Pending charges can change id when they post, so replace them each sync.
            conn.execute("DELETE FROM transactions WHERE account_id = ? AND status = 'pending'", (acct["id"],))
            for t in txns:
                details = t.get("details") or {}
                counterparty = (details.get("counterparty") or {}).get("name")
                teller_cat = details.get("category")
                conn.execute(
                    """INSERT INTO transactions (id, account_id, date, description, merchant, amount,
                                                 status, teller_category, auto_category)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(id) DO UPDATE SET date=excluded.date, description=excluded.description,
                           amount=excluded.amount, status=excluded.status,
                           teller_category=excluded.teller_category, auto_category=excluded.auto_category,
                           merchant=excluded.merchant""",
                    (t["id"], acct["id"], t["date"], t.get("description", ""),
                     clean_merchant(t.get("description", ""), counterparty),
                     normalize_amount(t["amount"], acct.get("type")), t.get("status"),
                     teller_cat, auto_category(t.get("description", ""), teller_cat)),
                )
                count += 1
        conn.execute(
            "UPDATE enrollments SET status='ok', status_detail=NULL, last_synced_at=? WHERE id=?",
            (datetime.now(timezone.utc).isoformat(timespec="seconds"), enrollment_id),
        )
        conn.commit()
    except TellerError as exc:
        conn.rollback()
        if exc.enrollment_broken:
            conn.execute("UPDATE enrollments SET status='error', status_detail=? WHERE id=?",
                         ("Bank link needs to be reconnected (" + exc.code + ")", enrollment_id))
            conn.commit()
            log.warning("Enrollment %s disconnected: %s", enrollment_id, exc.code)
        raise
    log.info("Synced enrollment %s: %d transactions", enrollment_id, count)
    return count


def sync_all(conn: sqlite3.Connection, vault: TokenVault, client: TellerClient, history_days: int) -> dict:
    results = {}
    for (eid,) in conn.execute("SELECT id FROM enrollments").fetchall():
        try:
            results[eid] = sync_enrollment(conn, vault, client, eid, history_days)
        except TellerError as exc:
            results[eid] = f"error: {exc.code}"
    return results
