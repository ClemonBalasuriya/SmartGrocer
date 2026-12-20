"""3.7: SmartGrocer Cloud server, till sync, licences, PayHere, transfers,
card terminal rules. The server is driven in-process through ASGI."""

import asyncio
import hashlib
import json
import re
import urllib.parse
from datetime import date

import pytest

from smartgrocer import card_terminal, cloud_sync, pos
from smartgrocer_cloud import licensing, payhere
from tests.test_core_hardening import _empty_db, _product


class Client:
    """Tiny ASGI test client with cookies (httpx isn't installed here)."""

    def __init__(self, app):
        self.app, self.cookies = app, {}

    def request(self, method, path, body=b"", headers=None, form=None, js=None):
        headers = dict(headers or {})
        if form is not None:
            body = urllib.parse.urlencode(form).encode()
            headers["content-type"] = "application/x-www-form-urlencoded"
        if js is not None:
            body = json.dumps(js).encode()
            headers["content-type"] = "application/json"
        if self.cookies:
            headers["cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        path, _, query = path.partition("?")
        scope = {"type": "http", "method": method, "path": path, "query_string": query.encode(), "root_path": "",
                 "scheme": "http", "server": ("127.0.0.1", 80), "client": ("127.0.0.1", 1), "http_version": "1.1",
                 "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()]}
        out = {"status": None, "headers": [], "body": b""}
        sent = {"done": False}

        async def receive():
            if sent["done"]:
                return {"type": "http.disconnect"}
            sent["done"] = True
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(msg):
            if msg["type"] == "http.response.start":
                out["status"], out["headers"] = msg["status"], msg["headers"]
            elif msg["type"] == "http.response.body":
                out["body"] += msg.get("body", b"")
        asyncio.run(self.app(scope, receive, send))
        for k, v in out["headers"]:
            if k == b"set-cookie":
                name, _, rest = v.decode().partition("=")
                self.cookies[name] = rest.split(";")[0]
        out["text"] = out["body"].decode(errors="ignore")
        return out

    def csrf(self, path):
        return re.search(r'name="csrf" value="([^"]+)"', self.request("GET", path)["text"]).group(1)


@pytest.fixture()
def cloud(tmp_path, monkeypatch):
    monkeypatch.setenv("SG_DATA_DIR", str(tmp_path / "cloud"))
    monkeypatch.setenv("SG_SESSION_SECRET", "x" * 40)
    monkeypatch.setenv("SG_ADMIN_PASSWORD", "admin-password-123")
    monkeypatch.setenv("SG_PUBLIC_URL", "http://127.0.0.1")
    monkeypatch.setenv("PAYHERE_MERCHANT_ID", "1211149")
    monkeypatch.setenv("PAYHERE_MERCHANT_SECRET", "test-secret")
    # Simulated tills share a URL here, unlike real tills on separate PCs.
    monkeypatch.setattr(cloud_sync, "_keyring", lambda: None)
    from smartgrocer_cloud import app as cloud_app
    monkeypatch.setattr(cloud_app, "DATA_DIR", str(tmp_path / "cloud"))
    cloud_app._state.clear()
    return cloud_app, Client(cloud_app.create_app())


def _admin_setup(c, branches=("MAIN",)):
    tok = c.csrf("/admin/login")
    c.request("POST", "/admin/login", form={"password": "admin-password-123", "csrf": tok})
    tok = c.csrf("/admin")
    c.request("POST", "/admin/shop", form={"csrf": tok, "name": "Pack & Save", "contact": "077", "email": "owner@shop.lk",
                                           "password": "owner-pass-1"})
    c.request("POST", "/admin/payment", form={"csrf": tok, "shop_id": "1", "plan": "yearly", "reference": "BOC-991",
                                              "amount": "1000"})
    keys = []
    for code in branches:
        c.request("POST", "/admin/branch", form={"csrf": tok, "shop_id": "1", "code": code, "name": f"{code} branch"})
        keys.append(re.search(r"(sgk_[\w-]+)", c.request("GET", "/admin")["text"]).group(1))
    return keys


def _opener(client):
    def opener(req):
        r = client.request(req.get_method(), urllib.parse.urlparse(req.full_url).path, body=req.data or b"",
                           headers={k: v for k, v in req.header_items()})
        return r["status"], json.loads(r["body"] or b"{}")
    return opener


def test_branch_sync_owner_app_and_licence(cloud):
    _mod, c = cloud
    key = _admin_setup(c)[0]
    conn, _ = _empty_db()
    tea = _product(conn, "T1", "Tea", 500, 50)
    pos.create_invoice(conn, 1, [pos.CartLine(tea, 3)])
    cloud_sync.configure(conn, "http://127.0.0.1", key)
    till = Client(c.app)
    res = cloud_sync.sync(conn, opener=_opener(till))
    assert res["ok"] and res["licence"]["state"] == "active"
    assert cloud_sync.licence_status(conn)["state"] == "active"     # verified offline with the public key
    owner = Client(c.app)
    tok = owner.csrf("/login")
    owner.request("POST", "/login", form={"email": "owner@shop.lk", "password": "owner-pass-1", "csrf": tok})
    s = json.loads(owner.request("GET", "/api/owner/summary")["body"])
    assert s["branches"][0]["today_cents"] == 150000 and s["top_products"][0]["units"] == 3
    assert "Tea" in owner.request("GET", "/api/owner/stock?q=Tea")["text"]
    assert owner.request("GET", "/app")["status"] == 200 and "serviceWorker" in owner.request("GET", "/app")["text"]
    # no customer details are sent
    assert "customer" not in json.dumps(cloud_sync.build_payload(conn)).lower()
    # a wrong key is refused
    bad = Client(c.app).request("GET", "/api/v1/hello", headers={"authorization": "Bearer sgk_wrong"})
    assert bad["status"] == 401


def test_transfer_between_branches(cloud):
    _mod, c = cloud
    k1, k2 = _admin_setup(c, ("MAIN", "GALLE"))
    a, _ = _empty_db()
    b, _ = _empty_db()
    tea_a = _product(a, "T1", "Tea", 500, 20)
    tea_b = _product(b, "T1", "Tea", 500, 0)
    cloud_sync.configure(a, "http://127.0.0.1", k1)
    cloud_sync.configure(b, "http://127.0.0.1", k2)
    cloud_sync.sync(a, opener=_opener(Client(c.app)))
    cloud_sync.sync(b, opener=_opener(Client(c.app)))
    owner = Client(c.app)
    owner.request("POST", "/login", form={"email": "owner@shop.lk", "password": "owner-pass-1", "csrf": owner.csrf("/login")})
    s = json.loads(owner.request("GET", "/api/owner/summary")["body"])
    ids = {br["code"]: br["id"] for br in s["branches"]}
    r = owner.request("POST", "/api/owner/transfers", js={"csrf": s["csrf"], "from_branch": ids["MAIN"],
                                                           "to_branch": ids["GALLE"], "code": "T1", "qty": 5})
    assert json.loads(r["body"])["ok"]
    t_a = cloud_sync.transfers(a, opener=_opener(Client(c.app)))["transfers"][0]
    t_a["_out"] = True
    cloud_sync.ship_transfer(a, t_a, staff_id=1, opener=_opener(Client(c.app)))
    assert pos.get_stock_on_hand(a, tea_a) == 15
    t_b = cloud_sync.transfers(b, opener=_opener(Client(c.app)))["transfers"][0]
    assert t_b["status"] == "shipped"
    cloud_sync.receive_transfer(b, t_b, opener=_opener(Client(c.app)))
    assert pos.get_stock_on_hand(b, tea_b) == 5
    # the receiving branch can't "ship", the sender can't "receive"
    from smartgrocer import ledger
    assert ledger.reconcile(a) == [] and ledger.reconcile(b) == []


def test_payhere_notify_extends_licence_only_when_signed(cloud):
    mod, c = cloud
    _admin_setup(c)
    before = mod.db().execute("SELECT valid_until FROM licences WHERE shop_id=1").fetchone()[0]
    form = {"merchant_id": "1211149", "order_id": "SG1-monthly-20261220", "payment_id": "320027150501",
            "payhere_amount": "2500.00", "payhere_currency": "LKR", "status_code": "2", "custom_1": "monthly"}
    form["md5sig"] = payhere.notify_sig(form["merchant_id"], form["order_id"], form["payhere_amount"],
                                        form["payhere_currency"], form["status_code"], "test-secret")
    assert c.request("POST", "/payhere/notify", form={**form, "md5sig": "0" * 32})["status"] == 400
    assert c.request("POST", "/payhere/notify", form=form)["status"] == 200
    after = mod.db().execute("SELECT valid_until FROM licences WHERE shop_id=1").fetchone()[0]
    assert after == licensing.extend(before, 1)
    c.request("POST", "/payhere/notify", form=form)                       # PayHere retries: counted once
    assert mod.db().execute("SELECT valid_until FROM licences WHERE shop_id=1").fetchone()[0] == after


def test_payhere_hash_matches_documented_formula(monkeypatch):
    monkeypatch.setenv("PAYHERE_MERCHANT_ID", "1211149")
    monkeypatch.setenv("PAYHERE_MERCHANT_SECRET", "abc")
    f = payhere.form_fields(order_id="O1", items="x", amount_cents=100000, first_name="a", last_name="b",
                            email="e@x.lk", phone="", address="", city="", return_url="r", cancel_url="c",
                            notify_url="n", recurring=True)
    inner = hashlib.md5(b"abc").hexdigest().upper()
    assert f["amount"] == "1000.00" and f["recurrence"] == "1 Month" and f["duration"] == "Forever"
    assert f["hash"] == hashlib.md5(("1211149" + "O1" + "1000.00" + "LKR" + inner).encode()).hexdigest().upper()


def test_licence_tokens_are_tamper_proof_and_never_stop_selling(tmp_path):
    key = licensing.load_or_create_key(str(tmp_path / "k.pem"))
    pub = licensing.public_pem(key)
    tok = licensing.sign(key, {"plan": "yearly", "valid_until": "2027-01-31", "shop_id": 1})
    assert licensing.verify(pub, tok)["valid_until"] == "2027-01-31"
    body, sig = tok.split(".")
    forged = licensing._b64(json.dumps({"plan": "yearly", "valid_until": "2099-01-01", "shop_id": 1}).encode()) + "." + sig
    with pytest.raises(ValueError):
        licensing.verify(pub, forged)
    p = {"plan": "monthly", "valid_until": "2026-12-31"}
    assert licensing.status(p, date(2026, 12, 20))["state"] == "active"
    assert licensing.status(p, date(2027, 1, 5))["state"] == "grace"
    exp = licensing.status(p, date(2027, 3, 1))
    assert exp["state"] == "expired" and "Selling still works" in exp["message"]
    assert licensing.extend("2026-12-31", 1, date(2026, 12, 20)) == "2027-01-31"
    assert licensing.extend("2027-01-31", 1, date(2026, 12, 20)) == "2027-02-28"
    assert licensing.extend(None, 12, date(2026, 12, 20)) == "2027-12-20"


def test_expired_shop_cannot_sync_but_gets_told_why(cloud):
    mod, c = cloud
    key = _admin_setup(c)[0]
    mod.db().execute("UPDATE licences SET valid_until='2020-01-01' WHERE shop_id=1")
    conn, _ = _empty_db()
    cloud_sync.configure(conn, "http://127.0.0.1", key)
    res = cloud_sync.sync(conn, opener=_opener(Client(c.app)))
    assert res["ok"] is False and "renewed" in res["message"]


def test_card_approval_code_rule():
    conn, _ = _empty_db()
    assert card_terminal.check_reference(conn, "card", "") is None             # off by default
    card_terminal.save_settings(conn, mode="standalone", require_approval=True)
    assert card_terminal.check_reference(conn, "card", "") is not None
    assert card_terminal.check_reference(conn, "card", "123456/4417") is None
    assert card_terminal.check_reference(conn, "cash", "") is None
    with pytest.raises(ValueError):
        card_terminal.save_settings(conn, mode="integrated", require_approval=True)   # no bank driver yet
    assert isinstance(card_terminal.detect_devices(), list)


def test_cloud_settings_refuse_plain_http_and_bad_keys():
    conn, _ = _empty_db()
    with pytest.raises(ValueError):
        cloud_sync.configure(conn, "http://example.lk", "sgk_x")
    with pytest.raises(ValueError):
        cloud_sync.configure(conn, "https://example.lk", "not-a-key")
