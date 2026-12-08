"""Read-only Teller API client.

Security notes:
  * Talks only to https://api.teller.io, over mutual TLS with your Teller
    app certificate (required for development/production).
  * Uses the per-enrollment access token as HTTP basic-auth username.
  * Never logs tokens. This client only uses GET endpoints, so it cannot
    move money.
"""
from datetime import date

import httpx

BASE_URL = "https://api.teller.io"


class TellerError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code, self.message = status, code, message

    @property
    def enrollment_broken(self) -> bool:
        """True when the bank link needs to be re-done (revoked, expired, MFA, etc.)."""
        return self.status in (401, 403, 404, 410) or self.code.startswith("enrollment.")


class TellerClient:
    def __init__(self, cert_path: str | None = None, key_path: str | None = None,
                 transport: httpx.BaseTransport | None = None):
        cert = (cert_path, key_path) if cert_path and key_path else None
        self._client = httpx.Client(
            base_url=BASE_URL,
            cert=cert,
            timeout=30.0,
            follow_redirects=False,  # never send a token anywhere but api.teller.io
            transport=transport,
            headers={"Accept": "application/json"},
        )

    def close(self) -> None:
        self._client.close()

    def _get(self, token: str, path: str, params: dict | None = None):
        resp = self._client.get(path, params=params, auth=(token, ""))
        if resp.status_code >= 400:
            code, message = "unknown", resp.reason_phrase
            try:
                err = resp.json().get("error", {})
                code, message = err.get("code", code), err.get("message", message)
            except ValueError:
                pass
            raise TellerError(resp.status_code, code, message)
        return resp.json()

    def accounts(self, token: str) -> list[dict]:
        return self._get(token, "/accounts")

    def transactions(self, token: str, account_id: str, start: date, page_size: int = 250) -> list[dict]:
        """All transactions since `start`, following Teller's from_id pagination."""
        out: list[dict] = []
        params: dict = {"count": page_size, "start_date": start.isoformat()}
        while True:
            page = self._get(token, f"/accounts/{account_id}/transactions", params)
            out.extend(page)
            if len(page) < page_size:
                return out
            params = {**params, "from_id": page[-1]["id"]}
