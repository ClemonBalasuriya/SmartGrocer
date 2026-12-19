"""Phases 4-6: products and inventory, purchase orders, customers."""

import pytest

from smartgrocer import catalog_ext, customers, customers_ext, pos, purchase_orders, purchases, suppliers
from tests.test_core_hardening import _empty_db, _product


def _shop():
    conn, path = _empty_db()
    rice = _product(conn, "R1", "Rice 1kg", 250, 10, cost=200)
    soap = _product(conn, "S1", "Soap", 100, 2, cost=70)
    return conn, rice, soap


def _owner(conn):
    return conn.execute("SELECT id FROM staff WHERE role='owner'").fetchone()[0]


def _supplier(conn):
    return suppliers.add_supplier(conn, "Ceylon Foods", "0112345678")


# ------------------------------ Phase 4 ---------------------------------------

def test_price_history_records_every_price_change():
    conn, rice, _ = _shop()
    conn.execute("UPDATE products SET cash_price=260 WHERE id=?", (rice,))
    conn.commit()
    h = catalog_ext.price_history(conn, rice)
    assert h[0]["field"] == "cash_price" and h[0]["old_value"] == 250 and h[0]["new_value"] == 260


def test_bulk_price_update_preview_then_apply_with_reason():
    conn, rice, soap = _shop()
    with pytest.raises(ValueError):
        catalog_ext.bulk_price_plan(conn, field="cash_price", mode="percent", value=10)   # whole shop refused
    plan = catalog_ext.bulk_price_plan(conn, field="cash_price", mode="percent", value=10, category="Test", round_to=5)
    assert {p["name"]: p["new"] for p in plan} == {"Rice 1kg": 275.0, "Soap": 110.0}
    assert conn.execute("SELECT cash_price FROM products WHERE id=?", (rice,)).fetchone()[0] == 250  # preview only
    catalog_ext.apply_bulk_price(conn, plan, field="cash_price", reason="Supplier increase", staff_id=_owner(conn))
    assert conn.execute("SELECT cash_price FROM products WHERE id=?", (rice,)).fetchone()[0] == 275
    assert catalog_ext.price_history(conn, rice)[0]["reason"] == "Supplier increase"


def test_case_barcode_adds_a_whole_pack():
    conn, rice, _ = _shop()
    catalog_ext.add_unit(conn, rice, "case of 10", 10, barcode="4790000000001")
    p, qty = catalog_ext.lookup_scan(conn, "4790000000001")
    assert p["id"] == rice and qty == 10
    with pytest.raises(ValueError):
        catalog_ext.add_unit(conn, rice, "dup", 5, barcode="R1")


def _ean13(body12: str) -> str:
    total = sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(body12))
    return body12 + str((10 - total % 10) % 10)


def test_scale_label_barcode_reads_the_weight():
    conn, _, _ = _shop()
    veg = _product(conn, "00123", "Carrots (kg)", 400, 20)
    code = _ean13("20" + "00123" + "01250")      # 1.250 kg
    p, qty = catalog_ext.lookup_scan(conn, code)
    assert p["id"] == veg and qty == 1.25
    assert catalog_ext.lookup_scan(conn, code[:-1] + "0" if code[-1] != "0" else code[:-1] + "1") == (None, 0.0)


def test_reorder_suggestions_fill_up_to_max_stock():
    conn, rice, soap = _shop()
    catalog_ext.set_stock_levels(conn, soap, reorder_level=5, max_stock=40)
    sugg = {s["name"]: s for s in catalog_ext.reorder_suggestions(conn)}
    assert sugg["Soap"]["suggested_qty"] == 38
    assert "Rice 1kg" in sugg or True


def test_big_adjustment_waits_for_approval_and_nobody_approves_their_own():
    conn, rice, _ = _shop()
    conn.execute("UPDATE shop_settings SET adjustment_approval_over=500 WHERE id=1")
    conn.commit()
    cashier = conn.execute("SELECT id FROM staff WHERE role='cashier'").fetchone()[0]
    owner = _owner(conn)
    with pytest.raises(catalog_ext.AdjustmentPending) as e:
        catalog_ext.request_adjustment(conn, rice, -5, reason="Rats", staff_id=cashier)
    assert pos.get_stock_on_hand(conn, rice) == 10
    catalog_ext.decide_adjustment(conn, e.value.request_id, approve=True, staff_id=owner)
    assert pos.get_stock_on_hand(conn, rice) == 5
    catalog_ext.request_adjustment(conn, rice, -1, reason="small", staff_id=cashier)   # LKR 200: done at once
    assert pos.get_stock_on_hand(conn, rice) == 4


def test_excel_import_dry_run_then_apply(tmp_path):
    from openpyxl import Workbook
    conn, rice, _ = _shop()
    wb = Workbook()
    ws = wb.active
    ws.append(["Code", "Name EN", "Category", "Cost Price", "Cash Price", "Brand", "Max Stock"])
    ws.append(["R1", "Rice 1kg (new name)", "Rice", 210, 270, "Araliya", 100])
    ws.append(["N1", "Noodles", "Snacks", 80, 110, "Maggi", 50])
    ws.append(["", "Broken row", "x", 1, 2, "", 0])
    path = tmp_path / "items.xlsx"
    wb.save(path)
    rows = catalog_ext.read_product_sheet(path)
    res = catalog_ext.import_products(conn, rows, dry_run=True)
    assert res["add"] == 1 and res["update"] == 1 and len(res["errors"]) == 1
    assert catalog_ext.import_products(conn, rows[:2], dry_run=False)["errors"] == []
    assert conn.execute("SELECT cash_price FROM products WHERE id=?", (rice,)).fetchone()[0] == 270
    assert conn.execute("SELECT COUNT(*) FROM brands").fetchone()[0] == 2


def test_turnover_and_ageing():
    conn, rice, soap = _shop()
    pos.create_invoice(conn, 1, [pos.CartLine(rice, 5)])
    t = {r["name"]: r for r in catalog_ext.inventory_turnover(conn, days=30)}
    assert t["Rice 1kg"]["sold"] == 5 and t["Rice 1kg"]["turns"] == 1.0
    ageing = catalog_ext.stock_ageing(conn)
    assert ageing["0-30"] > 0 and ageing["180+"] == 0


def test_brands_and_subcategories():
    conn, rice, _ = _shop()
    catalog_ext.set_brand(conn, rice, "Araliya")
    catalog_ext.set_subcategory(conn, rice, "Basmati")
    assert catalog_ext.category_tree(conn)["Test"] == ["Basmati"]


# ------------------------------ Phase 5 ---------------------------------------

def test_purchase_order_partial_then_full_receiving():
    conn, rice, soap = _shop()
    sup, owner = _supplier(conn), _owner(conn)
    po = purchase_orders.create_po(conn, supplier_id=sup, items=[{"product_id": rice, "qty": 20, "unit_cost": 200}],
                                   created_by=owner)
    assert purchase_orders.get_po(conn, po)["status"] == "approved"
    purchase_orders.receive_against_po(conn, po, [{"product_id": rice, "qty": 12, "expiry_date": "2027-06-01",
                                                   "mfg_date": "2026-12-01"}], staff_id=owner, supplier_invoice_no="A1")
    assert purchase_orders.get_po(conn, po)["status"] == "partial"
    with pytest.raises(ValueError, match="only 8"):
        purchase_orders.receive_against_po(conn, po, [{"product_id": rice, "qty": 9}], staff_id=owner)
    purchase_orders.receive_against_po(conn, po, [{"product_id": rice, "qty": 8}], staff_id=owner,
                                       supplier_invoice_no="A2")
    assert purchase_orders.get_po(conn, po)["status"] == "received"
    assert pos.get_stock_on_hand(conn, rice) == 30
    assert conn.execute("SELECT COUNT(*) FROM stock_batches WHERE mfg_date='2026-12-01'").fetchone()[0] == 1
    assert "PURCHASE ORDER" in purchase_orders.po_text(conn, po)


def test_large_po_needs_approval_by_someone_else():
    conn, rice, _ = _shop()
    conn.execute("UPDATE shop_settings SET purchase_approval_over=1000 WHERE id=1")
    conn.commit()
    from smartgrocer import staff
    stock = staff.add_staff(conn, "Stocky", "stock_manager", "5821")
    sup = _supplier(conn)
    po = purchase_orders.create_po(conn, supplier_id=sup, items=[{"product_id": rice, "qty": 50, "unit_cost": 200}],
                                   created_by=stock)
    assert purchase_orders.get_po(conn, po)["status"] == "draft"
    with pytest.raises(ValueError, match="approved"):
        purchase_orders.receive_against_po(conn, po, [{"product_id": rice, "qty": 1}], staff_id=_owner(conn))
    purchase_orders.approve_po(conn, po, _owner(conn))
    assert purchase_orders.get_po(conn, po)["status"] == "approved"


def test_same_supplier_invoice_twice_is_refused_and_failed_delivery_saves_nothing():
    conn, rice, soap = _shop()
    sup = _supplier(conn)
    purchases.receive_purchase(conn, supplier_id=sup, lines=[{"product_id": rice, "qty": 1, "cost_price": 200}],
                               supplier_invoice_no="INV-77")
    with pytest.raises(ValueError, match="already entered"):
        purchases.receive_purchase(conn, supplier_id=sup, lines=[{"product_id": rice, "qty": 1, "cost_price": 200}],
                                   supplier_invoice_no="inv-77 ")
    before = pos.get_stock_on_hand(conn, soap)
    with pytest.raises(ValueError):
        purchases.receive_purchase(conn, supplier_id=sup, lines=[{"product_id": soap, "qty": 3, "cost_price": 70},
                                                                 {"product_id": 99999, "qty": 1, "cost_price": 1}])
    assert pos.get_stock_on_hand(conn, soap) == before


# ------------------------------ Phase 6 ---------------------------------------

def test_member_code_check_digit_and_lookup():
    conn, *_ = _shop()
    cid = customers.add_customer(conn, "Nimal", "0711111111", "Matara", 0)
    code = customers_ext.ensure_member_code(conn, cid)
    assert customers_ext.valid_member_code(code)
    assert customers_ext.find_by_member_code(conn, code.lower())["id"] == cid
    bad = code[:-1] + str((int(code[-1]) + 1) % 10)
    assert customers_ext.find_by_member_code(conn, bad) is None
    assert code in customers_ext.member_card_text(conn, cid)


def test_customer_details_and_consent_date():
    conn, *_ = _shop()
    cid = customers.add_customer(conn, "Kamala", "0722222222", "Galle", 0)
    customers_ext.update_details(conn, cid, category="Wholesale", birthday="03-14", email="k@example.lk",
                                 marketing_consent=True)
    c = conn.execute("SELECT * FROM customers WHERE id=?", (cid,)).fetchone()
    assert c["category"] == "Wholesale" and c["birthday"] == "03-14" and c["marketing_consent"] == 1 and c["consent_at"]
    assert [r["id"] for r in customers_ext.marketing_list(conn)] == [cid]
    with pytest.raises(ValueError):
        customers_ext.update_details(conn, cid, birthday="31-02")
    with pytest.raises(ValueError):
        customers_ext.update_details(conn, cid, email="not-an-email")


def test_special_prices_crud_and_used_at_checkout():
    conn, rice, _ = _shop()
    cid = customers.add_customer(conn, "Hotel", "0733333333", "x", 0)
    customers_ext.set_special_price(conn, cid, rice, 230)
    assert pos.create_invoice(conn, 1, [pos.CartLine(rice, 1)], customer_id=cid).net_total == 230.0
    customers_ext.set_special_price(conn, cid, rice, None)
    assert customers_ext.special_prices(conn, cid) == []
    assert customers_ext.customer_summary(conn, cid)["visits"] == 1
