"""3.6: every money column has an exact integer-cents twin, kept in step by
triggers, and totals are added up in cents."""

import sqlite3

from smartgrocer import cash_drawer, cents, customers, db, expenses, money as m, pos, report_catalog
from tests.test_core_hardening import _empty_db, _product


def test_to_and_from_cents_round_half_up():
    assert cents.to_cents(0.1) == 10 and cents.to_cents(2.675) == 268 and cents.to_cents(-1.005) == -101
    assert cents.to_cents(None) is None and cents.from_cents(12345) == 123.45


def test_triggers_fill_cents_on_every_write_path():
    conn, _ = _empty_db()
    tea = _product(conn, "T1", "Tea", 333.33, 50)
    cid = customers.add_customer(conn, "Credit", "0770000001", "x", 10000)
    r = pos.create_invoice(conn, 1, [pos.CartLine(tea, 3)], customer_id=cid, payment_type="credit")
    inv = conn.execute("SELECT net_total, net_total_cents, subtotal_cents FROM invoices WHERE invoice_no=?",
                       (r.invoice_no,)).fetchone()
    assert inv["net_total_cents"] == round(inv["net_total"] * 100) == 99999
    assert conn.execute("SELECT credit_balance_cents FROM customers WHERE id=?", (cid,)).fetchone()[0] == 99999
    conn.execute("UPDATE products SET cash_price=? WHERE id=?", (350.5, tea))
    conn.commit()
    assert conn.execute("SELECT cash_price_cents FROM products WHERE id=?", (tea,)).fetchone()[0] == 35050
    pos.void_invoice(conn, conn.execute("SELECT id FROM invoices WHERE invoice_no=?", (r.invoice_no,)).fetchone()[0],
                     staff_id=3, reason="test")
    assert conn.execute("SELECT credit_balance_cents FROM customers WHERE id=?", (cid,)).fetchone()[0] == 0
    a = cents.audit(conn)
    # the test helper writes cost = price x 0.8 unrounded (266.664) - the audit must spot exactly that
    assert a["ok"] and a["checked"] > 10
    assert {x["table"] for x in a["sub_cent"]} <= {"products", "stock_batches"}


def test_existing_rows_are_backfilled_on_upgrade(tmp_path):
    conn, path = _empty_db()
    _product(conn, "T1", "Tea", 120.10, 5)
    conn.execute("UPDATE products SET cash_price_cents=NULL")          # as if from before 3.6
    conn.execute("ALTER TABLE products DROP COLUMN cash_price_cents") if sqlite3.sqlite_version_info >= (3, 35) else None
    conn.commit()
    cents.apply(conn)
    assert conn.execute("SELECT cash_price_cents FROM products").fetchone()[0] == 12010
    assert cents.audit(conn)["ok"]


def test_sums_are_exact_in_cents():
    conn, _ = _empty_db()
    tea = _product(conn, "T1", "Tea", 0.1, 10000)
    for _ in range(1000):
        pos.create_invoice(conn, 1, [pos.CartLine(tea, 1)])
    exact = conn.execute("SELECT SUM(net_total_cents) FROM invoices").fetchone()[0]
    assert exact == 10000
    title, cols, rows = report_catalog.run(conn, "sales_by_day", *report_catalog.default_range())
    net_key = next(k for k, _l, kind in cols if kind == "money" and "net" in k) if any("net" in k for k, _l, _k in cols) \
        else next(k for k, _l, kind in cols if kind == "money")
    assert m.money(sum(r[net_key] for r in rows)) == 100.0


def test_exact_sums_rewrite_only_touches_money_columns():
    sql = "SELECT SUM(i.net_total), SUM(qty), COALESCE(SUM(amount),0), SUM(ii.qty * ii.unit_price) FROM x"
    out = cents.exact_sums(sql)
    assert "(SUM(i.net_total_cents)/100.0)" in out and "SUM(qty)" in out and "(SUM(amount_cents)/100.0)" in out
    assert "SUM(ii.qty * ii.unit_price)" in out


def test_cash_up_uses_cents_and_still_balances():
    conn, _ = _empty_db()
    tea = _product(conn, "T1", "Tea", 99.99, 100)
    sid = cash_drawer.open_session(conn, 1, 1000.0)
    for _ in range(7):
        pos.create_invoice(conn, 1, [pos.CartLine(tea, 1)], payments=[("cash", 99.99)])
    s = conn.execute("SELECT * FROM cash_sessions WHERE id=?", (sid,)).fetchone()
    assert cash_drawer.expected_cash(conn, s) == m.money(1000 + 7 * 99.99)
