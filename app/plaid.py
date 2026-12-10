"""Read-only Plaid API client.

Security notes:
  * Talks only to https://{sandbox|production}.plaid.com over HTTPS and refuses redirects.
  * Your client_id/secret and each access token are sent in the JSON body, never in URLs or logs.
  * Only the Transactions product is requested, which cannot move money.
"""
import httpx

HOSTS = {"sandbox": "https://sandbox.plaid.com", "production": "https://production.plaid.com"}


class PlaidError(Exception):
    def __init__(self, status: int, error_type: str, code: str, message: str):
        super().__init__(f"{status} {error_type}/{code}: {message}")
        self.status, self.error_type, self.code, self.message = status, error_type, code, message

    @property
    def item_broken(self) -> bool:
        """True when the bank link has to be redone by the user (password changed, consent expired, etc.)."""
        return self.error_type == "ITEM_ERROR" or self.code in {
            "ITEM_LOGIN_REQUIRED", "ITEM_NOT_FOUND", "ACCESS_NOT_GRANTED", "INVALID_ACCESS_TOKEN",
            "USER_PERMISSION_REVOKED", "PENDING_EXPIRATION", "ITEM_LOCKED",
        }


class PlaidClient:
    def __init__(self, client_id: str, secret: str, environment: str = "sandbox",
                 transport: httpx.BaseTransport | None = None):
        if environment not in HOSTS:
            raise ValueError("PLAID_ENV must be sandbox or production")
        self._auth = {"client_id": client_id, "secret": secret}
        self._client = httpx.Client(base_url=HOSTS[environment], timeout=30.0,
                                    follow_redirects=False, transport=transport)

    def close(self) -> None:
        self._client.close()

    def _post(self, path: str, body: dict) -> dict:
        resp = self._client.post(path, json={**self._auth, **body})
        data = resp.json() if resp.content else {}
        if resp.status_code >= 400:
            raise PlaidError(resp.status_code, data.get("error_type", "API_ERROR"),
                             data.get("error_code", "UNKNOWN"), data.get("error_message", resp.reason_phrase))
        return data

    def create_link_token(self, user_id: str, access_token: str | None = None, history_days: int = 365) -> str:
        body = {
            "client_name": "BurnRate",
            "language": "en",
            "country_codes": ["US"],
            "user": {"client_user_id": user_id},
        }
        if access_token:  # "update mode": re-authenticate an existing link
            body["access_token"] = access_token
        else:
            body["products"] = ["transactions"]
            body["transactions"] = {"days_requested": max(30, min(history_days, 730))}
        return self._post("/link/token/create", body)["link_token"]

    def exchange_public_token(self, public_token: str) -> tuple[str, str]:
        data = self._post("/item/public_token/exchange", {"public_token": public_token})
        return data["access_token"], data["item_id"]

    def accounts(self, access_token: str) -> list[dict]:
        return self._post("/accounts/get", {"access_token": access_token})["accounts"]

    def transactions_updated_at(self, access_token: str) -> str | None:
        """When Plaid last pulled transactions from the bank (free; does not trigger a new pull)."""
        status = self._post("/item/get", {"access_token": access_token}).get("status") or {}
        return (status.get("transactions") or {}).get("last_successful_update")

    def sync_transactions(self, access_token: str, cursor: str | None) -> tuple[list, list, list, str]:
        """Follow /transactions/sync pages until has_more is false.

        Returns (added, modified, removed, next_cursor).
        """
        start_cursor = cursor
        for _attempt in range(3):
            added, modified, removed, cur = [], [], [], start_cursor
            try:
                while True:
                    body = {"access_token": access_token, "count": 500}
                    if cur:
                        body["cursor"] = cur
                    page = self._post("/transactions/sync", body)
                    added += page["added"]
                    modified += page["modified"]
                    removed += page["removed"]
                    cur = page["next_cursor"]
                    if not page["has_more"]:
                        return added, modified, removed, cur
            except PlaidError as exc:
                # Plaid asks you to restart the whole pagination if data changed mid-way
                if exc.code != "TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION":
                    raise
        raise PlaidError(500, "API_ERROR", "SYNC_RETRY_EXHAUSTED", "Transactions kept changing during sync")

    def remove_item(self, access_token: str) -> None:
        self._post("/item/remove", {"access_token": access_token})
