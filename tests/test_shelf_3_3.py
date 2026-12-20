"""3.3: customers taking packs from the back of the shelf, and old/new
printed prices side by side."""

from datetime import date, timedelta

import pytest

from smartgrocer import ledger, pos, purchases, shelf
from tests.test_core_hardening import _empty_db, _product

TODAY = date.today()


def _d(n):
    return (TODAY + timedelta(days=n)).isoformat()


def _milk(conn):
    pos.add_product(conn, code="M1", name_en="Milk 1L", category="Dairy", cost_price=300, cash_price=450,
                    is_perishable=True)
    return conn.execute("SELECT id FROM products WHERE code='M1'").fetchone()["id"]


def _qty(conn, bid):
    return conn.execute("SELECT qty_remaining FROM stock_batches WHERE id=?", (bid,)).fetchone()[0]


def _lines(conn, inv_no):
    return conn.execute("SELECT ii.batch_id, ii.qty, ii.unit_price, ii.override_reason FROM invoice_items ii "
                        "JOIN invoices i ON i.id=ii.invoice_id WHERE i.invoice_no=? ORDER BY ii.id", (inv_no,)).fetchall()


def test_never_charges_more_than_the_price_printed_on_the_pack():
    conn, _ = _empty_db()
    milk = _milk(conn)
    old = pos.receive_stock(conn, product_id=milk, qty=2, expiry_date=_d(3), marked_price=450)
    conn.execute("UPDATE products SET cash_price=480 WHERE id=?", (milk,))      # price rise
    new = pos.receive_stock(conn, product_id=milk, qty=5, expiry_date=_d(9), marked_price=480)
    conn.commit()
    # three units, no choice made: the 2 old packs (FEFO) at 450, then 1 new at 480
    r = pos.create_invoice(conn, 1, [pos.CartLine(milk, 3)])
    rows = _lines(conn, r.invoice_no)
    assert [(x["batch_id"], x["qty"], x["unit_price"]) for x in rows] == [(old, 2, 450), (new, 1, 480)]
    assert rows[0]["override_reason"] == "price printed on the pack"
    assert r.net_total == 1380


def test_price_choices_and_cashier_choice_books_the_right_batch():
    conn, _ = _empty_db()
    milk = _milk(conn)
    old = pos.receive_stock(conn, product_id=milk, qty=4, expiry_date=_d(3))
    conn.execute("UPDATE products SET cash_price=480 WHERE id=?", (milk,))
    assert pos.keep_old_price_for_stock(conn, milk, 450) == 4     # old packs show 450
    new = pos.receive_stock(conn, product_id=milk, qty=6, expiry_date=_d(9), marked_price=480)
    ch = pos.price_choices(conn, milk)
    assert [c["price"] for c in ch] == [450, 480] and ch[0]["qty"] == 4
    # customer took a NEW pack from the back: cashier picks 480
    r = pos.create_invoice(conn, 1, [pos.CartLine(milk, 1, pack_price=480)])
    assert _lines(conn, r.invoice_no)[0]["batch_id"] == new and r.net_total == 480
    assert _qty(conn, old) == 4 and _qty(conn, new) == 5
    assert shelf.open_signals(conn) == []           # records matched the pack


def test_pack_not_in_records_still_sells_and_raises_a_shelf_signal():
    conn, _ = _empty_db()
    milk = _milk(conn)
    old = pos.receive_stock(conn, product_id=milk, qty=2, expiry_date=_d(3), lot_no="A1")
    new = pos.receive_stock(conn, product_id=milk, qty=5, expiry_date=_d(9), lot_no="B2")
    # two customers took new packs from the back, but no QR -> the system booked the old batch
    pos.create_invoice(conn, 1, [pos.CartLine(milk, 2)])
    assert _qty(conn, old) == 0 and _qty(conn, new) == 5
    # now an OLD pack (lot A1) is scanned by its QR code: records say sold out
    r = pos.create_invoice(conn, 1, [pos.CartLine(milk, 1, lot_hint="A1", expiry_hint=_d(3))])
    assert r.net_total == 450 and _qty(conn, new) == 4
    sig = shelf.open_signals(conn)
    assert len(sig) == 1 and sig[0]["kind"] == "pack" and "lot A1" in sig[0]["detail"]
    item = next(i for i in shelf.check_list(conn) if i["product_id"] == milk)
    assert item["reasons"][0] == "till"


def test_qr_lot_books_the_exact_batch_when_it_is_in_stock():
    conn, _ = _empty_db()
    milk = _milk(conn)
    old = pos.receive_stock(conn, product_id=milk, qty=2, expiry_date=_d(3), lot_no="A1")
    new = pos.receive_stock(conn, product_id=milk, qty=5, expiry_date=_d(9), lot_no="B2")
    pos.create_invoice(conn, 1, [pos.CartLine(milk, 1, lot_hint="B2")])
    assert _qty(conn, old) == 2 and _qty(conn, new) == 4


def test_shelf_check_list_and_recount_moves_quantities_between_batches():
    conn, _ = _empty_db()
    milk = _milk(conn)
    old = pos.receive_stock(conn, product_id=milk, qty=3, expiry_date=_d(4))
    new = pos.receive_stock(conn, product_id=milk, qty=6, expiry_date=_d(12))
    pos.create_invoice(conn, 1, [pos.CartLine(milk, 3)])          # system: old sold out
    assert _qty(conn, old) == 0
    item = next(i for i in shelf.check_list(conn) if i["product_id"] == milk) \
        if any(i["product_id"] == milk for i in shelf.check_list(conn)) else None
    assert item is None              # only one batch in stock now -> not flagged by rotation
    cands = {c["id"] for c in shelf.recount_candidates(conn, milk)}
    assert {old, new} <= cands       # the sold-out old batch can still be counted
    # staff count: 2 old packs and 4 new on the shelf (customers took new ones)
    res = shelf.recount(conn, milk, {old: 2, new: 4}, staff_id=1, note="Monday check")
    assert res == {"before": 6, "after": 6, "moved": 4, "difference": 0}
    assert _qty(conn, old) == 2 and _qty(conn, new) == 4
    mv = conn.execute("SELECT reason, ref FROM stock_movements WHERE batch_id=? ORDER BY id DESC", (old,)).fetchone()
    assert mv["reason"] == "count" and mv["ref"].startswith("shelf check")
    assert ledger.reconcile(conn) == []          # ledger still matches the batches
    # now two dated batches, oldest within 14 days -> rotation check listed
    item = next(i for i in shelf.check_list(conn) if i["product_id"] == milk)
    assert "rotation" in item["reasons"] and item["oldest_expiry"] == _d(4)
    with pytest.raises(ValueError):
        shelf.recount(conn, milk, {old: -1})


def test_rotation_note_at_receiving_and_two_prices_flag():
    conn, _ = _empty_db()
    milk = _milk(conn)
    pos.receive_stock(conn, product_id=milk, qty=3, expiry_date=_d(4), marked_price=450)
    conn.execute("UPDATE products SET cash_price=480 WHERE id=?", (milk,))
    conn.commit()
    new = pos.receive_stock(conn, product_id=milk, qty=6, expiry_date=_d(12), marked_price=480)
    note = shelf.rotation_note(conn, milk, new)
    assert "3 older pack(s)" in note and "IN FRONT" in note and "different printed prices" in note
    item = next(i for i in shelf.check_list(conn) if i["product_id"] == milk)
    assert "two_prices" in item["reasons"] and "LKR 450.00 and LKR 480.00" in item["why"]


def test_old_printed_price_below_minimum_price_needs_no_approval():
    conn, _ = _empty_db()
    milk = _milk(conn)
    pos.receive_stock(conn, product_id=milk, qty=2, expiry_date=_d(3), marked_price=430)
    conn.execute("UPDATE products SET cash_price=480, min_price=470 WHERE id=?", (milk,))
    conn.commit()
    r = pos.create_invoice(conn, 1, [pos.CartLine(milk, 1)])     # legal: printed price
    assert r.net_total == 430


def test_hints_survive_the_offline_queue_and_held_bills():
    conn, _ = _empty_db()
    milk = _milk(conn)
    line = pos.CartLine(milk, 2, pack_price=450, expiry_hint=_d(3), lot_hint="A1")
    assert pos.cart_line_from_dict(pos._cart_dict(line)) == line
    pos.receive_stock(conn, product_id=milk, qty=5, expiry_date=_d(3))
    hid = pos.hold_cart(conn, staff_id=1, cart=[line], price_tier="cash")
    cart, _tier, _c = pos.resume_held_invoice(conn, hid)
    assert cart == [line]


def test_delivery_lines_carry_the_printed_price():
    conn, _ = _empty_db()
    milk = _milk(conn)
    sup = conn.execute("INSERT INTO suppliers (name) VALUES ('Dairy Co')").lastrowid
    conn.commit()
    purchases.receive_purchase(conn, supplier_id=sup, lines=[
        {"product_id": milk, "qty": 6, "cost_price": 300, "expiry_date": _d(7), "marked_price": 480}],
        payment_method="cash")
    assert conn.execute("SELECT marked_price FROM stock_batches").fetchone()[0] == 480


def test_delivery_with_higher_printed_price_raises_shelf_price_but_not_old_packs():
    conn, _ = _empty_db()
    milk = _milk(conn)
    old = pos.receive_stock(conn, product_id=milk, qty=3, expiry_date=_d(4))
    new = pos.receive_stock(conn, product_id=milk, qty=6, expiry_date=_d(12), marked_price=480)
    assert pos.raise_price_with_new_stock(conn, milk, 480, new) == 3
    p = conn.execute("SELECT cash_price, credit_price FROM products WHERE id=?", (milk,)).fetchone()
    assert (p["cash_price"], p["credit_price"]) == (480, 480)
    assert conn.execute("SELECT marked_price FROM stock_batches WHERE id=?", (old,)).fetchone()[0] == 450
    r = pos.create_invoice(conn, 1, [pos.CartLine(milk, 1)])
    assert r.net_total == 450        # the old pack, first-expiring, at its printed price
