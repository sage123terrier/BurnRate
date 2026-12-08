# BurnRate

A small, private budgeting app. It links to your bank through [Teller](https://teller.io), pulls every charge, sorts each one into a category (Dining, Transportation, Groceries, …), lets you change any category, and charts your spending.

It runs on your own computer. Your phone uses it as a web app over a private [Tailscale](https://tailscale.com) connection, so your bank data never sits on a public server.

## Features

* Link your bank with Teller Connect (you sign in on the bank's side; this app never sees your bank password)
* Pulls the last 12 months of transactions on first link, then syncs every 6 hours plus a manual **Sync** button
* Categorizes each transaction automatically, using Teller's category first and then keyword rules
* Lets you change any category with one tap, or apply it to every charge from that merchant ("Always for CHIPOTLE")
* A donut chart by category, a stacked bar chart over time (7 days, 30 days, 90 days, 1 year), and tapping a category filters everything to it
* Card payments and transfers are kept out of spending totals
* Installs on your phone's home screen (PWA)

## Setup

You need Python 3.11 or newer.

**Windows shortcut:** double-click `start.bat`. On first run it creates the Python environment, installs everything, runs the setup questions, then opens the app in your browser. After that, double-clicking it just starts the app.

**Mac/Linux, or doing it by hand:**

```bash
git clone https://github.com/sage123terrier/BurnRate.git
cd BurnRate
python3 -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python scripts/setup.py        # sets your app password and generates an encryption key
```

### 1. Try it with Teller's fake bank (5 minutes)

1. Sign up at [teller.io/signup](https://teller.io/signup) and copy your **Application ID** (`app_...`) into `.env`.
2. Keep `TELLER_ENVIRONMENT=sandbox`.
3. Run `uvicorn app.main:app --host 127.0.0.1 --port 8000` and open http://127.0.0.1:8000
4. Click **Link bank**, choose any bank, and sign in with username `username`, password `password`.

### 2. Connect your real Capital One account

1. In the Teller dashboard, download your **certificate** and **private key** and save them as `secrets/certificate.pem` and `secrets/private_key.pem`. Then run `chmod 600 secrets/*.pem`.
2. In `.env`, set `TELLER_ENVIRONMENT=development`. This is real data, free, with up to 100 bank links.
3. Restart the server, click **Link bank**, and pick Capital One.
4. **Check one thing after the first sync:** a normal purchase should show as a plain amount like `$14.25`, and your card payment should show green with a `+`. If they're backwards, tell Claude and it's a one-line fix in `app/sync.py` (`normalize_amount`).

### 3. Use it on your phone

1. Install [Tailscale](https://tailscale.com/download) on your computer and phone, and sign in to the same account on both.
2. On the computer, run `tailscale serve --bg 8000`. It prints an address like `https://your-mac.tail1234.ts.net`. Only your own devices can reach it.
3. Set `SECURE_COOKIES=true` in `.env` and restart the server.
4. Open that address on your phone, log in, then use **Share → Add to Home Screen**.

The computer has to be on and running the server for the phone to work.

## Security

| Risk | What this app does |
|---|---|
| Someone gets your database file | Teller tokens are encrypted with a key that lives only in `.env`. The DB file is set to owner-only permissions. Transactions themselves are not encrypted, so protect your computer (FileVault/BitLocker). |
| Someone on your network or the internet | The server listens on `127.0.0.1` only. The phone reaches it through Tailscale, which is private to your devices and uses HTTPS. |
| Someone guesses your app password | The password is hashed with scrypt. Logins lock for 15 minutes after 10 failures. |
| A malicious website tries to act as you | Cookies are `HttpOnly` and `SameSite=Strict`, every change needs a custom header (CSRF guard), and a strict Content Security Policy is set. |
| Leaked secrets on GitHub | `.env`, `secrets/`, `*.pem` and `data/` are all git-ignored. The repo is private. |
| The app moving money | It only calls Teller's read endpoints (`GET /accounts`, `GET .../transactions`). There is no code that can pay or transfer. |
| A token sent somewhere wrong | The Teller client only talks to `api.teller.io` and refuses redirects. |
| Third-party scripts | Chart.js is bundled in the repo (v4.6.3). The only outside script is Teller Connect, loaded from Teller's own CDN as Teller requires. |

To fully disconnect: tap **Remove** in the app, then also revoke "Teller" in Capital One's connected-apps settings.

## Development

```bash
pytest -q
```

Tests use a fake Teller API, so they never touch a real bank.

## Layout

```
app/
  main.py        web server and API
  teller.py      read-only Teller client (mTLS)
  sync.py        pulls accounts and transactions into SQLite
  categorize.py  category rules (edit KEYWORDS to tune)
  security.py    password hashing, sessions, token encryption
  db.py          SQLite schema
static/          the web app (HTML/CSS/JS, Chart.js)
scripts/setup.py one-time setup
tests/           pytest suite with a fake Teller
```
