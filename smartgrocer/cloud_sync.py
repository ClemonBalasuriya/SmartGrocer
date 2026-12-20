"""Till <-> SmartGrocer Cloud (3.7) - management layer.

Each till (Main Till of a branch) sends the cloud a summary every few hours
(and on "Sync Now"):
daily sales totals (in cents) and payment types, sales per product, current
stock levels and the owner's alerts. No customer names, phone numbers,
staff names or PINs leave the shop.

It also fetches the shop's signed licence and the branch's stock transfers.
Selling never depends on the cloud: without internet everything works and
the summary is sent later (days not yet sent are re-sent, the cloud replaces
them, so nothing is counted twice).

Settings (Network -> Cloud & Branches): cloud address and the branch's till
key. The key is kept in Windows Credential Manager when the `keyring`
package is installed, otherwise in the shop database (never in code).
"""

from __future__ import annotations

import json
import ssl
import urllib.error
import urllib.request
from datetime import date, timedelta

from . import money as m

KEYRING_SERVICE = "SmartGrocer Cloud"
SEND_DAYS = 7   # re-send the last 7 days every time (cheap; fixes late voids/returns)


def _setting(conn, key, default=None):
    r = conn.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
    return r[0] if r and r[0] not in (None, "") else default


def _set(conn, key, value) -> None:
    conn.execute("INSERT INTO app_settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, None if value is None else str(value)))


def _keyring():
    try:
        import keyring  # type: ignore[import-not-found]
        keyring.get_keyring()
        return keyring
    except Exception:  # noqa: BLE001
        return None


def configure(conn, url: str, device_key: str) -> None:
    url = (url or "").strip().rstrip("/")
    if not url.startswith("https://") and not url.startswith("http://127.0.0.1") and not url.startswith("http://localhost"):
        raise ValueError("The cloud address must start with https://")
    if not (device_key or "").startswith("sgk_"):
        raise ValueError("That doesn't look like a SmartGrocer till key (it starts with sgk_).")
    kr = _keyring()
    if kr is not None:
        kr.set_password(KEYRING_SERVICE, url, device_key)
        _set(conn, "cloud_key_local", None)
    else:
        _set(conn, "cloud_key_local", device_key)
    _set(conn, "cloud_url", url)
    _set(conn, "cloud_public_key", None)   # fetched again from the new server
    conn.commit()


def _key(conn, url) -> str | None:
    kr = _keyring()
    if kr is not None:
        k = kr.get_password(KEYRING_SERVICE, url)
        if k:
            return k
    return _setting(conn, "cloud_key_local")


def is_configured(conn) -> bool:
    url = _setting(conn, "cloud_url")
    return bool(url and _key(conn, url))


def _request(conn, method: str, path: str, body: dict | None = None, timeout: float = 15.0, opener=None):
    url = _setting(conn, "cloud_url")
    key = _key(conn, url) if url else None
    if not url or not key:
        raise RuntimeError("Cloud not set up on this till.")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url + path, data=data, method=method,
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                                          "User-Agent": "SmartGrocer-till"})
    if opener is not None:
        return opener(req)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context()) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {"error": str(e)}


def build_payload(conn, today: date | None = None, days: int = SEND_DAYS) -> dict:
    from . import __version__
    today = today or date.today()
    start = (today - timedelta(days=days - 1)).isoformat()
    end = (today + timedelta(days=1)).isoformat()
    sales_days = []
    for r in conn.execute("""SELECT date(datetime) d, COUNT(*) n, COALESCE(SUM(net_total_cents),0) c FROM invoices
                             WHERE voided=0 AND datetime >= ? AND datetime < ? GROUP BY d""", (start, end)):
        methods = {x[0]: int(x[1]) for x in conn.execute(
            """SELECT ip.method, COALESCE(SUM(ip.amount_cents),0) FROM invoice_payments ip JOIN invoices i ON i.id=ip.invoice_id
               WHERE i.voided=0 AND date(i.datetime)=? GROUP BY ip.method""", (r["d"],))}
        sales_days.append({"day": r["d"], "bills": r["n"], "net_cents": int(r["c"]), "by_method": methods})
    product_days = [{"day": r["d"], "code": r["code"], "name": r["name_en"], "units": m.qty(r["u"]),
                     "net_cents": int(r["c"])} for r in conn.execute(
        """SELECT date(i.datetime) d, p.code, p.name_en, SUM(ii.qty) u, COALESCE(SUM(ii.line_total_cents),0) c
           FROM invoice_items ii JOIN invoices i ON i.id=ii.invoice_id JOIN products p ON p.id=ii.product_id
           WHERE i.voided=0 AND i.datetime >= ? AND i.datetime < ? GROUP BY d, p.id""", (start, end))]
    stock = [{"code": r["code"], "name": r["name_en"], "qty": m.qty(r["q"]), "reorder_level": r["reorder_level"]}
             for r in conn.execute(
        """SELECT p.code, p.name_en, p.reorder_level,
                  COALESCE((SELECT SUM(qty_remaining) FROM stock_batches b WHERE b.product_id=p.id AND b.qty_remaining>0),0) q
           FROM products p WHERE p.active=1""")]
    alerts = []
    try:
        from .dashboard import extra
        alerts = [{"level": a.get("level", "info"), "text": a.get("text", "")} for a in extra.alerts(conn)]
    except Exception:  # noqa: BLE001 - alerts are a nice-to-have
        pass
    return {"app_version": __version__, "sales_days": sales_days, "product_days": product_days, "stock": stock,
            "alerts": alerts}


def sync(conn, opener=None) -> dict:
    """Send the summary and refresh the licence. Returns {"ok", "licence", ...}."""
    if _setting(conn, "cloud_public_key") is None:
        code, hello = _request(conn, "GET", "/api/v1/hello", opener=opener)
        if code != 200:
            raise RuntimeError(hello.get("error", f"cloud said {code}"))
        _set(conn, "cloud_public_key", hello["public_key"])
        _set(conn, "cloud_branch", f"{hello['shop']} - {hello['branch']}")
        conn.commit()
    lic = refresh_licence(conn, opener=opener)
    code, res = _request(conn, "POST", "/api/v1/sync", build_payload(conn), timeout=30, opener=opener)
    if code == 402:
        return {"ok": False, "licence": lic, "message": res.get("status", {}).get("message", "Licence needs renewing.")}
    if code != 200:
        raise RuntimeError(res.get("error", f"cloud said {code}"))
    from datetime import datetime
    _set(conn, "cloud_last_sync", datetime.now().isoformat(timespec="seconds"))
    conn.commit()
    return {"ok": True, "licence": lic}


# ---------------------------------------------------------------- licence

def refresh_licence(conn, opener=None) -> dict:
    try:
        code, res = _request(conn, "GET", "/api/v1/licence", opener=opener)
        if code == 200 and res.get("token"):
            _set(conn, "cloud_licence_token", res["token"])
            conn.commit()
    except (OSError, RuntimeError, ValueError):
        pass   # offline: keep using the saved licence
    return licence_status(conn)


def licence_status(conn, today: date | None = None) -> dict:
    """Checked offline against the saved, signed token. Never stops selling."""
    from smartgrocer_cloud import licensing
    token, pub = _setting(conn, "cloud_licence_token"), _setting(conn, "cloud_public_key")
    if not token or not pub:
        return licensing.status(None)
    try:
        return licensing.status(licensing.verify(pub, token), today)
    except ValueError as e:
        return {"state": "invalid", "message": str(e)}


# ---------------------------------------------------------------- branch transfers

def transfers(conn, opener=None) -> dict:
    code, res = _request(conn, "GET", "/api/v1/transfers", opener=opener)
    if code != 200:
        raise RuntimeError(res.get("error", f"cloud said {code}"))
    return res


def ship_transfer(conn, transfer: dict, *, staff_id: int | None = None, opener=None) -> None:
    """This branch sends stock: take it out of stock here (ledger 'adjust',
    ref 'transfer to <branch>'), then tell the cloud it is on the way."""
    from . import pos, stock_ext
    p = pos.get_product_by_code(conn, transfer["code"])
    if p is None:
        raise ValueError(f"No product with code {transfer['code']} here.")
    stock_ext.remove_for_transfer(conn, p["id"], float(transfer["qty"]),
                                  ref=f"transfer #{transfer['id']} to {transfer['to_name']}", staff_id=staff_id)
    code, res = _request(conn, "POST", f"/api/v1/transfers/{transfer['id']}", {"status": "shipped"}, opener=opener)
    if code != 200:
        raise RuntimeError(res.get("error", f"cloud said {code} - stock was taken out here; tell the owner"))


def receive_transfer(conn, transfer: dict, *, cost_price: float | None = None, expiry_date: str | None = None,
                     opener=None) -> None:
    """This branch receives stock sent by another branch. Perishables need
    the expiry date from the packs (expiry.py rules), as for any delivery."""
    from . import pos
    p = pos.get_product_by_code(conn, transfer["code"])
    if p is None:
        raise ValueError(f"No product with code {transfer['code']} here - add it first.")
    from . import expiry
    expiry.resolve(conn, p, expiry_date=expiry_date)   # raises for a perishable with no date - before anything changes
    code, res = _request(conn, "POST", f"/api/v1/transfers/{transfer['id']}", {"status": "received"}, opener=opener)
    if code != 200:
        raise RuntimeError(res.get("error", f"cloud said {code}"))
    pos.receive_stock(conn, product_id=p["id"], qty=float(transfer["qty"]),
                      cost_price=cost_price if cost_price is not None else p["cost_price"],
                      batch_no=f"TRF-{transfer['id']}", expiry_date=expiry_date)
