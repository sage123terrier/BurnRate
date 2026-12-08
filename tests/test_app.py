import os

os.environ["BUDGET_TESTING"] = "1"

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.categorize import auto_category, clean_merchant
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
    for path in ["/api/transactions", "/api/spending", "/api/items", "/api/config"]:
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


def test_link_and_categorize(env):
    client, state, _ = env
    login(client)
    assert link(client)["transactions"] == 9
    t = txs(client)
    assert t["txn_1"]["category"] == "Dining" and t["txn_1"]["amount"] == -14.25  # purchase = money out
    assert t["txn_1"]["merchant"] == "CHIPOTLE"
    assert t["txn_2"]["category"] == "Transportation"
    assert t["txn_3"]["category"] == "Groceries"
    assert t["txn_4"]["category"] == "Transportation"
    assert t["txn_5"]["category"] == "Dining"            # vague Plaid category, keyword fallback
    assert t["txn_6"]["category"] == "Transfers & Payments" and t["txn_6"]["amount"] == 300.0
    assert t["txn_7"]["category"] == "Shopping"
    assert t["txn_8"]["category"] == "Subscriptions"
    assert t["txn_9"]["status"] == "pending"
    assert all(r.url.host == "sandbox.plaid.com" for r, _ in state["requests"])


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


# ---------- categories & charts ----------
def test_change_category_one_and_merchant_rule(env):
    client, *_ = env
    login(client)
    link(client)
    assert client.patch("/api/transactions/txn_7", headers=H, json={"category": "Education"}).status_code == 200
    assert txs(client)["txn_7"]["category"] == "Education" and txs(client)["txn_7"]["edited"]
    client.patch("/api/transactions/txn_3", headers=H, json={"category": "Shopping", "apply_to_merchant": True})
    client.post("/api/sync", headers=H)
    assert txs(client)["txn_3"]["category"] == "Shopping"
    assert client.patch("/api/transactions/txn_3", headers=H, json={"category": "Bogus"}).status_code == 400


def test_spending_excludes_payments(env):
    client, *_ = env
    login(client)
    link(client)
    data = client.get("/api/spending?days=30").json()
    cats = {c["category"]: c["total"] for c in data["by_category"]}
    assert "Transfers & Payments" not in cats
    assert cats["Dining"] == pytest.approx(14.25 + 9.80 + 6.45)
    assert data["total"] == pytest.approx(sum(cats.values()))
    assert len(data["labels"]) == 30
    for s in data["series"]:
        assert sum(s["values"]) == pytest.approx(cats[s["category"]])
    assert client.get("/api/spending?days=90").status_code == 200
    assert client.get("/api/spending?days=365").json()["total"] == pytest.approx(data["total"])


# ---------- unit ----------
def test_normalize_amount():
    assert normalize_amount(12.50) == -12.50
    assert normalize_amount(-300) == 300


def test_clean_merchant():
    assert clean_merchant("TST* BRUEGGERS BAGELS") == "BRUEGGERS BAGELS"
    assert clean_merchant("anything", "Chipotle") == "CHIPOTLE"


def test_auto_category():
    assert auto_category("LYFT RIDE SAT 8PM") == "Transportation"
    assert auto_category("PAYMENT THANK YOU", "FOOD_AND_DRINK") == "Transfers & Payments"
    assert auto_category("X", "FOOD_AND_DRINK", "FOOD_AND_DRINK_GROCERIES") == "Groceries"
    assert auto_category("RANDOM LLC") == "Other"
