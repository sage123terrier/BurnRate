"""Check the Plaid keys saved in .env WITHOUT printing them, then test them against Plaid.

Usage:  python scripts/check_keys.py
"""
import re
import sys
from pathlib import Path

import httpx

ENV = Path(__file__).resolve().parent.parent / ".env"


def describe(name: str, value: str, expected_len: int) -> None:
    kind = "hex (good)" if re.fullmatch(r"[0-9a-f]+", value) else "NOT plain hex"
    bad = {repr(c) for c in value if not c.isalnum()}
    print(f"{name}: {len(value)} chars (Plaid uses {expected_len}), {kind}"
          + (f", contains odd characters {sorted(bad)}" if bad else "")
          + (f", starts with '{value[:3]}...'" if name == "PLAID_CLIENT_ID" else ""))


def main() -> None:
    if not ENV.exists():
        sys.exit("No .env file. Run scripts/setup.py first.")
    values = {}
    for line in ENV.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            values[k.strip()] = v.strip()
    cid, secret, env = values.get("PLAID_CLIENT_ID", ""), values.get("PLAID_SECRET", ""), values.get("PLAID_ENV", "")
    print(f"PLAID_ENV: {env!r}")
    describe("PLAID_CLIENT_ID", cid, 24)
    describe("PLAID_SECRET", secret, 30)
    host = "https://production.plaid.com" if env == "production" else "https://sandbox.plaid.com"
    r = httpx.post(f"{host}/link/token/create", json={
        "client_id": cid, "secret": secret, "client_name": "BurnRate", "language": "en",
        "country_codes": ["US"], "user": {"client_user_id": "check"}, "products": ["transactions"]}, timeout=20)
    if r.status_code == 200:
        print(f"Plaid {env}: keys WORK.")
    else:
        e = r.json()
        print(f"Plaid {env}: rejected ({e.get('error_code')}: {e.get('error_message')})")


if __name__ == "__main__":
    main()
