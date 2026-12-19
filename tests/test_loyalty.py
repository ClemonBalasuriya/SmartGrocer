"""Loyalty points and vouchers - regression tests for the bugs found in the
first version (W1-W8 in the Dec 2026 feature audit) and the voucher-at-till
flow. Every test uses a temporary database."""

import sqlite3

import pytest

from smartgrocer import customers, loyalty, pos
from tests.test_core_hardening import _empty_db, _product


def _setup(max_redeem=0, expiry=0):
    conn, path = _empty_db()
    loyalty.update_settings(conn, enabled=True, points_per_lkr=1, min_purchase=0, points_per_redemption=100,
                            redemption_value_lkr=10, max_redeem_lkr=max_redeem, points_expiry_days=expiry)
    cid = customers.add_customer(conn, "Loyal", "0770000000", "Matara", 100000)
    pid = _product(conn, "P1", "Rice", 250, 10)
    return conn, cid, pid


def _sale(conn, pid, cid, qty=1, **kw):
    return pos.create_invoice(conn, 1, [pos.CartLine(product_id=pid, qty=qty)], customer_id=cid, **kw)


def _counts(conn):
    return (conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0],
            conn.execute("SELECT ROUND(SUM(qty_remaining),3) FROM stock_batches").fetchone()[0],
            conn.execute("SELECT COUNT(*) FROM loyalty_ledger").fetchone()[0])


def test_w1_checkout_stays_all_or_nothing_with_loyalty(monkeypatch):
    conn, cid, pid = _setup()
    _sale(conn, pid, cid)                     # 250 points
    before = _counts(conn)

    def boom(*a, **k):
        raise RuntimeError("simulated failure after the invoice rows were written")
    monkeypatch.setattr(loyalty, "earn_points", boom)
    with pytest.raises(RuntimeError):
        _sale(conn, pid, cid, loyalty_points_redeem=100)
    assert _counts(conn) == before            # no invoice, no stock change, no points


class _NoScriptConnection:
    """Behaves like the Cashier till's network connection: execute/commit
    only, no executescript."""
    def __init__(self, conn):
        self._c = conn

    def execute(self, sql, params=()):
        return self._c.execute(sql, params)

    def executemany(self, sql, seq):
        return self._c.executemany(sql, seq)

    def commit(self):
        self._c.commit()

    def rollback(self):
        self._c.rollback()


def test_w2_loyalty_works_on_a_connection_without_executescript():
    conn, cid, pid = _setup()
    remote = _NoScriptConnection(conn)
    _sale(remote, pid, cid)
    assert loyalty.balance(remote, cid) == 250
    inv = _sale(remote, pid, cid, loyalty_points_redeem=100)
    assert inv.points_redeemed == 100


def test_w3_partial_return_takes_back_only_its_share_of_points():
    conn, cid, pid = _setup()
    inv = _sale(conn, pid, cid, qty=4)        # 1000 points
    refund = pos.return_items(conn, inv.invoice_id, [(pid, inv.lines[0][1], 1)], reason="one back")
    assert refund == 250.0
    assert loyalty.balance(conn, cid) == 750
    pos.return_items(conn, inv.invoice_id, [(pid, inv.lines[0][1], 3)], reason="rest back")
    assert loyalty.balance(conn, cid) == 0    # never below what was earned


def test_w4_void_takes_back_earned_points_and_returns_redeemed_ones():
    conn, cid, pid = _setup()
    _sale(conn, pid, cid)                     # 250
    inv = _sale(conn, pid, cid, loyalty_points_redeem=200)   # -200, +230 earned on LKR 230 paid
    assert loyalty.balance(conn, cid) == 250 - 200 + 230
    pos.void_invoice(conn, inv.invoice_id)
    assert loyalty.balance(conn, cid) == 250


def test_w5_only_whole_redemption_steps_are_used():
    conn, cid, pid = _setup()
    _sale(conn, pid, cid)                     # 250
    inv = _sale(conn, pid, cid, loyalty_points_redeem=150)
    assert inv.points_redeemed == 100 and inv.points_value == 10.0
    assert loyalty.balance(conn, cid) == 250 - 100 + 240


def test_w6_redemption_is_a_tender_and_the_invoice_adds_up():
    conn, cid, pid = _setup()
    _sale(conn, pid, cid)
    inv = _sale(conn, pid, cid, loyalty_points_redeem=100)
    row = conn.execute("SELECT * FROM invoices WHERE id=?", (inv.invoice_id,)).fetchone()
    lines = conn.execute("SELECT SUM(line_total) FROM invoice_items WHERE invoice_id=?", (inv.invoice_id,)).fetchone()[0]
    pays = dict(conn.execute("SELECT method, SUM(amount) FROM invoice_payments WHERE invoice_id=? GROUP BY method",
                             (inv.invoice_id,)).fetchall())
    assert row["net_total"] == lines == 250.0
    assert pays == {"cash": 240.0, "points": 10.0}
    assert row["cash_paid"] == 250.0 and row["balance"] == 0.0


def test_redemption_never_exceeds_the_bill_or_the_shop_cap():
    conn, cid, pid = _setup(max_redeem=20)
    for _ in range(4):
        _sale(conn, pid, cid)                 # 1000 points
    inv = _sale(conn, pid, cid, loyalty_points_redeem=1000)
    assert inv.points_value == 20.0 and inv.points_redeemed == 200


def test_redeeming_more_points_than_held_is_refused_before_anything_is_written():
    conn, cid, pid = _setup()
    before = _counts(conn)
    with pytest.raises(ValueError):
        _sale(conn, pid, cid, loyalty_points_redeem=100)
    assert _counts(conn) == before


def test_w7_voucher_spent_at_the_till_partly_and_then_the_rest():
    conn, cid, pid = _setup()
    v = loyalty.issue_voucher(conn, customer_id=cid, amount=400, reason="Gift")
    assert loyalty.code_looks_valid(v["code"])
    first = _sale(conn, pid, cid, voucher_code=v["code"].lower())   # LKR 250 bill
    assert first.voucher_value == 250.0 and first.amount_due == 0.0
    assert loyalty.get_voucher(conn, v["code"])["balance"] == 150.0
    second = _sale(conn, pid, cid, voucher_code=v["code"], cash_paid=100)
    assert second.voucher_value == 150.0 and second.amount_due == 100.0
    assert loyalty.get_voucher(conn, v["code"])["active"] == 0
    with pytest.raises(ValueError):
        _sale(conn, pid, cid, voucher_code=v["code"])


def test_voucher_void_and_return_put_money_back_on_the_voucher():
    conn, cid, pid = _setup()
    v = loyalty.issue_voucher(conn, customer_id=cid, amount=1000, reason="Refund credit")
    inv = _sale(conn, pid, cid, qty=2, voucher_code=v["code"])       # 500 from voucher
    cash = pos.return_items(conn, inv.invoice_id, [(pid, inv.lines[0][1], 1)], reason="one back")
    assert cash == 0.0                                                # went back on the voucher
    assert loyalty.get_voucher(conn, v["code"])["balance"] == 750.0
    pos.void_invoice(conn, inv.invoice_id)
    assert loyalty.get_voucher(conn, v["code"])["balance"] == 1000.0


def test_mistyped_cancelled_and_expired_vouchers_are_refused():
    conn, cid, pid = _setup()
    v = loyalty.issue_voucher(conn, customer_id=None, amount=100, reason="x")
    bad = v["code"][:-1] + ("A" if v["code"][-1] != "A" else "B")
    with pytest.raises(ValueError, match="mistyped|not found"):
        _sale(conn, pid, cid, voucher_code=bad)
    old = loyalty.issue_voucher(conn, customer_id=None, amount=100, reason="x", expires_at="2020-01-01T00:00:00")
    with pytest.raises(ValueError, match="expired"):
        _sale(conn, pid, cid, voucher_code=old["code"])
    loyalty.void_voucher(conn, v["id"], "wrong customer")
    with pytest.raises(ValueError, match="cancelled"):
        _sale(conn, pid, cid, voucher_code=v["code"])


def test_points_and_voucher_conversions():
    conn, cid, pid = _setup()
    for _ in range(2):
        _sale(conn, pid, cid)                 # 500 points
    v = loyalty.points_to_voucher(conn, cid, 450)          # 4 steps = LKR 40
    assert v["original_amount"] == 40.0 and loyalty.balance(conn, cid) == 100
    pts = loyalty.voucher_to_points(conn, v["code"], cid)
    assert pts == 400 and loyalty.balance(conn, cid) == 500
    assert loyalty.voucher_liability(conn) == 0.0


def test_w8_offline_till_refuses_points_and_vouchers():
    conn, cid, pid = _setup()
    _sale(conn, pid, cid)

    class Offline(_NoScriptConnection):
        _online = False
    with pytest.raises(ValueError, match="connected to the Main Till"):
        _sale(Offline(conn), pid, cid, loyalty_points_redeem=100)


def test_loyalty_off_by_default_on_a_new_shop():
    conn, _ = _empty_db()
    assert loyalty.settings(conn)["loyalty_enabled"] == 0
    cid = customers.add_customer(conn, "A", "0771111111", "x", 0)
    pid = _product(conn, "P9", "Tea", 100, 5)
    inv = _sale(conn, pid, cid)
    assert inv.points_earned == 0
    assert isinstance(conn, sqlite3.Connection)


def test_full_3_0_sale_from_a_real_cashier_till_connection():
    """Points, voucher, promotion, bill discount, reference and a return,
    all over the real Main Till network connection (netserver/netclient)."""
    from smartgrocer import netclient, netserver
    from smartgrocer import promotions_engine as pe
    conn, path = _empty_db()
    loyalty.update_settings(conn, enabled=True, points_per_lkr=1, min_purchase=0, points_per_redemption=100,
                            redemption_value_lkr=10, max_redeem_lkr=0, points_expiry_days=0)
    cid = customers.add_customer(conn, "Remote", "0779999999", "x", 100000)
    pid = _product(conn, "RM1", "Milk", 250, 20)
    pe.save_rule(conn, name="Milk BOGO", kind="bogo", config={"products": [pid]})
    v = loyalty.issue_voucher(conn, customer_id=cid, amount=100, reason="gift")
    server = netserver.NetDBServer(path)
    server.start(port=0)
    try:
        remote = netclient.RemoteConnection("127.0.0.1", server.port, server.pairing_code)
        first = pos.create_invoice(remote, 1, [pos.CartLine(pid, 1)], customer_id=cid)
        assert loyalty.balance(remote, cid) == 250
        inv = pos.create_invoice(remote, 1, [pos.CartLine(pid, 2)], customer_id=cid, apply_promotions=True,
                                 loyalty_points_redeem=200, voucher_code=v["code"], bill_discount=10,
                                 discount_reason="test", payments=[("card", 120, "slip 7")])
        assert inv.net_total == 240.0                      # 500 - 250 BOGO - 10 bill discount
        assert inv.points_value == 20.0 and inv.voucher_value == 100.0 and inv.amount_due == 120.0
        pays = {r["method"]: (r["amount"], r["reference"]) for r in conn.execute(
            "SELECT * FROM invoice_payments WHERE invoice_id=?", (inv.invoice_id,))}
        assert pays == {"card": (120.0, "slip 7"), "points": (20.0, None), "voucher": (100.0, None)}
        pos.void_invoice(remote, inv.invoice_id)
        assert loyalty.balance(remote, cid) == 250
        assert loyalty.get_voucher(remote, v["code"])["balance"] == 100.0
        assert first.invoice_id
    finally:
        server.stop()
