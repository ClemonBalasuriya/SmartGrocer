"""3.4: stock locations, reservations, consignment, bookkeeping checks,
decision support, the Sinhala/English assistant, CRM, vouchers, reliability."""

import json
import sqlite3
from datetime import date, datetime, timedelta

import pytest

from smartgrocer import crm, customers, expenses, finance, inventory, loyalty, pos, reliability, stock_ext, suppliers
from smartgrocer.intelligence import assistant, insights_ext
from tests.test_core_hardening import _empty_db, _product

TODAY = date.today()


def _d(n):
    return (TODAY + timedelta(days=n)).isoformat()


def _at(days_ago, hour=10):
    return (datetime.combine(TODAY - timedelta(days=days_ago), datetime.min.time()) + timedelta(hours=hour)
            ).isoformat(timespec="seconds")


def _sup(conn, name="Lanka Foods"):
    return suppliers.add_supplier(conn, name)


# --------------------------------------------------------------- stock -----

def test_locations_and_transfers_keep_the_total():
    conn, _ = _empty_db()
    rice = _product(conn, "R1", "Rice 5kg", 1500, 20)
    store = stock_ext.add_location(conn, "Store room")
    stock_ext.transfer(conn, rice, 12, from_location=None, to_location=store, staff_id=1)
    assert stock_ext.location_stock(conn, rice) == {"Store room": 12, stock_ext.SHOP_FLOOR: 8}
    assert pos.get_stock_on_hand(conn, rice) == 20
    with pytest.raises(ValueError):
        stock_ext.transfer(conn, rice, 9, from_location=None, to_location=store)     # only 8 on the floor
    stock_ext.transfer(conn, rice, 5, from_location=store, to_location=None)
    assert stock_ext.location_stock(conn, rice)[stock_ext.SHOP_FLOOR] == 13
    conn.execute("UPDATE products SET reorder_level=15 WHERE id=?", (rice,))
    conn.commit()
    assert stock_ext.shop_floor_low(conn)[0]["in_store"] == 7


def test_reservations_reduce_available_stock():
    conn, _ = _empty_db()
    tea = _product(conn, "T1", "Tea", 500, 10)
    cid = customers.add_customer(conn, "Hotel Saman", "0771112223", "x", 0)
    oid = stock_ext.create_order(conn, cid, [(tea, 6)], due_date=_d(2))
    assert stock_ext.reserved(conn, tea) == 6 and stock_ext.available(conn, tea) == 4
    assert stock_ext.selling_into_reserved(conn, tea, 5) == 1
    with pytest.raises(ValueError):
        stock_ext.create_order(conn, None, [(tea, 5)])
    cart, c = stock_ext.order_cart(conn, oid)
    r = pos.create_invoice(conn, 1, cart, customer_id=c)
    stock_ext.close_order(conn, oid, invoice_id=r.invoice_id if hasattr(r, "invoice_id") else None)
    assert stock_ext.reserved(conn, tea) == 0 and stock_ext.available(conn, tea) == 4


def test_consignment_is_owed_only_when_sold():
    conn, _ = _empty_db()
    sup = _sup(conn)
    pos.add_product(conn, code="C1", name_en="Kithul treacle", category="Grocery", cost_price=600, cash_price=800)
    pid = conn.execute("SELECT id FROM products WHERE code='C1'").fetchone()[0]
    pos.receive_stock(conn, product_id=pid, qty=10, cost_price=600, supplier_id=sup, payment_method="consignment")
    assert conn.execute("SELECT payable_balance FROM suppliers WHERE id=?", (sup,)).fetchone()[0] == 0
    pos.create_invoice(conn, 1, [pos.CartLine(pid, 3)])
    bal = stock_ext.consignment_balance(conn, sup)[0]
    assert bal["sold_at_cost"] == 1800 and bal["owed"] == 1800 and bal["stock_in_shop_at_cost"] == 4200
    with pytest.raises(ValueError):
        stock_ext.settle_consignment(conn, sup, 2000)
    stock_ext.settle_consignment(conn, sup, 1800, staff_id=1)
    assert stock_ext.consignment_balance(conn, sup)[0]["owed"] == 0


def test_missing_reason_and_wac_valuation():
    conn, _ = _empty_db()
    tea = _product(conn, "T1", "Tea", 500, 0)
    pos.receive_stock(conn, product_id=tea, qty=10, cost_price=300)
    pos.receive_stock(conn, product_id=tea, qty=10, cost_price=400)
    inventory.write_off(conn, tea, 2, "missing", staff_id=1)
    v = next(r for r in stock_ext.valuation(conn) if r["product_id"] == tea)
    assert v["qty"] == 18 and v["avg_cost"] == 350 and v["wac_value"] == 6300
    assert v["fifo_value"] == 8 * 300 + 10 * 400


# ------------------------------------------------------------- finance -----

def test_customer_and_supplier_ageing():
    conn, _ = _empty_db()
    tea = _product(conn, "T1", "Tea", 500, 50)
    cid = customers.add_customer(conn, "Owes", "0770000001", "x", 50000)
    pos.create_invoice(conn, 1, [pos.CartLine(tea, 2)], customer_id=cid, payment_type="credit", sold_at=_at(75))
    pos.create_invoice(conn, 1, [pos.CartLine(tea, 1)], customer_id=cid, payment_type="credit", sold_at=_at(5))
    row = finance.customer_ageing(conn)[0]
    assert row["owed"] == 1500 and row["0-30 days"] == 500 and row["61-90 days"] == 1000 and row["overdue"] == 1000
    sup = _sup(conn)
    pos.receive_stock(conn, product_id=tea, qty=4, cost_price=300, supplier_id=sup, payment_method="credit")
    s = finance.supplier_ageing(conn)[0]
    assert s["owed"] == 1200 and s["0-30 days"] == 1200


def test_supplier_invoice_and_settlement_checks():
    from smartgrocer import purchases
    conn, _ = _empty_db()
    tea = _product(conn, "T1", "Tea", 500, 0)
    sup = _sup(conn)
    purchases.receive_purchase(conn, supplier_id=sup, lines=[{"product_id": tea, "qty": 10, "cost_price": 300}],
                               supplier_invoice_no="INV-9", supplier_invoice_amount=3150)
    chk = finance.supplier_invoice_check(conn)[0]
    assert chk["difference"] == 150 and "higher" in chk["status"]
    pos.create_invoice(conn, 1, [pos.CartLine(tea, 2)], payments=[("card", 1000)])
    finance.record_settlement(conn, method="card", period_from=_d(0), period_to=_d(0), amount_received=970, fees=30)
    s = finance.settlement_check(conn)[0]
    assert s["till_takings"] == 1000 and s["difference"] == 0 and s["status"] == "matches"
    with pytest.raises(ValueError):
        finance.record_settlement(conn, method="cash", period_from=_d(0), period_to=_d(0), amount_received=1)


def test_closed_period_blocks_backdated_changes():
    conn, _ = _empty_db()
    tea = _product(conn, "T1", "Tea", 500, 50)
    old = pos.create_invoice(conn, 1, [pos.CartLine(tea, 1)], sold_at=_at(40))
    first = (TODAY - timedelta(days=60)).isoformat()
    last = (TODAY - timedelta(days=30)).isoformat()
    pid = finance.close_period(conn, first, last, staff_id=3)
    with pytest.raises(finance.PeriodClosed):
        pos.create_invoice(conn, 1, [pos.CartLine(tea, 1)], sold_at=_at(35))
    inv_id = conn.execute("SELECT id FROM invoices WHERE invoice_no=?", (old.invoice_no,)).fetchone()[0]
    with pytest.raises(finance.PeriodClosed):
        pos.void_invoice(conn, inv_id, staff_id=3, reason="test")
    with pytest.raises(finance.PeriodClosed):
        expenses.add_expense(conn, category=expenses.list_categories(conn)[0]["name"], amount=100,
                             expense_date=(TODAY - timedelta(days=45)).isoformat())
    pos.create_invoice(conn, 1, [pos.CartLine(tea, 1)])          # today is fine
    with pytest.raises(ValueError):
        finance.close_period(conn, _d(-1), _d(0))                  # can't close today
    finance.reopen_period(conn, pid, staff_id=3, reason="correction")
    pos.void_invoice(conn, inv_id, staff_id=3, reason="test")


def test_cash_discrepancies_and_sscl():
    conn, _ = _empty_db()
    conn.execute("INSERT INTO cash_sessions (staff_id, opened_at, opening_float, closed_at, counted_cash, expected_cash, variance) "
                 "VALUES (1, ?, 1000, ?, 4000, 5000, -1000)", (_at(1, 8), _at(1, 20)))
    conn.commit()
    d = finance.cash_discrepancies(conn)
    assert len(d) == 1 and d[0]["variance"] == -1000 and d[0]["repeat_shortages"] == 1
    assert finance.cash_discrepancies(conn, threshold=2000) == []
    tea = _product(conn, "T1", "Tea", 500, 50)
    pos.create_invoice(conn, 1, [pos.CartLine(tea, 4)])
    q = (TODAY.month - 1) // 3 + 1
    est = finance.sscl_estimate(conn, TODAY.year, q)
    assert est["turnover"] == 2000 and est["liable_turnover"] == 1000 and est["estimated_levy"] == 25
    assert est["enabled"] is False and "accountant" in est["note"]


# -------------------------------------------------------- intelligence -----

def test_substitutes_profitability_and_price_sensitivity():
    conn, _ = _empty_db()
    a = _product(conn, "A", "Anchor 400g", 1000, 0, cost=800)
    b = _product(conn, "B", "Highland 400g", 950, 10, cost=760)
    c = _product(conn, "C", "Pelwatte 400g", 1500, 10, cost=1200)       # too expensive
    for code, pid in (("A", a), ("B", b), ("C", c)):
        conn.execute("UPDATE products SET category='Milk powder' WHERE id=?", (pid,))
    conn.commit()
    subs = insights_ext.substitutes(conn, a)
    assert [s["product_id"] for s in subs] == [b]
    pos.create_invoice(conn, 1, [pos.CartLine(b, 2), pos.CartLine(c, 1)])
    prof = insights_ext.profitability(conn, _d(-1), _d(1))
    assert prof[0]["product_id"] in (b, c) and sum(p["share_of_profit_pct"] for p in prof) == pytest.approx(100, abs=0.2)
    # price rise 950 -> 1050 twenty days ago; sales halve
    conn.execute("INSERT INTO price_history (product_id, field, old_value, new_value, changed_at) VALUES (?,?,?,?,?)",
                 (b, "cash_price", 950, 1050, _at(20)))
    pos.receive_stock(conn, product_id=b, qty=100)
    for k in range(21, 48):
        pos.create_invoice(conn, 1, [pos.CartLine(b, 2)], sold_at=_at(k))
    for k in range(1, 20):
        pos.create_invoice(conn, 1, [pos.CartLine(b, 1)], sold_at=_at(k))
    e = insights_ext.price_sensitivity(conn)
    assert e and e[0]["elasticity"] < -1 and e[0]["reading"] == "customers react strongly"


def test_reorder_cash_plan_groups_by_supplier():
    conn, _ = _empty_db()
    tea = _product(conn, "T1", "Tea", 500, 0)
    sup = _sup(conn)
    pos.receive_stock(conn, product_id=tea, qty=1, cost_price=300, supplier_id=sup)
    plan = insights_ext.reorder_cash_plan(conn, 7, purchase_list=[
        {"product_id": tea, "name": "Tea", "suggested_reorder_qty": 20}])
    assert plan["total"] == 6000 and plan["by_supplier"] == {"Lanka Foods": 6000}


def test_customer_value_and_retention():
    conn, _ = _empty_db()
    tea = _product(conn, "T1", "Tea", 500, 100)
    cid = customers.add_customer(conn, "Regular", "0770000003", "x", 0)
    for k in (70, 40, 10):
        pos.create_invoice(conn, 1, [pos.CartLine(tea, 2)], customer_id=cid, sold_at=_at(k))
    v = insights_ext.customer_value(conn)[0]
    assert v["visits"] == 3 and v["lifetime_spend"] == 3000 and v["avg_basket"] == 1000
    r = insights_ext.retention(conn)
    assert r and r[0]["customers"] == 1


def test_assistant_answers_in_sinhala_and_english():
    conn, _ = _empty_db()
    tea = _product(conn, "T1", "Tea", 500, 10)
    conn.execute("UPDATE products SET name_si='තේ', reorder_level=20 WHERE id=?", (tea,))
    conn.commit()
    pos.create_invoice(conn, 1, [pos.CartLine(tea, 2)])
    en = assistant.answer(conn, "How much did I sell today?")
    assert en["intent"] == "sales_today" and "LKR 1,000.00" in en["text"]
    si = assistant.answer(conn, "අද විකුණුම් කීයද?")
    assert si["lang"] == "si" and si["intent"] == "sales_today" and "රු. 1,000.00" in si["text"]
    low = assistant.answer(conn, "අඩු තොග මොනවද?")
    assert low["intent"] == "low_stock" and "තේ" in low["text"]
    plan = assistant.answer(conn, "What should I reorder next week and how much money will I need?",
                            purchase_list=[{"product_id": tea, "name": "Tea", "suggested_reorder_qty": 10}])
    assert plan["intent"] == "reorder_cash" and "Money needed" in plan["text"]
    assert assistant.classify("is the lower shelf full") is None       # 'owe' inside 'lower' is not 'owed'
    assert assistant.answer(conn, "ගුවන් යානා")["intent"] is None


# ----------------------------------------------------------------- CRM -----

def test_referral_bonus_once_after_first_purchase():
    conn, _ = _empty_db()
    loyalty.update_settings(conn, enabled=True, points_per_lkr=1, min_purchase=0, points_per_redemption=100,
                            redemption_value_lkr=10, max_redeem_lkr=10, points_expiry_days=365)
    tea = _product(conn, "T1", "Tea", 500, 10)
    a = customers.add_customer(conn, "Amal", "0770000011", "x", 0)
    b = customers.add_customer(conn, "Bimal", "0770000012", "x", 0)
    crm.set_referrer(conn, b, a)
    assert crm.reward_referrals(conn) == 0
    pos.create_invoice(conn, 1, [pos.CartLine(tea, 1)], customer_id=b)
    before = loyalty.balance(conn, a)
    assert crm.reward_referrals(conn) == 1 and crm.reward_referrals(conn) == 0
    assert loyalty.balance(conn, a) - before == crm.REFERRAL_POINTS_DEFAULT
    with pytest.raises(ValueError):
        crm.set_referrer(conn, b, a)          # already bought


def test_feedback_and_whatsapp_receipts_need_consent():
    conn, _ = _empty_db()
    tea = _product(conn, "T1", "Tea", 500, 10)
    cid = customers.add_customer(conn, "Nimal", "071 234 5678", "x", 0)
    r = pos.create_invoice(conn, 1, [pos.CartLine(tea, 1)], customer_id=cid)
    inv = conn.execute("SELECT id FROM invoices WHERE invoice_no=?", (r.invoice_no,)).fetchone()[0]
    crm.add_feedback(conn, 2, customer_id=cid, invoice_id=inv, topic="freshness", comment="bread was old")
    s = crm.feedback_summary(conn, _d(-1), _d(1))
    assert s[0]["topic"] == "freshness" and s[0]["unhappy"] == 1
    with pytest.raises(PermissionError):
        crm.whatsapp_receipt_link(conn, inv)
    crm.set_whatsapp_consent(conn, cid, True)
    link = crm.whatsapp_receipt_link(conn, inv, staff_id=1)
    assert link.startswith("https://wa.me/94712345678?text=") and "Tea" in link.replace("%20", " ")
    assert crm.sl_whatsapp_number("0112345678") is None          # landline


def test_bulk_company_vouchers_and_owner_approved_adjustments():
    conn, _ = _empty_db()
    codes = crm.bulk_issue_vouchers(conn, 5, 1000, reason="Staff gifts", company="ABC Garments", staff_id=3)
    assert len(set(codes)) == 5
    det = crm.voucher_liability_detail(conn)
    assert det[0]["holder"] == "ABC Garments" and det[0]["outstanding"] == 5000
    vid = conn.execute("SELECT id FROM vouchers WHERE code=?", (codes[0],)).fetchone()[0]
    adj = crm.request_voucher_adjustment(conn, vid, -200, reason="damaged card", staff_id=1)
    with pytest.raises(PermissionError):
        crm.decide_voucher_adjustment(conn, adj, approve=True, staff_id=1)     # can't approve own / no right
    crm.decide_voucher_adjustment(conn, adj, approve=True, staff_id=3)
    assert conn.execute("SELECT balance FROM vouchers WHERE id=?", (vid,)).fetchone()[0] == 800
    assert crm.pending_voucher_adjustments(conn) == []


# --------------------------------------------------------- reliability -----

def test_backup_restore_check(tmp_path):
    conn, path = _empty_db()
    _product(conn, "T1", "Tea", 500, 10)
    from smartgrocer import reports
    bdir = tmp_path / "backups"
    reports.backup_database(path, bdir)
    latest = reliability.latest_backup(bdir)
    res = reliability.verify_backup(latest, conn)
    assert res["ok"] and res["checks"]["integrity"] == "ok" and res["checks"]["products"] >= 1
    assert reliability.last_backup_check(conn)["ok"] == 1
    bad = tmp_path / "broken.db"
    bad.write_bytes(b"not a database")
    assert reliability.verify_backup(bad)["ok"] is False


def test_crash_marker_cart_autosave_and_task_monitor(tmp_path):
    assert reliability.start_run(tmp_path) is None
    assert reliability.start_run(tmp_path) is not None          # previous run never ended
    reliability.end_run(tmp_path)
    assert reliability.start_run(tmp_path) is None
    reliability.save_cart(tmp_path, [{"product_id": 1, "qty": 2}], {"customer": "A"})
    assert reliability.load_cart(tmp_path)["cart"][0]["qty"] == 2
    reliability.save_cart(tmp_path, [])
    assert reliability.load_cart(tmp_path) is None
    conn, _ = _empty_db()
    with reliability.track(conn, "auto backup"):
        pass
    with pytest.raises(RuntimeError):
        with reliability.track(conn, "sync"):
            raise RuntimeError("network down")
    st = {t["name"]: t for t in reliability.task_status(conn)}
    assert st["auto backup"]["last_ok"] == 1 and st["sync"]["last_ok"] == 0 and "network down" in st["sync"]["last_error"]
    assert [t["name"] for t in reliability.failing_tasks(conn)] == ["sync"]
    assert reliability.health_check(conn)["integrity"] == "ok"
