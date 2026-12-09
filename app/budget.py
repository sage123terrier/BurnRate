"""YNAB-style budget math and reports. Pure functions over a sqlite3 connection."""
import sqlite3
from collections import defaultdict
from datetime import date, timedelta

from .categorize import COFFEE

# The category a transaction counts toward: your pick > merchant rule > auto key
EFFECTIVE = "COALESCE(t.category_id, r.category_id, k.category_id)"
TX_JOIN = ("transactions t LEFT JOIN merchant_rules r ON r.merchant = t.merchant "
           "LEFT JOIN category_keys k ON k.key = t.auto_key")


def r2(x: float) -> float:
    return round(x + 0.0, 2)


def month_of(d: str) -> str:
    return d[:7]


def add_months(m: str, n: int) -> str:
    y, mo = int(m[:4]), int(m[5:7]) - 1 + n
    return f"{y + mo // 12:04d}-{mo % 12 + 1:02d}"


def months_between(a: str, b: str) -> int:
    return (int(b[:4]) - int(a[:4])) * 12 + int(b[5:7]) - int(a[5:7])


def this_month() -> str:
    return date.today().isoformat()[:7]


# ---------------------------------------------------------------- plan
def plan(conn: sqlite3.Connection, month: str) -> dict:
    cats = conn.execute("SELECT * FROM categories ORDER BY sort, id").fetchall()
    kind = {c["id"]: c["kind"] for c in cats}
    activity = defaultdict(float)  # (month, cat) -> sum
    income = 0.0
    first = month
    for row in conn.execute(f"SELECT substr(t.date,1,7) m, {EFFECTIVE} c, SUM(t.amount) s FROM {TX_JOIN} GROUP BY m, c"):
        k = kind.get(row["c"])
        if k == "income":
            income += row["s"] if row["m"] <= max(month, this_month()) else 0
        elif k == "budget":
            activity[(row["m"], row["c"])] += row["s"]
        first = min(first, row["m"])
    assigned = defaultdict(float)
    total_assigned = 0.0
    for row in conn.execute("SELECT month, category_id, amount FROM assignments"):
        assigned[(row["month"], row["category_id"])] = row["amount"]
        total_assigned += row["amount"]
        first = min(first, row["month"])

    budget_ids = [c["id"] for c in cats if c["kind"] == "budget"]
    carry = defaultdict(float)
    overspent_before = 0.0
    m = first
    while m <= month:
        for cid in budget_ids:
            avail = carry[cid] + assigned[(m, cid)] + activity[(m, cid)]
            if m == month:
                carry[("start", cid)] = carry[cid]
                carry[("avail", cid)] = avail
            elif avail < 0:
                overspent_before += avail
            carry[cid] = max(avail, 0.0)
        m = add_months(m, 1)

    groups_out = []
    for g in conn.execute("SELECT * FROM groups ORDER BY sort, id").fetchall():
        rows = []
        for c in (c for c in cats if c["group_id"] == g["id"]):
            cid = c["id"]
            a, act, avail, start = assigned[(month, cid)], activity[(month, cid)], carry[("avail", cid)], carry[("start", cid)]
            need, progress = _target(c, month, a, avail, start)
            status = "over" if avail < -0.004 else ("under" if need > 0.004 else ("funded" if avail > 0.004 or c["target_type"] else "zero"))
            rows.append({"id": cid, "name": c["name"], "hidden": bool(c["hidden"]), "assigned": r2(a), "activity": r2(act),
                         "available": r2(avail), "needed": r2(need), "progress": progress, "status": status,
                         "target": {"type": c["target_type"], "amount": c["target_amount"], "date": c["target_date"]} if c["target_type"] else None})
        groups_out.append({"id": g["id"], "name": g["name"], "hidden": bool(g["hidden"]), "categories": rows,
                           "assigned": r2(sum(x["assigned"] for x in rows)), "activity": r2(sum(x["activity"] for x in rows)),
                           "available": r2(sum(x["available"] for x in rows))})
    uncategorized = conn.execute(f"SELECT COUNT(*) FROM {TX_JOIN} WHERE {EFFECTIVE} IS NULL").fetchone()[0]
    return {"month": month, "ready_to_assign": r2(income - total_assigned + overspent_before),
            "groups": groups_out, "uncategorized": uncategorized}


def _target(c, month: str, assigned: float, available: float, start: float) -> tuple[float, float]:
    t, amt = c["target_type"], c["target_amount"] or 0
    if not t or amt <= 0:
        return 0.0, 0.0
    if t == "monthly":
        return max(0.0, amt - assigned), min(1.0, max(0.0, assigned / amt))
    if t == "by_date" and c["target_date"]:
        left = max(1, months_between(month, c["target_date"][:7]) + 1)
        return max(0.0, (amt - start) / left - assigned), min(1.0, max(0.0, available / amt))
    return max(0.0, amt - (start + assigned)), min(1.0, max(0.0, available / amt))


def set_assigned(conn: sqlite3.Connection, month: str, cid: int, amount: float) -> None:
    conn.execute("INSERT INTO assignments VALUES (?, ?, ?) ON CONFLICT(month, category_id) DO UPDATE SET amount = excluded.amount",
                 (month, cid, r2(amount)))


def get_assigned(conn: sqlite3.Connection, month: str, cid: int) -> float:
    row = conn.execute("SELECT amount FROM assignments WHERE month = ? AND category_id = ?", (month, cid)).fetchone()
    return row["amount"] if row else 0.0


def move(conn: sqlite3.Connection, month: str, from_id: int | None, to_id: int | None, amount: float) -> None:
    """Move money between categories; None means Ready to Assign."""
    if from_id:
        set_assigned(conn, month, from_id, get_assigned(conn, month, from_id) - amount)
    if to_id:
        set_assigned(conn, month, to_id, get_assigned(conn, month, to_id) + amount)
    conn.commit()


def auto_assign(conn: sqlite3.Connection, month: str) -> int:
    n = 0
    for g in plan(conn, month)["groups"]:
        for c in g["categories"]:
            if c["needed"] > 0 and not c["hidden"]:
                set_assigned(conn, month, c["id"], c["assigned"] + c["needed"])
                n += 1
    conn.commit()
    return n


def delete_category(conn: sqlite3.Connection, cid: int, move_to: int) -> None:
    """Merge a category into another: its transactions, rules, auto keys and money all follow."""
    conn.execute("UPDATE transactions SET category_id = ? WHERE category_id = ?", (move_to, cid))
    conn.execute("UPDATE merchant_rules SET category_id = ? WHERE category_id = ?", (move_to, cid))
    conn.execute("UPDATE category_keys SET category_id = ? WHERE category_id = ?", (move_to, cid))
    for row in conn.execute("SELECT month, amount FROM assignments WHERE category_id = ?", (cid,)).fetchall():
        set_assigned(conn, row["month"], move_to, get_assigned(conn, row["month"], move_to) + row["amount"])
    conn.execute("DELETE FROM assignments WHERE category_id = ?", (cid,))
    conn.execute("DELETE FROM categories WHERE id = ?", (cid,))
    conn.commit()


# ---------------------------------------------------------------- reports
def reports(conn: sqlite3.Connection, span: str = "year") -> dict:
    today = date.today()
    start = {"month": today.replace(day=1), "year": today.replace(month=1, day=1)}.get(span, date(2000, 1, 1))
    rows = conn.execute(
        f"SELECT t.date, t.amount, t.merchant, c.name cname, c.kind, {EFFECTIVE} cid FROM {TX_JOIN} "
        "LEFT JOIN categories c ON c.id = " + EFFECTIVE + " WHERE t.date >= ? ORDER BY t.date", (start.isoformat(),)).fetchall()
    spend_rows = [x for x in rows if x["kind"] in ("budget", None) and x["amount"] < 0]
    spent = -sum(x["amount"] for x in spend_rows)
    income = sum(x["amount"] for x in rows if x["kind"] == "income")

    by_cat = defaultdict(float)
    for x in spend_rows:
        by_cat[x["cname"] or "Uncategorized"] -= x["amount"]

    # last 12 months in/out (always 12, independent of span)
    first12 = add_months(this_month(), -11)
    inout = {add_months(first12, i): [0.0, 0.0] for i in range(12)}
    for x in conn.execute(f"SELECT substr(t.date,1,7) m, c.kind, SUM(CASE WHEN t.amount<0 THEN -t.amount ELSE 0 END) o, "
                          f"SUM(t.amount) s FROM {TX_JOIN} LEFT JOIN categories c ON c.id = {EFFECTIVE} "
                          "WHERE t.date >= ? GROUP BY m, c.kind", (first12 + "-01",)):
        if x["m"] in inout:
            if x["kind"] == "income":
                inout[x["m"]][0] += x["s"]
            elif x["kind"] != "transfer":
                inout[x["m"]][1] += x["o"]

    daily = defaultdict(float)
    for x in spend_rows:
        daily[x["date"]] -= x["amount"]
    days = max(1, (today - start).days + 1) if span != "all" else max(1, (today - date.fromisoformat(rows[0]["date"])).days + 1 if rows else 1)
    weekday = [0.0] * 7
    for d, v in daily.items():
        weekday[date.fromisoformat(d).weekday()] += v
    weeks = max(1, days / 7)
    weekday = [r2(v / weeks) for v in weekday]

    merchants = defaultdict(lambda: [0, 0.0])
    for x in spend_rows:
        merchants[x["merchant"]][0] += 1
        merchants[x["merchant"]][1] -= x["amount"]
    top = sorted(merchants.items(), key=lambda kv: -kv[1][1])[:6]

    # net worth: today's balances, walked back through monthly cash flow
    bal = conn.execute("SELECT COALESCE(SUM(CASE WHEN type IN ('credit','loan') THEN -balance ELSE balance END), 0) FROM accounts "
                       "WHERE balance IS NOT NULL").fetchone()[0]
    flows = dict(conn.execute("SELECT substr(date,1,7), SUM(amount) FROM transactions WHERE date >= ? GROUP BY 1", (first12 + "-01",)).fetchall())
    nw, running = [], bal
    for m in reversed(list(inout)):
        nw.append({"month": m, "value": r2(running)})
        running -= flows.get(m, 0.0)
    nw.reverse()

    # category trends: last 7 months for the top 5 categories
    top_cats = [k for k, _ in sorted(by_cat.items(), key=lambda kv: -kv[1])[:5]]
    first7 = add_months(this_month(), -6)
    tr = defaultdict(lambda: defaultdict(float))
    for x in conn.execute(f"SELECT substr(t.date,1,7) m, c.name n, -SUM(t.amount) s FROM {TX_JOIN} LEFT JOIN categories c ON c.id = {EFFECTIVE} "
                          "WHERE t.date >= ? AND t.amount < 0 AND (c.kind = 'budget') GROUP BY m, n", (first7 + "-01",)):
        tr[x["n"]][x["m"]] = x["s"]
    trends = [{"name": n, "values": [r2(tr[n][add_months(first7, i)]) for i in range(7)]} for n in top_cats if n in tr]

    # fun facts
    streak = best = 0
    d = start
    while d <= today:
        streak = 0 if daily.get(d.isoformat()) else streak + 1
        best = max(best, streak)
        d += timedelta(days=1)
    amounts = defaultdict(int)
    for x in spend_rows:
        amounts[-x["amount"]] += 1
    common = max(amounts.items(), key=lambda kv: (kv[1], kv[0]))[0] if amounts else 0
    biggest = min(spend_rows, key=lambda x: x["amount"]) if spend_rows else None
    coffee = [x for x in spend_rows if COFFEE.search(x["merchant"])]
    names = ["Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays", "Sundays"]

    return {
        "span": span, "spent": r2(spent), "income": r2(income), "kept": r2(income - spent), "net_worth": r2(bal),
        "by_category": [{"name": k, "total": r2(v)} for k, v in sorted(by_cat.items(), key=lambda kv: -kv[1])],
        "inout": [{"month": m, "in": r2(v[0]), "out": r2(v[1])} for m, v in inout.items()],
        "daily": {d: r2(v) for d, v in daily.items()}, "start": start.isoformat(),
        "weekday": weekday, "net_worth_series": nw, "trends": trends,
        "merchants": [{"name": k, "visits": v[0], "total": r2(v[1])} for k, v in top],
        "facts": {
            "avg_day": r2(spent / days), "best_streak": best, "current_streak": streak,
            "common_amount": r2(common), "common_count": amounts.get(common, 0),
            "biggest": {"amount": r2(-biggest["amount"]), "merchant": biggest["merchant"], "date": biggest["date"]} if biggest else None,
            "coffee_total": r2(-sum(x["amount"] for x in coffee)), "coffee_count": len(coffee),
            "priciest_day": names[weekday.index(max(weekday))] if any(weekday) else None,
        },
    }
