"""3.1: customer segments, personal offers, unusual-sales alerts, supplier
price comparison. Sales are dated explicitly so the tests don't depend on
today's date."""

from datetime import date, datetime, timedelta

from smartgrocer import customers, pos, promotions_engine, receipts, settings_store, suppliers
from smartgrocer.intelligence import anomalies, personal_offers, segments, supplier_prices
from tests.test_core_hardening import _empty_db, _product

TODAY = date.today()


def _at(days_ago: int, hour: int = 10) -> str:
    return (datetime.combine(TODAY - timedelta(days=days_ago), datetime.min.time()) + timedelta(hours=hour)
            ).isoformat(timespec="seconds")


def _shop():
    conn, _ = _empty_db()
    rice = _product(conn, "R1", "Rice", 250, 5000, cost=200)
    dhal = _product(conn, "D1", "Dhal", 400, 5000, cost=300)
    tea = _product(conn, "T1", "Tea", 500, 5000, cost=380)
    return conn, rice, dhal, tea


def _buy(conn, cid, days_ago, lines, hour=10):
    return pos.create_invoice(conn, 1, [pos.CartLine(p, q) for p, q in lines], customer_id=cid, sold_at=_at(days_ago, hour))


def _cust(conn, name, phone):
    return customers.add_customer(conn, name, phone, "x", 0)


def test_segments_cover_every_rule():
    conn, rice, dhal, tea = _shop()
    big = _cust(conn, "Big", "071")
    reg = _cust(conn, "Regular", "072")
    risk = _cust(conn, "Risky", "073")
    new = _cust(conn, "Newbie", "074")
    gone = _cust(conn, "Gone", "075")
    _cust(conn, "Never", "076")
    occ = _cust(conn, "Occasional", "077")
    for k in range(8):
        _buy(conn, big, 40 + k * 20, [(tea, 10)])
        _buy(conn, reg, 40 + k * 20, [(rice, 1)])
    _buy(conn, big, 2, [(tea, 10)])
    _buy(conn, reg, 3, [(rice, 1)])
    for k in range(5):
        _buy(conn, risk, 60 + k * 30, [(rice, 2)])
    _buy(conn, new, 5, [(dhal, 1)])
    _buy(conn, gone, 200, [(rice, 1)])
    _buy(conn, occ, 100, [(rice, 1)])
    _buy(conn, occ, 10, [(rice, 1)])
    seg = {r["name"]: r["segment"] for r in segments.segment_customers(conn)}
    assert seg == {"Big": "High value", "Regular": "Regular", "Risky": "At risk", "Newbie": "New",
                   "Gone": "Inactive", "Never": "No purchases", "Occasional": "Occasional"}
    summary = {r["segment"]: r["customers"] for r in segments.segment_summary(conn)}
    assert summary["High value"] == 1 and sum(summary.values()) == 7


def test_personal_offers_are_for_that_customer_only_once():
    conn, rice, dhal, tea = _shop()
    risk = _cust(conn, "Risky", "073")
    other = _cust(conn, "Other", "078")
    for k in range(5):
        _buy(conn, risk, 50 + k * 25, [(rice, 2), (dhal, 1)])
    props = personal_offers.propose(conn)
    assert [(p["customer"], p["product"], p["percent"]) for p in props] == [("Risky", "Rice", 10)]
    assert personal_offers.create_offers(conn, props) == 1
    assert personal_offers.propose(conn) == []                      # already holds a live offer
    walk_in = pos.create_invoice(conn, 1, [pos.CartLine(rice, 1)], apply_promotions=True)
    someone_else = pos.create_invoice(conn, 1, [pos.CartLine(rice, 1)], customer_id=other, apply_promotions=True)
    assert walk_in.net_total == someone_else.net_total == 250.0
    text = receipts.build_receipt_text(conn, someone_else.invoice_id)
    assert "Your offer" not in text
    first = pos.create_invoice(conn, 1, [pos.CartLine(dhal, 1)], customer_id=risk, apply_promotions=True)
    assert "Your offer: 10% off Rice" in receipts.build_receipt_text(conn, first.invoice_id)
    used = pos.create_invoice(conn, 1, [pos.CartLine(rice, 1)], customer_id=risk, apply_promotions=True)
    assert used.net_total == 225.0
    again = pos.create_invoice(conn, 1, [pos.CartLine(rice, 1)], customer_id=risk, apply_promotions=True)
    assert again.net_total == 250.0                                 # one use only
    assert promotions_engine.personal_rules_for(conn, risk) == []


def test_cross_sell_offer_for_regulars_uses_items_bought_together():
    conn, rice, dhal, tea = _shop()
    reg = _cust(conn, "Regular", "072")
    for k in range(7):
        _buy(conn, reg, 3 + k * 10, [(rice, 1)])
    for k in range(3):                       # other shoppers buy rice with tea
        pos.create_invoice(conn, 1, [pos.CartLine(rice, 1), pos.CartLine(tea, 1)], sold_at=_at(4 + k))
    props = {p["customer"]: p for p in personal_offers.propose(conn)}
    assert props["Regular"]["product"] == "Tea" and "bought with Rice" in props["Regular"]["reason"]


def test_automatic_offers_only_when_switched_on_and_weekly():
    conn, rice, dhal, tea = _shop()
    risk = _cust(conn, "Risky", "073")
    for k in range(5):
        _buy(conn, risk, 50 + k * 25, [(rice, 2)])
    assert personal_offers.auto_generate_if_due(conn) == 0
    settings_store.set(conn, "personal_offers_auto", "1")
    assert personal_offers.auto_generate_if_due(conn) == 1
    assert personal_offers.auto_generate_if_due(conn) == 0          # not again within 7 days


def test_unusual_sales_spike_quiet_drop_and_cashier():
    conn, rice, dhal, tea = _shop()
    for k in range(1, 29):
        pos.create_invoice(conn, 1, [pos.CartLine(rice, 2), pos.CartLine(dhal, 6 if k != 1 else 0.001)],
                           sold_at=_at(k))
    conn.execute("DELETE FROM invoice_items WHERE product_id=? AND qty < 0.01", (dhal,))   # dhal: none yesterday
    conn.commit()
    pos.create_invoice(conn, 1, [pos.CartLine(rice, 40)], sold_at=_at(0, 9))
    for _ in range(3):
        inv = pos.create_invoice(conn, 1, [pos.CartLine(tea, 1)], sold_at=_at(0, 10))
        pos.void_invoice(conn, inv.invoice_id)
    kinds = {(f["kind"], f["subject"]) for f in anomalies.find(conn)}
    assert ("Product spike", "Rice") in kinds
    assert ("Product went quiet", "Dhal") in kinds
    assert any(k == "Many voids" for k, _ in kinds)


def test_shop_sales_drop_against_same_weekday():
    conn, rice, dhal, tea = _shop()
    for w in range(1, 5):
        pos.create_invoice(conn, 1, [pos.CartLine(rice, 40)], sold_at=_at(1 + 7 * w))
    pos.create_invoice(conn, 1, [pos.CartLine(rice, 5)], sold_at=_at(1))
    drop = [f for f in anomalies.find(conn) if f["kind"] == "Sales drop"]
    assert drop and drop[0]["detail"] == "88% lower"


def test_supplier_price_comparison_and_savings():
    conn, rice, dhal, tea = _shop()
    a = suppliers.add_supplier(conn, "Alpha Traders")
    b = suppliers.add_supplier(conn, "Beta Distributors")
    pos.receive_stock(conn, product_id=rice, qty=10, cost_price=190, supplier_id=a)
    pos.receive_stock(conn, product_id=rice, qty=10, cost_price=210, supplier_id=b)
    rows = {r["supplier"]: r for r in supplier_prices.comparison(conn, product_id=rice)}
    assert rows["Alpha Traders"]["cheapest"] == "yes" and rows["Beta Distributors"]["above_cheapest_pct"] == 10.5
    assert supplier_prices.cheapest_supplier(conn, rice)["supplier"] == "Alpha Traders"
    save = supplier_prices.savings_opportunities(conn)
    assert save[0]["bought_from"] == "Beta Distributors" and save[0]["saving_per_unit"] == 20.0
    from smartgrocer import report_catalog
    start, end = report_catalog.default_range(30)
    reorder = report_catalog.run(conn, "reorder", start, end)
    assert any(c[0] == "cheapest_supplier" for c in reorder[1])
