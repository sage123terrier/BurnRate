"""A fake Plaid API for tests (no network)."""
import json
from datetime import date, timedelta

import httpx

CLIENT_ID, SECRET = "c" * 24, "s" * 30
PUBLIC_TOKEN, ACCESS_TOKEN, ITEM_ID = "public-sandbox-abc", "access-sandbox-xyz", "item_1"


def _tx(i, days_ago, name, amount, primary=None, detailed=None, merchant=None, pending=False):
    """Plaid convention: positive amount = money out."""
    return {
        "transaction_id": f"txn_{i}", "account_id": "acc_card", "amount": amount,
        "date": (date.today() - timedelta(days=days_ago)).isoformat(),
        "name": name, "merchant_name": merchant, "pending": pending,
        "personal_finance_category": {"primary": primary, "detailed": detailed},
    }


TRANSACTIONS = [
    _tx(1, 1, "CHIPOTLE 1234 WEST LAFAYETTE IN", 14.25, "FOOD_AND_DRINK", "FOOD_AND_DRINK_FAST_FOOD", "Chipotle"),
    _tx(2, 2, "UBER *TRIP HELP.UBER.COM", 23.10, "TRANSPORTATION", "TRANSPORTATION_TAXIS_AND_RIDE_SHARES", "Uber"),
    _tx(3, 3, "KROGER #0912", 62.40, "FOOD_AND_DRINK", "FOOD_AND_DRINK_GROCERIES", "Kroger"),
    _tx(4, 4, "SHELL OIL 57444", 41.00, "TRANSPORTATION", "TRANSPORTATION_GAS"),
    _tx(5, 5, "TST* BRUEGGERS BAGELS", 9.80, "GENERAL_SERVICES", "GENERAL_SERVICES_OTHER_GENERAL_SERVICES"),
    _tx(6, 6, "CAPITAL ONE AUTOPAY PYMT", -300.00, "LOAN_PAYMENTS", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT"),
    _tx(7, 8, "AMAZON MKTPL*2K4", 35.99, "GENERAL_MERCHANDISE", "GENERAL_MERCHANDISE_ONLINE_MARKETPLACES", "Amazon"),
    _tx(8, 10, "SPOTIFY USA", 11.99, "ENTERTAINMENT", "ENTERTAINMENT_MUSIC_AND_AUDIO", "Spotify"),
    _tx(9, 0, "STARBUCKS STORE 1123", 6.45, None, None, "Starbucks", pending=True),
]

ACCOUNTS = [{"account_id": "acc_card", "name": "Quicksilver", "official_name": "Capital One Quicksilver",
             "mask": "4417", "type": "credit", "subtype": "credit card"}]


def make_transport(state: dict | None = None, page_size: int = 4) -> httpx.MockTransport:
    """state keys: 'requests' (log), 'broken' (simulate ITEM_LOGIN_REQUIRED), 'removed_ids', 'mutate_once'."""
    state = state if state is not None else {}

    def err(code, etype="ITEM_ERROR", status=400):
        return httpx.Response(status, json={"error_type": etype, "error_code": code, "error_message": code})

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        state.setdefault("requests", []).append((request, body))
        if body.get("client_id") != CLIENT_ID or body.get("secret") != SECRET:
            return err("INVALID_API_KEYS", "INVALID_INPUT")
        path = request.url.path
        if path == "/link/token/create":
            return httpx.Response(200, json={"link_token": "link-sandbox-123"})
        if path == "/item/public_token/exchange":
            if body["public_token"] != PUBLIC_TOKEN:
                return err("INVALID_PUBLIC_TOKEN", "INVALID_INPUT")
            return httpx.Response(200, json={"access_token": ACCESS_TOKEN, "item_id": ITEM_ID})
        if body.get("access_token") != ACCESS_TOKEN:
            return err("INVALID_ACCESS_TOKEN", "INVALID_INPUT")
        if state.get("broken"):
            return err("ITEM_LOGIN_REQUIRED")
        if path == "/accounts/get":
            return httpx.Response(200, json={"accounts": ACCOUNTS})
        if path == "/item/get":
            return httpx.Response(200, json={"item": {}, "status": {"transactions": {"last_successful_update": "2026-12-10T08:02:00Z"}}})
        if path == "/item/remove":
            state["item_removed"] = True
            return httpx.Response(200, json={})
        if path == "/transactions/sync":
            cursor = body.get("cursor")
            if state.pop("mutate_once", False) and cursor:
                return err("TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION", "TRANSACTIONS_ERROR")
            if cursor == "done":  # incremental sync after initial pull
                removed = [{"transaction_id": t, "account_id": "acc_card"} for t in state.pop("removed_ids", [])]
                return httpx.Response(200, json={"added": state.pop("added", []), "modified": [], "removed": removed,
                                                 "next_cursor": "done", "has_more": False})
            start = int(cursor or 0)
            page = TRANSACTIONS[start:start + page_size]
            end = start + len(page)
            more = end < len(TRANSACTIONS)
            return httpx.Response(200, json={"added": page, "modified": [], "removed": [],
                                             "next_cursor": str(end) if more else "done", "has_more": more})
        return err("NOT_FOUND", "INVALID_REQUEST", 404)

    return httpx.MockTransport(handler)
