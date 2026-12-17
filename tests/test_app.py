import os

os.environ["BUDGET_TESTING"] = "1"

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app import budget
from app.categorize import auto_key, clean_merchant
from app.config import Settings
from app.main import create_app
from app.plaid import PlaidClient
from app.security import hash_password, verify_password
from app.sync import normalize_amount
from tests.fake_plaid import ACCESS_TOKEN, CLIENT_ID, PUBLIC_TOKEN, SECRET, make_transport

H = {"X-Requested-With": "budget-app"}
PASSWORD = "correct horse battery"


@pytest.fixture
def env(tmp_path):
    state: dict = {}
    settings = Settings(
        plaid_client_id=CLIENT_ID, plaid_secret=SECRET, plaid_env="sandbox",
        encryption_key=Fernet.generate_key().decode(), password_hash=hash_password(PASSWORD),
        db_path=str(tmp_path / "test.db"), sync_interval_hours=0, secure_cookies=False, history_days=365,
    )
    app = create_app(settings, PlaidClient(CLIENT_ID, SECRET, "sandbox", transport=make_transport(state)))
    with TestClient(app) as client:
        yield client, state, settings


def login(client):
    assert client.post("/api/login", json={"password": PASSWORD}, headers=H).status_code == 200


def link(client):
    r = client.post("/api/items", headers=H, json={"public_token": PUBLIC_TOKEN, "institution": "Capital One"})
    assert r.status_code == 200, r.text
    return r.json()


def txs(client, days=30):
    return {t["id"]: t for t in client.get(f"/api/transactions?days={days}").json()}


# ---------- security ----------
def test_password_hashing():
    h = hash_password("hunter2hunter2")
    assert verify_password("hunter2hunter2", h)
    assert not verify_password("wrong", h)
    assert "hunter2" not in h


def test_api_requires_login(env):
    client, *_ = env
    for path in ["/api/transactions", "/api/plan", "/api/reports", "/api/items", "/api/config"]:
        assert client.get(path).status_code == 401
    assert client.post("/api/link-token", headers=H).status_code == 401
    assert client.get("/", follow_redirects=False).status_code == 303


def test_wrong_password_and_rate_limit(env):
    client, *_ = env
    for _ in range(10):
        assert client.post("/api/login", json={"password": "nope"}, headers=H).status_code == 401
    assert client.post("/api/login", json={"password": PASSWORD}, headers=H).status_code == 429


def test_csrf_header_required(env):
    client, *_ = env
    assert client.post("/api/login", json={"password": PASSWORD}).status_code == 403


def test_tokens_and_secrets_never_stored_or_returned_in_plain_text(env):
    client, _, settings = env
    login(client)
    link(client)
    raw = open(settings.db_path, "rb").read()
    assert ACCESS_TOKEN.encode() not in raw and SECRET.encode() not in raw
    everything = str(client.get("/api/items").json()) + str(client.get("/api/config").json())
    assert ACCESS_TOKEN not in everything and SECRET not in everything


def test_security_headers(env):
    client, *_ = env
    r = client.get("/login")
    csp = r.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in csp and "cdn.plaid.com" in csp
    assert r.headers["x-content-type-options"] == "nosniff"


# ---------- linking & sync ----------
def test_link_token(env):
    client, state, _ = env
    login(client)
    assert client.post("/api/link-token", headers=H).json()["link_token"].startswith("link-")
    body = state["requests"][-1][1]
    assert body["products"] == ["transactions"] and body["transactions"]["days_requested"] == 365


def cat_ids(client):
    return {c["name"]: c["id"] for c in client.get("/api/categories").json()["categories"]}


def test_link_and_categorize(env):
    client, state, _ = env
    login(client)
    assert link(client)["transactions"] == 9
    t, ids = txs(client), cat_ids(client)
    assert t["txn_1"]["category_id"] == ids["Dining Out"] and t["txn_1"]["amount"] == -14.25
    assert t["txn_2"]["category"] == "Gas & Transit" and t["txn_4"]["category"] == "Gas & Transit"
    assert t["txn_3"]["category"] == "Groceries"
    assert t["txn_5"]["category"] == "Dining Out"          # vague Plaid category, keyword fallback
    assert t["txn_6"]["category"] == "Transfers" and t["txn_6"]["amount"] == 300.0
    assert t["txn_7"]["category"] == "Shopping" and t["txn_8"]["category"] == "Subscriptions"
    assert t["txn_9"]["status"] == "pending"
    assert all(r.url.host == "sandbox.plaid.com" for r, _ in state["requests"])
    item = client.get("/api/items").json()[0]
    assert item["bank_updated_at"] == "2026-12-10T08:02:00Z" and item["newest"]


def test_incremental_sync_removes_and_is_idempotent(env):
    client, state, _ = env
    login(client)
    link(client)
    state["removed_ids"] = ["txn_9"]  # pending charge posted under a new id
    client.post("/api/sync", headers=H)
    t = txs(client)
    assert "txn_9" not in t and len(t) == 8
    client.post("/api/sync", headers=H)
    assert len(txs(client)) == 8


def test_pagination_restart_on_mutation(env):
    client, state, _ = env
    login(client)
    state["mutate_once"] = True
    assert link(client)["transactions"] == 9


def test_broken_item_flagged_and_reconnect(env):
    client, state, _ = env
    login(client)
    link(client)
    state["broken"] = True
    assert "error" in str(client.post("/api/sync", headers=H).json())
    item = client.get("/api/items").json()[0]
    assert item["status"] == "error" and "ITEM_LOGIN_REQUIRED" in item["status_detail"]
    # update-mode link token for the broken item uses its access token
    assert client.post("/api/link-token?item_id=item_1", headers=H).status_code == 200
    assert state["requests"][-1][1]["access_token"] == ACCESS_TOKEN
    state["broken"] = False
    assert client.post("/api/items/item_1/reconnected", headers=H).status_code == 200
    assert client.get("/api/items").json()[0]["status"] == "ok"


def test_remove_item_revokes_and_deletes(env):
    client, state, _ = env
    login(client)
    link(client)
    client.delete("/api/items/item_1", headers=H)
    assert state.get("item_removed")
    assert client.get("/api/transactions").json() == [] and client.get("/api/items").json() == []


# ---------- categories, plan, reports ----------
def month():
    from datetime import date
    return date.today().isoformat()[:7]


def test_rename_and_recategorize(env):
    client, *_ = env
    login(client)
    link(client)
    ids = cat_ids(client)
    client.patch(f"/api/categories/{ids['Dining Out']}", headers=H, json={"name": "Food Out"})
    assert txs(client)["txn_1"]["category"] == "Food Out"
    client.patch("/api/transactions/txn_7", headers=H, json={"category_id": ids["Education"]})
    assert txs(client)["txn_7"]["category"] == "Education" and txs(client)["txn_7"]["edited"]
    client.patch("/api/transactions/txn_3", headers=H, json={"category_id": ids["Shopping"], "apply_to_merchant": True})
    client.post("/api/sync", headers=H)
    assert txs(client)["txn_3"]["category"] == "Shopping"
    assert client.patch("/api/transactions/txn_3", headers=H, json={"category_id": 9999}).status_code == 400


def test_delete_category_merges_everything(env):
    client, *_ = env
    login(client)
    link(client)
    ids, m = cat_ids(client), month()
    client.put(f"/api/plan/{m}/{ids['Dining Out']}", headers=H, json={"amount": 50})
    client.put(f"/api/plan/{m}/{ids['Groceries']}", headers=H, json={"amount": 100})
    assert client.delete(f"/api/categories/{ids['Dining Out']}?move_to={ids['Groceries']}", headers=H).status_code == 200
    assert txs(client)["txn_1"]["category"] == "Groceries"
    groc = next(c for g in client.get("/api/plan").json()["groups"] for c in g["categories"] if c["name"] == "Groceries")
    assert groc["assigned"] == 150
    client.post("/api/sync", headers=H)  # future dining charges land in Groceries via the moved auto key
    assert txs(client)["txn_5"]["category"] == "Groceries"


def test_plan_math_rta_rollover_and_targets(env):
    client, *_ = env
    login(client)
    m = month()
    prev = budget.add_months(m, -1)
    ids = cat_ids(client)
    rta = ids["Ready to Assign"]
    from datetime import date
    first_prev = prev + "-15"
    # $1000 income last month, assign 200 groceries + 50 dining, overspend dining by 30
    client.post("/api/transactions", headers=H, json={"date": first_prev, "payee": "Paycheck", "amount": 1000, "category_id": rta})
    client.post("/api/transactions", headers=H, json={"date": first_prev, "payee": "Kroger", "amount": -120, "category_id": ids["Groceries"]})
    client.post("/api/transactions", headers=H, json={"date": first_prev, "payee": "Chipotle", "amount": -80, "category_id": ids["Dining Out"]})
    client.put(f"/api/plan/{prev}/{ids['Groceries']}", headers=H, json={"amount": 200})
    client.put(f"/api/plan/{prev}/{ids['Dining Out']}", headers=H, json={"amount": 50})
    p_prev = client.get(f"/api/plan?month={prev}").json()
    assert p_prev["ready_to_assign"] == 750
    cats = {c["name"]: c for g in p_prev["groups"] for c in g["categories"]}
    assert cats["Dining Out"]["available"] == -30 and cats["Dining Out"]["status"] == "over"
    p = client.get(f"/api/plan?month={m}").json()
    cats = {c["name"]: c for g in p["groups"] for c in g["categories"]}
    assert cats["Groceries"]["available"] == 80          # rollover
    assert cats["Dining Out"]["available"] == 0          # overspending does not roll
    assert p["ready_to_assign"] == 720                   # ...it comes out of Ready to Assign
    # targets + auto-assign + move money
    client.patch(f"/api/categories/{ids['Groceries']}", headers=H, json={"target_type": "monthly", "target_amount": 150})
    client.patch(f"/api/categories/{ids['Travel']}", headers=H, json={"target_type": "by_date", "target_amount": 600,
                                                                   "target_date": budget.add_months(m, 2) + "-01"})
    p = client.get(f"/api/plan?month={m}").json()
    cats = {c["name"]: c for g in p["groups"] for c in g["categories"]}
    assert cats["Groceries"]["needed"] == 150 and cats["Travel"]["needed"] == 200 and cats["Travel"]["status"] == "under"
    p = client.post(f"/api/plan/{m}/auto-assign", headers=H).json()
    assert p["ready_to_assign"] == 370
    p = client.post(f"/api/plan/{m}/move", headers=H, json={"from_id": ids["Groceries"], "to_id": ids["Dining Out"], "amount": 25}).json()
    cats = {c["name"]: c for g in p["groups"] for c in g["categories"]}
    assert cats["Dining Out"]["assigned"] == 25 and cats["Groceries"]["assigned"] == 125 and p["ready_to_assign"] == 370


def test_groups_and_categories_crud(env):
    client, *_ = env
    login(client)
    gid = client.post("/api/groups", headers=H, json={"name": "Goals"}).json()["id"]
    cid = client.post("/api/categories", headers=H, json={"group_id": gid, "name": "Ski Trip"}).json()["id"]
    client.patch(f"/api/groups/{gid}", headers=H, json={"name": "Big Goals"})
    names = [g["name"] for g in client.get("/api/plan").json()["groups"]]
    assert "Big Goals" in names
    assert client.delete(f"/api/groups/{gid}", headers=H).status_code == 400
    client.patch(f"/api/categories/{cid}", headers=H, json={"hidden": True})
    assert client.patch(f"/api/categories/{cid}", headers=H, json={"target_type": "weird"}).status_code == 400


def test_manual_transaction_and_reports(env):
    client, *_ = env
    login(client)
    link(client)
    tid = client.post("/api/transactions", headers=H, json={"date": "2026-01-02", "payee": "Cash lunch", "amount": -8}).json()["id"]
    assert client.get("/api/plan").json()["uncategorized"] >= 1
    r = client.get("/api/reports?span=all").json()
    assert r["spent"] > 0 and r["merchants"] and len(r["inout"]) == 12 and len(r["weekday"]) == 7
    assert r["facts"]["coffee_count"] == 1 and r["facts"]["biggest"]["merchant"] == "KROGER"
    assert "Transfers" not in [c["name"] for c in r["by_category"]]
    client.delete(f"/api/transactions/{tid}", headers=H)
    assert tid not in txs(client, 3650)
    s = client.put("/api/settings", headers=H, json={"accent": "ocean", "glow": False, "evil": 1}).json()
    assert s == {"accent": "ocean", "glow": False}


# ---------- unit ----------
def test_normalize_amount():
    assert normalize_amount(12.50) == -12.50
    assert normalize_amount(-300) == 300


def test_clean_merchant():
    assert clean_merchant("TST* BRUEGGERS BAGELS") == "BRUEGGERS BAGELS"
    assert clean_merchant("anything", "Chipotle") == "CHIPOTLE"


def test_auto_key():
    assert auto_key("LYFT RIDE SAT 8PM") == "transport"
    assert auto_key("PAYMENT THANK YOU", "FOOD_AND_DRINK") == "transfer"
    assert auto_key("X", "FOOD_AND_DRINK", "FOOD_AND_DRINK_GROCERIES") == "groceries"
    assert auto_key("RANDOM LLC") == "other"


# ---------------------------------------------------------------- v2: credit cards, undo, auto modes, summary
def _seed_card(settings):
    import sqlite3
    from app.sync import ensure_card_category
    db = sqlite3.connect(settings.db_path)
    db.row_factory = sqlite3.Row
    db.execute("INSERT INTO accounts (id, name, type, last_four, institution, balance) VALUES ('card1', 'Quicksilver', 'credit', '4417', 'Capital One', 30)")
    ensure_card_category(db, "card1", "Quicksilver", "4417")
    db.commit()
    return db


def _cats(p):
    return {c["name"]: c for g in p["groups"] for c in g["categories"]}


def test_credit_card_payment_logic(env):
    client, _, settings = env
    login(client)
    db = _seed_card(settings)
    ids = cat_ids(client)
    M, N = "2026-01", "2026-02"
    client.post("/api/transactions", headers=H, json={"date": M + "-03", "payee": "Paycheck", "amount": 1000, "category_id": ids["Ready to Assign"]})
    client.post("/api/transactions", headers=H, json={"date": M + "-04", "payee": "Kroger", "amount": -40, "category_id": ids["Groceries"]})  # cash overspend
    client.put(f"/api/plan/{M}/{ids['Dining Out']}", headers=H, json={"amount": 50})
    db.execute("INSERT INTO transactions (id, account_id, date, description, merchant, amount, status, auto_key) VALUES "
               "('c1','card1',?, 'CHIPOTLE','CHIPOTLE',-80,'posted','dining')", (M + "-05",))
    db.execute("INSERT INTO transactions (id, account_id, date, description, merchant, amount, status, auto_key) VALUES "
               "('p1','card1',?, 'PAYMENT THANK YOU','PAYMENT',50,'posted','transfer')", (N + "-02",))
    db.commit()
    p = client.get(f"/api/plan?month={M}").json()
    c = _cats(p)
    card = next(x for x in c.values() if x["kind"] == "ccpay")
    assert c["Dining Out"]["available"] == -30 and c["Dining Out"]["status"] == "credit"   # overspent on credit
    assert c["Groceries"]["status"] == "over"                                             # overspent with cash
    assert card["activity"] == 50 and card["available"] == 50                             # covered spending moved to the card
    assert p["ready_to_assign"] == 950
    p2 = client.get(f"/api/plan?month={N}").json()
    c2 = _cats(p2)
    assert p2["ready_to_assign"] == 910            # only the cash overspending comes out of Ready to Assign
    assert next(x for x in c2.values() if x["kind"] == "ccpay")["available"] == 0  # payment used the set-aside money
    s = p2["summary"]
    assert s["overspent_last"] == 40
    assert round(s["left_over"] + s["income"] - s["assigned"] - s["assigned_future"] - s["overspent_last"], 2) == p2["ready_to_assign"]


def test_undo_redo_and_moves(env):
    client, *_ = env
    login(client)
    ids, M = cat_ids(client), "2026-01"
    client.put(f"/api/plan/{M}/{ids['Groceries']}", headers=H, json={"amount": 100})
    client.post(f"/api/plan/{M}/move", headers=H, json={"from_id": ids["Groceries"], "to_id": ids["Dining Out"], "amount": 30})
    g = lambda: _cats(client.get(f"/api/plan?month={M}").json())
    assert g()["Groceries"]["assigned"] == 70 and g()["Dining Out"]["assigned"] == 30
    assert client.post("/api/undo", headers=H).json()["changed"]
    assert g()["Groceries"]["assigned"] == 100 and g()["Dining Out"]["assigned"] == 0
    client.post("/api/redo", headers=H)
    assert g()["Dining Out"]["assigned"] == 30
    moves = client.get("/api/moves").json()
    assert moves[0]["label"] == "Moved money" and moves[1]["label"] == "Assigned"
    client.post("/api/undo", headers=H); client.post("/api/undo", headers=H)
    assert g()["Groceries"]["assigned"] == 0
    assert not client.post("/api/undo", headers=H).json()["changed"]


def test_auto_assign_modes_and_selection(env):
    client, *_ = env
    login(client)
    ids, M, P = cat_ids(client), "2026-02", "2026-01"
    client.put(f"/api/plan/{P}/{ids['Groceries']}", headers=H, json={"amount": 120})
    client.put(f"/api/plan/{P}/{ids['Shopping']}", headers=H, json={"amount": 40})
    client.patch(f"/api/categories/{ids['Health']}", headers=H, json={"target_type": "monthly", "target_amount": 25})
    p = client.post(f"/api/plan/{M}/auto-assign", headers=H, json={"mode": "assigned_last", "ids": [ids["Groceries"]]}).json()
    c = _cats(p)
    assert c["Groceries"]["assigned"] == 120 and c["Shopping"]["assigned"] == 0      # only the selected category
    p = client.post(f"/api/plan/{M}/auto-assign", headers=H, json={"mode": "underfunded"}).json()
    assert _cats(p)["Health"]["assigned"] == 25
    p = client.post(f"/api/plan/{M}/auto-assign", headers=H, json={"mode": "reset_assigned"}).json()
    assert all(x["assigned"] == 0 for x in _cats(p).values())
    assert client.post(f"/api/plan/{M}/auto-assign", headers=H, json={"mode": "nope"}).status_code == 400
    # snoozing a target removes it from underfunded for that month
    client.patch(f"/api/categories/{ids['Health']}", headers=H, json={"snoozed": M})
    assert _cats(client.get(f"/api/plan?month={M}").json())["Health"]["needed"] == 0


def test_notes_collapse_and_nickname(env):
    client, _, settings = env
    login(client)
    ids = cat_ids(client)
    client.put("/api/notes/2026-01", headers=H, json={"note": "ski trip month"})
    client.patch(f"/api/categories/{ids['Groceries']}", headers=H, json={"note": "Kroger runs"})
    p = client.get("/api/plan?month=2026-01").json()
    assert p["note"] == "ski trip month" and _cats(p)["Groceries"]["note"] == "Kroger runs"
    client.post("/api/groups/collapse", headers=H, json={"collapsed": True})
    assert all(g["collapsed"] for g in client.get("/api/plan").json()["groups"])
    _seed_card(settings)
    client.patch("/api/accounts/card1", headers=H, json={"name": "Daily card"})
    acc = next(a for a in client.get("/api/accounts").json() if a["id"] == "card1")
    assert acc["name"] == "Daily card" and acc["balance"] == -30


def test_notifications_for_new_unsure_transactions(env, monkeypatch):
    from app import notify
    from tests.fake_plaid import _tx
    sent = []
    monkeypatch.setattr(notify, "available", lambda: True)
    monkeypatch.setattr(notify, "_send", lambda nid, title, body: sent.append((title, body)) or True)
    client, state, _ = env
    login(client)
    link(client)
    assert sent == []                                   # a year of history on first link: silence
    weird = _tx(50, 0, "ZXQ HOLDINGS 8812", 42.0)        # nothing matches: unsure
    tacos = _tx(51, 0, "CHIPOTLE 99", 11.0, "FOOD_AND_DRINK", "FOOD_AND_DRINK_FAST_FOOD", "Chipotle")
    tacos["personal_finance_category"]["confidence_level"] = "VERY_HIGH"
    state["added"] = [weird, tacos]
    client.post("/api/sync", headers=H)
    assert len(sent) == 1 and "Zxq Holdings" in sent[0][0]        # default: only the unsure one
    review = client.get("/api/transactions?review=true&days=30").json()
    assert [t["id"] for t in review] == ["txn_50"]
    client.post("/api/sync", headers=H)
    assert len(sent) == 1                                          # never notified twice
    # categorizing clears it from review
    ids = cat_ids(client)
    client.patch("/api/transactions/txn_50", headers=H, json={"category_id": ids["Shopping"]})
    assert client.get("/api/transactions?review=true&days=30").json() == []
    # "all" mode tells you about everything new; "off" about nothing
    client.put("/api/settings", headers=H, json={"notify": "all"})
    state["added"] = [_tx(52, 0, "KROGER #1", 20.0, "FOOD_AND_DRINK", "FOOD_AND_DRINK_GROCERIES", "Kroger")]
    client.post("/api/sync", headers=H)
    assert len(sent) == 2 and "Filed under Groceries" in sent[1][1]
    client.put("/api/settings", headers=H, json={"notify": "off"})
    state["added"] = [_tx(53, 0, "ZZZ MYSTERY", 5.0)]
    client.post("/api/sync", headers=H)
    assert len(sent) == 2
    assert client.put("/api/settings", headers=H, json={"notify": "loud"}).status_code == 400


def test_low_confidence_guess_needs_review():
    from app.categorize import guess
    assert guess("SOME CAFE", "FOOD_AND_DRINK", None, "LOW") == ("dining", True)
    assert guess("SOME CAFE", "FOOD_AND_DRINK", None, "HIGH") == ("dining", False)
    assert guess("ASDF LLC") == ("other", True)
    assert guess("PAYMENT THANK YOU") == ("transfer", False)


def test_split_transaction(env):
    client, *_ = env
    login(client)
    m = month()
    ids = cat_ids(client)
    tx = client.post("/api/transactions", headers=H, json={"date": m + "-05", "payee": "Target", "amount": -100,
                                                            "category_id": ids["Groceries"]}).json()["id"]
    bad = client.post(f"/api/transactions/{tx}/split", headers=H, json={"parts": [
        {"category_id": ids["Groceries"], "amount": -60}, {"category_id": ids["Dining Out"], "amount": -30}]})
    assert bad.status_code == 400
    ok = client.post(f"/api/transactions/{tx}/split", headers=H, json={"parts": [
        {"category_id": ids["Groceries"], "amount": -70}, {"category_id": ids["Dining Out"], "amount": -30}]})
    assert ok.status_code == 200
    rows = client.get(f"/api/transactions?month={m}").json()
    assert sorted(r["amount"] for r in rows) == [-70, -30] and all(r["split_of"] == tx for r in rows)
    cats = {c["name"]: c for g in client.get(f"/api/plan?month={m}").json()["groups"] for c in g["categories"]}
    assert cats["Groceries"]["activity"] == -70 and cats["Dining Out"]["activity"] == -30
    client.delete(f"/api/transactions/{tx}/split", headers=H)
    rows = client.get(f"/api/transactions?month={m}").json()
    assert [r["amount"] for r in rows] == [-100]


def test_scheduled_transactions(env):
    from datetime import date
    from app import schedule
    client, *_ = env
    login(client)
    ids = cat_ids(client)
    assert [d.isoformat() for d in schedule.occurrences("2026-01-31", "monthly", date(2026, 1, 1), date(2026, 4, 30))] == \
        ["2026-01-31", "2026-02-28", "2026-03-31", "2026-04-30"]
    m = month()
    y, mo = map(int, m.split("-"))
    import calendar
    last = f"{m}-{calendar.monthrange(y, mo)[1]:02d}"
    assert client.post("/api/scheduled", headers=H, json={"payee": "Netflix", "amount": -15.99, "category_id": ids["Subscriptions"],
                                                           "next_date": last, "frequency": "monthly"}).status_code == 200
    assert client.post("/api/scheduled", headers=H, json={"payee": "X", "amount": -1, "next_date": last, "frequency": "daily"}).status_code == 400
    data = client.get("/api/scheduled").json()
    assert data["items"][0]["payee"] == "Netflix" and data["upcoming"][0]["date"] == last
    cats = {c["name"]: c for g in client.get(f"/api/plan?month={m}").json()["groups"] for c in g["categories"]}
    assert cats["Subscriptions"]["upcoming"] == 15.99 and cats["Subscriptions"]["upcoming_short"] == 15.99
    client.put(f"/api/plan/{m}/{ids['Subscriptions']}", headers=H, json={"amount": 20})
    cats = {c["name"]: c for g in client.get(f"/api/plan?month={m}").json()["groups"] for c in g["categories"]}
    assert cats["Subscriptions"]["upcoming_short"] == 0
    sid = data["items"][0]["id"]
    client.delete(f"/api/scheduled/{sid}", headers=H)
    assert client.get("/api/scheduled").json()["items"] == []


def test_payee_rename_and_rules(env):
    client, *_ = env
    login(client)
    m = month()
    ids = cat_ids(client)
    tx = client.post("/api/transactions", headers=H, json={"date": m + "-03", "payee": "Sq *Blue Bottle 0423", "amount": -5}).json()["id"]
    merchant = client.get(f"/api/transactions?month={m}").json()[0]["merchant"]
    client.put(f"/api/payees/{merchant}", headers=H, json={"name": "Blue Bottle"})
    client.patch(f"/api/transactions/{tx}", headers=H, json={"category_id": ids["Dining Out"], "apply_to_merchant": True})
    row = client.get(f"/api/transactions?month={m}&q=blue bottle").json()[0]
    assert row["payee_name"] == "Blue Bottle" and row["category"] == "Dining Out"
    rules = client.get("/api/rules").json()
    assert rules[0]["payee_name"] == "Blue Bottle" and rules[0]["category"] == "Dining Out"
    client.delete(f"/api/rules/{merchant}", headers=H)
    assert client.get("/api/rules").json()[0]["category_id"] is None
    client.put(f"/api/payees/{merchant}", headers=H, json={"name": ""})
    assert client.get("/api/rules").json() == []


def test_manual_accounts_running_balance_and_reconcile(env):
    client, *_ = env
    login(client)
    m = month()
    ids = cat_ids(client)
    rta = ids["Ready to Assign"]
    before = client.get(f"/api/plan?month={m}").json()["ready_to_assign"]
    venmo = client.post("/api/accounts", headers=H, json={"name": "Venmo", "balance": 200}).json()["id"]
    loan = client.post("/api/accounts", headers=H, json={"name": "Car loan", "type": "loan", "balance": -9000}).json()["id"]
    assert client.get(f"/api/plan?month={m}").json()["ready_to_assign"] == before + 200   # loan is tracking only
    client.post("/api/transactions", headers=H, json={"account_id": venmo, "date": m + "-02", "payee": "Pizza", "amount": -25,
                                                       "category_id": ids["Dining Out"]})
    client.post("/api/transactions", headers=H, json={"account_id": loan, "date": m + "-02", "payee": "Interest", "amount": -40})
    assert client.get(f"/api/plan?month={m}").json()["ready_to_assign"] == before + 200
    accts = {a["id"]: a for a in client.get("/api/accounts").json()}
    assert accts[venmo]["balance"] == 175 and accts[loan]["tracking"] == 1
    rows = client.get(f"/api/transactions?account_id={venmo}&days=3650").json()
    assert rows[0]["running"] == 175
    r = client.post(f"/api/accounts/{venmo}/reconcile", headers=H, json={"balance": 170}).json()
    assert r == {"ok": False, "difference": -5, "balance": 175}
    r = client.post(f"/api/accounts/{venmo}/reconcile", headers=H, json={"balance": 170, "adjust": True}).json()
    assert r["ok"] and client.get("/api/accounts").json() and all(
        x["reconciled"] for x in client.get(f"/api/transactions?account_id={venmo}&days=3650").json())
    assert {a["id"]: a for a in client.get("/api/accounts").json()}[venmo]["balance"] == 170
    assert client.delete(f"/api/accounts/{loan}", headers=H).status_code == 200
    assert client.post("/api/transactions", headers=H, json={"account_id": "nope", "date": m + "-02", "payee": "X", "amount": -1}).status_code == 400


def test_weekly_and_yearly_targets(env):
    client, *_ = env
    login(client)
    m = month()
    ids = cat_ids(client)
    weeks = budget.weekdays_in(m, 4)
    assert budget.weekdays_in("2026-12", 4) == 4 and budget.weekdays_in("2026-01", 4) == 5
    client.patch(f"/api/categories/{ids['Groceries']}", headers=H, json={"target_type": "weekly", "target_amount": 100, "target_date": "4"})
    due = budget.add_months(m, 3)
    client.patch(f"/api/categories/{ids['Travel']}", headers=H, json={"target_type": "yearly", "target_amount": 1200, "target_date": due + "-01"})
    cats = {c["name"]: c for g in client.get(f"/api/plan?month={m}").json()["groups"] for c in g["categories"]}
    assert cats["Groceries"]["needed"] == 100 * weeks
    assert cats["Travel"]["needed"] == 300


def test_age_of_money(env):
    client, *_ = env
    login(client)
    ids = cat_ids(client)
    m = month()
    prev = budget.add_months(m, -1)
    client.post("/api/transactions", headers=H, json={"date": prev + "-01", "payee": "Paycheck", "amount": 100, "category_id": ids["Ready to Assign"]})
    client.post("/api/transactions", headers=H, json={"date": prev + "-11", "payee": "Food", "amount": -50, "category_id": ids["Groceries"]})
    client.post("/api/transactions", headers=H, json={"date": prev + "-21", "payee": "Food", "amount": -50, "category_id": ids["Groceries"]})
    assert client.get(f"/api/plan?month={m}").json()["age_of_money"] == 15


def test_opening_balance_start_month_and_piggy_bank(env):
    client, *_ = env
    login(client)
    m = month()
    prev = budget.add_months(m, -1)
    ids = cat_ids(client)
    # an account that already held $5,000 before last month's $300 of spending
    acct = client.post("/api/accounts", headers=H, json={"name": "Checking"}).json()["id"]
    client.post("/api/transactions", headers=H, json={"account_id": acct, "date": prev + "-01", "payee": "Before", "amount": 5000,
                                                       "category_id": ids["Ready to Assign"]})
    client.post("/api/transactions", headers=H, json={"account_id": acct, "date": prev + "-10", "payee": "Food", "amount": -300,
                                                       "category_id": ids["Groceries"]})
    p = client.get(f"/api/plan?month={m}").json()
    assert p["ready_to_assign"] == 4700                      # old overspending already comes out
    # fresh start this month: the $4,700 you have now is the starting balance, last month is ignored
    client.put("/api/settings", headers=H, json={"budget_start": m})
    p = client.get(f"/api/plan?month={m}").json()
    assert p["ready_to_assign"] == 4700 and p["opening"] == 4700 and p["start"] == m
    assert client.put("/api/settings", headers=H, json={"budget_start": "2026-13"}).status_code == 400
    # piggy bank: hold $4,000 back, release $1,000 a month
    p = client.post("/api/piggy", headers=H, json={"amount": 4000, "release_amount": 1000}).json()
    assert p["ready_to_assign"] == 700 and p["runway"]["months"] == 4.0
    piggy = next(c for g in p["groups"] for c in g["categories"] if c["reserve"])
    assert piggy["name"] == "Internship Piggy Bank" and piggy["available"] == 4000
    # this month is already counted; next month releases on its own
    nxt = budget.add_months(m, 1)
    from app import db as dbmod
    conn = dbmod.connect(env[2].db_path)
    assert budget.release_reserves(conn, nxt) == 1000
    assert budget.release_reserves(conn, nxt) == 0                     # only once a month
    p = budget.plan(conn, nxt)
    piggy = next(c for g in p["groups"] for c in g["categories"] if c["reserve"])
    assert piggy["available"] == 3000 and p["ready_to_assign"] == 1700
    # auto-assign never touches the piggy bank
    budget.auto_assign(conn, nxt, "reset_available")
    piggy = next(c for g in budget.plan(conn, nxt)["groups"] for c in g["categories"] if c["reserve"])
    assert piggy["available"] == 3000



def test_existing_category_becomes_piggy_bank(env):
    client, *_ = env
    login(client)
    m = month()
    ids = cat_ids(client)
    client.post("/api/transactions", headers=H, json={"date": m + "-01", "payee": "Summer pay", "amount": 6000, "category_id": ids["Ready to Assign"]})
    client.put(f"/api/plan/{m}/{ids['Travel']}", headers=H, json={"amount": 5000})
    p = client.post("/api/piggy", headers=H, json={"category_id": ids["Travel"], "release_amount": 500}).json()
    piggy = next(c for g in p["groups"] for c in g["categories"] if c["reserve"])
    assert piggy["id"] == ids["Travel"] and piggy["name"] == "Internship Piggy Bank" and piggy["available"] == 5000
    assert p["ready_to_assign"] == 1000 and p["runway"]["months"] == 10.0
    assert client.post("/api/piggy", headers=H, json={"category_id": ids["Travel"]}).status_code == 404   # already one
    from app import db as dbmod
    conn = dbmod.connect(env[2].db_path)
    assert budget.release_reserves(conn, budget.add_months(m, 1)) == 500

def test_friends_owe_me(env):
    client, *_ = env
    login(client)
    m = month()
    ids = cat_ids(client)
    client.post("/api/transactions", headers=H, json={"date": m + "-01", "payee": "Paycheck", "amount": 500, "category_id": ids["Ready to Assign"]})
    dinner = client.post("/api/transactions", headers=H, json={"date": m + "-02", "payee": "Olive Garden", "amount": -90,
                                                                "category_id": ids["Dining Out"]}).json()["id"]
    assert client.post(f"/api/transactions/{dinner}/owed", headers=H, json={"owed": [{"person": "Sam", "amount": 100}]}).status_code == 400
    assert client.post(f"/api/transactions/{dinner}/owed", headers=H, json={"owed": [{"person": "Sam", "amount": 30},
                                                                                       {"person": "Alex", "amount": 30}]}).status_code == 200
    p = client.get(f"/api/plan?month={m}").json()
    cats = {c["name"]: c for g in p["groups"] for c in g["categories"]}
    assert cats["Dining Out"]["activity"] == -30            # only your share is spending
    assert p["ready_to_assign"] == 440 and p["friends_owe"] == 60
    data = client.get("/api/ious").json()
    assert data["people"] == {"Sam": 30, "Alex": 30} and data["total"] == 60
    # Sam pays $35 on Venmo (an extra $5 for gas): $30 settles the IOU, $5 goes to Ready to Assign
    pay = client.post("/api/transactions", headers=H, json={"date": m + "-04", "payee": "Venmo Sam", "amount": 35}).json()["id"]
    assert pay in [c["id"] for c in client.get("/api/ious").json()["candidates"]]
    sam = next(i for i in data["open"] if i["person"] == "Sam")
    assert client.post("/api/ious/settle", headers=H, json={"ids": [sam["id"]], "tx_id": pay}).status_code == 200
    p = client.get(f"/api/plan?month={m}").json()
    assert p["ready_to_assign"] == 475 and p["friends_owe"] == 30
    # Alex is off the hook: their share becomes your dining spending
    alex = next(i for i in data["open"] if i["person"] == "Alex")
    client.delete(f"/api/ious/{alex['id']}", headers=H)
    p = client.get(f"/api/plan?month={m}").json()
    cats = {c["name"]: c for g in p["groups"] for c in g["categories"]}
    assert cats["Dining Out"]["activity"] == -60 and p["friends_owe"] == 0


def test_weekly_digest(env):
    from datetime import date as d, datetime, timedelta
    from app import notify, db as dbmod
    client, _, settings = env
    login(client)
    ids = cat_ids(client)
    today = d.today()
    client.post("/api/transactions", headers=H, json={"date": today.isoformat(), "payee": "Kroger", "amount": -80, "category_id": ids["Groceries"]})
    client.post("/api/transactions", headers=H, json={"date": (today - timedelta(days=9)).isoformat(), "payee": "Kroger", "amount": -50,
                                                       "category_id": ids["Groceries"]})
    dg = client.get("/api/digest").json()
    assert dg["spent"] == 80 and dg["spent_last_week"] == 50 and dg["top"][0]["name"] == "Groceries"
    assert "up $30.00 from last week" in dg["body"]
    conn = dbmod.connect(settings.db_path)
    sunday_evening = datetime(2026, 12, 13, 18, 30)
    assert notify.digest_due(conn, True, sunday_evening) and not notify.digest_due(conn, False, sunday_evening)
    assert not notify.digest_due(conn, True, datetime(2026, 12, 13, 9, 0)) and not notify.digest_due(conn, True, datetime(2026, 12, 12, 19, 0))
    conn.execute("""INSERT INTO settings VALUES ('digest_last', '"2026-12-13"')""")
    conn.commit()
    assert not notify.digest_due(conn, True, sunday_evening)


def test_ynab_import(env):
    client, *_ = env
    login(client)
    link(client)
    t = txs(client, days=3650)
    ours = sorted(t.values(), key=lambda x: x["date"])
    a, b = next(x for x in ours if x["amount"] < 0), [x for x in ours if x["amount"] < 0][1]
    us = lambda iso: f"{iso[5:7]}/{iso[8:10]}/{iso[:4]}"
    out = lambda amt: f"${-amt:,.2f}"
    register = "﻿" + "\n".join([
        '"Account","Flag","Date","Payee","Category Group/Category","Category Group","Category","Memo","Outflow","Inflow","Cleared"',
        f'"Checking","","{us(a["date"])}","Somewhere","Fun: Concerts","Fun","Concerts","from ynab","{out(a["amount"])}","$0.00","Cleared"',
        f'"Checking","","{us(b["date"])}","Split shop","Everyday: Groceries","Everyday","Groceries","Split (1/2) food","{out(round(b["amount"] / 2, 2))}","$0.00","Cleared"',
        f'"Checking","","{us(b["date"])}","Split shop","Fun: Shopping","Fun","Shopping","Split (2/2) ","{out(round(b["amount"] - round(b["amount"] / 2, 2), 2))}","$0.00","Cleared"',
        '"Checking","","04/02/2026","Old coffee","Everyday: Dining Out","Everyday","Dining Out","","$4.50","$0.00","Cleared"',
    ])
    plan = "\n".join(['"Month","Category Group/Category","Category Group","Category","Assigned","Activity","Available"',
                      '"Apr 2026","Everyday: Groceries","Everyday","Groceries","$300.00","$0.00","$300.00"',
                      '"Apr 2026","Inflow: Ready to Assign","Inflow","Ready to Assign","$0.00","$0.00","$0.00"'])
    prev = client.post("/api/import/ynab", headers=H, json={"register_csv": register, "plan_csv": plan}).json()
    assert prev["transactions"] == 3 and prev["matched"] == 2 and prev["unmatched"] == 1 and prev["splits"] == 1
    assert prev["new_categories"] == {"Concerts": "Fun"} and prev["assigned_months"] == ["2026-04"]
    assert "Concerts" not in cat_ids(client)                          # preview changes nothing
    client.post("/api/import/ynab", headers=H, json={"register_csv": register, "plan_csv": plan, "apply": True})
    ids = cat_ids(client)
    t = txs(client, days=3650)
    assert t[a["id"]]["category_id"] == ids["Concerts"]
    parts = [x for x in t.values() if x.get("split_of") == b["id"]]
    assert sorted(x["category"] for x in parts) == ["Groceries", "Shopping"]
    assert client.get("/api/moves").json()[0]["label"] == "Imported from YNAB"
    assert client.post("/api/import/ynab", headers=H, json={"register_csv": "nonsense"}).json()["transactions"] == 0
    # older history: the April coffee predates the bank's history, so it can be brought in, once
    prev = client.post("/api/import/ynab", headers=H, json={"register_csv": register}).json()
    acc = prev["accounts"][0]
    assert acc["ynab"] == "Checking" and acc["older"] == 1 and acc["suggested"] == a.get("account_id", acc["suggested"])
    body = {"register_csv": register, "apply": True, "history": {"Checking": acc["suggested"]}}
    assert client.post("/api/import/ynab", headers=H, json=body).json()["history_added"] == 1
    assert client.post("/api/import/ynab", headers=H, json=body).json()["history_added"] == 0
    old = [x for x in txs(client, days=3650).values() if x["date"] == "2026-04-02"]
    assert len(old) == 1 and old[0]["category"] == "Dining Out" and old[0]["amount"] == -4.5


def test_unreview_puts_charge_back_in_review(env):
    from tests.fake_plaid import _tx
    client, state, _ = env
    login(client)
    link(client)
    state["added"] = [_tx(50, 0, "ZXQ HOLDINGS 8812", 42.0)]
    client.post("/api/sync", headers=H)
    t = next(r for r in client.get("/api/transactions?review=true&days=3650").json() if r["id"] == "txn_50")
    ids = cat_ids(client)
    client.patch(f"/api/transactions/{t['id']}", headers=H, json={"category_id": ids["Groceries"]})
    assert t["id"] not in [r["id"] for r in client.get("/api/transactions?review=true&days=3650").json()]
    assert client.post(f"/api/transactions/{t['id']}/unreview", headers=H).status_code == 200
    back = next(r for r in client.get("/api/transactions?review=true&days=3650").json() if r["id"] == t["id"])
    assert back["category_id"] == t["category_id"]
