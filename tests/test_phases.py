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


# --------------------------------------------------------------------------- #
# Phase 8 - expenses, write-offs, corrections, deliveries, barcodes, permissions, printing
# --------------------------------------------------------------------------- #

from smartgrocer import cash_drawer, expenses, inventory, permissions, printing, purchases, receipts, staff  # noqa: E402


def test_expenses_are_recorded_cancelled_not_deleted_and_lower_drawer_cash():
    conn, _ = _empty_db()
    rice = _product(conn, "111", "Rice", 250, 10)
    session_id = cash_drawer.open_session(conn, 1, 1000)
    pos.create_invoice(conn, 1, [pos.CartLine(product_id=rice, qty=2)])
    e1 = expenses.add_expense(conn, category="Transport", amount=300, description="three-wheeler", paid_from="cash_drawer", staff_id=1)
    expenses.add_expense(conn, category="Electricity", amount=4500, paid_from="bank", staff_id=1)
    session = conn.execute("SELECT * FROM cash_sessions WHERE id=?", (session_id,)).fetchone()
    assert cash_drawer.expected_cash(conn, session) == 1000 + 500 - 300
    expenses.void_expense(conn, e1, staff_id=1, reason="entered twice")
    assert cash_drawer.expected_cash(conn, session) == 1500
    today = __import__("datetime").date.today().isoformat()
    assert expenses.total(conn, today, "9999-12-31") == 4500
    assert conn.execute("SELECT COUNT(*) FROM expenses").fetchone()[0] == 2  # cancelled one kept
    with pytest.raises(ValueError):
        expenses.add_expense(conn, category="Transport", amount=-5)


def test_write_off_records_waste_at_cost_and_in_the_ledger():
    conn, _ = _empty_db()
    milk = _product(conn, "555", "Milk 1L", 400, 6, cost=300)
    lost = inventory.write_off(conn, milk, 2, "expired", note="fridge failed", staff_id=1)
    assert lost == 600 and pos.get_stock_on_hand(conn, milk) == 4
    assert conn.execute("SELECT SUM(value_lost) FROM waste_events").fetchone()[0] == 600
    assert conn.execute("SELECT reason FROM stock_movements ORDER BY id DESC LIMIT 1").fetchone()[0] == "waste"
    with pytest.raises(ValueError):
        inventory.write_off(conn, milk, 10, "damaged")
    assert ledger.reconcile(conn) == []


def test_stock_correction_needs_a_reason_and_goes_both_ways():
    conn, _ = _empty_db()
    soap = _product(conn, "777", "Soap", 120, 10)
    with pytest.raises(ValueError):
        inventory.adjust_stock(conn, soap, 3, reason="")
    inventory.adjust_stock(conn, soap, 3, reason="found in back store", staff_id=1)
    inventory.adjust_stock(conn, soap, -5, reason="typed 15 instead of 10", staff_id=1)
    assert pos.get_stock_on_hand(conn, soap) == 8
    assert ledger.reconcile(conn) == []


def test_delivery_creates_one_grn_with_batches_and_correct_payable():
    conn, _ = _empty_db()
    sid = suppliers.add_supplier(conn, "Lanka Foods")
    rice = _product(conn, "111", "Rice", 250, 0)
    dhal = _product(conn, "222", "Dhal", 150, 0)
    pid = purchases.receive_purchase(conn, supplier_id=sid, supplier_invoice_no="LF-889", payment_method="credit",
                                     staff_id=1, lines=[{"product_id": rice, "qty": 20, "cost_price": 200},
                                                        {"product_id": dhal, "qty": 10, "cost_price": 120,
                                                         "expiry_date": "2027-06-30"}])
    p = conn.execute("SELECT * FROM purchases WHERE id=?", (pid,)).fetchone()
    assert p["grn_no"] == "GRN0000001" and p["total"] == 5200
    assert conn.execute("SELECT payable_balance FROM suppliers WHERE id=?", (sid,)).fetchone()[0] == 5200
    assert pos.get_stock_on_hand(conn, rice) == 20 and pos.get_stock_on_hand(conn, dhal) == 10
    assert conn.execute("SELECT COUNT(*) FROM purchase_items WHERE batch_id IS NOT NULL").fetchone()[0] == 2
    pid2 = purchases.receive_purchase(conn, supplier_id=sid, payment_method="cheque", cheque_number="00123",
                                      cheque_date="2026-12-31", lines=[{"product_id": rice, "qty": 5, "cost_price": 210}])
    assert conn.execute("SELECT COUNT(*) FROM supplier_payments WHERE method='cheque'").fetchone()[0] == 1
    assert conn.execute("SELECT grn_no FROM purchases WHERE id=?", (pid2,)).fetchone()[0] == "GRN0000002"
    assert len(purchases.cost_history(conn, rice)) == 2


def test_extra_barcode_finds_the_product_and_cannot_be_reused():
    conn, _ = _empty_db()
    rice = _product(conn, "4790001", "Rice", 250, 5)
    _product(conn, "4790002", "Dhal", 150, 5)
    pos.add_barcode(conn, rice, "8901234567890")
    assert pos.get_product_by_code(conn, "8901234567890")["id"] == rice
    with pytest.raises(ValueError):
        pos.add_barcode(conn, rice, "4790002")  # another product's main code
    with pytest.raises(ValueError):
        pos.add_barcode(conn, rice, "8901234567890")


def test_permissions_and_manager_approval():
    conn, _ = _empty_db()
    cashier = staff.add_staff(conn, "Kamal", "cashier", "5821")
    admin = staff.add_staff(conn, "Nimal", "admin", "7710")
    assert not permissions.can(conn, cashier, "sale.void")
    assert permissions.can(conn, admin, "sale.void")
    assert not permissions.can(conn, admin, "backup.restore")
    with pytest.raises(permissions.PermissionDenied):
        permissions.require(conn, cashier, "sale.discount")
    assert not permissions.approve(conn, manager_id=admin, pin="0001", permission="sale.discount", for_staff_id=cashier)
    assert permissions.approve(conn, manager_id=admin, pin="7710", permission="sale.discount", for_staff_id=cashier)
    assert not permissions.approve(conn, manager_id=cashier, pin="5821", permission="sale.discount", for_staff_id=cashier)
    assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE action='approval.sale.discount'").fetchone()[0] == 1


def test_escpos_receipt_bytes_have_init_drawer_kick_and_cut():
    conn, path = _empty_db()
    rice = _product(conn, "111", "Rice", 250, 5)
    sale = pos.create_invoice(conn, 1, [pos.CartLine(product_id=rice, qty=1)])
    text = receipts.build_receipt_text(conn, sale.invoice_id, duplicate=True)
    assert "DUPLICATE COPY" in text
    data = printing.receipt_bytes(text, open_drawer=True)
    assert data.startswith(printing.INIT + printing.DRAWER_KICK)
    assert data.endswith(printing.FEED_AND_CUT)
    out = Path(tempfile.mkdtemp()) / "r.bin"
    printing.send(data, {**printing.DEFAULT_CONFIG, "mode": "file", "file_path": str(out)})
    assert out.read_bytes() == data


# --------------------------------------------------------------------------- #
# Phase 9 - VAT and RAMIS
# --------------------------------------------------------------------------- #

from smartgrocer import tax  # noqa: E402
from smartgrocer.ramis import adapter as ramis_adapter, queue as ramis_queue  # noqa: E402


def _vat_shop(inclusive=True):
    conn, path = _empty_db()
    tax.update_settings(conn, business_name="Balasuriya Stores", business_tin="123456789",
                        vat_reg_no="123456789-7000", prices_include_vat=1 if inclusive else 0)
    tax.update_settings(conn, vat_registered=1)
    return conn, path


def test_a_shop_without_vat_sees_no_tax_anywhere():
    conn, _ = _empty_db()
    rice = _product(conn, "111", "Rice", 118, 5)
    sale = pos.create_invoice(conn, 1, [pos.CartLine(product_id=rice, qty=1)])
    inv = conn.execute("SELECT * FROM invoices WHERE id=?", (sale.invoice_id,)).fetchone()
    assert inv["tax_total"] == 0 and sale.net_total == 118
    assert "VAT" not in receipts.build_receipt_text(conn, sale.invoice_id)


def test_vat_cannot_be_switched_on_without_tin():
    conn, _ = _empty_db()
    with pytest.raises(ValueError):
        tax.update_settings(conn, vat_registered=1)


def test_vat_inclusive_prices_keep_the_total_and_show_the_vat():
    conn, _ = _vat_shop(inclusive=True)
    rice = _product(conn, "111", "Rice", 118, 5)
    veg = _product(conn, "222", "Carrots", 200, 5, category="Vegetables")
    tax.set_category_for_product_category(conn, "Vegetables", "EXEMPT")
    sale = pos.create_invoice(conn, 1, [pos.CartLine(product_id=rice, qty=1), pos.CartLine(product_id=veg, qty=1)])
    inv = conn.execute("SELECT * FROM invoices WHERE id=?", (sale.invoice_id,)).fetchone()
    assert sale.net_total == 318 and inv["tax_total"] == 18.0
    text = receipts.build_receipt_text(conn, sale.invoice_id)
    assert "VAT 18% incl." in text and "TIN: 123456789" in text


def test_vat_exclusive_prices_add_the_vat():
    conn, _ = _vat_shop(inclusive=False)
    rice = _product(conn, "111", "Rice", 100, 5)
    sale = pos.create_invoice(conn, 1, [pos.CartLine(product_id=rice, qty=2)])
    assert sale.net_total == 236.0
    assert conn.execute("SELECT tax_total FROM invoices WHERE id=?", (sale.invoice_id,)).fetchone()[0] == 36.0


def test_rate_change_applies_from_its_date_and_keeps_history():
    conn, _ = _vat_shop()
    tax.change_rate(conn, "STANDARD", 20.0, "2030-01-01", note="hypothetical")
    assert tax.rate_for(conn, "STANDARD", "2029-12-31") == 18.0
    assert tax.rate_for(conn, "STANDARD", "2030-01-01") == 20.0
    rice = _product(conn, "111", "Rice", 120, 5)
    sale = pos.create_invoice(conn, 1, [pos.CartLine(product_id=rice, qty=1)], sold_at="2030-02-01T10:00:00")
    assert conn.execute("SELECT tax_rate FROM invoice_items WHERE invoice_id=?", (sale.invoice_id,)).fetchone()[0] == 20.0


def test_vat_summary_nets_out_returns():
    conn, _ = _vat_shop()
    rice = _product(conn, "111", "Rice", 118, 10)
    sale = pos.create_invoice(conn, 1, [pos.CartLine(product_id=rice, qty=3)])
    pos.return_items(conn, sale.invoice_id, [(rice, sale.lines[0][1], 1)])
    today = __import__("datetime").date.today().isoformat()
    summary = tax.tax_summary(conn, today, "9999-12-31")
    assert summary == [{"rate": 18.0, "rate_label": "18%", "taxable": 200.0, "tax": 36.0}]


def test_ramis_queue_submits_retries_and_never_sends_twice():
    conn, _ = _vat_shop()
    rice = _product(conn, "111", "Rice", 118, 10)
    sale = pos.create_invoice(conn, 1, [pos.CartLine(product_id=rice, qty=2)])
    pos.return_items(conn, sale.invoice_id, [(rice, sale.lines[0][1], 1)])
    tax.issue_debit_note(conn, sale.invoice_id, 59, "undercharged")
    assert ramis_queue.enqueue_new_documents(conn) == 0          # RAMIS still switched off
    tax.update_settings(conn, ramis_enabled=1)
    assert ramis_queue.enqueue_new_documents(conn) == 3          # invoice + credit note + debit note
    assert ramis_queue.enqueue_new_documents(conn) == 0          # not queued twice
    mock = ramis_adapter.MockRamisAdapter(offline=True)
    assert ramis_queue.process(conn, mock)["failed"] == 3
    mock.offline = False
    from datetime import datetime, timedelta
    assert ramis_queue.process(conn, mock, now=datetime.now() + timedelta(hours=5))["submitted"] == 3
    assert ramis_queue.status_counts(conn) == {"submitted": 3}
    assert len(mock.received) == 3


def test_real_ramis_adapter_refuses_to_run_without_the_official_spec():
    with pytest.raises(NotImplementedError):
        ramis_adapter.IrdWebApiAdapter()


# --------------------------------------------------------------------------- #
# Phases 10-12 - encrypted backups, backup tool, logging, terminals/branches
# --------------------------------------------------------------------------- #

from smartgrocer import backup_tool, logsetup, reports  # noqa: E402


def test_encrypted_backup_round_trip_and_wrong_passphrase():
    conn, path = _empty_db()
    rice = _product(conn, "111", "Rice", 250, 5)
    pos.create_invoice(conn, 1, [pos.CartLine(product_id=rice, qty=1)])
    folder = Path(tempfile.mkdtemp())
    enc = reports.encrypted_backup(path, folder, "kandy-tea-2026")
    assert enc.endswith(".sgbak")
    assert b"invoices" not in Path(enc).read_bytes()  # nothing readable inside
    with pytest.raises(ValueError):
        reports.decrypt_backup(enc, "wrong passphrase", folder / "x.db")
    out = reports.decrypt_backup(enc, "kandy-tea-2026", folder / "restored.db")
    import sqlite3
    assert sqlite3.connect(out).execute("SELECT COUNT(*) FROM invoices").fetchone()[0] == 1
    with pytest.raises(ValueError):
        reports.encrypted_backup(path, folder, "short")


def test_backup_tool_check_command(capsys):
    conn, path = _empty_db()
    backup = reports.backup_database(path, Path(tempfile.mkdtemp()))
    assert backup_tool.main(["check", backup]) == 0
    assert "OK" in capsys.readouterr().out
    bad = Path(tempfile.mkdtemp()) / "bad.db"
    bad.write_text("nope")
    assert backup_tool.main(["check", str(bad)]) == 1


def test_every_sale_records_its_branch_and_till():
    conn, _ = _empty_db()
    rice = _product(conn, "111", "Rice", 250, 5)
    sale = pos.create_invoice(conn, 1, [pos.CartLine(product_id=rice, qty=1)], terminal="TILL-2")
    row = conn.execute("SELECT branch_id, terminal FROM invoices WHERE id=?", (sale.invoice_id,)).fetchone()
    assert row["branch_id"] == 1 and row["terminal"] == "TILL-2"
    other = pos.create_invoice(conn, 1, [pos.CartLine(product_id=rice, qty=1)])
    assert conn.execute("SELECT terminal FROM invoices WHERE id=?", (other.invoice_id,)).fetchone()[0] == pos.THIS_TERMINAL


def test_error_log_is_written():
    log = logsetup.setup()
    log.error("test entry from the test suite")
    for h in log.handlers:
        h.flush()
    files = list((db.ensure_output_dir() / "logs").glob("smartgrocer.log*"))
    assert files and "test entry from the test suite" in files[0].read_text(encoding="utf-8")
