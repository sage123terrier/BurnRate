"""Phone notifications for new transactions.

On Android (Termux) this uses `termux-notification` from the Termux:API add-on, so notifications
look and behave like any other app's. Anywhere else (e.g. the laptop) it quietly does nothing.
"""
import logging
import shutil
import sqlite3
import subprocess
from datetime import date, timedelta

from .budget import EFFECTIVE, TX_JOIN

log = logging.getLogger("burnrate.notify")
APP_URL = "http://127.0.0.1:8000/#review"


def available() -> bool:
    return shutil.which("termux-notification") is not None


def _send(nid: str, title: str, content: str) -> bool:
    if not available():
        return False
    cmd = ["termux-notification", "--id", nid, "--group", "burnrate", "--title", title, "--content", content,
           "--priority", "high", "--icon", "account_balance_wallet",
           "--action", f"termux-open-url {APP_URL}", "--button1", "Categorize", "--button1-action", f"termux-open-url {APP_URL}"]
    try:
        subprocess.run(cmd, timeout=10, check=False, capture_output=True)
        return True
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("Notification failed: %s", exc)
        return False


def money(x: float) -> str:
    return ("−" if x < 0 else "") + f"${abs(x):,.2f}"


def pending_alerts(conn: sqlite3.Connection, mode: str) -> list[dict]:
    """New transactions not yet notified about, from the last 3 days, filtered by the user's setting."""
    since = (date.today() - timedelta(days=3)).isoformat()
    rows = conn.execute(
        f"SELECT t.id, t.merchant, t.amount, t.date, t.needs_review, {EFFECTIVE} AS cid, c.name AS cname FROM {TX_JOIN} "
        f"LEFT JOIN categories c ON c.id = {EFFECTIVE} WHERE t.notified = 0 AND t.manual = 0 AND t.date >= ? "
        "ORDER BY t.date, t.id", (since,)).fetchall()
    out = []
    for r in rows:
        unsure = r["cid"] is None or bool(r["needs_review"])
        if mode == "all" or (mode == "unsure" and unsure):
            out.append(dict(r) | {"unsure": unsure})
    return out


def run(conn: sqlite3.Connection, mode: str) -> int:
    """Send notifications for anything new, then mark everything new as handled. Returns how many were sent."""
    alerts = [] if mode == "off" else pending_alerts(conn, mode)
    sent = 0
    if len(alerts) > 3:
        unsure = sum(a["unsure"] for a in alerts)
        sent = int(_send("burnrate-batch", f"{len(alerts)} new transactions",
                         f"{unsure} need a category. Tap to review." if unsure else "Tap to see them."))
    else:
        for a in alerts:
            who = a["merchant"].title()
            if a["unsure"]:
                body = (f"Best guess: {a['cname']}. Tap to confirm or change." if a["cname"] else "Not sure where this goes. Tap to pick a category.")
                title = f"{who} · {money(-a['amount']) if a['amount'] < 0 else '+' + money(a['amount'])}"
            else:
                title, body = f"{who} · {money(-a['amount']) if a['amount'] < 0 else '+' + money(a['amount'])}", f"Filed under {a['cname']}."
            sent += int(_send(f"burnrate-{a['id'][-12:]}", title, body))
    conn.execute("UPDATE transactions SET notified = 1 WHERE notified = 0")
    conn.commit()
    return sent


def test() -> dict:
    if not available():
        return {"ok": False, "detail": "Notifications only work when BurnRate runs on your phone with the Termux:API app installed "
                                       "(F-Droid: Termux:API, then in Termux: pkg install termux-api)."}
    ok = _send("burnrate-test", "BurnRate notifications are on", "You'll hear from me when a new charge needs a category.")
    return {"ok": ok, "detail": "Sent. Check your notifications." if ok else "Couldn't send. Is Termux:API installed and allowed to post notifications?"}
