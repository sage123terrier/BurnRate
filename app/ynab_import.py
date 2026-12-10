"""Import from a YNAB export: copy YNAB's categories onto the matching BurnRate transactions, and bring in
what you assigned each month.

In YNAB: Budget menu > Export budget. That gives a zip with two CSV files:
  "... Register.csv": every transaction (Account, Date, Payee, Category Group, Category, Memo, Outflow, Inflow)
  "... Plan.csv" (older exports: "Budget.csv"): per month and category, Assigned / Activity / Available

Transactions are matched on amount and date (within a few days); each BurnRate transaction is used once.
YNAB split transactions ("Split (1/3)" memos) are matched on their total and split the same way here.
"""
import csv
import io
import re
import sqlite3
from collections import defaultdict
from datetime import date, datetime, timedelta

from . import budget

MONEY = re.compile(r"[^0-9.\-]")


def _money(v: str | None) -> float:
    v = (v or "").strip()
    if not v:
        return 0.0
    neg = v.startswith("-") or v.startswith("(") or "−" in v
    n = float(MONEY.sub("", v.replace("−", "")) or 0)
    return -abs(n) if neg else n


def _date(v: str) -> date:
    v = v.strip()
    for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%m/%d/%y", "%d.%m.%Y"):
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            pass
    raise ValueError(f"Unrecognized date: {v}")


def _month(v: str) -> str:
    v = v.strip()
    for fmt in ("%b %Y", "%B %Y", "%Y-%m", "%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(v, fmt).strftime("%Y-%m")
        except ValueError:
            pass
    raise ValueError(f"Unrecognized month: {v}")


def _rows(text: str) -> list[dict]:
    text = text.lstrip("﻿")
    return [{(k or "").strip().strip('"'): (v or "").strip() for k, v in r.items()} for r in csv.DictReader(io.StringIO(text))]


def _cat_names(r: dict) -> tuple[str, str]:
    group, cat = r.get("Category Group", ""), r.get("Category", "")
    if not cat and r.get("Category Group/Category"):
        group, _, cat = r["Category Group/Category"].partition(": ")
    return group.strip(), cat.strip()


def parse_register(text: str) -> list[dict]:
    """YNAB register rows, with split rows folded into one transaction that has parts."""
    out, splits = [], defaultdict(list)
    for r in _rows(text):
        if not r.get("Date"):
            continue
        group, cat = _cat_names(r)
        amount = round(_money(r.get("Inflow")) - _money(r.get("Outflow")), 2)
        row = {"account": r.get("Account", ""), "date": _date(r["Date"]), "payee": r.get("Payee", ""), "group": group,
               "category": cat, "memo": r.get("Memo", ""), "amount": amount}
        m = re.match(r"Split \((\d+)/(\d+)\)\s*(.*)", row["memo"])
        if m:
            row["memo"] = m.group(3)
            splits[(row["account"], row["date"], row["payee"], m.group(2))].append(row)
        else:
            out.append(row | {"parts": None})
    for (_, d, payee, _), parts in splits.items():
        out.append({"account": parts[0]["account"], "date": d, "payee": payee, "group": "", "category": "",
                    "memo": "", "amount": round(sum(p["amount"] for p in parts), 2), "parts": parts})
    return sorted(out, key=lambda x: x["date"])


def _kind_for(group: str, cat: str, payee: str) -> str:
    g, c = group.lower(), cat.lower()
    if payee.lower().startswith("transfer :") or "credit card payments" in g:
        return "transfer"
    if "ready to assign" in c or "to be budgeted" in c or c.startswith("inflow") or g.startswith("inflow"):
        return "income"
    if not cat or c == "uncategorized":
        return "none"
    return "budget"


class Mapper:
    """YNAB category name -> BurnRate category id, creating missing ones (only when applying)."""

    def __init__(self, conn: sqlite3.Connection, create: bool):
        self.conn, self.create = conn, create
        self.by_name = {r["name"].lower(): r["id"] for r in conn.execute("SELECT id, name FROM categories WHERE kind = 'budget'")}
        self.income = conn.execute("SELECT id FROM categories WHERE kind = 'income' ORDER BY id LIMIT 1").fetchone()["id"]
        self.transfer = conn.execute("SELECT id FROM categories WHERE kind = 'transfer' ORDER BY id LIMIT 1").fetchone()["id"]
        self.new: dict[str, str] = {}

    def __call__(self, group: str, cat: str, payee: str = "") -> int | None:
        kind = _kind_for(group, cat, payee)
        if kind == "income":
            return self.income
        if kind == "transfer":
            return self.transfer
        if kind == "none":
            return None
        key = cat.lower()
        if key in self.by_name:
            return self.by_name[key]
        self.new[cat] = group or "Imported"
        if not self.create:
            return -1  # placeholder for a category that will be created
        gname = group or "Imported"
        g = self.conn.execute("SELECT id FROM groups WHERE name = ? AND system = 0", (gname,)).fetchone()
        gid = g["id"] if g else self.conn.execute("INSERT INTO groups (name, sort) VALUES (?, (SELECT COALESCE(MAX(sort), 0) + 1 FROM groups))",
                                                  (gname,)).lastrowid
        cid = self.conn.execute("INSERT INTO categories (group_id, name, sort) VALUES (?, ?, (SELECT COALESCE(MAX(sort), 0) + 1 FROM categories))",
                                (gid, cat)).lastrowid
        self.by_name[key] = cid
        return cid


def _match(conn: sqlite3.Connection, ynab: list[dict], days: int = 3) -> list[tuple[dict, dict | None]]:
    ours = [dict(r) for r in conn.execute(
        f"SELECT t.id, t.date, t.amount, t.merchant, t.is_split, {budget.EFFECTIVE} AS cid FROM transactions t "
        "LEFT JOIN merchant_rules r ON r.merchant = t.merchant LEFT JOIN category_keys k ON k.key = t.auto_key "
        "WHERE t.split_of IS NULL")]
    by_amount = defaultdict(list)
    for t in ours:
        by_amount[round(t["amount"], 2)].append(t)
    used, out = set(), []
    for y in ynab:
        best, best_score = None, None
        for t in by_amount.get(y["amount"], []):
            if t["id"] in used:
                continue
            gap = abs((date.fromisoformat(t["date"]) - y["date"]).days)
            if gap > days:
                continue
            words = {w for w in re.findall(r"[a-z]{3,}", y["payee"].lower())}
            score = (gap, 0 if any(w in t["merchant"].lower() for w in words) else 1)
            if best_score is None or score < best_score:
                best, best_score = t, score
        if best:
            used.add(best["id"])
        out.append((y, best))
    return out


def run(conn: sqlite3.Connection, register: str | None, plan_csv: str | None, apply: bool) -> dict:
    """Preview (apply=False) or apply the import. Applying is one batch: categories set by hand, assignments undoable."""
    mapper = Mapper(conn, create=apply)
    result = {"transactions": 0, "matched": 0, "changed": 0, "unmatched": 0, "unmatched_examples": [],
              "splits": 0, "new_categories": {}, "assigned_months": [], "assigned_rows": 0, "skipped_plan_rows": 0,
              "first_date": None, "last_date": None}
    if register:
        ynab = parse_register(register)
        result["transactions"] = len(ynab)
        if ynab:
            result["first_date"], result["last_date"] = ynab[0]["date"].isoformat(), ynab[-1]["date"].isoformat()
        for y, t in _match(conn, ynab):
            if t is None:
                result["unmatched"] += 1
                if len(result["unmatched_examples"]) < 8:
                    result["unmatched_examples"].append({"date": y["date"].isoformat(), "payee": y["payee"], "amount": y["amount"],
                                                         "account": y["account"]})
                continue
            result["matched"] += 1
            if y["parts"]:
                ids = [mapper(p["group"], p["category"], p["payee"]) for p in y["parts"]]
                if any(i is None for i in ids) or len(ids) < 2:
                    continue
                result["splits"] += 1
                result["changed"] += 1
                if apply and not t["is_split"]:
                    _split(conn, t["id"], [(cid, p["amount"], p["memo"]) for cid, p in zip(ids, y["parts"])])
                continue
            cid = mapper(y["group"], y["category"], y["payee"])
            if cid is None or cid == t["cid"]:
                continue
            result["changed"] += 1
            if apply:
                conn.execute("UPDATE transactions SET category_id = ?, needs_review = 0, memo = COALESCE(NULLIF(memo, ''), NULLIF(?, '')) "
                             "WHERE id = ?", (cid, y["memo"][:200], t["id"]))
    if plan_csv:
        changes = []
        for r in _rows(plan_csv):
            if not r.get("Month"):
                continue
            group, cat = _cat_names(r)
            if _kind_for(group, cat, "") != "budget":
                result["skipped_plan_rows"] += 1
                continue
            amt = _money(r.get("Assigned") or r.get("Budgeted"))
            if abs(amt) < 0.005:
                continue
            m = _month(r["Month"])
            cid = mapper(group, cat)
            result["assigned_rows"] += 1
            if m not in result["assigned_months"]:
                result["assigned_months"].append(m)
            changes.append((m, cid, amt))
        if apply and changes:
            budget.apply_changes(conn, "Imported from YNAB", changes)
        result["assigned_months"].sort()
    result["new_categories"] = mapper.new
    if apply:
        conn.commit()
    return result


def _split(conn: sqlite3.Connection, tx_id: str, parts: list[tuple[int, float, str]]) -> None:
    p = conn.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone()
    for i, (cid, amt, memo) in enumerate(parts):
        conn.execute("INSERT INTO transactions (id, account_id, date, description, merchant, amount, status, bank_category, "
                     "auto_key, category_id, memo, manual, needs_review, notified, split_of) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 1, ?)",
                     (f"{tx_id}~{i}", p["account_id"], p["date"], p["description"], p["merchant"], round(amt, 2), p["status"],
                      p["bank_category"], p["auto_key"], cid, (memo or "")[:200] or None, tx_id))
    conn.execute("UPDATE transactions SET is_split = 1, needs_review = 0 WHERE id = ?", (tx_id,))
