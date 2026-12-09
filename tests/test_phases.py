"""
Tests for the roadmap phases built after core-hardening (Dec 2026):
stock ledger, void records and credit notes (Phase 4), shop features
(Phase 8), the owner dashboard (Phases 5-7), tax and RAMIS (Phase 9) and
security/packaging helpers (Phases 10-11).

Every test uses its own throwaway database.
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from smartgrocer import customers, db, ledger, pos, stock_take, suppliers


def _empty_db():
    path = Path(tempfile.mkdtemp()) / "phases.db"
    return db.reset_db(path), path


def _product(conn, code, name, price, qty, cost=None, category="Test"):
    pos.add_product(conn, code=code, name_en=name, category=category,
                    cost_price=cost if cost is not None else round(price * 0.8, 2),
                    cash_price=price, initial_qty=qty)
    return conn.execute("SELECT id FROM products WHERE code=?", (code,)).fetchone()["id"]


# --------------------------------------------------------------------------- #
# Phase 4 - ledger, voids, credit notes
# --------------------------------------------------------------------------- #

def test_every_stock_change_is_in_the_ledger_and_labelled():
    conn, _ = _empty_db()
    sid = suppliers.add_supplier(conn, "Lanka Foods")
    rice = _product(conn, "111", "Rice", 250, 20)
    dhal = _product(conn, "222", "Dhal", 150, 10)
    pos.receive_stock(conn, product_id=rice, qty=5, supplier_id=sid)
    sale = pos.create_invoice(conn, 1, [pos.CartLine(product_id=rice, qty=7), pos.CartLine(product_id=dhal, qty=2)])
    pos.return_items(conn, sale.invoice_id, [(rice, sale.lines[0][1], 1)], reason="damaged", staff_id=1)
    sale2 = pos.create_invoice(conn, 1, [pos.CartLine(product_id=dhal, qty=1)])
    pos.void_invoice(conn, sale2.invoice_id, staff_id=1, reason="wrong item")
    batch = conn.execute("SELECT id FROM stock_batches WHERE supplier_id=?", (sid,)).fetchone()["id"]
    suppliers.return_to_supplier(conn, batch_id=batch, qty=2, reason="expired")
    take = stock_take.start_session(conn, 1, "Test")
    rows = stock_take.products_for_count(conn, "Test")
    stock_take.save_counts(conn, take, [
        (r["product_id"], r["system_qty"], r["system_qty"] - (1 if r["product_id"] == dhal else 0), r["cost_price"])
        for r in rows
    ])
    stock_take.finish_session(conn, take, apply_adjustments=True, actor_staff_id=1, actor_name="Admin")

    assert ledger.reconcile(conn) == []
    reasons = {r["reason"] for r in conn.execute("SELECT DISTINCT reason FROM stock_movements")}
    assert reasons == {"receive", "sale", "return", "void", "supplier_return", "count"}
    assert "unlabelled" not in reasons
    on_hand = pos.get_stock_on_hand(conn, rice)
    ledger_total = conn.execute("SELECT SUM(qty_change) FROM stock_movements WHERE product_id=?", (rice,)).fetchone()[0]
    assert round(ledger_total, 3) == on_hand == 17  # 20 + 5 - 7 + 1 - 2


def test_ledger_opening_balance_explains_an_existing_database():
    conn, path = _empty_db()
    rice = _product(conn, "111", "Rice", 250, 12)
    # Simulate a database from before the ledger existed.
    conn.executescript("DROP TRIGGER trg_stock_ledger_insert; DROP TRIGGER trg_stock_ledger_update; "
                       "DROP TRIGGER trg_stock_ledger_delete; DELETE FROM stock_movements;")
    conn.execute("UPDATE stock_batches SET qty_remaining=9")
    conn.commit()
    db.init_db(conn)  # upgrade
    assert ledger.reconcile(conn) == []
    assert conn.execute("SELECT reason, qty_change FROM stock_movements").fetchall()[0][:] == ("opening", 9.0)
    pos.create_invoice(conn, 1, [pos.CartLine(product_id=rice, qty=2)])
    assert ledger.reconcile(conn) == []


def test_unlabelled_change_is_still_recorded():
    conn, _ = _empty_db()
    rice = _product(conn, "111", "Rice", 250, 5)
    conn.execute("UPDATE stock_batches SET qty_remaining = qty_remaining - 1 WHERE product_id=?", (rice,))
    conn.commit()
    last = conn.execute("SELECT reason, qty_change FROM stock_movements ORDER BY id DESC LIMIT 1").fetchone()
    assert last["reason"] == "unlabelled" and last["qty_change"] == -1
    assert ledger.reconcile(conn) == []


def test_void_keeps_the_invoice_figures_and_records_who_and_why():
    conn, _ = _empty_db()
    rice = _product(conn, "111", "Rice", 250, 5)
    sale = pos.create_invoice(conn, 1, [pos.CartLine(product_id=rice, qty=2)])
    pos.void_invoice(conn, sale.invoice_id, staff_id=1, reason="customer changed mind")
    inv = conn.execute("SELECT * FROM invoices WHERE id=?", (sale.invoice_id,)).fetchone()
    assert inv["voided"] == 1 and inv["net_total"] == 500
    v = conn.execute("SELECT * FROM invoice_voids WHERE invoice_id=?", (sale.invoice_id,)).fetchone()
    assert v["staff_id"] == 1 and v["reason"] == "customer changed mind"


def test_each_return_gets_a_numbered_credit_note():
    conn, _ = _empty_db()
    rice = _product(conn, "111", "Rice", 250, 5)
    sale = pos.create_invoice(conn, 1, [pos.CartLine(product_id=rice, qty=3)])
    batch = sale.lines[0][1]
    pos.return_items(conn, sale.invoice_id, [(rice, batch, 1)], staff_id=1)
    pos.return_items(conn, sale.invoice_id, [(rice, batch, 1)], staff_id=1)
    notes = conn.execute("SELECT note_no, amount FROM credit_notes ORDER BY id").fetchall()
    assert [n["note_no"] for n in notes] == ["CN0000001", "CN0000002"]
    assert [n["amount"] for n in notes] == [250.0, 250.0]
    assert conn.execute("SELECT COUNT(*) FROM returns WHERE credit_note_id IS NOT NULL").fetchone()[0] == 2
