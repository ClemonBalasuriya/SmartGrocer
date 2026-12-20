"""3.2: expiry sources and QR codes, waste detection, out-of-stock days,
offer experiments, customer data requests, research export, Objective 2
real-data evaluation, offline field-test report."""

import json
import sqlite3
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from smartgrocer import (customers, customers_ext, db, expiry, field_test, inventory, loyalty, pos, promotions,
                         purchases, research_export, waste)
from smartgrocer.intelligence import availability, experiments
from tests.test_core_hardening import _empty_db, _product

TODAY = date.today()
ROOT = Path(__file__).resolve().parents[1]


def _d(days: int) -> str:
    return (TODAY + timedelta(days=days)).isoformat()


def _at(days_ago: int, hour: int = 10) -> str:
    return (datetime.combine(TODAY - timedelta(days=days_ago), datetime.min.time()) + timedelta(hours=hour)
            ).isoformat(timespec="seconds")


def _plain(conn, code, name, category="Grocery", perishable=False, shelf=None):
    pos.add_product(conn, code=code, name_en=name, category=category, cost_price=80, cash_price=100,
                    is_perishable=perishable, shelf_life_days=shelf)
    return conn.execute("SELECT id FROM products WHERE code=?", (code,)).fetchone()["id"]


def _batch(conn, bid):
    return conn.execute("SELECT * FROM stock_batches WHERE id=?", (bid,)).fetchone()


# --------------------------------------------------------------------------- #
# GS1 codes
# --------------------------------------------------------------------------- #

def test_gs1_bracketed_raw_and_digital_link():
    a = expiry.parse_gs1("(01)04791234567896(17)270331(10)LOT7")
    assert a == {"gtin": "04791234567896", "expiry": "2027-03-31", "production": None, "lot": "LOT7", "serial": None}
    raw = expiry.parse_gs1("]d20104791234567896" + "11261201" + "17270600" + "10AB12\x1d21XYZ")
    assert raw["gtin"] == "04791234567896" and raw["production"] == "2026-12-01"
    assert raw["expiry"] == "2027-06-30"            # day 00 = last day of the month
    assert raw["lot"] == "AB12" and raw["serial"] == "XYZ"
    link = expiry.parse_gs1("https://id.example.lk/01/4791234567896/10/B5?17=270115")
    assert link["gtin"] == "04791234567896" and link["lot"] == "B5" and link["expiry"] == "2027-01-15"
    assert expiry.parse_gs1("4791234567896") is None          # an ordinary EAN-13
    assert expiry.parse_gs1("hello") is None
    assert "4791234567896" in expiry.gtin_candidates("04791234567896")


def test_scan_code_matches_existing_barcode_and_flags_expired_items():
    conn, _ = _empty_db()
    pid = _plain(conn, "4791234567896", "Biscuits")
    p, info = pos.scan_code(conn, "(01)04791234567896(17)200101")
    assert p["id"] == pid and info["expired"] is True
    p, info = pos.scan_code(conn, "4791234567896")
    assert p["id"] == pid and info is None


# --------------------------------------------------------------------------- #
# Expiry at receiving
# --------------------------------------------------------------------------- #

def test_expiry_sources_in_order_of_trust():
    conn, _ = _empty_db()
    milk = _plain(conn, "M1", "Fresh milk", "Dairy", perishable=True, shelf=7)
    rice = _plain(conn, "R1", "Rice 5kg", "Rice")
    soap = _plain(conn, "S1", "Bath soap", "Household")
    b = pos.receive_stock(conn, product_id=milk, qty=10, expiry_date=_d(5))
    assert _batch(conn, b)["expiry_source"] == "entered"
    b = pos.receive_stock(conn, product_id=milk, qty=10, expiry_date=_d(6), expiry_source="qr", lot_no="L1")
    assert _batch(conn, b)["expiry_source"] == "qr" and _batch(conn, b)["lot_no"] == "L1"
    b = pos.receive_stock(conn, product_id=milk, qty=10, mfg_date=_d(-2))
    assert (_batch(conn, b)["expiry_date"], _batch(conn, b)["expiry_source"]) == (_d(5), "mfg+shelf_life")
    b = pos.receive_stock(conn, product_id=milk, qty=10)
    assert (_batch(conn, b)["expiry_date"], _batch(conn, b)["expiry_source"]) == (_d(7), "product_shelf_life")
    b = pos.receive_stock(conn, product_id=rice, qty=5, expiry_period_days=expiry.PERIODS["6 months"])
    assert (_batch(conn, b)["expiry_date"], _batch(conn, b)["expiry_source"]) == (_d(182), "period")
    b = pos.receive_stock(conn, product_id=soap, qty=5)
    assert (_batch(conn, b)["expiry_date"], _batch(conn, b)["expiry_source"]) == (_d(1095), "default")
    b = pos.receive_stock(conn, product_id=rice, qty=5)
    assert _batch(conn, b)["expiry_date"] == _d(365)           # 'rice' starting guess


def test_perishable_without_any_date_is_refused():
    conn, _ = _empty_db()
    bread = _plain(conn, "B1", "Bread", "Bakery", perishable=True)
    with pytest.raises(expiry.ExpiryRequired):
        pos.receive_stock(conn, product_id=bread, qty=5)
    pos.receive_stock(conn, product_id=bread, qty=5, expiry_period_days=3)
    with pytest.raises(ValueError):
        pos.receive_stock(conn, product_id=bread, qty=5, expiry_date=_d(2), mfg_date=_d(3))   # mfg in the future
    with pytest.raises(expiry.ExpiryRequired):
        pos.add_product(conn, code="B2", name_en="Buns", category="Bakery", cost_price=10, cash_price=20,
                        is_perishable=True, initial_qty=10)
    assert conn.execute("SELECT 1 FROM products WHERE code='B2'").fetchone() is None   # nothing half-made


def test_delivery_lines_pass_expiry_choices_through():
    conn, _ = _empty_db()
    milk = _plain(conn, "M1", "Milk", "Dairy", perishable=True)
    sup = conn.execute("INSERT INTO suppliers (name) VALUES ('Dairy Co')").lastrowid
    conn.commit()
    purchases.receive_purchase(conn, supplier_id=sup, lines=[
        {"product_id": milk, "qty": 6, "cost_price": 50, "expiry_period_days": 7}], payment_method="cash")
    row = conn.execute("SELECT b.expiry_source, pi.expiry_date FROM purchase_items pi JOIN stock_batches b "
                       "ON b.id=pi.batch_id").fetchone()
    assert row["expiry_source"] == "period" and row["expiry_date"] == _d(7)


def test_sales_take_good_stock_before_expired_stock():
    conn, _ = _empty_db()
    tea = _plain(conn, "T1", "Tea", "Tea")
    old = pos.receive_stock(conn, product_id=tea, qty=3, expiry_date=_d(-1))
    new = pos.receive_stock(conn, product_id=tea, qty=3, expiry_date=_d(30))
    pos.create_invoice(conn, 1, [pos.CartLine(tea, 2)])
    assert _batch(conn, new)["qty_remaining"] == 1 and _batch(conn, old)["qty_remaining"] == 3


def test_default_guesses_do_not_trigger_urgency_discounts():
    conn, _ = _empty_db()
    soap = _plain(conn, "S1", "Soap", "Household")
    b = pos.receive_stock(conn, product_id=soap, qty=5)
    conn.execute("UPDATE stock_batches SET expiry_date=? WHERE id=?", (_d(1), b))   # guessed, about to 'expire'
    conn.commit()
    assert all(p["batch_id"] != b for p in promotions.compute_promotions(conn))
    conn.execute("UPDATE stock_batches SET expiry_source='entered' WHERE id=?", (b,))
    conn.commit()
    assert any(p["batch_id"] == b for p in promotions.compute_promotions(conn))


# --------------------------------------------------------------------------- #
# Waste
# --------------------------------------------------------------------------- #

def test_expired_stock_list_and_remove_from_shelf():
    conn, _ = _empty_db()
    milk = _plain(conn, "M1", "Milk", "Dairy", perishable=True)
    soap = _plain(conn, "S1", "Soap", "Household")
    b1 = pos.receive_stock(conn, product_id=milk, qty=4, cost_price=50, expiry_date=_d(-2))
    b2 = pos.receive_stock(conn, product_id=soap, qty=2, cost_price=30)
    conn.execute("UPDATE stock_batches SET expiry_date=? WHERE id=?", (_d(-1), b2))
    conn.commit()
    items = waste.expired_stock(conn)
    assert [i["batch_id"] for i in items] == [b1, b2]
    assert items[0]["exact"] and "Remove" in items[0]["action"]
    assert not items[1]["exact"] and "Check the pack" in items[1]["action"]
    assert waste.summary(conn) == {"count": 2, "value": 260.0, "exact": 1, "estimated": 1}
    waste.correct_expiry(conn, b2, _d(200), staff_id=1)          # pack shows a later date
    assert len(waste.expired_stock(conn)) == 1
    lost = waste.remove_expired(conn, [b1], staff_id=1)
    assert lost == 200.0 and waste.expired_stock(conn) == []
    ev = conn.execute("SELECT reason, found_by, qty_wasted FROM waste_events").fetchone()
    assert (ev["reason"], ev["found_by"], ev["qty_wasted"]) == ("expired", "expiry_check", 4)
    inventory.write_off(conn, soap, 1, "damaged", staff_id=1)
    assert conn.execute("SELECT found_by FROM waste_events WHERE reason='damaged'").fetchone()[0] == "staff"


def test_batch_outcomes_follow_the_thesis_waste_rule():
    conn, _ = _empty_db()
    milk = _plain(conn, "M1", "Milk", "Dairy", perishable=True)
    sold = pos.receive_stock(conn, product_id=milk, qty=10, expiry_date=_d(-1))
    wasted = pos.receive_stock(conn, product_id=milk, qty=10, expiry_date=_d(-1))
    small = pos.receive_stock(conn, product_id=milk, qty=20, expiry_date=_d(-1))
    later = pos.receive_stock(conn, product_id=milk, qty=10, expiry_date=_d(5))
    conn.execute("UPDATE stock_batches SET qty_remaining=0 WHERE id=?", (sold,))
    conn.execute("UPDATE stock_batches SET qty_remaining=2 WHERE id=?", (small,))   # 10% exactly -> not wasted
    conn.commit()
    inventory.write_off(conn, milk, 4, "expired", batch_id=wasted)
    lab = {o["id"]: o for o in waste.batch_outcomes(conn)}
    assert lab[sold]["label"] == "sold_out"
    assert lab[wasted]["label"] == "wasted" and lab[wasted]["wasted_qty"] == 10   # 4 written off + 6 left
    assert lab[small]["label"] == "ok"
    assert lab[later]["label"] == "open"


# --------------------------------------------------------------------------- #
# Out-of-stock days
# --------------------------------------------------------------------------- #

def _move(conn, pid, batch, qty, reason, days_ago):
    conn.execute("INSERT INTO stock_movements (product_id, batch_id, qty_change, reason, at) VALUES (?,?,?,?,?)",
                 (pid, batch, qty, reason, _at(days_ago)))


def test_unavailable_days_from_the_ledger_and_masking():
    conn, _ = _empty_db()
    tea = _plain(conn, "T1", "Tea", "Tea")
    conn.execute("DELETE FROM stock_movements")
    b = conn.execute("INSERT INTO stock_batches (product_id, batch_no, qty_received, qty_remaining, received_date, "
                     "cost_price) VALUES (?,?,?,?,?,?)", (tea, "X", 10, 4, _d(-10), 80)).lastrowid
    conn.execute("DELETE FROM stock_movements")
    _move(conn, tea, b, 10, "receive", 9)
    _move(conn, tea, b, -10, "sale", 7)      # ran out 7 days ago
    _move(conn, tea, b, 4, "receive", 4)     # out all day for days 6, 5; back on day 4
    conn.commit()
    levels = {r["date"]: r["status"] for r in availability.daily_levels(conn, tea)}
    assert levels[_d(-7)] == "ran_out"
    assert levels[_d(-6)] == "out_all_day" and levels[_d(-5)] == "out_all_day"
    assert levels[_d(-4)] == "available" and levels[_d(-8)] == "available"
    assert availability.unavailable_days(conn, tea) == {_d(-7), _d(-6), _d(-5)}
    assert availability.mask_enabled(conn) is False


def test_forecast_masking_is_off_by_default(monkeypatch):
    from smartgrocer import forecasting
    import inspect
    assert inspect.signature(forecasting.select_best_model).parameters["mask_unavailable"].default is False


# --------------------------------------------------------------------------- #
# Offer experiments with a control group
# --------------------------------------------------------------------------- #

def _offer_shop():
    conn, _ = _empty_db()
    tea = _product(conn, "T1", "Tea", 500, 5000, cost=380)
    cids = []
    for k in range(12):
        cid = customers.add_customer(conn, f"C{k}", f"07{k:02d}", "x", 0)
        for j in range(5):   # regular buyers of tea, last 20 days
            pos.create_invoice(conn, 1, [pos.CartLine(tea, 1)], customer_id=cid, sold_at=_at(3 + j * 4))
        cids.append(cid)
    return conn, tea, cids


def test_experiment_splits_at_random_by_segment_and_records_everyone():
    conn, tea, cids = _offer_shop()
    res = experiments.create(conn, "Tea test", control_share=0.5, seed=123, days=14)
    assert res["offer"] + res["control"] == 12 and res["offer"] == 6
    rows = conn.execute("SELECT * FROM offer_assignments WHERE experiment_id=?", (res["experiment_id"],)).fetchall()
    assert {r["customer_id"] for r in rows} == set(cids)
    assert all(r["rule_id"] for r in rows if r["grp"] == "offer")
    assert not any(r["rule_id"] for r in rows if r["grp"] == "control")
    # same seed -> same split (repeatable)
    conn2, _, _ = _offer_shop()
    res2 = experiments.create(conn2, "Tea test", control_share=0.5, seed=123, days=14)
    g = lambda c, e: sorted(r[0] for r in c.execute(
        "SELECT customer_id FROM offer_assignments WHERE experiment_id=? AND grp='offer'", (e,)))
    assert g(conn, res["experiment_id"]) == g(conn2, res2["experiment_id"])
    # control customers get no discount at the till
    ctrl = conn.execute("SELECT customer_id FROM offer_assignments WHERE grp='control'").fetchone()[0]
    off = conn.execute("SELECT customer_id FROM offer_assignments WHERE grp='offer'").fetchone()[0]
    r_ctrl = pos.create_invoice(conn, 1, [pos.CartLine(tea, 1)], customer_id=ctrl, apply_promotions=True)
    r_off = pos.create_invoice(conn, 1, [pos.CartLine(tea, 1)], customer_id=off, apply_promotions=True)
    net = lambda r: conn.execute("SELECT net_total FROM invoices WHERE invoice_no=?", (r.invoice_no,)).fetchone()[0]
    assert net(r_ctrl) == 500 and net(r_off) < 500


def test_experiment_analysis_measures_the_difference():
    conn, tea, _ = _offer_shop()
    res = experiments.create(conn, "Tea test", seed=5)
    eid = res["experiment_id"]
    for r in conn.execute("SELECT customer_id, grp FROM offer_assignments WHERE experiment_id=?", (eid,)).fetchall():
        qty = 3 if r["grp"] == "offer" else 1
        pos.create_invoice(conn, 1, [pos.CartLine(tea, qty)], customer_id=r["customer_id"])
    a = experiments.analyse(conn, eid, permutations=999)
    u = a["metrics"]["units"]
    assert u["offer_mean"] == 3 and u["control_mean"] == 1 and u["uplift_per_customer"] == 2
    assert u["p_value"] < 0.05
    assert experiments.results_table(conn)[0]["extra_units_per_customer"] == 2


def test_rule_uplift_compares_before_and_during():
    from smartgrocer import promotions_engine
    conn, _ = _empty_db()
    tea = _product(conn, "T1", "Tea", 500, 5000, cost=380)
    for k in range(1, 8):
        pos.create_invoice(conn, 1, [pos.CartLine(tea, 1)], sold_at=_at(6 + k))     # before: 1/day
        pos.create_invoice(conn, 1, [pos.CartLine(tea, 2)], sold_at=_at(k - 1))     # during: 2/day
    rid = promotions_engine.save_rule(conn, name="Tea 5%", kind="percent", config={"products": [tea], "percent": 5},
                                      starts_at=_d(-6), ends_at=_d(0))
    r = experiments.rule_uplift(conn, rid)
    assert r["daily_units_before"] == 1 and r["daily_units_during"] == 2 and r["uplift_vs_before_pct"] == 100.0


# --------------------------------------------------------------------------- #
# Customer data requests (PDPA)
# --------------------------------------------------------------------------- #

def test_export_and_erase_customer():
    conn, _ = _empty_db()
    tea = _product(conn, "T1", "Tea", 500, 50)
    cid = customers.add_customer(conn, "Nimal Perera", "0771234567", "12 Galle Rd", 1000)
    customers_ext.update_details(conn, cid, email="n@example.lk", birthday="1990-05-04", marketing_consent=True)
    customers_ext.set_special_price(conn, cid, tea, 450)
    pos.create_invoice(conn, 1, [pos.CartLine(tea, 1)], customer_id=cid, customer_name="Nimal Perera")
    data = customers_ext.export_customer_data(conn, cid)
    assert data["customer"]["phone"] == "0771234567" and len(data["purchases"]) == 1
    json.dumps(data)                                   # saveable as JSON
    customers_ext.erase_customer(conn, cid, staff_id=3)
    c = conn.execute("SELECT * FROM customers WHERE id=?", (cid,)).fetchone()
    assert c["name"] == customers_ext.ERASED_NAME and c["phone"] is None and c["email"] is None
    assert c["birthday"] is None and c["active"] == 0 and c["marketing_consent"] == 0
    assert conn.execute("SELECT customer_name FROM invoices WHERE customer_id=?", (cid,)).fetchone()[0] == \
        customers_ext.ERASED_NAME
    assert conn.execute("SELECT COUNT(*) FROM customer_prices WHERE customer_id=?", (cid,)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0] == 1          # sales kept
    log = conn.execute("SELECT reason FROM customer_erasures").fetchone()
    assert log is not None and "Nimal" not in str(dict(log))
    with pytest.raises(ValueError):
        customers_ext.erase_customer(conn, cid, staff_id=3)


def test_erase_is_refused_while_money_is_owed_and_for_cashiers():
    conn, _ = _empty_db()
    tea = _product(conn, "T1", "Tea", 500, 50)
    cid = customers.add_customer(conn, "Owes", "0770000001", "x", 5000)
    pos.create_invoice(conn, 1, [pos.CartLine(tea, 1)], customer_id=cid, payment_type="credit")
    with pytest.raises(ValueError, match="owes"):
        customers_ext.erase_customer(conn, cid, staff_id=3)
    from smartgrocer import staff
    cashier = staff.add_staff(conn, "Kamal", "cashier", "4321")
    other = customers.add_customer(conn, "Other", "0770000002", "x", 0)
    with pytest.raises(PermissionError):
        customers_ext.erase_customer(conn, other, staff_id=cashier)
    assert "erase your details" in customers_ext.privacy_notice(conn)


# --------------------------------------------------------------------------- #
# Research export, Objective 2 script, field test
# --------------------------------------------------------------------------- #

def test_research_export_removes_personal_details(tmp_path):
    conn, _ = _empty_db()
    tea = _product(conn, "T1", "Tea", 500, 50)
    cid = customers.add_customer(conn, "Nimal Perera", "0771234567", "12 Galle Rd", 0)
    pos.create_invoice(conn, 1, [pos.CartLine(tea, 1)], customer_id=cid, customer_name="Nimal Perera")
    folder = research_export.export(conn, tmp_path)
    assert (folder / "README.txt").exists() and (folder / "invoices.csv").exists()
    dump = "".join(p.read_text(encoding="utf-8", errors="ignore") for p in folder.glob("*.csv"))
    assert "Nimal" not in dump and "0771234567" not in dump
    x = sqlite3.connect(folder / "smartgrocer_research.db")
    assert x.execute("SELECT name, phone FROM customers WHERE id=?", (cid,)).fetchone() == (f"Customer {cid}", None)
    assert x.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == 0
    assert all(r[0] in (None, "x") for r in x.execute("SELECT pin FROM staff"))
    # the live database is untouched
    assert conn.execute("SELECT name FROM customers WHERE id=?", (cid,)).fetchone()[0] == "Nimal Perera"


def test_objective2_real_evaluation_runs_on_recorded_batches():
    sys.path.insert(0, str(ROOT / "scripts" / "research"))
    import evaluate_objective2_real as ev
    assert ev.auc([0.1, 0.4, 0.35, 0.8], [0, 0, 1, 1]) == 0.75
    conn, path = _empty_db()
    milk = _plain(conn, "M1", "Milk", "Dairy", perishable=True)
    for k in range(6):
        b = pos.receive_stock(conn, product_id=milk, qty=10, expiry_date=_d(-1 - k))
        conn.execute("UPDATE stock_movements SET at=? WHERE batch_id=?", (_at(30 + k), b))
        conn.execute("UPDATE stock_batches SET received_date=? WHERE id=?", (_d(-30 - k), b))
        if k % 2:
            inventory.write_off(conn, milk, 10, "expired", batch_id=b)
        else:
            conn.execute("UPDATE stock_batches SET qty_remaining=0 WHERE id=?", (b,))
            conn.execute("INSERT INTO stock_movements (product_id,batch_id,qty_change,reason,at) VALUES (?,?,?,?,?)",
                         (milk, b, -10, "sale", _at(1)))
    conn.commit()
    rows = ev.build_rows(conn, checkpoint_days=7)
    assert len(rows) == 6 and sum(r["wasted"] for r in rows) == 3
    res = ev.evaluate(rows, permutations=199)
    assert res["batches"] == 6 and res["enough_data"] is False and "note" in res


def test_field_test_report_checks_every_offline_sale(tmp_path):
    from smartgrocer import offline_sync
    conn, _ = _empty_db()
    tea = _product(conn, "T1", "Tea", 500, 50)
    ok = pos.create_invoice(conn, 1, [pos.CartLine(tea, 2)], txn_uuid="u-ok")
    mirror = tmp_path / "offline_mirror.db"
    m = sqlite3.connect(mirror)
    m.executescript(offline_sync._OUTBOX_SCHEMA)
    for col, decl in offline_sync._OUTBOX_COLUMNS.items():
        m.execute(f"ALTER TABLE _offline_outbox ADD COLUMN {col} {decl}")
    rows = [("u-ok", "synced", _at(0, 10), _at(0, 11), ok.invoice_no, [2]),
            ("u-lost", "synced", _at(0, 10), _at(0, 11), "INV-X", [1]),
            ("u-wait", "pending", _at(0, 12), None, None, [1])]
    for i, (u, st, q, s, ref, qtys) in enumerate(rows):
        payload = {"txn_uuid": u, "cart": [{"product_id": tea, "qty": x} for x in qtys], "local_invoice_no": f"L{i}"}
        m.execute("INSERT INTO _offline_outbox (batch_id, seq, sql, params_json, queued_at, kind, payload_json, "
                  "txn_uuid, status, synced_at, main_ref) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                  (i, 0, "", "[]", q, "sale", json.dumps(payload), u, st, s, ref))
    m.commit()
    m.close()
    rep = field_test.report(mirror, conn)
    assert rep["offline_sales"] == 3 and rep["synced"] == 2 and rep["waiting"] == 1
    assert rep["missing"] == 1 and rep["duplicates"] == 0 and rep["passed"] is False
    assert rep["wait_seconds"]["median"] == 3600.0
    assert "MISSING" in field_test.as_text(rep)
