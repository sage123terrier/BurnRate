"""Scheduled (recurring) transactions: forecasts of bills and paychecks that bank sync has not brought in yet."""
import calendar
import sqlite3
from datetime import date, timedelta

FREQUENCIES = ("once", "weekly", "biweekly", "monthly", "yearly")


def _step(d: date, freq: str, anchor_day: int) -> date | None:
    if freq == "once":
        return None
    if freq == "weekly":
        return d + timedelta(days=7)
    if freq == "biweekly":
        return d + timedelta(days=14)
    months = 1 if freq == "monthly" else 12
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(anchor_day, calendar.monthrange(y, m)[1]))


def occurrences(next_date: str, freq: str, start: date, end: date) -> list[date]:
    """Dates of a schedule that fall in [start, end]."""
    d = date.fromisoformat(next_date)
    anchor, out = d.day, []
    for _ in range(1000):
        if d > end:
            break
        if d >= start:
            out.append(d)
        d = _step(d, freq, anchor)
        if d is None:
            break
    return out


def upcoming(conn: sqlite3.Connection, start: date, end: date) -> list[dict]:
    rows = conn.execute("SELECT s.*, c.name AS category FROM scheduled s LEFT JOIN categories c ON c.id = s.category_id").fetchall()
    out = []
    for r in rows:
        for d in occurrences(r["next_date"], r["frequency"], start, end):
            out.append({"id": r["id"], "date": d.isoformat(), "payee": r["payee"], "amount": r["amount"],
                        "category_id": r["category_id"], "category": r["category"], "frequency": r["frequency"], "memo": r["memo"]})
    return sorted(out, key=lambda x: (x["date"], x["payee"]))


def due_by_category(conn: sqlite3.Connection, month: str) -> dict[int, float]:
    """Money still going out this month per category, counting from today for the current month."""
    y, m = map(int, month.split("-"))
    start = max(date(y, m, 1), date.today())
    end = date(y, m, calendar.monthrange(y, m)[1])
    due: dict[int, float] = {}
    if start > end:
        return due
    for u in upcoming(conn, start, end):
        if u["category_id"] and u["amount"] < 0:
            due[u["category_id"]] = due.get(u["category_id"], 0.0) - u["amount"]
    return due


def roll_forward(conn: sqlite3.Connection) -> None:
    """Move each schedule's next date past today; drop one-time schedules that have passed."""
    today = date.today()
    for r in conn.execute("SELECT id, next_date, frequency FROM scheduled WHERE next_date < ?", (today.isoformat(),)).fetchall():
        d = date.fromisoformat(r["next_date"])
        anchor = d.day
        while d < today:
            d = _step(d, r["frequency"], anchor)
            if d is None:
                break
        if d is None:
            conn.execute("DELETE FROM scheduled WHERE id = ?", (r["id"],))
        else:
            conn.execute("UPDATE scheduled SET next_date = ? WHERE id = ?", (d.isoformat(), r["id"]))
    conn.commit()
