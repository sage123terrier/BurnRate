"""Import from a YNAB export: copy YNAB's categories onto the matching BurnRate transactions, and bring in
what you assigned each month.

In YNAB: Budget menu > Export budget. That gives a zip with two CSV files:
  "... Register.csv": every transaction (Account, Date, Payee, Category Group, Category, Memo, Outflow, Inflow)
  "... Plan.csv" (older exports: "Budget.csv"): per month and category, Assigned / Activity / Available

Transactions are matched on amount and date (within a few days); each BurnRate transaction is used once.
YNAB split transactions ("Split (1/3)" memos) are matched on their total and split the same way here.
"""
import csv
import hashlib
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
        gid = g["id"] if g else self.conn.execute(
            "INSERT INTO groups (name, sort, hidden) VALUES (?, (SELECT COALESCE(MAX(sort), 0) + 1 FROM groups), ?)",
            (gname, int(gname.lower() == "hidden categories"))).lastrowid
        cid = self.conn.execute("INSERT INTO categories (group_id, name, sort) VALUES (?, ?, (SELECT COALESCE(MAX(sort), 0) + 1 FROM categories))",
                                (gid, cat)).lastrowid
        self.by_name[key] = cid
        return cid


def _match(conn: sqlite3.Connection, ynab: list[dict], days: int = 3) -> list[tuple[dict, dict | None]]:
    ours = [dict(r) for r in conn.execute(
        f"SELECT t.id, t.account_id, t.date, t.amount, t.merchant, t.is_split, {budget.EFFECTIVE} AS cid FROM transactions t "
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


def _history_id(y: dict, n: int) -> str:
    key = f"{y['account']}|{y['date'].isoformat()}|{y['payee']}|{y['amount']:.2f}|{n}"
    return "ynab_" + hashlib.sha1(key.encode()).hexdigest()[:16]


def run(conn: sqlite3.Connection, register: str | None, plan_csv: str | None, apply: bool,
        history: dict[str, str] | None = None) -> dict:
    """history: YNAB account name -> BurnRate account id. YNAB transactions in that account that are older than
    BurnRate's own history there are added with their YNAB category (balances still come from the bank)."""
    """Preview (apply=False) or apply the import. Applying is one batch: categories set by hand, assignments undoable."""
    mapper = Mapper(conn, create=apply)
    result = {"transactions": 0, "matched": 0, "changed": 0, "unmatched": 0, "unmatched_examples": [],
              "splits": 0, "new_categories": {}, "assigned_months": [], "assigned_rows": 0, "skipped_plan_rows": 0,
              "first_date": None, "last_date": None, "columns": [], "categories_seen": {}, "matched_no_category": 0,
              "matched_same": 0, "oldest_burnrate": None, "accounts": [], "history_added": 0,
              "rules_learned": 0, "keys_remapped": 0}
    key_votes: dict[int, dict[int, int]] = defaultdict(lambda: defaultdict(int))   # BurnRate's guess -> YNAB's pick
    merchant_votes: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    if register:
        result["columns"] = list(csv.reader(io.StringIO(register.lstrip("\ufeff").split("\n", 1)[0])))[0] if register.strip() else []
        result["oldest_burnrate"] = conn.execute("SELECT MIN(date) FROM transactions WHERE manual = 0").fetchone()[0]
        ynab = [y for y in parse_register(register) if y["payee"].strip().lower() != "starting balance"]
        result["transactions"] = len(ynab)
        if ynab:
            result["first_date"], result["last_date"] = ynab[0]["date"].isoformat(), ynab[-1]["date"].isoformat()
        pairs = _match(conn, ynab)
        _history(conn, pairs, mapper, history or {}, apply, result)
        for y, t in pairs:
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
            label = f"{y['group']}: {y['category']}" if y["group"] else (y["category"] or "(none)")
            result["categories_seen"][label] = result["categories_seen"].get(label, 0) + 1
            cid = mapper(y["group"], y["category"], y["payee"])
            if cid is None:
                result["matched_no_category"] += 1
                continue
            if _kind_for(y["group"], y["category"], y["payee"]) == "budget":
                if t["cid"] is not None:
                    key_votes[t["cid"]][cid] += 1
                merchant_votes[t["merchant"]][cid] += 1
            if cid == t["cid"]:
                result["matched_same"] += 1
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
    _learn(conn, key_votes, merchant_votes, apply, result)
    if apply:
        conn.commit()
    return result


def _learn(conn: sqlite3.Connection, key_votes, merchant_votes, apply: bool, result: dict) -> None:
    """So new charges land in your YNAB categories: point BurnRate's built-in guesses at the YNAB category they
    usually became, and add an "Always for" rule for merchants you always filed the same way (never replacing yours)."""
    budget_ids = {r["id"] for r in conn.execute("SELECT id FROM categories WHERE kind = 'budget'")}
    for old, votes in key_votes.items():
        new, n = max(votes.items(), key=lambda kv: kv[1])
        if old in budget_ids and new != old and n >= 2 and n * 2 > sum(votes.values()):
            result["keys_remapped"] += 1
            if apply:
                conn.execute("UPDATE category_keys SET category_id = ? WHERE category_id = ?", (new, old))
    for merchant, votes in merchant_votes.items():
        if len(votes) == 1:
            (new, n), = votes.items()
            if n >= 2 and not conn.execute("SELECT 1 FROM merchant_rules WHERE merchant = ?", (merchant,)).fetchone():
                result["rules_learned"] += 1
                if apply and new > 0:
                    conn.execute("INSERT INTO merchant_rules VALUES (?, ?)", (merchant, new))


def _history(conn: sqlite3.Connection, pairs, mapper, chosen: dict, apply: bool, result: dict) -> None:
    accts = {a["id"]: dict(a) for a in conn.execute(
        "SELECT a.id, COALESCE(a.nickname, a.name) AS name, a.last_four, a.type, "
        "(SELECT MIN(date) FROM transactions t WHERE t.account_id = a.id AND t.id NOT LIKE 'ynab_%' AND t.manual = 0) AS oldest "
        "FROM accounts a WHERE a.tracking = 0")}
    votes: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for y, t in pairs:
        if t is not None:
            votes[y["account"]][t["account_id"]] += 1
    names = sorted({y["account"] for y, _ in pairs})
    for name in names:
        guess = max(votes[name].items(), key=lambda kv: kv[1])[0] if votes[name] else None
        if guess is None:  # nothing matched: try the last four digits, then the account type
            digits = re.findall(r"\d{4}", name)
            guess = next((a["id"] for a in accts.values() if a["last_four"] and a["last_four"] in digits), None)
            if guess is None:
                word = "saving" if "saving" in name.lower() else "check" if "check" in name.lower() else None
                hits = [a["id"] for a in accts.values() if word and word in a["name"].lower()]
                guess = hits[0] if len(hits) == 1 else None
        target = chosen.get(name, guess) if chosen else guess
        cutoff = accts.get(target, {}).get("oldest") if target else None
        older = [y for y, t in pairs if t is None and y["account"] == name and (cutoff is None or y["date"].isoformat() < cutoff)]
        result["accounts"].append({"ynab": name, "suggested": guess, "older": len(older), "cutoff": cutoff,
                                   "first": older[0]["date"].isoformat() if older else None})
        if not (apply and chosen and chosen.get(name) and chosen[name] in accts):
            continue
        seen: dict[tuple, int] = defaultdict(int)
        for y in older:
            key = (y["date"], y["payee"], y["amount"])
            seen[key] += 1
            cid = mapper(y["group"], y["category"], y["payee"]) if not y["parts"] else None
            tid = _history_id(y, seen[key])
            cur = conn.execute("INSERT OR IGNORE INTO transactions (id, account_id, date, description, merchant, amount, status, "
                               "auto_key, category_id, memo, manual, needs_review, notified, first_seen) "
                               "VALUES (?, ?, ?, ?, ?, ?, 'posted', 'ynab', ?, ?, 0, 0, 1, datetime('now'))",
                               (tid, chosen[name], y["date"].isoformat(), y["payee"] or "YNAB", (y["payee"] or "YNAB").upper()[:60],
                                y["amount"], cid, (y["memo"] or "")[:200] or None))
            if cur.rowcount and y["parts"]:
                ids = [mapper(p["group"], p["category"], p["payee"]) for p in y["parts"]]
                if all(i is not None for i in ids):
                    _split(conn, tid, [(i, p["amount"], p["memo"]) for i, p in zip(ids, y["parts"])])
            result["history_added"] += cur.rowcount


def _split(conn: sqlite3.Connection, tx_id: str, parts: list[tuple[int, float, str]]) -> None:
    p = conn.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone()
    for i, (cid, amt, memo) in enumerate(parts):
        conn.execute("INSERT INTO transactions (id, account_id, date, description, merchant, amount, status, bank_category, "
                     "auto_key, category_id, memo, manual, needs_review, notified, split_of) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 1, ?)",
                     (f"{tx_id}~{i}", p["account_id"], p["date"], p["description"], p["merchant"], round(amt, 2), p["status"],
                      p["bank_category"], p["auto_key"], cid, (memo or "")[:200] or None, tx_id))
    conn.execute("UPDATE transactions SET is_split = 1, needs_review = 0 WHERE id = ?", (tx_id,))
