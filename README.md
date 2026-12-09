# BurnRate

A small, private budgeting app. It links to your bank through [Plaid](https://plaid.com), pulls every charge, sorts each one into a category (Dining, Transportation, Groceries, …), lets you change any category, and charts your spending.

It runs on your own computer. Your phone uses it as a web app over a private [Tailscale](https://tailscale.com) connection, so your bank data never sits on a public server.

## Features

* Link your bank with Plaid Link. You sign in on the bank's side, so this app never sees your bank password.
* Pulls up to 12 months of history, then syncs every 6 hours, plus a manual **Sync** button
* Categorizes each transaction automatically, using Plaid's category first and then keyword rules
* Lets you change any category with one tap, or apply it to every charge from that merchant ("Always for CHIPOTLE")
* A donut chart by category and a stacked bar chart over time (7 days, 30 days, 90 days, 1 year). Tapping a category filters everything to it.
* Keeps card payments and transfers out of spending totals
* Shows a **Reconnect** button when the bank asks you to sign in again
* Installs on your phone's home screen (PWA)

## Setup

You need Python 3.11 or newer and a free Plaid account (sign up at dashboard.plaid.com and choose **Personal use**).

**Windows:** double-click `start.bat`. On first run it creates the Python environment, installs everything, asks the setup questions, then opens the app in your browser. After that, double-clicking it just starts the app.

**Mac/Linux, or by hand:**

```bash
python3 -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python scripts/setup.py
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Setup asks for your Plaid **client_id** and **secret**, which are under Developers > Keys in the Plaid dashboard. The secret is hidden while you paste it and is saved only in `.env` on your computer.

### 1. Try it with Plaid's test bank

1. Use your **sandbox** secret and choose `sandbox` during setup.
2. Open the app, click **Link bank**, pick any bank, and sign in with username `user_good`, password `pass_good`.

### 2. Connect your real Capital One account

1. Run `python scripts/setup.py` again (in the BurnRate folder, with the environment activated). It keeps your password and data and only updates the Plaid keys. Enter your **production** secret and choose `production`.
2. Restart, click **Link bank**, and pick Capital One. Capital One opens in a pop-up for you to approve.
3. Right after linking, Capital One may still be preparing your history. BurnRate checks again after 30 seconds, 2 minutes and 10 minutes, or you can tap **Sync**.

Sandbox and production use separate database files, so test data never mixes with your real data.

**Plaid's free Trial plan** allows 10 bank links in total, and removing a link does **not** give the slot back. Avoid linking and unlinking for fun; use sandbox for that.

### Run it on an Android phone instead (the phone is the server)

Your phone is always on, so it makes a good home for BurnRate. Your laptop then opens it from the phone.

1. Install **F-Droid** (f-droid.org), then **Termux** from F-Droid. The Play Store version of Termux is outdated.
2. Samsung: Settings → Apps → Termux → Battery → **Unrestricted**, so Android doesn't kill it.
3. Install **Tailscale** on the phone and the laptop, signed in to the same account.
4. In Termux:
   ```bash
   pkg update && pkg upgrade -y
   pkg install -y python git rust python-cryptography gh iproute2
   gh auth login                      # pick GitHub.com, HTTPS, log in with a browser
   gh repo clone sage123terrier/BurnRate ~/BurnRate
   bash ~/BurnRate/scripts/start-phone.sh
   ```
   The first run takes 5–10 minutes while Python packages build, then asks your setup questions.
5. On the phone, open `http://127.0.0.1:8000` in Chrome → ⋮ → **Add to Home screen**.
6. On the laptop, open `http://<phone's Tailscale IP>:8000`. The Tailscale app on the phone shows the IP (starts with 100.).
7. Start it automatically when the phone boots: install **Termux:Boot** from F-Droid, open it once, then in Termux run
   ```bash
   mkdir -p ~/.termux/boot && cp ~/BurnRate/scripts/termux-boot.sh ~/.termux/boot/burnrate && chmod +x ~/.termux/boot/burnrate
   ```
   After that, BurnRate is always running and the home-screen icon just opens it. To update later: `cd ~/BurnRate && git pull`, then restart the phone (or run start-phone.sh).

Only this phone and your Tailscale devices can connect (anyone else on the same Wi-Fi gets refused).

**Notifications:** install **Termux:API** from F-Droid, open it once, then in Termux run `pkg install termux-api`. Allow notifications for Termux:API in Android settings. In BurnRate → Accounts & settings → Notifications, pick what to hear about and tap **Send a test notification**.

### 3. Use it on your phone (laptop as the server)

1. Install [Tailscale](https://tailscale.com/download) on your computer and phone, and sign in to the same account on both.
2. On the computer, run `tailscale serve --bg 8000`. It prints an address like `https://your-pc.tail1234.ts.net`. Only your own devices can reach it.
3. Set `SECURE_COOKIES=true` in `.env` and restart BurnRate.
4. Open that address on your phone, log in, then use **Share → Add to Home Screen**.

The computer has to be on and running BurnRate for the phone to work.

## Security

| Risk | What BurnRate does |
|---|---|
| Someone gets the database file | Plaid access tokens are encrypted with a key that only lives in `.env`. Transactions themselves are not encrypted, so keep your computer protected (BitLocker/FileVault). |
| Someone on your network or the internet | The server listens on `127.0.0.1` only. Your phone reaches it through Tailscale, which is private to your devices and uses HTTPS. |
| Someone guesses your app password | Passwords are hashed with scrypt, and logins lock for 15 minutes after 10 failures. |
| A malicious website acting as you | Cookies are `HttpOnly` and `SameSite=Strict`, changes require a custom header (CSRF guard), and a strict Content Security Policy is set. |
| Secrets leaking to GitHub | `.env`, `secrets/` and `data/` are git-ignored |
| The app moving money | It only requests Plaid's **Transactions** product, which is read-only |
| A token sent somewhere wrong | The Plaid client only talks to `*.plaid.com` and refuses redirects |
| Third-party scripts | Chart.js is bundled in the repo (v4.6.3). The only outside script is Plaid Link, loaded from Plaid's own CDN as Plaid requires. |

Removing a bank in the app also revokes its access at Plaid. You can also see and revoke connections at my.plaid.com.

## Development

```bash
pytest -q
```

Tests use a fake Plaid API, so they never touch a real bank.

## Layout

```
app/
  main.py        web server and API
  plaid.py       read-only Plaid client
  sync.py        pulls accounts and transactions into SQLite
  categorize.py  category rules (edit KEYWORDS to tune)
  security.py    password hashing, sessions, token encryption
  db.py          SQLite schema
static/          the web app (HTML/CSS/JS, Chart.js)
scripts/setup.py setup and updating Plaid keys
start.bat        Windows one-click start
tests/           pytest suite with a fake Plaid
```
