"""Phase 1 (checkout and cash) and Phase 2 (roles and permissions)."""

import pytest

from smartgrocer import cash_drawer, customers, loyalty, permissions, pos, staff
from tests.test_core_hardening import _empty_db, _product


def _shop():
    conn, _ = _empty_db()
    rice = _product(conn, "R1", "Rice", 250, 50, cost=200)
    dhal = _product(conn, "D1", "Dhal", 400, 50, cost=300)
    return conn, rice, dhal


# ------------------------------- bill discount --------------------------------

def test_bill_discount_is_stored_with_reason_and_spread_over_lines():
    conn, rice, dhal = _shop()
    inv = pos.create_invoice(conn, 1, [pos.CartLine(rice, 2), pos.CartLine(dhal, 1)],
                             bill_discount=90, discount_reason="Regular customer")
    row = conn.execute("SELECT * FROM invoices WHERE id=?", (inv.invoice_id,)).fetchone()
    assert row["bill_discount"] == 90.0 and row["discount_reason"] == "Regular customer"
    assert row["subtotal"] == 900.0 and row["net_total"] == 810.0 and row["discount"] == 90.0
    lines = conn.execute("SELECT SUM(line_total) FROM invoice_items WHERE invoice_id=?", (inv.invoice_id,)).fetchone()[0]
    assert lines == 810.0


def test_bill_discount_bigger_than_bill_is_refused():
    conn, rice, _ = _shop()
    with pytest.raises(ValueError, match="more than the bill"):
        pos.create_invoice(conn, 1, [pos.CartLine(rice, 1)], bill_discount=300)


# ------------------------------- price override -------------------------------

def test_price_override_needs_a_reason_and_is_recorded():
    conn, rice, _ = _shop()
    with pytest.raises(ValueError, match="reason"):
        pos.create_invoice(conn, 1, [pos.CartLine(rice, 1, unit_price=230)])
    inv = pos.create_invoice(conn, 1, [pos.CartLine(rice, 1, unit_price=230, override_reason="Torn bag")])
    item = conn.execute("SELECT * FROM invoice_items WHERE invoice_id=?", (inv.invoice_id,)).fetchone()
    assert item["unit_price"] == 230.0 and item["list_price"] == 250.0 and item["override_reason"] == "Torn bag"


def test_below_minimum_price_needs_approval():
    conn, rice, _ = _shop()
    conn.execute("UPDATE products SET min_price=240 WHERE id=?", (rice,))
    conn.commit()
    before = conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0]
    with pytest.raises(pos.PriceRuleError, match="minimum price"):
        pos.create_invoice(conn, 1, [pos.CartLine(rice, 1, unit_price=220, override_reason="x")])
    assert conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0] == before
    pos.create_invoice(conn, 1, [pos.CartLine(rice, 1, unit_price=220, override_reason="x")], price_approved=True)


def test_below_cost_only_warns_unless_the_shop_blocks_it():
    conn, rice, _ = _shop()
    cart = [pos.CartLine(rice, 1, discount=60)]           # 190 each, cost 200
    assert any("below cost" in w for w in pos.price_warnings(conn, cart))
    pos.create_invoice(conn, 1, cart)                      # allowed: warning only
    conn.execute("UPDATE shop_settings SET block_below_cost=1 WHERE id=1")
    conn.commit()
    with pytest.raises(pos.PriceRuleError, match="below cost"):
        pos.create_invoice(conn, 1, [pos.CartLine(rice, 1, discount=60)])


def test_customer_special_price_is_used():
    conn, rice, _ = _shop()
    cid = customers.add_customer(conn, "Hotel", "0772222222", "Galle", 0)
    conn.execute("INSERT INTO customer_prices (customer_id, product_id, price, updated_at) VALUES (?,?,?,datetime('now'))",
                 (cid, rice, 235))
    conn.commit()
    inv = pos.create_invoice(conn, 1, [pos.CartLine(rice, 2)], customer_id=cid)
    assert inv.net_total == 470.0


# ------------------------------- tenders --------------------------------------

def test_bank_transfer_and_qr_with_references():
    conn, rice, dhal = _shop()
    inv = pos.create_invoice(conn, 1, [pos.CartLine(rice, 1), pos.CartLine(dhal, 1)],
                             payments=[("bank", 400, "BOC 99812"), ("qr", 250, "LQR-77")])
    rows = {r["method"]: r["reference"] for r in conn.execute(
        "SELECT method, reference FROM invoice_payments WHERE invoice_id=?", (inv.invoice_id,))}
    assert rows == {"bank": "BOC 99812", "qr": "LQR-77"}


def test_unknown_payment_method_is_refused():
    conn, rice, _ = _shop()
    with pytest.raises(ValueError, match="Unknown payment method"):
        pos.create_invoice(conn, 1, [pos.CartLine(rice, 1)], payments=[("bitcoin", 250)])


# ------------------------------- cash drawer ----------------------------------

def test_cash_in_out_and_expected_cash():
    conn, rice, _ = _shop()
    cash_drawer.open_session(conn, 1, 1000)
    pos.create_invoice(conn, 1, [pos.CartLine(rice, 2)])                 # +500 cash
    cash_drawer.add_cash_movement(conn, kind="in", amount=500, reason="Float top-up", staff_id=1)
    cash_drawer.add_cash_movement(conn, kind="out", amount=300, reason="Bought milk", staff_id=1)
    session = cash_drawer.get_open_session(conn)
    assert cash_drawer.expected_cash(conn, session) == 1700.0
    with pytest.raises(ValueError, match="reason"):
        cash_drawer.add_cash_movement(conn, kind="out", amount=10, reason=" ", staff_id=1)
    with pytest.raises(ValueError, match="isn't that much"):
        cash_drawer.add_cash_movement(conn, kind="out", amount=5000, reason="bank", staff_id=1)


def test_large_cash_out_needs_approval():
    conn, _, _ = _shop()
    conn.execute("UPDATE shop_settings SET cash_out_approval_over=1000 WHERE id=1")
    conn.commit()
    cash_drawer.open_session(conn, 1, 5000)
    with pytest.raises(cash_drawer.ApprovalNeeded):
        cash_drawer.add_cash_movement(conn, kind="out", amount=2000, reason="Bank deposit", staff_id=2)
    cash_drawer.add_cash_movement(conn, kind="out", amount=2000, reason="Bank deposit", staff_id=2, approved_by=1)


def test_refund_back_onto_a_voucher_does_not_reduce_drawer_cash():
    conn, rice, _ = _shop()
    cash_drawer.open_session(conn, 1, 0)
    v = loyalty.issue_voucher(conn, customer_id=None, amount=500, reason="gift")
    inv = pos.create_invoice(conn, 1, [pos.CartLine(rice, 2)], voucher_code=v["code"])
    pos.return_items(conn, inv.invoice_id, [(rice, inv.lines[0][1], 1)], reason="back")
    assert cash_drawer.expected_cash(conn, cash_drawer.get_open_session(conn)) == 0.0


def test_shift_hand_over_records_each_cashiers_variance():
    conn, rice, _ = _shop()
    cash_drawer.open_session(conn, 1, 1000)
    cash_drawer.start_shift(conn, 2)
    pos.create_invoice(conn, 2, [pos.CartLine(rice, 4)])                 # +1000
    res = cash_drawer.hand_over(conn, counted_cash=1990, next_staff_id=1)
    assert res["expected_cash"] == 2000.0 and res["variance"] == -10.0
    assert cash_drawer.current_shift(conn)["staff_id"] == 1
    session = cash_drawer.get_open_session(conn)
    cash_drawer.close_session(conn, session["id"], 1990)
    assert all(s["ended_at"] for s in cash_drawer.shift_history(conn, session["id"]))


def test_x_and_z_reports():
    conn, rice, dhal = _shop()
    sid = cash_drawer.open_session(conn, 1, 500)
    pos.create_invoice(conn, 1, [pos.CartLine(rice, 1)])
    pos.create_invoice(conn, 1, [pos.CartLine(dhal, 1)], payments=[("card", 400, "slip 1")])
    x = cash_drawer.session_report(conn)
    assert x["kind"] == "X" and x["sales_count"] == 2 and x["net"] == 650.0
    assert dict(x["tenders"]) == {"card": 400.0, "cash": 250.0}
    assert x["expected_cash"] == 750.0
    cash_drawer.close_session(conn, sid, 750)
    z = cash_drawer.session_report(conn, sid)
    assert z["kind"] == "Z" and z["variance"] == 0.0
    text = cash_drawer.report_text(z)
    assert "Z REPORT" in text and "Card" in text


# ------------------------------- roles ----------------------------------------

def test_seven_roles_with_sensible_defaults():
    conn, _, _ = _empty_db(), None, None
    conn = conn[0]
    ids = {role: staff.add_staff(conn, f"{role} person", role, "5821") for role in
           ("manager", "supervisor", "stock_manager", "accountant")}
    assert permissions.can(conn, ids["supervisor"], "sale.void")
    assert not permissions.can(conn, ids["supervisor"], "product.edit")
    assert permissions.can(conn, ids["stock_manager"], "stock.receive")
    assert not permissions.can(conn, ids["stock_manager"], "sale.void")
    assert permissions.can(conn, ids["accountant"], "dashboard.finance")
    assert not permissions.can(conn, ids["accountant"], "sale.create")
    assert permissions.can(conn, ids["manager"], "purchase.approve")
    assert not permissions.can(conn, ids["manager"], "staff.manage")


def test_only_the_owner_edits_permissions_and_the_owner_cannot_be_locked_out():
    conn, _ = _empty_db()
    owner = conn.execute("SELECT id FROM staff WHERE role='owner'").fetchone()[0]
    admin = conn.execute("SELECT id FROM staff WHERE role='admin'").fetchone()[0]
    cashier = conn.execute("SELECT id FROM staff WHERE role='cashier'").fetchone()[0]
    with pytest.raises(permissions.PermissionDenied):
        permissions.set_permission(conn, role="cashier", permission="sale.void", allowed=True, changed_by=admin)
    permissions.set_permission(conn, role="cashier", permission="sale.void", allowed=True, changed_by=owner)
    assert permissions.can(conn, cashier, "sale.void")
    with pytest.raises(ValueError):
        permissions.set_permission(conn, role="owner", permission="backup.restore", allowed=False, changed_by=owner)
    assert permissions.can(conn, owner, "backup.restore")
    permissions.reset_role(conn, "cashier", owner)
    assert not permissions.can(conn, cashier, "sale.void")
    assert conn.execute("SELECT COUNT(*) FROM permission_changes").fetchone()[0] > 0


def test_nobody_approves_their_own_request():
    conn, _ = _empty_db()
    sup = staff.add_staff(conn, "Sup", "supervisor", "5821")
    assert not permissions.approve(conn, manager_id=sup, pin="5821", permission="sale.void", for_staff_id=sup)
    cashier = conn.execute("SELECT id FROM staff WHERE role='cashier'").fetchone()[0]
    assert permissions.approve(conn, manager_id=sup, pin="5821", permission="sale.void", for_staff_id=cashier)
