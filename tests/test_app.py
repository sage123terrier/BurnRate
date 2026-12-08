import os

os.environ["BUDGET_TESTING"] = "1"

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.categorize import auto_category, clean_merchant
from app.config import Settings
from app.main import create_app
from app.security import hash_password, verify_password
from app.sync import normalize_amount
from app.teller import TellerClient
from tests.fake_teller import TOKEN, make_transport

H = {"X-Requested-With": "budget-app"}
PASSWORD = "correct horse battery"


@pytest.fixture
def env(tmp_path):
    state: dict = {}
    settings = Settings(
        teller_application_id="app_test", teller_environment="sandbox",
        teller_cert_path=None, teller_key_path=None,
        encryption_key=Fernet.generate_key().decode(), password_hash=hash_password(PASSWORD),
        db_path=str(tmp_path / "test.db"), sync_interval_hours=0, secure_cookies=False, history_days=365,
    )
    app = create_app(settings, TellerClient(transport=make_transport(state)))
    with TestClient(app) as client:
        yield client, state, settings


def login(client):
    assert client.post("/api/login", json={"password": PASSWORD}, headers=H).status_code == 200


def link(client):
    r = client.post("/api/enrollments", headers=H, json={
        "accessToken": TOKEN, "enrollmentId": "enr_1", "institution": "Capital One"})
    assert r.status_code == 200, r.text
    return r.json()


# ---------- security ----------
def test_password_hashing():
    h = hash_password("hunter2hunter2")
    assert verify_password("hunter2hunter2", h)
    assert not verify_password("wrong", h)
    assert "hunter2" not in h


def test_api_requires_login(env):
    client, *_ = env
    for path in ["/api/transactions", "/api/spending", "/api/enrollments", "/api/config"]:
        assert client.get(path).status_code == 401
    assert client.get("/", follow_redirects=False).status_code == 303


def test_wrong_password_and_rate_limit(env):
    client, *_ = env
    for _ in range(10):
        assert client.post("/api/login", json={"password": "nope"}, headers=H).status_code == 401
    assert client.post("/api/login", json={"password": PASSWORD}, headers=H).status_code == 429


def test_csrf_header_required(env):
    client, *_ = env
    assert client.post("/api/login", json={"password": PASSWORD}).status_code == 403


def test_token_encrypted_at_rest(env):
    client, _, settings = env
    login(client)
    link(client)
    raw = open(settings.db_path, "rb").read()
    assert TOKEN.encode() not in raw


def test_security_headers(env):
    client, *_ = env
    r = client.get("/login")
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"


# ---------- sync & categories ----------
def test_link_and_sync(env):
    client, state, _ = env
    login(client)
    assert link(client)["transactions"] == 9
    txs = {t["id"]: t for t in client.get("/api/transactions?days=30").json()}
    assert txs["txn_1"]["category"] == "Dining"
    assert txs["txn_1"]["amount"] == -14.25          # purchase = money out
    assert txs["txn_2"]["category"] == "Transportation"
    assert txs["txn_4"]["category"] == "Transportation"  # fuel
    assert txs["txn_5"]["category"] == "Dining"          # 'general' falls back to keywords
    assert txs["txn_6"]["category"] == "Transfers & Payments"
    assert txs["txn_6"]["amount"] == 300.0
    assert txs["txn_8"]["category"] == "Subscriptions"
    assert txs["txn_9"]["status"] == "pending"
    # every request went only to Teller's API host
    assert all(r.url.host == "api.teller.io" for r in state["requests"])


def test_resync_is_idempotent(env):
    client, *_ = env
    login(client)
    link(client)
    client.post("/api/sync", headers=H)
    assert len(client.get("/api/transactions?days=30").json()) == 9


def test_change_category_one_and_merchant_rule(env):
    client, *_ = env
    login(client)
    link(client)
    r = client.patch("/api/transactions/txn_7", headers=H, json={"category": "Education"})
    assert r.status_code == 200
    tx = next(t for t in client.get("/api/transactions").json() if t["id"] == "txn_7")
    assert tx["category"] == "Education" and tx["edited"]

    client.patch("/api/transactions/txn_3", headers=H, json={"category": "Shopping", "apply_to_merchant": True})
    client.post("/api/sync", headers=H)  # rule survives a re-sync
    tx = next(t for t in client.get("/api/transactions").json() if t["id"] == "txn_3")
    assert tx["category"] == "Shopping"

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
    # weekly and monthly buckets work too
    assert client.get("/api/spending?days=90").status_code == 200
    assert client.get("/api/spending?days=365").json()["total"] == pytest.approx(data["total"])


def test_revoked_enrollment_is_flagged(env):
    client, state, _ = env
    login(client)
    link(client)
    state["revoked"] = True
    client.post("/api/sync", headers=H)
    links = client.get("/api/enrollments").json()
    assert links[0]["status"] == "error"
    assert "access_token" not in str(links) and TOKEN not in str(links)


def test_remove_enrollment_deletes_data(env):
    client, *_ = env
    login(client)
    link(client)
    client.delete("/api/enrollments/enr_1", headers=H)
    assert client.get("/api/transactions").json() == []


# ---------- unit ----------
def test_normalize_amount():
    assert normalize_amount("12.50", "credit") == -12.50
    assert normalize_amount("-12.50", "depository") == -12.50


def test_clean_merchant():
    assert clean_merchant("TST* BRUEGGERS BAGELS") == "BRUEGGERS BAGELS"
    assert clean_merchant("anything", "Chipotle") == "CHIPOTLE"


def test_auto_category_keywords():
    assert auto_category("LYFT RIDE SAT 8PM", None) == "Transportation"
    assert auto_category("PAYMENT THANK YOU", "dining") == "Transfers & Payments"
    assert auto_category("RANDOM LLC", None) == "Other"
