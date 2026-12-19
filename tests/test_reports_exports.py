"""Phase 8: every report in the catalogue runs and exports as CSV, Excel and PDF."""

import io

import pytest

from smartgrocer import cash_drawer, customers, exports, expenses, loyalty, pos, report_catalog
from smartgrocer import promotions_engine as pe
from tests.test_core_hardening import _empty_db, _product


@pytest.fixture(scope="module")
def busy_shop():
    conn, _ = _empty_db()
    loyalty.update_settings(conn, enabled=True, points_per_lkr=0.01, min_purchase=0, points_per_redemption=100,
                            redemption_value_lkr=50, max_redeem_lkr=0, points_expiry_days=365)
    rice = _product(conn, "R1", "Rice", 250, 100, cost=200)
    soap = _product(conn, "S1", "Soap", 100, 100, cost=70)
    cid = customers.add_customer(conn, "Member", "0770000001", "x", 10000)
    pe.save_rule(conn, name="Soap BOGO", kind="bogo", config={"products": [soap]})
    cash_drawer.open_session(conn, 1, 1000)
    cash_drawer.start_shift(conn, 1)
    pos.create_invoice(conn, 1, [pos.CartLine(rice, 3), pos.CartLine(soap, 2)], customer_id=cid,
                       apply_promotions=True, bill_discount=20, discount_reason="loyal")
    pos.create_invoice(conn, 1, [pos.CartLine(rice, 1, unit_price=240, override_reason="dent")],
                       payments=[("card", 240, "slip")])
    cash_drawer.add_cash_movement(conn, kind="out", amount=100, reason="tea", staff_id=1)
    loyalty.issue_voucher(conn, customer_id=cid, amount=500, reason="gift")
    expenses.add_expense(conn, category="Rent", amount=5000, paid_from="bank")
    conn.execute("UPDATE products SET cash_price=260 WHERE id=?", (rice,))
    conn.commit()
    return conn


@pytest.mark.parametrize("key", list(report_catalog.CATALOG))
def test_every_report_exports_in_every_format(busy_shop, key):
    start, end = report_catalog.default_range(30)
    rep = report_catalog.run(busy_shop, key, start, end)
    title, cols, rows = rep
    assert title and cols
    for fmt in ("csv", "xlsx", "pdf"):
        data, media = exports.export(rep, fmt, period="test")
        assert data and media


def test_profit_and_loss_adds_up(busy_shop):
    start, end = report_catalog.default_range(30)
    rows = {r["line"]: r["amount"] for r in report_catalog.run(busy_shop, "pnl", start, end)[2]}
    assert rows["Sales"] == 830.0 + 240.0    # 750 + 200 - 100 (BOGO) - 20 (bill discount), then 240
    assert rows["GROSS PROFIT"] == round(rows["Net sales"] + rows["Cost of goods sold"], 2)
    assert rows["NET RESULT"] == round(rows["GROSS PROFIT"] - 5000, 2)


def test_excel_has_a_working_total_row(busy_shop):
    from openpyxl import load_workbook
    start, end = report_catalog.default_range(30)
    data, _ = exports.export(report_catalog.run(busy_shop, "tenders", start, end), "xlsx")
    ws = load_workbook(io.BytesIO(data)).active
    last = [c.value for c in ws[ws.max_row]]
    assert last[0] == "TOTAL" and str(last[2]).startswith("=SUM(")


def test_discount_report_lists_bill_discount_and_price_change(busy_shop):
    start, end = report_catalog.default_range(30)
    rows = report_catalog.run(busy_shop, "discounts", start, end)[2]
    kinds = {r["kind"].split(":")[0] for r in rows}
    assert kinds == {"Bill discount", "Price change"}
