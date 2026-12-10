"""YNAB-style budget math and reports. Pure functions over a sqlite3 connection."""
import sqlite3
from collections import defaultdict
from datetime import date, timedelta

from .categorize import COFFEE

# The category a transaction counts toward: your pick > merchant rule > auto key
EFFECTIVE = "COALESCE(t.category_id, r.category_id, k.category_id)"
ON_BUDGET = "t.account_id NOT IN (SELECT id FROM accounts WHERE tracking = 1)"
TX_JOIN = ("(SELECT rowid AS rid, * FROM transactions WHERE is_split = 0) t LEFT JOIN merchant_rules r ON r.merchant = t.merchant "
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


def weekdays_in(month: str, weekday: int) -> int:
    """How many times a weekday (0 = Monday) falls in a month."""
    import calendar
    y, m = map(int, month.split("-"))
    return sum(1 for d in range(1, calendar.monthrange(y, m)[1] + 1) if calendar.weekday(y, m, d) == weekday % 7)


def this_month() -> str:
    return date.today().isoformat()[:7]


# ---------------------------------------------------------------- plan
def iou_category(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT id FROM categories WHERE kind = 'iou'").fetchone()
    if row:
        return row["id"]
    cid = conn.execute("INSERT INTO categories (name, kind) VALUES ('Owed to me', 'iou')").lastrowid
    conn.commit()
    return cid


def setting(conn: sqlite3.Connection, key: str, default=None):
    import json
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def budget_start(conn: sqlite3.Connection) -> str:
    """First month the budget counts. Set in Settings; otherwise the first month with any data."""
    s = setting(conn, "budget_start")
    if s:
        return s
    row = conn.execute("SELECT MIN(m) FROM (SELECT MIN(substr(date,1,7)) m FROM transactions "
                       "UNION ALL SELECT MIN(month) FROM assignments)").fetchone()
    return row[0] or this_month()


def opening_balances(conn: sqlite3.Connection, start: str) -> dict[str, tuple[str, float]]:
    """Each on-budget account's balance just before `start`: today's balance minus everything since.
    Returns account id -> (type, signed amount; negative means owed)."""
    out = {}
    for a in conn.execute(
            "SELECT a.id, a.type, CASE WHEN a.balance IS NULL THEN (SELECT COALESCE(SUM(amount), 0) FROM transactions "
            "WHERE account_id = a.id AND is_split = 0) WHEN a.type IN ('credit', 'loan') THEN -a.balance ELSE a.balance END AS bal, "
            "(SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE account_id = a.id AND is_split = 0 AND date >= ?) AS since "
            "FROM accounts a WHERE a.tracking = 0", (start + "-01",)):
        amt = r2(a["bal"] - a["since"])
        if abs(amt) >= 0.005:
            out[a["id"]] = (a["type"], amt)
    return out


def _ledger(conn: sqlite3.Connection, start: str = "0000-00"):
    """Per month and category: cash/credit outflows and inflows, card payments, income."""
    cash_out, cash_in = defaultdict(float), defaultdict(float)
    card_out, card_in = defaultdict(float), defaultdict(float)   # (m, cid, card) -> amount
    payments, income = defaultdict(float), defaultdict(float)    # (m, card) / m
    months = set()
    for r in conn.execute(
            f"SELECT substr(t.date,1,7) m, {EFFECTIVE} c, cat.kind kind, a.type atype, t.account_id acc, "
            "SUM(CASE WHEN t.amount < 0 THEN t.amount ELSE 0 END) o, SUM(CASE WHEN t.amount > 0 THEN t.amount ELSE 0 END) i "
            f"FROM {TX_JOIN} JOIN accounts a ON a.id = t.account_id LEFT JOIN categories cat ON cat.id = {EFFECTIVE} "
            "WHERE a.tracking = 0 AND t.date >= ? GROUP BY m, c, kind, atype, acc", (start + "-01",)):
        m, c, credit = r["m"], r["c"], r["atype"] == "credit"
        months.add(m)
        if r["kind"] == "income":
            income[m] += r["o"] + r["i"]
        elif r["kind"] == "iou":
            # money lent to friends leaves Ready to Assign; paying it back returns it.
            # on a card, the lent part is set aside for the card payment like covered spending
            income[m] += r["o"] + r["i"]
            if credit:
                payments[(m, r["acc"])] += r["o"] + r["i"]
        elif r["kind"] == "transfer":
            if credit:
                payments[(m, r["acc"])] += r["i"]
        elif r["kind"] == "budget":
            if credit:
                card_out[(m, c, r["acc"])] += r["o"]
                card_in[(m, c, r["acc"])] += r["i"]
            else:
                cash_out[(m, c)] += r["o"]
                cash_in[(m, c)] += r["i"]
    return cash_out, cash_in, card_out, card_in, payments, income, months


def compute(conn: sqlite3.Connection, through: str) -> dict:
    """Walk every month up to `through`, YNAB-style. Returns per-month, per-category numbers."""
    cats = conn.execute("SELECT * FROM categories ORDER BY sort, id").fetchall()
    budget_ids = [c["id"] for c in cats if c["kind"] == "budget"]
    card_cat = {c["account_id"]: c["id"] for c in cats if c["kind"] == "ccpay"}
    start = budget_start(conn)
    cash_out, cash_in, card_out, card_in, payments, income, months = _ledger(conn, start)
    assigned = defaultdict(float)
    for r in conn.execute("SELECT month, category_id, amount FROM assignments WHERE month >= ?", (start,)):
        assigned[(r["month"], r["category_id"])] = r["amount"]
        months.add(r["month"])
    # money you already had when the budget starts: cash lands in Ready to Assign; card debt is set
    # aside in the card's payment category (out of Ready to Assign) so paying it off nets to zero
    opening_cash = 0.0
    opening_card = defaultdict(float)
    for acc, (atype, amt) in opening_balances(conn, start).items():
        if atype == "credit" and acc in card_cat and amt < 0:
            opening_card[card_cat[acc]] += -amt
        opening_cash += amt
    if opening_cash or opening_card:
        income[start] += opening_cash
    cards_by_cat = defaultdict(set)
    for (m, c, acc) in list(card_out) + list(card_in):
        cards_by_cat[c].add(acc)
    first = max(start, min(months | {through})) if through >= start else through
    out = {"cells": {}, "cash_over": defaultdict(float), "income": income, "assigned": assigned, "start": start,
           "opening": r2(opening_cash), "opening_card": r2(sum(opening_card.values()))}
    carry = defaultdict(float)
    for cid, amt in opening_card.items():
        carry[cid] += amt
    m = first
    while m <= through:
        cc_act = defaultdict(float)
        for cid in budget_ids:
            a = assigned[(m, cid)]
            cards = cards_by_cat.get(cid, ())
            c_out = {acc: -card_out[(m, cid, acc)] for acc in cards}
            c_in = {acc: card_in[(m, cid, acc)] for acc in cards}
            credit_spend, credit_ref = sum(c_out.values()), sum(c_in.values())
            after_cash = carry[cid] + a + cash_in[(m, cid)] + cash_out[(m, cid)] + credit_ref
            covered = min(max(after_cash, 0.0), credit_spend)
            for acc in cards:  # covered credit spending moves to the card's payment category
                if credit_spend:
                    cc_act[acc] += covered * c_out[acc] / credit_spend
                cc_act[acc] -= c_in[acc]
            avail = after_cash - credit_spend
            cash_over = max(0.0, -after_cash)
            if cash_over:
                out["cash_over"][m] += cash_over
            out["cells"][(m, cid)] = {"assigned": a, "activity": cash_in[(m, cid)] + cash_out[(m, cid)] + credit_ref - credit_spend,
                                      "available": avail, "start": carry[cid], "cash_over": cash_over,
                                      "credit_over": max(0.0, credit_spend - covered) if avail < 0 else 0.0}
            carry[cid] = max(avail, 0.0)
        for acc, cid in card_cat.items():
            a = assigned[(m, cid)]
            act = cc_act[acc] - payments[(m, acc)]
            avail = carry[cid] + a + act
            if avail < 0:
                out["cash_over"][m] += -avail
            out["cells"][(m, cid)] = {"assigned": a, "activity": act, "available": avail, "start": carry[cid],
                                      "cash_over": max(0.0, -avail), "credit_over": 0.0}
            carry[cid] = max(avail, 0.0)
        m = add_months(m, 1)
    return out


def plan(conn: sqlite3.Connection, month: str) -> dict:
    cats = conn.execute("SELECT * FROM categories ORDER BY sort, id").fetchall()
    data = compute(conn, month)
    cells, assigned = data["cells"], data["assigned"]
    now = max(month, this_month())
    income_total = sum(v for m, v in data["income"].items() if m <= now)
    assigned_total = sum(assigned.values())
    over_before = sum(v for m, v in data["cash_over"].items() if m < month)
    rta = income_total - assigned_total - over_before
    prev = add_months(month, -1)
    last3 = [add_months(month, -i) for i in (1, 2, 3)]

    def spent(m, cid):
        cell = cells.get((m, cid))
        return max(0.0, -cell["activity"]) if cell else 0.0

    from .schedule import due_by_category
    due = due_by_category(conn, month)
    reserve_total = release_total = 0.0
    groups_out = []
    auto_totals = defaultdict(float)
    for g in conn.execute("SELECT * FROM groups ORDER BY sort, id").fetchall():
        rows = []
        for c in (c for c in cats if c["group_id"] == g["id"]):
            cid = c["id"]
            cell = cells.get((month, cid), {"assigned": 0.0, "activity": 0.0, "available": 0.0, "start": 0.0, "cash_over": 0.0, "credit_over": 0.0})
            snoozed = c["snoozed"] == month
            need, progress = _target(c, month, cell["assigned"], cell["available"], cell["start"])
            if snoozed:
                need = 0.0
            av = cell["available"]
            if av < -0.004:
                status = "over" if cell["cash_over"] > 0.004 else "credit"
            elif need > 0.004:
                status = "under"
            elif av > 0.004 or c["target_type"]:
                status = "funded"
            else:
                status = "zero"
            amt = c["target_amount"] or 0
            overfunded = c["target_type"] not in (None, "weekly") and amt > 0 and (cell["assigned"] if c["target_type"] == "monthly" else av) > amt + 0.004
            auto = {"underfunded": cell["assigned"] + need, "assigned_last": assigned[(prev, cid)], "spent_last": spent(prev, cid),
                    "avg_assigned": sum(assigned[(m, cid)] for m in last3) / 3, "avg_spent": sum(spent(m, cid) for m in last3) / 3,
                    "reset_available": cell["assigned"] - max(av, 0.0), "reset_assigned": 0.0}
            if c["reserve"]:
                auto = {k: cell["assigned"] for k in auto}
                reserve_total += max(av, 0.0)
                release_total += reserve_release_amount(c, None)
            elif c["kind"] == "budget" and not c["hidden"]:
                auto_totals["underfunded"] += need
                for k in ("assigned_last", "spent_last", "avg_assigned", "avg_spent"):
                    auto_totals[k] += auto[k]
                auto_totals["reset_available"] += max(av, 0.0)
                auto_totals["reset_assigned"] += cell["assigned"]
            rows.append({"id": cid, "name": c["name"], "kind": c["kind"], "hidden": bool(c["hidden"]),
                         "assigned": r2(cell["assigned"]), "activity": r2(cell["activity"]), "available": r2(av),
                         "needed": r2(need), "progress": progress, "status": status, "overfunded": overfunded,
                         "snoozed": snoozed, "note": c["note"] or "",
                         "reserve": bool(c["reserve"]), "release_amount": c["release_amount"], "release_mode": c["release_mode"],
                         "upcoming": r2(due.get(cid, 0.0)), "upcoming_short": r2(max(0.0, due.get(cid, 0.0) - max(av, 0.0))), "account_id": c["account_id"],
                         "target": {"type": c["target_type"], "amount": c["target_amount"], "date": c["target_date"]} if c["target_type"] else None,
                         "auto": {k: r2(v) for k, v in auto.items()}})
        if not rows and g["system"]:
            continue
        groups_out.append({"id": g["id"], "name": g["name"], "hidden": bool(g["hidden"]), "collapsed": bool(g["collapsed"]),
                           "system": bool(g["system"]), "categories": rows,
                           "assigned": r2(sum(x["assigned"] for x in rows)), "activity": r2(sum(x["activity"] for x in rows)),
                           "available": r2(sum(x["available"] for x in rows))})
    starting = data["opening"] if month == data["start"] else 0.0
    income_this = data["income"].get(month, 0.0) - starting
    assigned_this = sum(v for (m, _), v in assigned.items() if m == month)
    assigned_future = sum(v for (m, _), v in assigned.items() if m > month)
    over_last = data["cash_over"].get(prev, 0.0)
    note = conn.execute("SELECT note FROM month_notes WHERE month = ?", (month,)).fetchone()
    uncategorized = conn.execute(f"SELECT COUNT(*) FROM {TX_JOIN} WHERE {ON_BUDGET} AND ({EFFECTIVE} IS NULL OR "
                                 "(t.needs_review = 1 AND t.category_id IS NULL AND r.category_id IS NULL))").fetchone()[0]
    return {"month": month, "ready_to_assign": r2(rta), "groups": groups_out, "uncategorized": uncategorized,
            "age_of_money": age_of_money(conn), "start": data["start"],
            "friends_owe": r2(conn.execute("SELECT COALESCE(SUM(amount), 0) FROM ious WHERE settled_at IS NULL").fetchone()[0]),
            "opening": data["opening"], "opening_card": data["opening_card"],
            "runway": _runway(month, reserve_total, release_total, auto_totals["avg_spent"]) if reserve_total or release_total else None,
            "summary": {"left_over": r2(rta - income_this - starting + assigned_this + assigned_future + over_last), "income": r2(income_this),
                        "starting": r2(starting),
                        "assigned": r2(assigned_this), "assigned_future": r2(assigned_future), "overspent_last": r2(over_last)},
            "auto_totals": {k: r2(v) for k, v in auto_totals.items()}, "note": note["note"] if note else "",
            "can_undo": bool(conn.execute("SELECT 1 FROM moves WHERE undone = 0 LIMIT 1").fetchone()),
            "can_redo": bool(conn.execute("SELECT 1 FROM moves WHERE undone = 1 LIMIT 1").fetchone())}


def age_of_money(conn: sqlite3.Connection, last: int = 10) -> int | None:
    """YNAB-style: how many days old the dollars in your last few outflows were (first in, first out)."""
    start = budget_start(conn)
    rows = conn.execute(
        f"SELECT t.date, t.amount, c.kind FROM {TX_JOIN} JOIN accounts a ON a.id = t.account_id "
        f"LEFT JOIN categories c ON c.id = {EFFECTIVE} WHERE a.tracking = 0 AND COALESCE(c.kind, 'budget') != 'transfer' "
        "AND COALESCE(t.status, 'posted') != 'pending' AND t.date >= ? ORDER BY t.date, t.amount DESC", (start + "-01",)).fetchall()
    inflows: list[list] = []  # [date, remaining]
    opening = sum(amt for _, amt in opening_balances(conn, start).values())
    if opening > 0:
        inflows.append([date.fromisoformat(start + "-01"), opening])
    ages: list[tuple[float, float]] = []  # (age in days, amount)
    i = 0
    for r in rows:
        if r["kind"] == "income" and r["amount"] > 0:
            inflows.append([date.fromisoformat(r["date"]), r["amount"]])
        elif r["amount"] < 0 and r["kind"] != "income":
            need, spent_on, weighted = -r["amount"], date.fromisoformat(r["date"]), 0.0
            out_amt = need
            while need > 0.004 and i < len(inflows):
                take = min(need, inflows[i][1])
                weighted += take * (spent_on - inflows[i][0]).days
                inflows[i][1] -= take
                need -= take
                if inflows[i][1] <= 0.004:
                    i += 1
            if out_amt - need > 0.004:
                ages.append((weighted / (out_amt - need), out_amt - need))
    if not ages:
        return None
    recent = ages[-last:]
    return round(sum(a * w for a, w in recent) / sum(w for _, w in recent))


def _runway(month: str, balance: float, release: float, avg_spent: float) -> dict:
    """How long the piggy bank lasts: by the monthly release if set, else by average spending."""
    burn = release or avg_spent
    months = balance / burn if burn > 0.004 else None
    return {"balance": r2(balance), "release": r2(release), "avg_spent": r2(avg_spent), "burn": r2(burn),
            "months": round(months, 1) if months is not None else None,
            "until": add_months(month, int(months)) if months is not None else None}


def reserve_release_amount(c, avg_spent: float | None) -> float:
    """What a piggy bank releases each month: a fixed amount, or average spending when that is known."""
    if c["release_mode"] == "avg_spent" and avg_spent is not None:
        return max(0.0, avg_spent)
    return max(0.0, c["release_amount"] or 0.0)


def release_reserves(conn: sqlite3.Connection, month: str | None = None) -> float:
    """Once a month, move each piggy bank's release into Ready to Assign (undoable, and you can change it after)."""
    month = month or this_month()
    if month < budget_start(conn):
        return 0.0
    cats = conn.execute("SELECT * FROM categories WHERE reserve = 1").fetchall()
    todo = [c for c in cats if not conn.execute("SELECT 1 FROM reserve_releases WHERE month = ? AND category_id = ?",
                                                (month, c["id"])).fetchone()]
    if not todo:
        return 0.0
    p = plan(conn, month)
    avg = p["auto_totals"].get("avg_spent", 0.0)
    avail = {c["id"]: c["available"] for g in p["groups"] for c in g["categories"]}
    total, changes = 0.0, []
    for c in todo:
        amt = r2(min(reserve_release_amount(c, avg), max(0.0, avail.get(c["id"], 0.0))))
        conn.execute("INSERT INTO reserve_releases VALUES (?, ?, ?)", (month, c["id"], amt))
        if amt > 0:
            changes.append((month, c["id"], get_assigned(conn, month, c["id"]) - amt))
            total += amt
    if changes:
        apply_changes(conn, "Piggy bank release", changes)
    conn.commit()
    return total


def _target(c, month: str, assigned: float, available: float, start: float) -> tuple[float, float]:
    t, amt = c["target_type"], c["target_amount"] or 0
    if not t or amt <= 0:
        return 0.0, 0.0
    if t == "monthly":
        return max(0.0, amt - assigned), min(1.0, max(0.0, assigned / amt))
    if t == "weekly":
        need = amt * weekdays_in(month, int(c["target_date"] or 0))
        return max(0.0, need - assigned), min(1.0, max(0.0, assigned / need)) if need else 0.0
    if t == "yearly" and c["target_date"]:
        due_m = c["target_date"][5:7]
        due = f"{month[:4]}-{due_m}" if month[5:7] <= due_m else f"{int(month[:4]) + 1}-{due_m}"
        left = months_between(month, due) + 1
        return max(0.0, (amt - start) / left - assigned), min(1.0, max(0.0, available / amt))
    if t == "by_date" and c["target_date"]:
        left = max(1, months_between(month, c["target_date"][:7]) + 1)
        return max(0.0, (amt - start) / left - assigned), min(1.0, max(0.0, available / amt))
    return max(0.0, amt - (start + assigned)), min(1.0, max(0.0, available / amt))


# ---------------------------------------------------------------- assigning, with undo history
def get_assigned(conn: sqlite3.Connection, month: str, cid: int) -> float:
    row = conn.execute("SELECT amount FROM assignments WHERE month = ? AND category_id = ?", (month, cid)).fetchone()
    return row["amount"] if row else 0.0


def _write(conn, month, cid, amount):
    conn.execute("INSERT INTO assignments VALUES (?, ?, ?) ON CONFLICT(month, category_id) DO UPDATE SET amount = excluded.amount",
                 (month, cid, r2(amount)))


def apply_changes(conn: sqlite3.Connection, label: str, changes: list[tuple[str, int, float]]) -> int:
    """Set several assigned amounts as one undoable step. changes: (month, category_id, new_amount)."""
    real = [(m, c, r2(v), get_assigned(conn, m, c)) for m, c, v in changes]
    real = [x for x in real if abs(x[2] - x[3]) > 0.004]
    if not real:
        return 0
    conn.execute("DELETE FROM moves WHERE undone = 1")  # a new action clears the redo stack
    batch = conn.execute("SELECT COALESCE(MAX(batch), 0) + 1 FROM moves").fetchone()[0]
    for m, c, new, old in real:
        _write(conn, m, c, new)
        conn.execute("INSERT INTO moves (batch, label, month, category_id, before, after) VALUES (?, ?, ?, ?, ?, ?)",
                     (batch, label, m, c, old, new))
    conn.execute("DELETE FROM moves WHERE batch <= ?", (batch - 200,))  # keep the last 200 steps
    conn.commit()
    return len(real)


def set_assigned(conn: sqlite3.Connection, month: str, cid: int, amount: float, label: str = "Assigned") -> None:
    apply_changes(conn, label, [(month, cid, amount)])


def move(conn: sqlite3.Connection, month: str, from_id: int | None, to_id: int | None, amount: float) -> None:
    """Move money between categories; None means Ready to Assign."""
    changes = []
    if from_id:
        changes.append((month, from_id, get_assigned(conn, month, from_id) - amount))
    if to_id:
        changes.append((month, to_id, get_assigned(conn, month, to_id) + amount))
    apply_changes(conn, "Moved money", changes)


AUTO_LABELS = {"underfunded": "Auto-assign: underfunded", "assigned_last": "Auto-assign: assigned last month",
               "spent_last": "Auto-assign: spent last month", "avg_assigned": "Auto-assign: average assigned",
               "avg_spent": "Auto-assign: average spent", "reset_available": "Reset available amounts",
               "reset_assigned": "Reset assigned amounts"}


def auto_assign(conn: sqlite3.Connection, month: str, mode: str = "underfunded", ids: list[int] | None = None) -> int:
    if mode not in AUTO_LABELS:
        raise ValueError("Unknown auto-assign option")
    changes = []
    for g in plan(conn, month)["groups"]:
        for c in g["categories"]:
            if c["kind"] != "budget" or c["hidden"] or c["reserve"] or (ids and c["id"] not in ids):
                continue
            changes.append((month, c["id"], c["auto"][mode]))
    return apply_changes(conn, AUTO_LABELS[mode], changes)


def _step(conn, undo: bool) -> bool:
    if undo:
        row = conn.execute("SELECT MAX(batch) b FROM moves WHERE undone = 0").fetchone()
    else:
        row = conn.execute("SELECT MIN(batch) b FROM moves WHERE undone = 1").fetchone()
    if row["b"] is None:
        return False
    rows = conn.execute("SELECT * FROM moves WHERE batch = ? ORDER BY id" + (" DESC" if undo else ""), (row["b"],)).fetchall()
    for r in rows:
        _write(conn, r["month"], r["category_id"], r["before"] if undo else r["after"])
    conn.execute("UPDATE moves SET undone = ? WHERE batch = ?", (1 if undo else 0, row["b"]))
    conn.commit()
    return True


def undo(conn): return _step(conn, True)
def redo(conn): return _step(conn, False)


def recent_moves(conn: sqlite3.Connection, limit: int = 20) -> list[dict]:
    rows = conn.execute(
        "SELECT batch, MIN(at) at, label, MIN(month) month, COUNT(*) n, SUM(after - before) delta, MAX(undone) undone, "
        "GROUP_CONCAT(c.name, ', ') names FROM moves LEFT JOIN categories c ON c.id = moves.category_id "
        "GROUP BY batch ORDER BY batch DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) | {"delta": r2(r["delta"])} for r in rows]


def delete_category(conn: sqlite3.Connection, cid: int, move_to: int) -> None:
    """Merge a category into another: its transactions, rules, auto keys and money all follow."""
    conn.execute("UPDATE transactions SET category_id = ? WHERE category_id = ?", (move_to, cid))
    conn.execute("UPDATE merchant_rules SET category_id = ? WHERE category_id = ?", (move_to, cid))
    conn.execute("UPDATE category_keys SET category_id = ? WHERE category_id = ?", (move_to, cid))
    conn.execute("UPDATE scheduled SET category_id = ? WHERE category_id = ?", (move_to, cid))
    for row in conn.execute("SELECT month, amount FROM assignments WHERE category_id = ?", (cid,)).fetchall():
        _write(conn, row["month"], move_to, get_assigned(conn, row["month"], move_to) + row["amount"])
    conn.execute("DELETE FROM assignments WHERE category_id = ?", (cid,))
    conn.execute("DELETE FROM moves WHERE category_id = ?", (cid,))
    conn.execute("DELETE FROM categories WHERE id = ?", (cid,))
    conn.commit()


# ---------------------------------------------------------------- reports
def reports(conn: sqlite3.Connection, span: str = "year") -> dict:
    today = date.today()
    start = {"month": today.replace(day=1), "year": today.replace(month=1, day=1)}.get(span, date(2000, 1, 1))
    rows = conn.execute(
        f"SELECT t.date, t.amount, t.merchant, c.name cname, c.kind, {EFFECTIVE} cid FROM {TX_JOIN} "
        "LEFT JOIN categories c ON c.id = " + EFFECTIVE + f" WHERE t.date >= ? AND {ON_BUDGET} ORDER BY t.date", (start.isoformat(),)).fetchall()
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
                          f"WHERE t.date >= ? AND {ON_BUDGET} GROUP BY m, c.kind", (first12 + "-01",)):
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
    bal = conn.execute("SELECT COALESCE(SUM(CASE WHEN a.balance IS NULL THEN (SELECT COALESCE(SUM(amount), 0) FROM transactions "
                       "WHERE account_id = a.id AND is_split = 0) WHEN a.type IN ('credit','loan') THEN -a.balance ELSE a.balance END), 0) "
                       "FROM accounts a").fetchone()[0]
    flows = dict(conn.execute("SELECT substr(date,1,7), SUM(amount) FROM transactions WHERE date >= ? AND is_split = 0 GROUP BY 1", (first12 + "-01",)).fetchall())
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
                          f"WHERE t.date >= ? AND t.amount < 0 AND (c.kind = 'budget') AND {ON_BUDGET} GROUP BY m, n", (first7 + "-01",)):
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
