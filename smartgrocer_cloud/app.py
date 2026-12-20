"""SmartGrocer Cloud web server (Starlette).

Environment variables (set in docker-compose / .env, never in code):
  SG_DATA_DIR            folder for cloud.db and the licence signing key (Docker volume)
  SG_SESSION_SECRET      long random string for signing login cookies
  SG_ADMIN_PASSWORD      password for /admin (the software vendor - Balasuriya Group)
  SG_PUBLIC_URL          https://your-domain (used for PayHere return/notify URLs)
  SG_BANK_DETAILS        text shown to shops paying by bank transfer
  PAYHERE_MERCHANT_ID, PAYHERE_MERCHANT_SECRET, PAYHERE_SANDBOX=1|0   (optional)
"""

from __future__ import annotations

import asyncio
import html
import json
import os
import secrets
from datetime import date, datetime, timedelta, timezone

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from starlette.routing import Route

from . import licensing, payhere, store
from .pwa import APP_HTML, ICON_SVG, MANIFEST, SW_JS

DATA_DIR = os.environ.get("SG_DATA_DIR", "./cloud-data")
_state: dict = {}


def db():
    if "db" not in _state:
        _state["db"] = store.connect(os.path.join(DATA_DIR, "cloud.db"))
    return _state["db"]


def signing_key():
    if "key" not in _state:
        _state["key"] = licensing.load_or_create_key(os.path.join(DATA_DIR, "licence_signing_key.pem"))
    return _state["key"]


def esc(x) -> str:
    return html.escape("" if x is None else str(x))


def page(title: str, body: str) -> HTMLResponse:
    return HTMLResponse(f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport"
content="width=device-width,initial-scale=1"><title>{esc(title)}</title><style>
body{{font-family:system-ui,sans-serif;max-width:980px;margin:24px auto;padding:0 14px;color:#0f172a}}
input,select,button{{font-size:15px;padding:6px;margin:3px}} table{{border-collapse:collapse;width:100%}}
td,th{{border-bottom:1px solid #e2e8f0;padding:6px;text-align:left}} .card{{border:1px solid #e2e8f0;border-radius:8px;
padding:12px;margin:12px 0}} .muted{{color:#64748b}} button{{background:#0d9488;color:#fff;border:0;border-radius:6px}}
</style></head><body><h2>{esc(title)}</h2>{body}</body></html>""")


def _csrf(request: Request) -> str:
    tok = request.session.get("csrf")
    if not tok:
        tok = secrets.token_urlsafe(24)
        request.session["csrf"] = tok
    return tok


def _csrf_ok(request: Request, form) -> bool:
    return bool(request.session.get("csrf")) and secrets.compare_digest(str(form.get("csrf", "")),
                                                                         request.session["csrf"])


def licence_payload(shop_id: int) -> dict | None:
    r = db().execute("SELECT l.*, s.name FROM licences l JOIN shops s ON s.id=l.shop_id WHERE l.shop_id=?",
                     (shop_id,)).fetchone()
    if r is None:
        return None
    return {"shop_id": shop_id, "shop": r["name"], "plan": r["plan"], "valid_until": r["valid_until"],
            "max_branches": r["max_branches"], "issued": store.now()}


def extend_licence(shop_id: int, plan_code: str, who: str) -> str:
    c = db()
    plan = c.execute("SELECT * FROM plans WHERE code=?", (plan_code,)).fetchone()
    if plan is None:
        raise ValueError("Unknown plan")
    cur = c.execute("SELECT valid_until FROM licences WHERE shop_id=?", (shop_id,)).fetchone()
    new_end = licensing.extend(cur["valid_until"] if cur else None, plan["months"])
    c.execute("""INSERT INTO licences (shop_id, plan, valid_until, max_branches, updated_at) VALUES (?,?,?,?,?)
                 ON CONFLICT(shop_id) DO UPDATE SET plan=excluded.plan, valid_until=excluded.valid_until,
                 max_branches=excluded.max_branches, updated_at=excluded.updated_at""",
              (shop_id, plan_code, new_end, plan["max_branches"], store.now()))
    store.log(c, who, "licence.extend", f"shop {shop_id} plan {plan_code} -> {new_end}")
    return new_end


# ---------------------------------------------------------------- till API

def _device(request: Request):
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        return None
    return db().execute("SELECT b.*, s.name shop FROM branches b JOIN shops s ON s.id=b.shop_id WHERE device_key_hash=?",
                        (store.key_hash(auth[7:].strip()),)).fetchone()


def _deny():
    return JSONResponse({"error": "unknown device key"}, status_code=401)


async def api_hello(request: Request):
    b = _device(request)
    if b is None:
        return _deny()
    return JSONResponse({"shop": b["shop"], "branch": b["name"], "branch_code": b["code"],
                         "public_key": licensing.public_pem(signing_key())})


async def api_licence(request: Request):
    b = _device(request)
    if b is None:
        return _deny()
    p = licence_payload(b["shop_id"])
    return JSONResponse({"token": licensing.sign(signing_key(), p) if p else None,
                         "status": licensing.status(p)})


async def api_sync(request: Request):
    b = _device(request)
    if b is None:
        return _deny()
    st = licensing.status(licence_payload(b["shop_id"]))
    if st["state"] in ("expired", "none"):
        return JSONResponse({"error": "licence", "status": st}, status_code=402)
    data = await request.json()
    c, now = db(), store.now()
    with c:
        c.execute("BEGIN")
        for d in data.get("sales_days", []):
            c.execute("""INSERT INTO sales_days (branch_id, day, bills, net_cents, by_method, updated_at) VALUES (?,?,?,?,?,?)
                         ON CONFLICT(branch_id, day) DO UPDATE SET bills=excluded.bills, net_cents=excluded.net_cents,
                         by_method=excluded.by_method, updated_at=excluded.updated_at""",
                      (b["id"], d["day"], int(d["bills"]), int(d["net_cents"]), json.dumps(d.get("by_method", {})), now))
        for d in data.get("product_days", []):
            c.execute("""INSERT INTO product_days (branch_id, day, code, name, units, net_cents) VALUES (?,?,?,?,?,?)
                         ON CONFLICT(branch_id, day, code) DO UPDATE SET name=excluded.name, units=excluded.units,
                         net_cents=excluded.net_cents""",
                      (b["id"], d["day"], str(d["code"]), d.get("name"), float(d["units"]), int(d["net_cents"])))
        if "stock" in data:
            c.execute("DELETE FROM stock_levels WHERE branch_id=?", (b["id"],))
            c.executemany("INSERT INTO stock_levels (branch_id, code, name, qty, reorder_level, updated_at) VALUES (?,?,?,?,?,?)",
                          [(b["id"], str(s["code"]), s.get("name"), float(s["qty"]), s.get("reorder_level"), now)
                           for s in data["stock"]])
        if "alerts" in data:
            c.execute("DELETE FROM alerts WHERE branch_id=?", (b["id"],))
            c.executemany("INSERT INTO alerts (branch_id, level, text, updated_at) VALUES (?,?,?,?)",
                          [(b["id"], a.get("level", "info"), str(a["text"])[:300], now) for a in data["alerts"]])
        c.execute("UPDATE branches SET last_seen=?, app_version=? WHERE id=?", (now, data.get("app_version"), b["id"]))
    return JSONResponse({"ok": True, "status": st})


async def api_transfers(request: Request):
    b = _device(request)
    if b is None:
        return _deny()
    rows = db().execute(
        """SELECT t.*, f.name from_name, f.code from_code, x.name to_name, x.code to_code FROM transfers t
           JOIN branches f ON f.id=t.from_branch JOIN branches x ON x.id=t.to_branch
           WHERE (t.from_branch=? OR t.to_branch=?) AND t.status IN ('requested','shipped') ORDER BY t.id""",
        (b["id"], b["id"])).fetchall()
    return JSONResponse({"branch_id": b["id"], "transfers": [dict(r) for r in rows]})


async def api_transfer_update(request: Request):
    b = _device(request)
    if b is None:
        return _deny()
    tid = int(request.path_params["tid"])
    status = (await request.json()).get("status")
    t = db().execute("SELECT * FROM transfers WHERE id=?", (tid,)).fetchone()
    if t is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    allowed = {("requested", "shipped"): t["from_branch"], ("shipped", "received"): t["to_branch"]}
    who = allowed.get((t["status"], status))
    if who != b["id"]:
        return JSONResponse({"error": f"can't change {t['status']} to {status} from this branch"}, status_code=409)
    db().execute("UPDATE transfers SET status=?, updated_at=? WHERE id=?", (status, store.now(), tid))
    return JSONResponse({"ok": True})


# ---------------------------------------------------------------- owner

def _owner(request: Request):
    oid = request.session.get("owner_id")
    if not oid:
        return None
    return db().execute("SELECT o.*, s.name shop FROM owners o JOIN shops s ON s.id=o.shop_id WHERE o.id=?",
                        (oid,)).fetchone()


async def login(request: Request):
    if request.method == "POST":
        form = await request.form()
        o = db().execute("SELECT * FROM owners WHERE email=?", (str(form.get("email", "")).strip().lower(),)).fetchone()
        if o and store.check_password(str(form.get("password", "")), o["password_hash"]) and _csrf_ok(request, form):
            request.session.clear()
            request.session["owner_id"] = o["id"]
            return RedirectResponse("/app", status_code=303)
        await asyncio.sleep(1.0)   # slow down guessing
        msg = "<p style='color:#b91c1c'>Wrong email or password.</p>"
    else:
        msg = ""
    return page("SmartGrocer - owner sign in", f"""{msg}<form method="post">
<input type="hidden" name="csrf" value="{_csrf(request)}"><input name="email" type="email" placeholder="Email" required><br>
<input name="password" type="password" placeholder="Password" required><br><button>Sign in</button></form>""")


async def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


async def app_page(request: Request):
    if _owner(request) is None:
        return RedirectResponse("/login", status_code=303)
    return HTMLResponse(APP_HTML)


async def manifest(request: Request):
    return Response(MANIFEST, media_type="application/manifest+json")


async def sw(request: Request):
    return Response(SW_JS, media_type="application/javascript")


async def icon(request: Request):
    return Response(ICON_SVG, media_type="image/svg+xml")


async def owner_summary(request: Request):
    o = _owner(request)
    if o is None:
        return JSONResponse({"error": "sign in"}, status_code=401)
    c, shop = db(), o["shop_id"]
    days = max(1, min(int(request.query_params.get("days", 7)), 90))
    start = (date.today() - timedelta(days=days - 1)).isoformat()
    today = date.today().isoformat()
    branches = []
    for b in c.execute("SELECT * FROM branches WHERE shop_id=? ORDER BY name", (shop,)):
        series = {r["day"]: r["net_cents"] for r in c.execute(
            "SELECT day, net_cents FROM sales_days WHERE branch_id=? AND day >= ?", (b["id"], start))}
        low = [dict(r) for r in c.execute(
            "SELECT code, name, qty, reorder_level FROM stock_levels WHERE branch_id=? AND reorder_level IS NOT NULL "
            "AND qty <= reorder_level ORDER BY qty LIMIT 20", (b["id"],))]
        branches.append({"id": b["id"], "code": b["code"], "name": b["name"], "last_seen": b["last_seen"],
                         "today_cents": series.get(today, 0), "series": series, "low_stock": low,
                         "alerts": [dict(r) for r in c.execute("SELECT level, text FROM alerts WHERE branch_id=?", (b["id"],))]})
    top = [dict(r) for r in c.execute(
        """SELECT p.code, MAX(p.name) name, SUM(p.units) units, SUM(p.net_cents) net_cents FROM product_days p
           JOIN branches b ON b.id=p.branch_id WHERE b.shop_id=? AND p.day >= ? GROUP BY p.code
           ORDER BY net_cents DESC LIMIT 10""", (shop, start))]
    transfers = [dict(r) for r in c.execute(
        """SELECT t.id, t.code, t.name, t.qty, t.status, f.name from_name, x.name to_name FROM transfers t
           JOIN branches f ON f.id=t.from_branch JOIN branches x ON x.id=t.to_branch
           WHERE t.shop_id=? AND t.status IN ('requested','shipped') ORDER BY t.id DESC""", (shop,))]
    return JSONResponse({"shop": o["shop"], "days": days, "branches": branches, "top_products": top,
                         "transfers": transfers, "licence": licensing.status(licence_payload(shop)),
                         "csrf": _csrf(request)})


async def owner_stock(request: Request):
    o = _owner(request)
    if o is None:
        return JSONResponse({"error": "sign in"}, status_code=401)
    q = "%" + request.query_params.get("q", "").strip() + "%"
    rows = db().execute(
        """SELECT s.code, s.name, b.name branch, b.id branch_id, s.qty FROM stock_levels s JOIN branches b ON b.id=s.branch_id
           WHERE b.shop_id=? AND (s.name LIKE ? OR s.code LIKE ?) ORDER BY s.name, b.name LIMIT 100""",
        (o["shop_id"], q, q)).fetchall()
    return JSONResponse({"rows": [dict(r) for r in rows]})


async def owner_transfer(request: Request):
    o = _owner(request)
    if o is None:
        return JSONResponse({"error": "sign in"}, status_code=401)
    d = await request.json()
    if not _csrf_ok(request, d):
        return JSONResponse({"error": "session expired - reload"}, status_code=403)
    c = db()
    ids = {r["id"] for r in c.execute("SELECT id FROM branches WHERE shop_id=?", (o["shop_id"],))}
    f, t, qty = int(d["from_branch"]), int(d["to_branch"]), float(d["qty"])
    if f not in ids or t not in ids or f == t or qty <= 0:
        return JSONResponse({"error": "choose two of your branches and a quantity"}, status_code=400)
    name = c.execute("SELECT name FROM stock_levels WHERE branch_id=? AND code=?", (f, str(d["code"]))).fetchone()
    c.execute("""INSERT INTO transfers (shop_id, from_branch, to_branch, code, name, qty, created_at, updated_at, note)
                 VALUES (?,?,?,?,?,?,?,?,?)""", (o["shop_id"], f, t, str(d["code"]), name[0] if name else None, qty,
                                                 store.now(), store.now(), d.get("note")))
    store.log(c, o["email"], "transfer.request", f"{d['code']} x{qty} {f}->{t}")
    return JSONResponse({"ok": True})


# ---------------------------------------------------------------- subscriptions

async def subscribe(request: Request):
    o = _owner(request)
    if o is None:
        return RedirectResponse("/login", status_code=303)
    plans = db().execute("SELECT * FROM plans WHERE price_cents > 0 ORDER BY months").fetchall()
    st = licensing.status(licence_payload(o["shop_id"]))
    rows = "".join(f"""<div class="card"><b>{esc(p['name'])}</b> - LKR {p['price_cents']/100:,.2f}
 for {p['months']} month(s), up to {p['max_branches']} branch(es)
 {f'''<form method="post" action="/subscribe/pay" style="display:inline"><input type="hidden" name="csrf" value="{_csrf(request)}">
 <input type="hidden" name="plan" value="{esc(p['code'])}"><button>Pay by card (PayHere)</button>
 {'<label><input type="checkbox" name="recurring" value="1"> renew automatically every month</label>' if p['months'] == 1 else ''}
 </form>''' if payhere.enabled() else ''}</div>""" for p in plans) or "<p>No plans are on sale yet.</p>"
    bank = esc(os.environ.get("SG_BANK_DETAILS", "Ask SmartGrocer support for bank details."))
    return page("SmartGrocer subscription", f"""<p>{esc(st['message'])}</p>{rows}
<div class="card"><b>Pay by bank transfer</b><p>{bank}</p><p class="muted">Use reference SG-{o['shop_id']}.
Your licence is extended when the payment is confirmed.</p></div><p><a href="/app">Back</a></p>""")


async def subscribe_pay(request: Request):
    o = _owner(request)
    if o is None or not payhere.enabled():
        return RedirectResponse("/subscribe", status_code=303)
    form = await request.form()
    if not _csrf_ok(request, form):
        return PlainTextResponse("Session expired - go back and try again.", status_code=403)
    p = db().execute("SELECT * FROM plans WHERE code=? AND price_cents > 0", (form.get("plan"),)).fetchone()
    if p is None:
        return RedirectResponse("/subscribe", status_code=303)
    base = os.environ.get("SG_PUBLIC_URL", "").rstrip("/")
    order_id = f"SG{o['shop_id']}-{p['code']}-{datetime.now(timezone.utc):%Y%m%d%H%M%S}"
    fields = payhere.form_fields(order_id=order_id, items=f"SmartGrocer {p['name']}", amount_cents=p["price_cents"],
                                 first_name=o["shop"][:40], last_name="Owner", email=o["email"], phone="",
                                 address="", city="", return_url=f"{base}/subscribe/done", cancel_url=f"{base}/subscribe",
                                 notify_url=f"{base}/payhere/notify", custom_1=p["code"],
                                 recurring=bool(form.get("recurring")) and p["months"] == 1)
    inputs = "".join(f'<input type="hidden" name="{esc(k)}" value="{esc(v)}">' for k, v in fields.items())
    return HTMLResponse(f"""<!doctype html><html><body onload="document.forms[0].submit()">
<form method="post" action="{payhere.action_url()}">{inputs}<noscript><button>Continue to PayHere</button></noscript>
</form></body></html>""")


async def subscribe_done(request: Request):
    return page("Thank you", "<p>When PayHere confirms the payment your licence is extended automatically "
                             "(usually within a minute). Tills pick it up at their next sync.</p><p><a href='/app'>Back</a></p>")


async def payhere_notify(request: Request):
    form = dict(await request.form())
    if not payhere.verify_notify(form):
        return PlainTextResponse("bad signature", status_code=400)
    order_id = form.get("order_id", "")
    try:
        shop_id = int(order_id.split("-")[0][2:])
    except ValueError:
        return PlainTextResponse("bad order", status_code=400)
    plan = form.get("custom_1") or order_id.split("-")[1]
    status_code = str(form.get("status_code"))
    reference = form.get("payment_id") or order_id
    c = db()
    try:
        cents = int(round(float(form.get("payhere_amount", "0")) * 100))
        c.execute("""INSERT INTO payments (shop_id, source, reference, order_id, amount_cents, plan, status, raw, at)
                     VALUES (?,?,?,?,?,?,?,?,?)""", (shop_id, "payhere", reference, order_id, cents, plan,
                                                     status_code, json.dumps(form)[:4000], store.now()))
    except Exception:   # duplicate notification for the same payment - already handled
        return PlainTextResponse("ok")
    if status_code == "2":
        extend_licence(shop_id, plan, "payhere")
    return PlainTextResponse("ok")


# ---------------------------------------------------------------- admin (software vendor)

def _admin(request: Request) -> bool:
    return request.session.get("admin") is True


async def admin_login(request: Request):
    if request.method == "POST":
        form = await request.form()
        pw = os.environ.get("SG_ADMIN_PASSWORD", "")
        if pw and len(pw) >= 12 and secrets.compare_digest(str(form.get("password", "")), pw) and _csrf_ok(request, form):
            request.session["admin"] = True
            return RedirectResponse("/admin", status_code=303)
        await asyncio.sleep(1.5)
    return page("SmartGrocer Cloud admin", f"""<form method="post"><input type="hidden" name="csrf" value="{_csrf(request)}">
<input name="password" type="password" placeholder="Admin password"><button>Sign in</button></form>
<p class="muted">Set SG_ADMIN_PASSWORD (12+ characters) on the server.</p>""")


async def admin(request: Request):
    if not _admin(request):
        return RedirectResponse("/admin/login", status_code=303)
    c, tok = db(), _csrf(request)
    note = request.session.pop("flash", "")
    shops = c.execute("""SELECT s.*, l.plan, l.valid_until, (SELECT COUNT(*) FROM branches b WHERE b.shop_id=s.id) nb
                         FROM shops s LEFT JOIN licences l ON l.shop_id=s.id ORDER BY s.id""").fetchall()
    plans = c.execute("SELECT * FROM plans ORDER BY months").fetchall()
    shop_rows = "".join(f"<tr><td>{s['id']}</td><td>{esc(s['name'])}</td><td>{s['nb']}</td><td>{esc(s['plan'])}</td>"
                        f"<td>{esc(s['valid_until'])}</td></tr>" for s in shops)
    plan_opts = "".join(f"<option value='{esc(p['code'])}'>{esc(p['name'])}</option>" for p in plans)
    plan_rows = "".join(f"""<tr><td>{esc(p['code'])}</td><td><form method="post" action="/admin/plan">
<input type="hidden" name="csrf" value="{tok}"><input type="hidden" name="code" value="{esc(p['code'])}">
<input name="price" value="{p['price_cents']/100:.2f}" size="8"> LKR, branches <input name="max_branches"
value="{p['max_branches']}" size="3"><button>Save</button></form></td></tr>""" for p in plans)
    pays = "".join(f"<tr><td>{esc(p['at'][:16])}</td><td>{p['shop_id']}</td><td>{esc(p['source'])}</td>"
                   f"<td>{esc(p['reference'])}</td><td>{p['amount_cents']/100:,.2f}</td><td>{esc(p['status'])}</td></tr>"
                   for p in c.execute("SELECT * FROM payments ORDER BY id DESC LIMIT 30"))
    return page("SmartGrocer Cloud admin", f"""<p style="color:#0f766e">{esc(note)}</p>
<div class="card"><b>Shops</b><table><tr><th>#</th><th>Shop</th><th>Branches</th><th>Plan</th><th>Valid until</th></tr>{shop_rows}</table></div>
<div class="card"><b>New shop</b><form method="post" action="/admin/shop"><input type="hidden" name="csrf" value="{tok}">
<input name="name" placeholder="Shop name" required><input name="contact" placeholder="Phone">
<input name="email" type="email" placeholder="Owner email" required><input name="password" placeholder="Owner first password (8+)" required>
<button>Create</button></form></div>
<div class="card"><b>New branch / till key</b><form method="post" action="/admin/branch"><input type="hidden" name="csrf" value="{tok}">
<input name="shop_id" placeholder="Shop #" size="4" required><input name="code" placeholder="Code e.g. MAIN" required>
<input name="name" placeholder="Branch name" required><button>Create and show key</button></form>
<p class="muted">The key is shown once - type it into the till (Network &rarr; Cloud &amp; Branches).</p></div>
<div class="card"><b>Bank transfer received</b><form method="post" action="/admin/payment"><input type="hidden" name="csrf" value="{tok}">
<input name="shop_id" placeholder="Shop #" size="4" required><select name="plan">{plan_opts}</select>
<input name="reference" placeholder="Bank reference" required><input name="amount" placeholder="Amount LKR" required>
<button>Record and extend licence</button></form></div>
<div class="card"><b>Plans</b><table>{plan_rows}</table></div>
<div class="card"><b>Payments</b><table>{pays}</table></div><p><a href="/admin/logout">Sign out</a></p>""")


async def admin_post(request: Request):
    if not _admin(request):
        return RedirectResponse("/admin/login", status_code=303)
    form = await request.form()
    if not _csrf_ok(request, form):
        return PlainTextResponse("Session expired.", status_code=403)
    c, what, msg = db(), request.path_params["what"], ""
    try:
        if what == "shop":
            cur = c.execute("INSERT INTO shops (name, contact, created_at) VALUES (?,?,?)",
                            (form["name"].strip(), form.get("contact"), store.now()))
            c.execute("INSERT INTO owners (shop_id, email, password_hash, created_at) VALUES (?,?,?,?)",
                      (cur.lastrowid, form["email"].strip().lower(), store.hash_password(form["password"]), store.now()))
            msg = f"Shop #{cur.lastrowid} created."
        elif what == "branch":
            sid = int(form["shop_id"])
            lic = c.execute("SELECT max_branches FROM licences WHERE shop_id=?", (sid,)).fetchone()
            n = c.execute("SELECT COUNT(*) FROM branches WHERE shop_id=?", (sid,)).fetchone()[0]
            if lic and n >= lic["max_branches"]:
                raise ValueError(f"The shop's plan allows {lic['max_branches']} branch(es).")
            key = store.new_device_key()
            c.execute("INSERT INTO branches (shop_id, code, name, device_key_hash) VALUES (?,?,?,?)",
                      (sid, form["code"].strip().upper(), form["name"].strip(), store.key_hash(key)))
            msg = f"Branch created. Till key (copy it now, it is not shown again): {key}"
        elif what == "payment":
            sid = int(form["shop_id"])
            c.execute("""INSERT INTO payments (shop_id, source, reference, amount_cents, plan, status, at)
                         VALUES (?,?,?,?,?,?,?)""", (sid, "bank_transfer", form["reference"].strip(),
                                                     int(round(float(form["amount"]) * 100)), form["plan"], "2", store.now()))
            msg = f"Recorded. Licence now valid until {extend_licence(sid, form['plan'], 'admin')}."
        elif what == "plan":
            c.execute("UPDATE plans SET price_cents=?, max_branches=? WHERE code=?",
                      (int(round(float(form["price"]) * 100)), int(form["max_branches"]), form["code"]))
            msg = "Plan saved."
        store.log(c, "admin", f"admin.{what}", msg[:120] if what != "branch" else "branch created")
    except Exception as e:  # noqa: BLE001
        msg = f"Not saved: {e}"
    request.session["flash"] = msg
    return RedirectResponse("/admin", status_code=303)


async def admin_logout(request: Request):
    request.session.pop("admin", None)
    return RedirectResponse("/admin/login", status_code=303)


async def health(request: Request):
    db().execute("SELECT 1")
    return JSONResponse({"ok": True})


def create_app() -> Starlette:
    secret = os.environ.get("SG_SESSION_SECRET", "")
    if len(secret) < 32:
        raise RuntimeError("Set SG_SESSION_SECRET to a random string of at least 32 characters.")
    https = os.environ.get("SG_PUBLIC_URL", "").startswith("https://")
    routes = [
        Route("/", lambda r: RedirectResponse("/app")), Route("/health", health),
        Route("/login", login, methods=["GET", "POST"]), Route("/logout", logout),
        Route("/app", app_page), Route("/manifest.webmanifest", manifest), Route("/sw.js", sw), Route("/icon.svg", icon),
        Route("/api/owner/summary", owner_summary), Route("/api/owner/stock", owner_stock),
        Route("/api/owner/transfers", owner_transfer, methods=["POST"]),
        Route("/subscribe", subscribe), Route("/subscribe/pay", subscribe_pay, methods=["POST"]),
        Route("/subscribe/done", subscribe_done), Route("/payhere/notify", payhere_notify, methods=["POST"]),
        Route("/api/v1/hello", api_hello), Route("/api/v1/licence", api_licence),
        Route("/api/v1/sync", api_sync, methods=["POST"]), Route("/api/v1/transfers", api_transfers),
        Route("/api/v1/transfers/{tid:int}", api_transfer_update, methods=["POST"]),
        Route("/admin", admin), Route("/admin/login", admin_login, methods=["GET", "POST"]),
        Route("/admin/logout", admin_logout), Route("/admin/{what}", admin_post, methods=["POST"]),
    ]
    return Starlette(routes=routes, middleware=[
        Middleware(SessionMiddleware, secret_key=secret, https_only=https, same_site="lax", max_age=14 * 24 * 3600)])
