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


def _send(nid: str, title: str, content: str, url: str = APP_URL, button: str | None = "Categorize") -> bool:
    if not available():
        return False
    cmd = ["termux-notification", "--id", nid, "--group", "burnrate", "--title", title, "--content", content,
           "--priority", "high", "--icon", "account_balance_wallet", "--action", f"termux-open-url {url}"]
    if button:
        cmd += ["--button1", button, "--button1-action", f"termux-open-url {url}"]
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


def digest(conn: sqlite3.Connection, today: date | None = None) -> dict:
    """The Sunday summary: last 7 days of spending, what's left to assign, piggy bank runway, IOUs."""
    from . import budget
    today = today or date.today()
    start, prev_start = today - timedelta(days=6), today - timedelta(days=13)
    q = (f"SELECT c.name, -SUM(t.amount) s FROM {TX_JOIN} LEFT JOIN categories c ON c.id = {EFFECTIVE} "
         f"WHERE t.amount < 0 AND t.date BETWEEN ? AND ? AND COALESCE(c.kind, 'budget') = 'budget' AND {budget.ON_BUDGET} "
         "GROUP BY c.name ORDER BY s DESC")
    week = conn.execute(q, (start.isoformat(), today.isoformat())).fetchall()
    last = conn.execute(q, (prev_start.isoformat(), (start - timedelta(days=1)).isoformat())).fetchall()
    spent, spent_last = sum(r["s"] for r in week), sum(r["s"] for r in last)
    p = budget.plan(conn, budget.this_month())
    over = [c["name"] for g in p["groups"] for c in g["categories"] if c["status"] == "over"]
    lines = [f"Spent {money(spent)} this week" + (f" ({'up' if spent > spent_last else 'down'} {money(abs(spent - spent_last))} from last week)" if spent_last else "") + "."]
    if week:
        top = week[0]
        lines.append(f"Most went to {top['name'] or 'uncategorized'}: {money(top['s'])}.")
    lines.append(f"Ready to Assign: {money(p['ready_to_assign'])}." if p["ready_to_assign"] >= 0 else
                 f"You've assigned {money(-p['ready_to_assign'])} more than you have.")
    if over:
        lines.append("Overspent: " + ", ".join(over[:3]) + (f" and {len(over) - 3} more" if len(over) > 3 else "") + ".")
    r = p.get("runway")
    if r and r.get("months") is not None:
        lines.append(f"Piggy bank: {money(r['balance'])}, lasts {r['months']} months.")
    if p.get("friends_owe"):
        lines.append(f"Friends owe you {money(p['friends_owe'])}.")
    if p.get("uncategorized"):
        lines.append(f"{p['uncategorized']} to review.")
    return {"title": f"Your week: {money(spent)} spent", "body": " ".join(lines), "spent": round(spent, 2),
            "spent_last_week": round(spent_last, 2), "top": [{"name": r["name"], "total": round(r["s"], 2)} for r in week[:5]]}


def send_digest(conn: sqlite3.Connection) -> bool:
    d = digest(conn)
    return _send("burnrate-digest", d["title"], d["body"], url=APP_URL.replace("#review", "#plan"), button=None)


def digest_due(conn: sqlite3.Connection, enabled: bool, now=None) -> bool:
    """Sunday from 6 pm, once per week."""
    from datetime import datetime
    now = now or datetime.now()
    if not enabled or now.weekday() != 6 or now.hour < 18:
        return False
    row = conn.execute("SELECT value FROM settings WHERE key = 'digest_last'").fetchone()
    return not row or row["value"].strip('"') != now.date().isoformat()


def test() -> dict:
    if not available():
        return {"ok": False, "detail": "Notifications only work when BurnRate runs on your phone with the Termux:API app installed "
                                       "(F-Droid: Termux:API, then in Termux: pkg install termux-api)."}
    ok = _send("burnrate-test", "BurnRate notifications are on", "You'll hear from me when a new charge needs a category.")
    return {"ok": ok, "detail": "Sent. Check your notifications." if ok else "Couldn't send. Is Termux:API installed and allowed to post notifications?"}
