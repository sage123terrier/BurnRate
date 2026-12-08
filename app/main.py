"""Budget app server.

Run:  uvicorn app.main:app --host 127.0.0.1 --port 8000
"""
import asyncio
import logging
import os
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import db as dbmod
from .categorize import CATEGORIES, NON_SPENDING
from .config import ROOT, Settings, load_settings
from .security import LoginLimiter, Sessions, TokenVault, verify_password
from .plaid import PlaidClient, PlaidError
from .sync import save_item, sync_all, sync_item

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


class CategoryBody(BaseModel):
    category: str
    apply_to_merchant: bool = False


def create_app(settings: Settings | None = None, plaid: PlaidClient | None = None) -> FastAPI:
    settings = settings or load_settings()
    conn = dbmod.connect(settings.db_path)
    vault = TokenVault(settings.encryption_key)
    client = plaid or PlaidClient(settings.plaid_client_id, settings.plaid_secret, settings.plaid_env)
    sessions, limiter = Sessions(), LoginLimiter()
    sync_lock = asyncio.Lock()
    background: set[asyncio.Task] = set()

    async def run_sync(item_id: str | None = None):
        async with sync_lock:
            if item_id:
                return await asyncio.to_thread(sync_item, conn, vault, client, item_id)
            return await asyncio.to_thread(sync_all, conn, vault, client)

    async def periodic_sync():
        while True:
            await asyncio.sleep(settings.sync_interval_hours * 3600)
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
        return FileResponse(STATIC / "index.html")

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
        return {"environment": settings.plaid_env, "categories": CATEGORIES}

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
            "SELECT id, institution, status, status_detail, last_synced_at FROM items ORDER BY created_at"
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

    # ---------- transactions ----------
    @app.get("/api/transactions", dependencies=auth)
    def list_transactions(days: int = 30, category: str | None = None, q: str | None = None, limit: int = 500):
        since = (date.today() - timedelta(days=max(1, min(days, 3650)))).isoformat()
        sql = f"""SELECT t.id, t.date, t.description, t.merchant, t.amount, t.status,
                         {CAT_SQL} AS category, t.user_category IS NOT NULL AS edited,
                         a.name AS account, a.last_four
                  FROM {TX_FROM} WHERE t.date >= ?"""
        params: list = [since]
        if category:
            sql += f" AND {CAT_SQL} = ?"
            params.append(category)
        if q:
            sql += " AND (t.description LIKE ? OR t.merchant LIKE ?)"
            params += [f"%{q}%", f"%{q}%"]
        sql += " ORDER BY t.date DESC, t.id LIMIT ?"
        params.append(max(1, min(limit, 5000)))
        return [dict(r) for r in conn.execute(sql, params).fetchall()]

    @app.patch("/api/transactions/{tx_id}", dependencies=auth)
    def set_category(tx_id: str, body: CategoryBody):
        if body.category not in CATEGORIES:
            raise HTTPException(status_code=400, detail="Unknown category")
        row = conn.execute("SELECT merchant FROM transactions WHERE id = ?", (tx_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Transaction not found")
        if body.apply_to_merchant:
            conn.execute(
                "INSERT INTO merchant_rules (merchant, category) VALUES (?, ?) "
                "ON CONFLICT(merchant) DO UPDATE SET category = excluded.category",
                (row["merchant"], body.category),
            )
            # The rule now decides, so clear one-off edits for this merchant
            conn.execute("UPDATE transactions SET user_category = NULL WHERE merchant = ?", (row["merchant"],))
        else:
            conn.execute("UPDATE transactions SET user_category = ? WHERE id = ?", (body.category, tx_id))
        conn.commit()
        return {"ok": True}

    # ---------- charts ----------
    @app.get("/api/spending", dependencies=auth)
    def spending(days: int = 30):
        days = max(1, min(days, 3650))
        start = date.today() - timedelta(days=days - 1)
        rows = conn.execute(
            f"SELECT t.date AS date, {CAT_SQL} AS category, -t.amount AS spent FROM {TX_FROM} "
            "WHERE t.date >= ? AND t.amount < 0",
            (start.isoformat(),),
        ).fetchall()

        if days <= 31:
            bucket, label = (lambda d: d), (lambda d: d.strftime("%b %d"))
            keys = [start + timedelta(days=i) for i in range(days)]
        elif days <= 180:
            bucket = lambda d: d - timedelta(days=d.weekday())  # week starting Monday
            label = lambda d: "Wk " + d.strftime("%b %d")
            first = bucket(start)
            keys = [first + timedelta(weeks=i) for i in range((date.today() - first).days // 7 + 1)]
        else:
            bucket, label = (lambda d: d.replace(day=1)), (lambda d: d.strftime("%b %Y"))
            keys, k = [], start.replace(day=1)
            while k <= date.today():
                keys.append(k)
                k = (k.replace(day=28) + timedelta(days=4)).replace(day=1)

        by_cat: dict[str, float] = defaultdict(float)
        series: dict[str, dict] = defaultdict(lambda: defaultdict(float))
        for r in rows:
            if r["category"] in NON_SPENDING:
                continue
            d = datetime.strptime(r["date"], "%Y-%m-%d").date()
            by_cat[r["category"]] += r["spent"]
            series[r["category"]][bucket(d)] += r["spent"]

        cats = sorted(by_cat, key=by_cat.get, reverse=True)
        return {
            "days": days,
            "total": round(sum(by_cat.values()), 2),
            "by_category": [{"category": c, "total": round(by_cat[c], 2)} for c in cats],
            "labels": [label(k) for k in keys],
            "series": [{"category": c, "values": [round(series[c].get(k, 0.0), 2) for k in keys]} for c in cats],
        }

    return app


def _make_default_app():
    try:
        return create_app()
    except RuntimeError as exc:
        raise SystemExit(f"Config error: {exc}")


# Tests build their own app with create_app(); everything else gets the real one.
app = None if os.environ.get("BUDGET_TESTING") else _make_default_app()
