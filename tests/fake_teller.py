"""A fake Teller API for tests (no network)."""
import json
from datetime import date, timedelta

import httpx

TOKEN = "token_test123"


def _tx(i, days_ago, desc, amount, category=None, counterparty=None, status="posted"):
    return {
        "id": f"txn_{i}", "account_id": "acc_card", "amount": amount,
        "date": (date.today() - timedelta(days=days_ago)).isoformat(),
        "description": desc, "status": status, "type": "card_payment",
        "details": {"category": category, "processing_status": "complete",
                    "counterparty": {"name": counterparty, "type": "organization"}},
    }


# Credit card: Teller reports purchases as positive amounts
TRANSACTIONS = [
    _tx(1, 1, "CHIPOTLE 1234 WEST LAFAYETTE IN", "14.25", "dining", "CHIPOTLE"),
    _tx(2, 2, "UBER *TRIP HELP.UBER.COM", "23.10", "transportation", "UBER"),
    _tx(3, 3, "KROGER #0912", "62.40", "groceries", "KROGER"),
    _tx(4, 4, "SHELL OIL 57444", "41.00", "fuel", None),
    _tx(5, 5, "TST* BRUEGGERS BAGELS", "9.80", "general", None),
    _tx(6, 6, "CAPITAL ONE AUTOPAY PYMT", "-300.00", "general", None),
    _tx(7, 8, "AMAZON MKTPL*2K4", "35.99", "shopping", "AMAZON"),
    _tx(8, 10, "SPOTIFY USA", "11.99", "software", "SPOTIFY"),
    _tx(9, 0, "STARBUCKS STORE 1123", "6.45", None, None, status="pending"),
]

ACCOUNTS = [{
    "id": "acc_card", "name": "Quicksilver", "type": "credit", "subtype": "credit_card",
    "last_four": "4417", "institution": {"id": "capital_one", "name": "Capital One"},
    "enrollment_id": "enr_1",
}]


def make_transport(state: dict | None = None) -> httpx.MockTransport:
    state = state if state is not None else {}

    def handler(request: httpx.Request) -> httpx.Response:
        state.setdefault("requests", []).append(request)
        if state.get("revoked"):
            return httpx.Response(404, json={"error": {"code": "enrollment.disconnected", "message": "gone"}})
        auth = request.headers.get("authorization", "")
        import base64
        expected = "Basic " + base64.b64encode(f"{TOKEN}:".encode()).decode()
        if auth != expected:
            return httpx.Response(401, json={"error": {"code": "unauthorized", "message": "bad token"}})
        if request.url.path == "/accounts":
            return httpx.Response(200, json=ACCOUNTS)
        if request.url.path == "/accounts/acc_card/transactions":
            count = int(request.url.params.get("count", 250))
            items = TRANSACTIONS
            from_id = request.url.params.get("from_id")
            if from_id:
                idx = next(i for i, t in enumerate(items) if t["id"] == from_id)
                items = items[idx + 1:]
            return httpx.Response(200, content=json.dumps(items[:count]))
        return httpx.Response(404, json={"error": {"code": "not_found", "message": "nope"}})

    return httpx.MockTransport(handler)
