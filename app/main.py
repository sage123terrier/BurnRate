"""Budget app server.

Run:  uvicorn app.main:app --host 127.0.0.1 --port 8000
"""
import asyncio
import ipaddress
import json
import logging
import os
import secrets
from contextlib import asynccontextmanager
from datetime import date, timedelta

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import budget, notify, schedule, ynab_import
from . import db as dbmod
from .budget import r2
from .config import ROOT, Settings, load_settings
from .security import LoginLimiter, Sessions, TokenVault, verify_password
from .plaid import PlaidClient, PlaidError
from .sync import ensure_card_category, save_item, sync_all, sync_item

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("burnrate")

STATIC = ROOT / "static"
COOKIE = "budget_session"

CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self' https://cdn.plaid.com",
    "frame-src https://cdn.plaid.com https://*.plaid.com",
    "connect-src 'self' https://*.plaid.com",
    "img-src 'self' data: https://*.plaid.com",
    "style-src 'self' 'unsafe-inline'",
    "frame-ancestors 'none'",
    "base-uri 'none'",
    "form-action 'self'",
])

# Category expression used everywhere: manual edit > merchant rule > automatic
CAT_SQL = "COALESCE(t.user_category, r.category, t.auto_category)"
TX_FROM = "transactions t LEFT JOIN merchant_rules r ON r.merchant = t.merchant JOIN accounts a ON a.id = t.account_id"


class LoginBody(BaseModel):
    password: str = Field(max_length=200)


class LinkBody(BaseModel):
    public_token: str = Field(min_length=5, max_length=500)
    institution: str = Field(default="Bank", max_length=200)


class ScheduledBody(BaseModel):
    payee: str = Field(min_length=1, max_length=80)
    amount: float = Field(ge=-1e9, le=1e9)
    category_id: int | None = None
    next_date: date
    frequency: str = "monthly"
    memo: str | None = Field(default=None, max_length=200)


class PayeeBody(BaseModel):
    name: str = Field(max_length=80)


class PiggyBody(BaseModel):
    name: str = Field(default="Internship Piggy Bank", min_length=1, max_length=60)
    amount: float = Field(default=0, ge=0, le=1e9)
    release_amount: float | None = Field(default=None, ge=0, le=1e9)
    release_mode: str = "fixed"
    category_id: int | None = None   # turn this existing category into the piggy bank


class PiggyEditBody(BaseModel):
    release_amount: float | None = Field(default=None, ge=0, le=1e9)
    release_mode: str = "fixed"


class AmountBody(BaseModel):
    amount: float = Field(ge=-1e9, le=1e9)


class MoveBody(BaseModel):
    from_id: int | None = None
    to_id: int | None = None
    amount: float = Field(gt=0, le=1e9)


class NameBody(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class GroupBody(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    hidden: bool | None = None
    collapsed: bool | None = None
    sort: int | None = None


class NewCategoryBody(BaseModel):
    group_id: int
    name: str = Field(min_length=1, max_length=60)


class CategoryEditBody(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    group_id: int | None = None
    hidden: bool | None = None
    sort: int | None = None
    target_type: str | None = None
    target_amount: float | None = Field(default=None, ge=0, le=1e9)
    target_date: str | None = Field(default=None, max_length=10)
    note: str | None = Field(default=None, max_length=2000)
    snoozed: str | None = Field(default=None, max_length=7)


class AutoBody(BaseModel):
    mode: str = "underfunded"
    ids: list[int] | None = None


class NoteBody(BaseModel):
    note: str = Field(default="", max_length=2000)


class CollapseBody(BaseModel):
    collapsed: bool


class TxEditBody(BaseModel):
    category_id: int | None = None
    apply_to_merchant: bool = False
    memo: str | None = None


class SplitPart(BaseModel):
    category_id: int
    amount: float
    memo: str | None = None


class SplitBody(BaseModel):
    parts: list[SplitPart]


class NewAccountBody(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    type: str = "depository"
    tracking: bool = False
    balance: float = Field(default=0, ge=-1e12, le=1e12)


class ReconcileBody(BaseModel):
    balance: float = Field(ge=-1e12, le=1e12)
    adjust: bool = False


class OwedPart(BaseModel):
    person: str = Field(min_length=1, max_length=40)
    amount: float = Field(gt=0, le=1e9)


class OwedBody(BaseModel):
    owed: list[OwedPart]


class SettleBody(BaseModel):
    ids: list[int]
    tx_id: str | None = None


class YnabImportBody(BaseModel):
    register_csv: str | None = Field(default=None, max_length=30_000_000)
    plan_csv: str | None = Field(default=None, max_length=30_000_000)
    apply: bool = False
    history: dict[str, str] | None = None


class NewTxBody(BaseModel):
    account_id: str = "manual"
    date: date
    payee: str = Field(min_length=1, max_length=80)
    amount: float = Field(ge=-1e9, le=1e9)
    category_id: int | None = None
    memo: str | None = Field(default=None, max_length=200)


def create_app(settings: Settings | None = None, plaid: PlaidClient | None = None) -> FastAPI:
    settings = settings or load_settings()
    conn = dbmod.connect(settings.db_path)
    vault = TokenVault(settings.encryption_key)
    client = plaid or PlaidClient(settings.plaid_client_id, settings.plaid_secret, settings.plaid_env)
    sessions, limiter = Sessions(), LoginLimiter()
    sync_lock = asyncio.Lock()
    background: set[asyncio.Task] = set()

    def setting(key, default):
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    async def run_sync(item_id: str | None = None):
        async with sync_lock:
            if item_id:
                result = await asyncio.to_thread(sync_item, conn, vault, client, item_id)
            else:
                result = await asyncio.to_thread(sync_all, conn, vault, client)
            await asyncio.to_thread(notify.run, conn, setting("notify", "unsure"))
            return result

    async def periodic_sync():
        # checks once a minute so a changed "sync every" setting applies without a restart
        last = asyncio.get_running_loop().time()
        while True:
            await asyncio.sleep(60)
            try:
                if notify.digest_due(conn, setting("digest", True)):
                    conn.execute("INSERT INTO settings VALUES ('digest_last', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                                 (json.dumps(date.today().isoformat()),))
                    conn.commit()
                    await asyncio.to_thread(notify.send_digest, conn)
            except Exception:
                log.exception("Weekly summary failed")
            hours = float(setting("sync_hours", settings.sync_interval_hours) or settings.sync_interval_hours)
            if asyncio.get_running_loop().time() - last < hours * 3600:
                continue
            last = asyncio.get_running_loop().time()
            try:
                log.info("Scheduled sync: %s", await run_sync())
            except Exception:  # keep the loop alive no matter what
                log.exception("Scheduled sync failed")

    @asynccontextmanager
    async def lifespan(_app):
        task = asyncio.create_task(periodic_sync()) if settings.sync_interval_hours > 0 else None
        yield
        if task:
            task.cancel()
        for t in background:
            t.cancel()
        client.close()
        conn.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    allowed = [ipaddress.ip_network(n.strip()) for n in os.environ.get(
        "ALLOWED_CLIENTS", "127.0.0.1/32,::1/128,100.64.0.0/10,fd7a:115c:a1e0::/48").split(",") if n.strip()]

    @app.middleware("http")
    async def only_my_devices(request: Request, call_next):
        # This device plus Tailscale addresses only; anyone else on the same Wi-Fi is refused
        try:
            ip = ipaddress.ip_address(request.client.host if request.client else "")
        except ValueError:
            ip = None
        if ip is None and request.client and request.client.host == "testclient":
            return await call_next(request)
        if ip is None or not any(ip in n for n in allowed):
            return JSONResponse({"detail": "Not allowed from this network"}, status_code=403)
        return await call_next(request)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        # Simple CSRF guard: state-changing API calls must come from our own JS
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.url.path.startswith("/api/"):
            if request.headers.get("x-requested-with") != "budget-app":
                return JSONResponse({"detail": "Missing CSRF header"}, status_code=403)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        elif request.url.path.startswith("/static/"):
            # always check for a newer app.js/styles.css after an update (unchanged files still come back as 304)
            response.headers["Cache-Control"] = "no-cache"
        return response

    def require_login(request: Request):
        if not sessions.valid(request.cookies.get(COOKIE)):
            raise HTTPException(status_code=401, detail="Not logged in")

    auth = [Depends(require_login)]

    # ---------- pages ----------
    @app.get("/")
    def index(request: Request):
        if not sessions.valid(request.cookies.get(COOKIE)):
            return RedirectResponse("/login", status_code=303)
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/login")
    def login_page():
        return FileResponse(STATIC / "login.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/manifest.webmanifest")
    def manifest():
        return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")

    # ---------- auth ----------
    @app.post("/api/login")
    def login(body: LoginBody, response: Response):
        if limiter.blocked():
            raise HTTPException(status_code=429, detail="Too many attempts. Try again in 15 minutes.")
        if not verify_password(body.password, settings.password_hash):
            limiter.record_failure()
            raise HTTPException(status_code=401, detail="Wrong password")
        response.set_cookie(COOKIE, sessions.create(), httponly=True, samesite="strict",
                            secure=settings.secure_cookies, max_age=Sessions.TTL_SECONDS)
        return {"ok": True}

    @app.post("/api/logout")
    def logout(request: Request, response: Response):
        sessions.destroy(request.cookies.get(COOKIE))
        response.delete_cookie(COOKIE)
        return {"ok": True}

    # ---------- bank links ----------
    @app.get("/api/config", dependencies=auth)
    def config():
        return {"environment": settings.plaid_env}

    @app.post("/api/link-token", dependencies=auth)
    def link_token(item_id: str | None = None):
        """Start Plaid Link. With item_id, re-authenticates an existing link ("update mode")."""
        access_token = None
        if item_id:
            row = conn.execute("SELECT token_encrypted FROM items WHERE id = ?", (item_id,)).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="Unknown bank link")
            access_token = vault.decrypt(row["token_encrypted"])
        try:
            token = client.create_link_token("burnrate-owner", access_token, settings.history_days)
        except PlaidError as exc:
            log.warning("Plaid refused link token: %s / %s: %s", exc.error_type, exc.code, exc.message)
            raise HTTPException(status_code=502, detail=f"Plaid: {exc.code}: {exc.message}")
        return {"link_token": token}

    @app.get("/api/items", dependencies=auth)
    def items():
        rows = conn.execute(
            "SELECT i.id, i.institution, i.status, i.status_detail, i.last_synced_at, i.bank_updated_at, "
            "(SELECT MAX(t.date) FROM transactions t JOIN accounts a ON a.id = t.account_id WHERE a.item_id = i.id) AS newest "
            "FROM items i ORDER BY i.created_at"
        ).fetchall()
        return [dict(r) for r in rows]

    @app.post("/api/items", dependencies=auth)
    async def add_item(body: LinkBody):
        try:
            access_token, item_id = client.exchange_public_token(body.public_token)
        except PlaidError as exc:
            raise HTTPException(status_code=502, detail=f"Plaid: {exc.message}")
        save_item(conn, vault, item_id, body.institution, access_token)

        async def follow_up_syncs():
            # Right after linking, the bank is often still preparing history. Check back a few times.
            for delay in (30, 120, 600):
                await asyncio.sleep(delay)
                try:
                    await run_sync(item_id)
                except Exception:
                    log.exception("Follow-up sync failed")

        t = asyncio.create_task(follow_up_syncs())
        background.add(t)
        t.add_done_callback(background.discard)
        try:
            count = await run_sync(item_id)
        except PlaidError as exc:
            raise HTTPException(status_code=502, detail=f"Linked, but the first sync failed: {exc.message}")
        return {"ok": True, "transactions": count}

    @app.post("/api/items/{item_id}/reconnected", dependencies=auth)
    async def item_reconnected(item_id: str):
        conn.execute("UPDATE items SET status='ok', status_detail=NULL WHERE id = ?", (item_id,))
        conn.commit()
        try:
            await run_sync(item_id)
        except PlaidError as exc:
            raise HTTPException(status_code=502, detail=f"Sync failed: {exc.message}")
        return {"ok": True}

    @app.delete("/api/items/{item_id}", dependencies=auth)
    def remove_item(item_id: str):
        row = conn.execute("SELECT token_encrypted FROM items WHERE id = ?", (item_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Unknown bank link")
        try:  # revoke the token at Plaid so it can never be used again
            client.remove_item(vault.decrypt(row["token_encrypted"]))
        except PlaidError as exc:
            log.warning("Plaid item/remove failed (%s); deleting locally anyway", exc.code)
        conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
        conn.commit()
        return {"ok": True}

    @app.post("/api/sync", dependencies=auth)
    async def sync_now():
        return await run_sync()

    # ---------- plan ----------
    def month_param(month: str | None) -> str:
        if month and len(month) == 7 and month[4] == "-":
            return month
        return budget.this_month()

    @app.get("/api/plan", dependencies=auth)
    def get_plan(month: str | None = None):
        budget.release_reserves(conn)
        return budget.plan(conn, month_param(month))

    @app.put("/api/plan/{month}/{cid}", dependencies=auth)
    def put_assigned(month: str, cid: int, body: AmountBody):
        budget.set_assigned(conn, month_param(month), cid, body.amount)
        conn.commit()
        return budget.plan(conn, month_param(month))

    @app.post("/api/plan/{month}/move", dependencies=auth)
    def move_money(month: str, body: MoveBody):
        budget.move(conn, month_param(month), body.from_id, body.to_id, body.amount)
        return budget.plan(conn, month_param(month))

    @app.post("/api/plan/{month}/auto-assign", dependencies=auth)
    def auto_assign(month: str, body: AutoBody | None = None):
        body = body or AutoBody()
        try:
            budget.auto_assign(conn, month_param(month), body.mode, body.ids or None)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        return budget.plan(conn, month_param(month))

    # ---------- piggy bank (a reserve that pays you a monthly allowance) ----------
    @app.post("/api/piggy", dependencies=auth)
    def add_piggy(body: PiggyBody):
        if body.release_mode not in ("fixed", "avg_spent"):
            raise HTTPException(400, "Unknown release option")
        if body.category_id is not None:
            cur = conn.execute("SELECT id FROM categories WHERE id = ? AND kind = 'budget' AND reserve = 0", (body.category_id,)).fetchone()
            if not cur:
                raise HTTPException(404, "That category can't be a piggy bank")
            cid = cur["id"]
            conn.execute("UPDATE categories SET name = ?, reserve = 1, release_amount = ?, release_mode = ?, hidden = 0 WHERE id = ?",
                         (body.name.strip(), body.release_amount, body.release_mode, cid))
        else:
            g = conn.execute("SELECT id FROM groups WHERE name = 'Savings' AND system = 0").fetchone()
            gid = g["id"] if g else conn.execute("INSERT INTO groups (name, sort) VALUES ('Savings', -1)").lastrowid
            cid = conn.execute("INSERT INTO categories (group_id, name, kind, reserve, release_amount, release_mode) "
                               "VALUES (?, ?, 'budget', 1, ?, ?)", (gid, body.name.strip(), body.release_amount, body.release_mode)).lastrowid
        m = budget.this_month()
        # this month's allowance comes out of what you put in, so mark it released now
        conn.execute("INSERT OR IGNORE INTO reserve_releases VALUES (?, ?, 0)", (m, cid))
        conn.commit()
        if body.amount:
            budget.move(conn, m, None, cid, body.amount)
        return budget.plan(conn, m)

    @app.put("/api/piggy/{cid}", dependencies=auth)
    def edit_piggy(cid: int, body: PiggyEditBody):
        if body.release_mode not in ("fixed", "avg_spent"):
            raise HTTPException(400, "Unknown release option")
        conn.execute("UPDATE categories SET release_amount = ?, release_mode = ? WHERE id = ? AND reserve = 1",
                     (body.release_amount, body.release_mode, cid))
        conn.commit()
        return {"ok": True}

    @app.post("/api/piggy/{cid}/skip", dependencies=auth)
    def skip_piggy(cid: int):
        """Put this month's release back in the piggy bank."""
        m = budget.this_month()
        r = conn.execute("SELECT amount FROM reserve_releases WHERE month = ? AND category_id = ?", (m, cid)).fetchone()
        if r and r["amount"]:
            budget.apply_changes(conn, "Skipped piggy bank release", [(m, cid, budget.get_assigned(conn, m, cid) + r["amount"])])
            conn.execute("UPDATE reserve_releases SET amount = 0 WHERE month = ? AND category_id = ?", (m, cid))
            conn.commit()
        return budget.plan(conn, m)

    # ---------- payees and rules ----------
    @app.get("/api/rules", dependencies=auth)
    def list_rules():
        merchants = conn.execute(
            "SELECT m.merchant, pn.name AS payee_name, r.category_id, c.name AS category, "
            "(SELECT COUNT(*) FROM transactions t WHERE t.merchant = m.merchant AND t.is_split = 0) AS count "
            "FROM (SELECT merchant FROM merchant_rules UNION SELECT merchant FROM payee_names) m "
            "LEFT JOIN merchant_rules r ON r.merchant = m.merchant LEFT JOIN payee_names pn ON pn.merchant = m.merchant "
            "LEFT JOIN categories c ON c.id = r.category_id ORDER BY COALESCE(pn.name, m.merchant)").fetchall()
        return [dict(r) for r in merchants]

    @app.put("/api/payees/{merchant}", dependencies=auth)
    def rename_payee(merchant: str, body: PayeeBody):
        name = body.name.strip()
        if name:
            conn.execute("INSERT INTO payee_names VALUES (?, ?) ON CONFLICT(merchant) DO UPDATE SET name = excluded.name", (merchant, name))
        else:
            conn.execute("DELETE FROM payee_names WHERE merchant = ?", (merchant,))
        conn.commit()
        return {"ok": True}

    @app.delete("/api/rules/{merchant}", dependencies=auth)
    def delete_rule(merchant: str):
        conn.execute("DELETE FROM merchant_rules WHERE merchant = ?", (merchant,))
        conn.commit()
        return {"ok": True}

    # ---------- scheduled transactions ----------
    def _check_sched(body: ScheduledBody):
        if body.frequency not in schedule.FREQUENCIES:
            raise HTTPException(400, "Unknown frequency")
        if body.category_id is not None and not conn.execute("SELECT 1 FROM categories WHERE id = ?", (body.category_id,)).fetchone():
            raise HTTPException(400, "Unknown category")

    @app.get("/api/scheduled", dependencies=auth)
    def list_scheduled(days: int = 45):
        schedule.roll_forward(conn)
        items = [dict(r) for r in conn.execute("SELECT s.*, c.name AS category FROM scheduled s LEFT JOIN categories c "
                                               "ON c.id = s.category_id ORDER BY s.next_date, s.payee")]
        today = date.today()
        return {"items": items, "upcoming": schedule.upcoming(conn, today, today + timedelta(days=max(1, min(days, 400))))}

    @app.post("/api/scheduled", dependencies=auth)
    def add_scheduled(body: ScheduledBody):
        _check_sched(body)
        cur = conn.execute("INSERT INTO scheduled (payee, amount, category_id, next_date, frequency, memo) VALUES (?, ?, ?, ?, ?, ?)",
                           (body.payee, r2(body.amount), body.category_id, body.next_date.isoformat(), body.frequency, body.memo))
        conn.commit()
        return {"id": cur.lastrowid}

    @app.put("/api/scheduled/{sid}", dependencies=auth)
    def edit_scheduled(sid: int, body: ScheduledBody):
        _check_sched(body)
        conn.execute("UPDATE scheduled SET payee = ?, amount = ?, category_id = ?, next_date = ?, frequency = ?, memo = ? WHERE id = ?",
                     (body.payee, r2(body.amount), body.category_id, body.next_date.isoformat(), body.frequency, body.memo, sid))
        conn.commit()
        return {"ok": True}

    @app.delete("/api/scheduled/{sid}", dependencies=auth)
    def delete_scheduled(sid: int):
        conn.execute("DELETE FROM scheduled WHERE id = ?", (sid,))
        conn.commit()
        return {"ok": True}

    @app.post("/api/undo", dependencies=auth)
    def undo():
        return {"changed": budget.undo(conn)}

    @app.post("/api/redo", dependencies=auth)
    def redo():
        return {"changed": budget.redo(conn)}

    @app.get("/api/moves", dependencies=auth)
    def moves():
        return budget.recent_moves(conn)

    @app.put("/api/notes/{month}", dependencies=auth)
    def month_note(month: str, body: NoteBody):
        conn.execute("INSERT INTO month_notes VALUES (?, ?) ON CONFLICT(month) DO UPDATE SET note = excluded.note",
                     (month_param(month), body.note))
        conn.commit()
        return {"ok": True}

    @app.post("/api/groups/collapse", dependencies=auth)
    def collapse_all(body: CollapseBody):
        conn.execute("UPDATE groups SET collapsed = ?", (int(body.collapsed),))
        conn.commit()
        return {"ok": True}

    @app.patch("/api/accounts/{account_id}", dependencies=auth)
    def rename_account(account_id: str, body: NameBody):
        conn.execute("UPDATE accounts SET nickname = ? WHERE id = ?", (body.name, account_id))
        conn.commit()
        return {"ok": True}

    def _balance(account_id: str) -> float:
        row = next((a for a in accounts() if a["id"] == account_id), None)
        if row is None:
            raise HTTPException(404, "Account not found")
        return row["balance"]

    @app.post("/api/accounts", dependencies=auth)
    def add_account(body: NewAccountBody):
        if body.type not in ("depository", "credit", "loan", "investment", "other"):
            raise HTTPException(400, "Unknown account type")
        aid = "acct_" + secrets.token_hex(6)
        tracking = body.tracking or body.type in ("loan", "investment")
        conn.execute("INSERT INTO accounts (id, name, type, institution, tracking) VALUES (?, ?, ?, 'Manual', ?)",
                     (aid, body.name.strip(), body.type, int(tracking)))
        if body.type == "credit" and not tracking:
            ensure_card_category(conn, aid, body.name.strip(), None)
        if body.balance:
            income = conn.execute("SELECT id FROM categories WHERE kind = 'income' ORDER BY id LIMIT 1").fetchone()
            conn.execute("INSERT INTO transactions (id, account_id, date, description, merchant, amount, status, auto_key, "
                         "category_id, manual, reconciled) VALUES (?, ?, ?, 'Starting balance', 'STARTING BALANCE', ?, 'posted', 'manual', ?, 1, 1)",
                         ("manual_" + secrets.token_hex(8), aid, date.today().isoformat(), r2(body.balance),
                          None if tracking or not income else income["id"]))
        conn.commit()
        return {"id": aid}

    @app.delete("/api/accounts/{account_id}", dependencies=auth)
    def delete_account(account_id: str):
        acct = conn.execute("SELECT item_id FROM accounts WHERE id = ?", (account_id,)).fetchone()
        if acct is None or acct["item_id"] is not None or account_id == "manual":
            raise HTTPException(400, "Only accounts you created can be deleted here")
        conn.execute("DELETE FROM transactions WHERE account_id = ?", (account_id,))
        conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
        conn.commit()
        return {"ok": True}

    @app.post("/api/accounts/{account_id}/reconcile", dependencies=auth)
    def reconcile(account_id: str, body: ReconcileBody):
        """Compare our balance with the bank's. If they match (or you accept an adjustment), lock posted rows."""
        ours = _balance(account_id)
        diff = r2(body.balance - ours)
        if abs(diff) >= 0.005:
            if not body.adjust:
                return {"ok": False, "difference": diff, "balance": r2(ours)}
            acct = conn.execute("SELECT item_id, tracking FROM accounts WHERE id = ?", (account_id,)).fetchone()
            if acct["item_id"] is not None:
                raise HTTPException(400, "Bank-linked balances come from your bank; sync instead")
            income = conn.execute("SELECT id FROM categories WHERE kind = 'income' ORDER BY id LIMIT 1").fetchone()
            conn.execute("INSERT INTO transactions (id, account_id, date, description, merchant, amount, status, auto_key, "
                         "category_id, manual) VALUES (?, ?, ?, 'Balance adjustment', 'BALANCE ADJUSTMENT', ?, 'posted', 'manual', ?, 1)",
                         ("manual_" + secrets.token_hex(8), account_id, date.today().isoformat(), diff,
                          None if acct["tracking"] or not income else income["id"]))
        conn.execute("UPDATE transactions SET reconciled = 1 WHERE account_id = ? AND COALESCE(status, 'posted') != 'pending'", (account_id,))
        conn.execute("UPDATE accounts SET reconciled_at = datetime('now') WHERE id = ?", (account_id,))
        conn.commit()
        return {"ok": True, "difference": diff, "balance": r2(body.balance)}

    # ---------- categories ----------
    @app.get("/api/categories", dependencies=auth)
    def categories():
        groups = [dict(g) for g in conn.execute("SELECT id, name, hidden FROM groups ORDER BY sort, id")]
        cats = [dict(c) for c in conn.execute("SELECT id, group_id, name, kind, hidden FROM categories ORDER BY sort, id")]
        return {"groups": groups, "categories": cats}

    @app.post("/api/groups", dependencies=auth)
    def add_group(body: NameBody):
        sort = conn.execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM groups").fetchone()[0]
        gid = conn.execute("INSERT INTO groups (name, sort) VALUES (?, ?)", (body.name, sort)).lastrowid
        conn.commit()
        return {"id": gid}

    @app.patch("/api/groups/{gid}", dependencies=auth)
    def edit_group(gid: int, body: GroupBody):
        for field in ("name", "hidden", "sort", "collapsed"):
            value = getattr(body, field)
            if value is not None:
                conn.execute(f"UPDATE groups SET {field} = ? WHERE id = ?", (value, gid))
        conn.commit()
        return {"ok": True}

    @app.delete("/api/groups/{gid}", dependencies=auth)
    def delete_group(gid: int):
        if conn.execute("SELECT 1 FROM categories WHERE group_id = ?", (gid,)).fetchone():
            raise HTTPException(400, "Move or delete its categories first")
        conn.execute("DELETE FROM groups WHERE id = ?", (gid,))
        conn.commit()
        return {"ok": True}

    @app.post("/api/categories", dependencies=auth)
    def add_category(body: NewCategoryBody):
        sort = conn.execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM categories WHERE group_id = ?", (body.group_id,)).fetchone()[0]
        cid = conn.execute("INSERT INTO categories (group_id, name, sort) VALUES (?, ?, ?)", (body.group_id, body.name, sort)).lastrowid
        conn.commit()
        return {"id": cid}

    @app.patch("/api/categories/{cid}", dependencies=auth)
    def edit_category(cid: int, body: CategoryEditBody):
        data = body.model_dump(exclude_unset=True)
        if data.get("target_type") not in (None, "monthly", "weekly", "yearly", "by_date", "balance"):
            raise HTTPException(400, "Bad target type")
        for field, value in data.items():
            conn.execute(f"UPDATE categories SET {field} = ? WHERE id = ?", (value, cid))
        conn.commit()
        return {"ok": True}

    @app.delete("/api/categories/{cid}", dependencies=auth)
    def remove_category(cid: int, move_to: int):
        kinds = {r["id"]: r["kind"] for r in conn.execute("SELECT id, kind FROM categories WHERE id IN (?, ?)", (cid, move_to))}
        if kinds.get(cid) != "budget" or move_to not in kinds or cid == move_to:
            raise HTTPException(400, "Pick another category to move everything into")
        budget.delete_category(conn, cid, move_to)
        return {"ok": True}

    # ---------- transactions ----------
    @app.get("/api/transactions", dependencies=auth)
    def list_transactions(days: int = 90, category_id: int | None = None, uncategorized: bool = False, review: bool = False,
                          account_id: str | None = None, q: str | None = None, month: str | None = None,
                          limit: int = 400):
        sql = (f"SELECT t.id, t.date, t.description, t.merchant, t.amount, t.status, t.memo, t.manual, t.split_of, t.reconciled, "
               f"(a.tracking = 0 AND ({budget.EFFECTIVE} IS NULL OR (t.needs_review = 1 AND t.category_id IS NULL AND r.category_id IS NULL))) AS review, "
               f"{budget.EFFECTIVE} AS category_id, c.name AS category, c.kind, t.category_id IS NOT NULL AS edited, "
               f"COALESCE(a.nickname, a.name) AS account, a.last_four, a.type AS account_type, pn.name AS payee_name "
               f"FROM {budget.TX_JOIN} JOIN accounts a ON a.id = t.account_id LEFT JOIN payee_names pn ON pn.merchant = t.merchant "
               f"LEFT JOIN categories c ON c.id = {budget.EFFECTIVE} WHERE 1=1")
        params: list = []
        if month:
            sql += " AND substr(t.date,1,7) = ?"
            params.append(month)
        else:
            sql += " AND t.date >= ?"
            params.append((date.today() - timedelta(days=max(1, min(days, 3650)))).isoformat())
        if uncategorized:
            sql += f" AND {budget.EFFECTIVE} IS NULL"
        if review:
            sql += f" AND a.tracking = 0 AND ({budget.EFFECTIVE} IS NULL OR (t.needs_review = 1 AND t.category_id IS NULL AND r.category_id IS NULL))"
        if category_id:
            sql += f" AND {budget.EFFECTIVE} = ?"
            params.append(category_id)
        if account_id:
            sql += " AND t.account_id = ?"
            params.append(account_id)
        if q:
            sql += " AND (t.description LIKE ? OR t.merchant LIKE ? OR t.memo LIKE ? OR pn.name LIKE ?)"
            params += [f"%{q}%"] * 4
        sql += " ORDER BY t.date DESC, t.rid DESC LIMIT ?"
        params.append(max(1, min(limit, 5000)))
        rows = [dict(r) for r in conn.execute(sql, params)]
        if account_id and not (category_id or uncategorized or review or q):
            # running balance, newest first, walking back from today's balance
            run_bal = _balance(account_id) - sum(x["amount"] for x in conn.execute(
                "SELECT amount FROM transactions WHERE account_id = ? AND is_split = 0 AND date > ?",
                (account_id, month + "-31" if month else "9999")))
            for r in rows:
                r["running"] = r2(run_bal)
                run_bal -= r["amount"]
        return rows

    @app.post("/api/transactions/{tx_id}/confirm", dependencies=auth)
    def confirm_transaction(tx_id: str):
        """The guess was right: stop asking about it."""
        conn.execute("UPDATE transactions SET needs_review = 0 WHERE id = ?", (tx_id,))
        conn.commit()
        return {"ok": True}

    @app.post("/api/transactions/{tx_id}/unreview", dependencies=auth)
    def unreview_transaction(tx_id: str):
        """Undo a review: back to BurnRate's guess and back in the review list."""
        conn.execute("UPDATE transactions SET category_id = NULL, needs_review = 1 WHERE id = ? AND manual = 0", (tx_id,))
        conn.commit()
        return {"ok": True}

    @app.patch("/api/transactions/{tx_id}", dependencies=auth)
    def edit_transaction(tx_id: str, body: TxEditBody):
        row = conn.execute("SELECT merchant FROM transactions WHERE id = ?", (tx_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Transaction not found")
        if body.memo is not None:
            conn.execute("UPDATE transactions SET memo = ? WHERE id = ?", (body.memo[:200], tx_id))
        if body.category_id is not None:
            cat = conn.execute("SELECT kind FROM categories WHERE id = ?", (body.category_id,)).fetchone()
            if not cat or cat["kind"] == "ccpay":
                raise HTTPException(400, "Unknown category")
            if body.apply_to_merchant:
                conn.execute("INSERT INTO merchant_rules VALUES (?, ?) ON CONFLICT(merchant) DO UPDATE SET category_id = excluded.category_id",
                             (row["merchant"], body.category_id))
                conn.execute("UPDATE transactions SET category_id = NULL, needs_review = 0 WHERE merchant = ?", (row["merchant"],))
            else:
                conn.execute("UPDATE transactions SET category_id = ?, needs_review = 0 WHERE id = ?", (body.category_id, tx_id))
        conn.commit()
        return {"ok": True}

    @app.post("/api/transactions/{tx_id}/split", dependencies=auth)
    def split_transaction(tx_id: str, body: SplitBody):
        """Replace one charge with parts in different categories. The parts must add up to the charge."""
        p = conn.execute("SELECT * FROM transactions WHERE id = ? AND split_of IS NULL", (tx_id,)).fetchone()
        if p is None:
            raise HTTPException(404, "Transaction not found")
        if len(body.parts) < 2:
            raise HTTPException(400, "A split needs at least two parts")
        if abs(sum(x.amount for x in body.parts) - p["amount"]) > 0.005:
            raise HTTPException(400, f"Parts must add up to {p['amount']:.2f}")
        for x in body.parts:
            cat = conn.execute("SELECT kind FROM categories WHERE id = ?", (x.category_id,)).fetchone()
            if not cat or cat["kind"] == "ccpay":
                raise HTTPException(400, "Unknown category")
        conn.execute("DELETE FROM transactions WHERE split_of = ?", (tx_id,))
        for i, x in enumerate(body.parts):
            conn.execute("INSERT INTO transactions (id, account_id, date, description, merchant, amount, status, bank_category, "
                         "auto_key, category_id, memo, manual, needs_review, notified, split_of) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 1, ?)",
                         (f"{tx_id}~{i}", p["account_id"], p["date"], p["description"], p["merchant"], r2(x.amount), p["status"],
                          p["bank_category"], p["auto_key"], x.category_id, (x.memo or "")[:200] or None, tx_id))
        conn.execute("UPDATE transactions SET is_split = 1, needs_review = 0 WHERE id = ?", (tx_id,))
        conn.commit()
        return {"ok": True}

    @app.delete("/api/transactions/{tx_id}/split", dependencies=auth)
    def unsplit_transaction(tx_id: str):
        conn.execute("DELETE FROM ious WHERE tx_id IN (SELECT id FROM transactions WHERE split_of = ?)", (tx_id,))
        conn.execute("DELETE FROM transactions WHERE split_of = ?", (tx_id,))
        conn.execute("UPDATE transactions SET is_split = 0 WHERE id = ?", (tx_id,))
        conn.commit()
        return {"ok": True}

    # ---------- friends owe me (reimbursements) ----------
    @app.post("/api/transactions/{tx_id}/owed", dependencies=auth)
    def mark_owed(tx_id: str, body: OwedBody):
        """You paid for friends: split their share off into "Owed to me" until they pay you back."""
        t = conn.execute(f"SELECT t.amount, t.split_of, t.is_split, {budget.EFFECTIVE} AS cid, c.kind FROM {budget.TX_JOIN} "
                         f"LEFT JOIN categories c ON c.id = {budget.EFFECTIVE} WHERE t.id = ?", (tx_id,)).fetchone()
        if t is None:
            raise HTTPException(404, "Transaction not found")
        if t["split_of"]:
            raise HTTPException(400, "Undo the split first, then mark what friends owe")
        if t["amount"] >= 0:
            raise HTTPException(400, "Only charges you paid can be owed back")
        owed = sum(p.amount for p in body.owed)
        if not body.owed or owed > -t["amount"] + 0.005:
            raise HTTPException(400, "Friends can't owe more than the charge")
        if t["cid"] is None or t["kind"] not in ("budget",):
            raise HTTPException(400, "Give the charge a category first")
        iou = budget.iou_category(conn)
        parts = ([SplitPart(category_id=t["cid"], amount=r2(t["amount"] + owed))] if -t["amount"] - owed > 0.005 else [])
        parts += [SplitPart(category_id=iou, amount=-p.amount, memo=f"Owed by {p.person.strip()}") for p in body.owed]
        if len(parts) == 1:  # friends owe the whole thing: no split needed
            conn.execute("UPDATE transactions SET category_id = ?, needs_review = 0 WHERE id = ?", (iou, tx_id))
            conn.execute("INSERT INTO ious (tx_id, person, amount, back_to) VALUES (?, ?, ?, ?)",
                         (tx_id, body.owed[0].person.strip(), r2(body.owed[0].amount), t["cid"]))
        else:
            split_transaction(tx_id, SplitBody(parts=parts))
            first = 1 if parts[0].category_id != iou else 0
            for i, p in enumerate(body.owed):
                conn.execute("INSERT INTO ious (tx_id, person, amount, back_to) VALUES (?, ?, ?, ?)",
                             (f"{tx_id}~{i + first}", p.person.strip(), r2(p.amount), t["cid"]))
        conn.commit()
        return {"ok": True}

    @app.get("/api/ious", dependencies=auth)
    def list_ious():
        rows = [dict(r) for r in conn.execute(
            "SELECT i.*, t.date, t.merchant, pn.name AS payee_name FROM ious i LEFT JOIN transactions t ON t.id = i.tx_id "
            "LEFT JOIN payee_names pn ON pn.merchant = t.merchant "
            "WHERE i.settled_at IS NULL OR i.settled_at >= datetime('now', '-60 days') ORDER BY i.settled_at IS NOT NULL, t.date DESC")]
        open_ = [r for r in rows if not r["settled_at"]]
        # deposits that could be a friend paying you back: money in, not yet used, after the oldest open IOU
        since = min((r["date"] for r in open_ if r["date"]), default=None)
        candidates = []
        if since:
            candidates = [dict(r) for r in conn.execute(
                f"SELECT t.id, t.date, t.merchant, t.description, t.amount, pn.name AS payee_name FROM {budget.TX_JOIN} "
                "LEFT JOIN payee_names pn ON pn.merchant = t.merchant LEFT JOIN categories c ON c.id = "
                f"{budget.EFFECTIVE} WHERE t.amount > 0 AND t.date >= ? AND COALESCE(c.kind, '') != 'iou' "
                "AND t.id NOT IN (SELECT settled_tx FROM ious WHERE settled_tx IS NOT NULL) ORDER BY t.date DESC LIMIT 50", (since,))]
        people: dict[str, float] = {}
        for r in open_:
            people[r["person"]] = r2(people.get(r["person"], 0) + r["amount"])
        return {"open": open_, "settled": [r for r in rows if r["settled_at"]], "people": people,
                "total": r2(sum(people.values())), "candidates": candidates}

    @app.post("/api/ious/settle", dependencies=auth)
    def settle_ious(body: SettleBody):
        rows = conn.execute(f"SELECT * FROM ious WHERE settled_at IS NULL AND id IN ({','.join('?' * len(body.ids))})", body.ids).fetchall()
        if not rows or len(rows) != len(set(body.ids)):
            raise HTTPException(400, "Pick what was paid back")
        total = r2(sum(r["amount"] for r in rows))
        if body.tx_id:
            t = conn.execute("SELECT amount FROM transactions WHERE id = ? AND is_split = 0", (body.tx_id,)).fetchone()
            if t is None or t["amount"] <= 0:
                raise HTTPException(400, "Pick a deposit")
            iou = budget.iou_category(conn)
            if abs(t["amount"] - total) < 0.005:
                conn.execute("UPDATE transactions SET category_id = ?, needs_review = 0 WHERE id = ?", (iou, body.tx_id))
            elif t["amount"] > total:  # paid back plus something else: the extra goes to Ready to Assign
                rta = conn.execute("SELECT id FROM categories WHERE kind = 'income' ORDER BY id LIMIT 1").fetchone()["id"]
                split_transaction(body.tx_id, SplitBody(parts=[SplitPart(category_id=iou, amount=total, memo="Paid back"),
                                                               SplitPart(category_id=rta, amount=r2(t["amount"] - total))]))
            else:
                raise HTTPException(400, f"That deposit is less than the {total:.2f} owed; pick fewer IOUs")
        conn.execute(f"UPDATE ious SET settled_at = datetime('now'), settled_tx = ? WHERE id IN ({','.join('?' * len(rows))})",
                     [body.tx_id] + [r["id"] for r in rows])
        conn.commit()
        return {"ok": True}

    @app.delete("/api/ious/{iid}", dependencies=auth)
    def cancel_iou(iid: int):
        """They don't owe you after all: their share goes back to the charge's category as your spending."""
        r = conn.execute("SELECT * FROM ious WHERE id = ?", (iid,)).fetchone()
        if r is None:
            raise HTTPException(404, "Not found")
        conn.execute("UPDATE transactions SET category_id = ? WHERE id = ?", (r["back_to"], r["tx_id"]))
        conn.execute("DELETE FROM ious WHERE id = ?", (iid,))
        conn.commit()
        return {"ok": True}

    @app.post("/api/transactions", dependencies=auth)
    def add_transaction(body: NewTxBody):
        acct = conn.execute("SELECT item_id FROM accounts WHERE id = ?", (body.account_id,)).fetchone()
        if acct is None or acct["item_id"] is not None:
            raise HTTPException(400, "Add transactions only to accounts you created")
        tx_id = "manual_" + secrets.token_hex(8)
        conn.execute("INSERT INTO transactions (id, account_id, date, description, merchant, amount, status, auto_key, "
                     "category_id, memo, manual) VALUES (?, ?, ?, ?, ?, ?, 'posted', 'manual', ?, ?, 1)",
                     (tx_id, body.account_id, body.date.isoformat(), body.payee, body.payee.upper()[:60], r2(body.amount), body.category_id, body.memo))
        conn.commit()
        return {"id": tx_id}

    @app.delete("/api/transactions/{tx_id}", dependencies=auth)
    def delete_transaction(tx_id: str):
        conn.execute("DELETE FROM transactions WHERE id = ? AND manual = 1", (tx_id,))
        conn.commit()
        return {"ok": True}

    # ---------- reports, accounts, settings ----------
    @app.get("/api/reports", dependencies=auth)
    def get_reports(span: str = "year"):
        return budget.reports(conn, span if span in ("month", "year", "all") else "year")

    @app.post("/api/import/ynab", dependencies=auth)
    def import_ynab(body: YnabImportBody):
        if not body.register_csv and not body.plan_csv:
            raise HTTPException(400, "Choose the Register and/or Plan CSV from your YNAB export")
        try:
            return ynab_import.run(conn, body.register_csv, body.plan_csv, body.apply, body.history)
        except (ValueError, KeyError) as exc:
            conn.rollback()
            raise HTTPException(400, f"Couldn't read that file: {exc}")

    @app.get("/api/digest", dependencies=auth)
    def get_digest():
        return notify.digest(conn)

    @app.post("/api/digest/send", dependencies=auth)
    def send_digest_now():
        if not notify.available():
            return {"ok": False, "detail": notify.test()["detail"]}
        ok = notify.send_digest(conn)
        return {"ok": ok, "detail": "Sent. Check your notifications." if ok else "Couldn't send the summary."}

    @app.post("/api/notify/test", dependencies=auth)
    def notify_test():
        return notify.test()

    @app.get("/api/accounts", dependencies=auth)
    def accounts():
        return [dict(r) for r in conn.execute(
            "SELECT a.id, COALESCE(a.nickname, a.name) AS name, a.type, a.last_four, a.institution, a.item_id, a.tracking, a.reconciled_at, "
            "CASE WHEN a.balance IS NULL THEN (SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE account_id = a.id AND is_split = 0) "
            "WHEN a.type IN ('credit', 'loan') THEN -a.balance ELSE a.balance END AS balance "
            "FROM accounts a ORDER BY a.type = 'credit', a.item_id IS NULL, a.institution, a.name")]

    @app.get("/api/settings", dependencies=auth)
    def get_settings():
        return {r["key"]: json.loads(r["value"]) for r in conn.execute("SELECT key, value FROM settings")}

    @app.put("/api/settings", dependencies=auth)
    def put_settings(body: dict):
        if body.get("notify") not in (None, "unsure", "all", "off") or body.get("sync_hours") not in (None, 1, 3, 6, 12):
            raise HTTPException(400, "Bad setting")
        if "digest" in body and not isinstance(body["digest"], bool):
            raise HTTPException(400, "Bad setting")
        if "budget_start" in body:
            v = body["budget_start"]
            if v is not None and not (isinstance(v, str) and len(v) == 7 and v[4] == "-" and v[:4].isdigit() and v[5:].isdigit()
                                      and 1 <= int(v[5:]) <= 12):
                raise HTTPException(400, "Bad start month")
            if v is None:
                conn.execute("DELETE FROM settings WHERE key = 'budget_start'")
        for key in ("accent", "positive", "glow", "bars", "notify", "sync_hours", "budget_start", "digest"):
            if key == "budget_start" and body.get(key) is None:
                continue
            if key in body:
                conn.execute("INSERT INTO settings VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                             (key, json.dumps(body[key])))
        conn.commit()
        return get_settings()

    return app


def _make_default_app():
    try:
        return create_app()
    except RuntimeError as exc:
        raise SystemExit(f"Config error: {exc}")


# Tests build their own app with create_app(); everything else gets the real one.
app = None if os.environ.get("BUDGET_TESTING") else _make_default_app()
