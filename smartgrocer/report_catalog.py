"""SmartGrocer 3.0 - every report in one list (Phase 8).

Each report returns (title, columns, rows): columns are (key, label, kind)
with kind '' (text), 'money', 'num' or 'int'. The same report can then be
shown on the owner dashboard, printed, or exported as Excel, PDF or CSV
(exports.py), so all three always show the same numbers.

Reports only read the database. Who may run which report is decided by
the permission given with each entry (permissions.py).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from . import money as m

Report = tuple[str, list[tuple[str, str, str]], list[dict]]


def _has(conn, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def sales_by_day(conn, start, end) -> Report:
    from .dashboard import kpis
    rows = kpis.daily_series(conn, start, end)
    cols = [(k, k.replace("_", " ").capitalize(), "money" if k not in ("day", "invoices", "date") else
             ("int" if k == "invoices" else "")) for k in (rows[0].keys() if rows else ["day"])]
    return "Sales by day", cols, rows


def sales_by_product(conn, start, end) -> Report:
    from .dashboard import kpis
    rows = kpis.top_products(conn, start, end, 5000)
    cols = [(k, k.replace("_", " ").capitalize(), "num" if k in ("qty",) else "" if k in ("name", "category", "code")
             else "money") for k in (rows[0].keys() if rows else ["name"])]
    return "Sales by product", cols, rows


def tenders(conn, start, end) -> Report:
    from .pos import PAYMENT_LABELS
    rows = [{"method": PAYMENT_LABELS.get(r[0], r[0]), "sales": r[1], "amount": m.money(r[2])} for r in conn.execute(
        """SELECT ip.method, COUNT(DISTINCT i.id), (SUM(ip.amount_cents)/100.0) FROM invoice_payments ip
           JOIN invoices i ON i.id = ip.invoice_id WHERE i.voided=0 AND i.datetime >= ? AND i.datetime < ?
           GROUP BY ip.method ORDER BY 3 DESC""", (start, end))]
    return "Payments by type", [("method", "Payment type", ""), ("sales", "Sales", "int"),
                                ("amount", "Amount", "money")], rows


def profit_and_loss(conn, start, end) -> Report:
    """Sales, cost of goods (from the batches each line was taken from),
    gross profit, expenses and net result for the period."""
    sales = conn.execute("SELECT COALESCE((SUM(net_total_cents)/100.0),0) FROM invoices WHERE voided=0 AND datetime >= ? "
                         "AND datetime < ?", (start, end)).fetchone()[0]
    cogs = conn.execute(
        """SELECT COALESCE(SUM(ii.qty * COALESCE(b.cost_price, p.cost_price)),0) FROM invoice_items ii
           JOIN invoices i ON i.id = ii.invoice_id JOIN products p ON p.id = ii.product_id
           LEFT JOIN stock_batches b ON b.id = ii.batch_id WHERE i.voided=0 AND i.datetime >= ? AND i.datetime < ?""",
        (start, end)).fetchone()[0]
    refunds = conn.execute("SELECT COALESCE((SUM(amount_cents)/100.0),0) FROM credit_notes WHERE issued_at >= ? AND issued_at < ?",
                           (start, end)).fetchone()[0]
    expenses = 0.0
    by_cat = []
    if _has(conn, "expenses"):
        by_cat = conn.execute(
            """SELECT COALESCE(c.name, 'Other'), (SUM(e.amount_cents)/100.0) FROM expenses e
               LEFT JOIN expense_categories c ON c.id = e.category_id
               WHERE e.voided=0 AND e.expense_date >= ? AND e.expense_date < ? GROUP BY 1 ORDER BY 2 DESC""",
            (start[:10], end[:10])).fetchall()
        expenses = sum(r[1] or 0 for r in by_cat)
    waste = 0.0
    if _has(conn, "stock_movements"):
        waste = -(conn.execute(
            """SELECT COALESCE(SUM(qty_change * COALESCE(b.cost_price,0)),0) FROM stock_movements sm
               LEFT JOIN stock_batches b ON b.id = sm.batch_id WHERE sm.reason='waste'
               AND sm.at >= ? AND sm.at < ?""", (start, end)).fetchone()[0] or 0)
    net_sales = m.money(sales - refunds)
    gross = m.money(net_sales - cogs)
    rows = [{"line": "Sales", "amount": m.money(sales)}, {"line": "Less refunds", "amount": -m.money(refunds)},
            {"line": "Net sales", "amount": net_sales}, {"line": "Cost of goods sold", "amount": -m.money(cogs)},
            {"line": "GROSS PROFIT", "amount": gross},
            {"line": "Gross margin %", "amount": round(100 * gross / net_sales, 1) if net_sales else 0.0}]
    rows += [{"line": f"Expense: {r[0]}", "amount": -m.money(r[1] or 0)} for r in by_cat]
    if waste:
        rows.append({"line": "Stock written off (at cost)", "amount": -m.money(waste)})
    rows.append({"line": "NET RESULT", "amount": m.money(gross - expenses - waste)})
    return "Profit and loss", [("line", "", ""), ("amount", "LKR", "money")], rows


def loyalty_report(conn, start, end) -> Report:
    from . import loyalty
    rows = []
    for c in conn.execute("SELECT id, name, phone, tier FROM customers WHERE name <> 'Walk-in' ORDER BY name"):
        earned = conn.execute(
            "SELECT COALESCE(SUM(points),0) FROM loyalty_ledger WHERE customer_id=? AND entry_type IN ('earn','bonus') "
            "AND created_at >= ? AND created_at < ?", (c["id"], start, end)).fetchone()[0]
        spent = -conn.execute(
            "SELECT COALESCE(SUM(points),0) FROM loyalty_ledger WHERE customer_id=? AND entry_type='redeem' "
            "AND created_at >= ? AND created_at < ?", (c["id"], start, end)).fetchone()[0]
        bal = loyalty.balance(conn, c["id"])
        if earned or spent or bal:
            rows.append({"name": c["name"], "phone": c["phone"], "tier": (c["tier"] or "").capitalize(),
                         "earned": earned, "redeemed": spent, "balance": bal})
    return "Loyalty points", [("name", "Customer", ""), ("phone", "Phone", ""), ("tier", "Tier", ""),
                              ("earned", "Earned", "int"), ("redeemed", "Redeemed", "int"),
                              ("balance", "Balance", "int")], rows


def voucher_report(conn, start, end) -> Report:
    rows = [dict(r) for r in conn.execute(
        """SELECT v.code, COALESCE(c.name,'-') AS customer, v.original_amount, v.balance,
                  substr(v.created_at,1,10) AS issued, substr(COALESCE(v.expires_at,''),1,10) AS expires,
                  CASE WHEN v.voided_at IS NOT NULL THEN 'cancelled' WHEN v.active=0 THEN 'used up' ELSE 'live' END AS status
           FROM vouchers v LEFT JOIN customers c ON c.id = v.customer_id ORDER BY v.id DESC""")]
    return "Vouchers", [("code", "Code", ""), ("customer", "Customer", ""), ("original_amount", "Issued", "money"),
                        ("balance", "Balance", "money"), ("issued", "Date", ""), ("expires", "Expires", ""),
                        ("status", "Status", "")], rows


def promotion_report(conn, start, end) -> Report:
    from . import promotions_engine
    rows = promotions_engine.performance(conn, start, end)
    return "Promotion results", [("name", "Promotion", ""), ("kind_label", "Type", ""), ("sales", "Sales", "int"),
                                 ("discount", "Discount given", "money"), ("revenue", "Revenue", "money")], rows


def turnover_report(conn, start, end) -> Report:
    from . import catalog_ext
    days = max(1, (date.fromisoformat(end[:10]) - date.fromisoformat(start[:10])).days)
    rows = catalog_ext.inventory_turnover(conn, days)
    return "Inventory turnover", [("name", "Item", ""), ("category", "Category", ""), ("stock", "Stock", "num"),
                                  ("stock_value", "Value", "money"), ("sold", "Sold", "num"), ("turns", "Turns", "num"),
                                  ("days_cover", "Days of cover", "num")], rows


def ageing_report(conn, start, end) -> Report:
    from . import catalog_ext
    rows = catalog_ext.stock_ageing(conn)["rows"]
    return "Stock ageing", [("name", "Item", ""), ("category", "Category", ""), ("age_days", "Days in shop", "int"),
                            ("qty", "Qty", "num"), ("value", "Value", "money"), ("expiry", "Expiry", "")], rows


def reorder_report(conn, start, end) -> Report:
    from . import catalog_ext
    from .intelligence import supplier_prices
    rows = catalog_ext.reorder_suggestions(conn)
    for r in rows:   # 3.1: who sold it cheapest lately
        best = supplier_prices.cheapest_supplier(conn, r["product_id"])
        r["cheapest_supplier"] = best["supplier"] if best else ""
        r["cheapest_cost"] = best["last_cost"] if best else None
    return "Reorder list", [("code", "Code", ""), ("name", "Item", ""), ("stock", "Stock", "num"),
                            ("reorder_level", "Reorder at", "num"), ("suggested_qty", "Order", "num"),
                            ("est_cost", "Est. cost", "money"), ("cheapest_supplier", "Cheapest supplier", ""),
                            ("cheapest_cost", "Their price", "money")], rows


def segments_report(conn, start, end) -> Report:
    from .intelligence import segments
    rows = segments.segment_customers(conn, as_of=(end[:10] if end else None))
    return "Customer segments", [("segment", "Segment", ""), ("name", "Customer", ""), ("phone", "Phone", ""),
                                 ("tier", "Tier", ""), ("visits_12m", "Visits (12 m)", "int"),
                                 ("spend_12m", "Spend (12 m)", "money"), ("avg_basket", "Avg basket", "money"),
                                 ("last_visit", "Last visit", ""), ("why", "Why", "")], rows


def personal_offers_report(conn, start, end) -> Report:
    import json
    rows = []
    for r in conn.execute("SELECT * FROM promotion_rules WHERE name LIKE 'Personal: %' AND created_at >= ? "
                          "AND created_at < ? ORDER BY id DESC", (start, end)):
        cfg = json.loads(r["config_json"])
        used = conn.execute("SELECT COUNT(*), COALESCE((SUM(discount_cents)/100.0),0) FROM promotion_usage WHERE rule_id=? "
                            "AND reversed=0", (r["id"],)).fetchone()
        rows.append({"offer": r["name"][len("Personal: "):], "segment": cfg.get("segment", ""),
                     "reason": cfg.get("reason", ""), "percent": cfg.get("percent"), "from": (r["starts_at"] or "")[:10],
                     "to": (r["ends_at"] or "")[:10], "used": "yes" if used[0] else "no", "discount": used[1]})
    return "Personal offers", [("offer", "Offer", ""), ("segment", "Segment", ""), ("reason", "Why", ""),
                               ("percent", "% off", "num"), ("from", "From", ""), ("to", "To", ""),
                               ("used", "Used", ""), ("discount", "Discount", "money")], rows


def unusual_sales_report(conn, start, end) -> Report:
    from .intelligence import anomalies
    return "Unusual sales today", [("kind", "What", ""), ("subject", "Item / who", ""), ("seen", "Seen", ""),
                                   ("normal", "Normal", ""), ("detail", "Detail", "")], anomalies.find(conn)


def supplier_prices_report(conn, start, end) -> Report:
    from .intelligence import supplier_prices
    return "Supplier price comparison", [("name_en", "Item", ""), ("supplier", "Supplier", ""),
                                         ("last_cost", "Last price", "money"), ("avg_cost", "Average", "money"),
                                         ("n", "Deliveries", "int"), ("last_date", "Last bought", ""),
                                         ("cheapest", "Cheapest", ""), ("above_cheapest_pct", "% above cheapest", "num")
                                         ], supplier_prices.comparison(conn)


def expired_stock_report(conn, start, end) -> Report:
    from . import expiry, waste
    rows = waste.expired_stock(conn, as_of=(end[:10] if end else None))
    for r in rows:
        r["source"] = expiry.SOURCE_LABELS.get(r["expiry_source"], r["expiry_source"])
    return "Expired stock - remove from shelf", [
        ("name_en", "Item", ""), ("batch_no", "Batch", ""), ("expiry_date", "Expiry", ""),
        ("days_over", "Days over", "int"), ("qty_remaining", "Qty", "num"), ("value", "Value (cost)", "money"),
        ("source", "Date from", ""), ("action", "What to do", "")], rows


def waste_report(conn, start, end) -> Report:
    rows = [dict(r) for r in conn.execute(
        """SELECT w.waste_date, p.name_en, w.reason, COALESCE(w.found_by,'staff') found_by, w.qty_wasted, w.value_lost
           FROM waste_events w JOIN products p ON p.id=w.product_id
           WHERE w.waste_date >= ? AND w.waste_date < ? ORDER BY w.waste_date""", (start[:10], end[:10]))]
    for r in rows:
        r["found_by"] = "Expiry check" if r["found_by"] == "expiry_check" else "Staff"
    return "Waste and write-offs", [("waste_date", "Date", ""), ("name_en", "Item", ""), ("reason", "Reason", ""),
                                    ("found_by", "Found by", ""), ("qty_wasted", "Qty", "num"),
                                    ("value_lost", "Value (cost)", "money")], rows


def batch_outcomes_report(conn, start, end) -> Report:
    from . import expiry, waste
    rows = [r for r in waste.batch_outcomes(conn, as_of=(end[:10] if end else None))
            if start[:10] <= r["expiry_date"] < end[:10]]
    for r in rows:
        r["source"] = expiry.SOURCE_LABELS.get(r["expiry_source"], r["expiry_source"])
    return "Batch outcomes (research)", [
        ("name_en", "Item", ""), ("received_date", "Received", ""), ("expiry_date", "Expiry", ""),
        ("source", "Expiry from", ""), ("qty_received", "Received qty", "num"), ("wasted_qty", "Wasted qty", "num"),
        ("wasted_share", "Wasted share", "num"), ("label", "Outcome", "")], rows


def stockout_report(conn, start, end) -> Report:
    from .intelligence import availability
    s, e = date.fromisoformat(start[:10]), date.fromisoformat(end[:10])
    rows = availability.stockout_report(conn, days=max(1, (e - s).days), as_of=(e - timedelta(days=1)).isoformat())
    return "Out-of-stock days and lost sales", [
        ("code", "Code", ""), ("name", "Item", ""), ("out_all_day", "Days out", "int"), ("ran_out", "Ran out", "int"),
        ("avg_daily_when_available", "Avg/day in stock", "num"), ("est_lost_units", "Est. lost units", "num"),
        ("est_lost_sales", "Est. lost sales", "money")], rows


def offer_tests_report(conn, start, end) -> Report:
    from .intelligence import experiments
    return "Offer tests (offer vs control group)", [
        ("experiment", "Test", ""), ("from", "From", ""), ("to", "To", ""), ("offer_customers", "Offer group", "int"),
        ("control_customers", "Control group", "int"), ("units_offer_avg", "Units/customer (offer)", "num"),
        ("units_control_avg", "Units/customer (control)", "num"),
        ("extra_units_per_customer", "Extra units/customer", "num"), ("p_value", "p-value", "num")], \
        experiments.results_table(conn)


def promotion_uplift_report(conn, start, end) -> Report:
    from .intelligence import experiments
    return "Promotion uplift (before vs during)", [
        ("rule", "Promotion", ""), ("kind", "Kind", ""), ("from", "From", ""), ("to", "To", ""),
        ("times_used", "Used", "int"), ("daily_units_before", "Units/day before", "num"),
        ("daily_units_during", "Units/day during", "num"), ("uplift_vs_before_pct", "Uplift %", "num"),
        ("uplift_vs_last_year_pct", "vs last year %", "num"), ("festival_days_in_window", "Festival days", "int")], \
        experiments.promotion_uplift_table(conn)


def shelf_check_report(conn, start, end) -> Report:
    from . import shelf
    rows = shelf.check_list(conn)
    for r in rows:
        r["reasons"] = ", ".join(r["reasons"])
    return "Shelf check", [("name", "Item", ""), ("code", "Code", ""), ("qty", "In stock", "num"),
                           ("oldest_expiry", "Oldest expiry", ""), ("why", "Why", "")], rows


# ---- 3.4 ----------------------------------------------------------------

def _cols(spec):
    return [(k, label, kind) for k, label, kind in spec]


def customer_ageing_report(conn, start, end) -> Report:
    from . import finance
    return "Customers who owe (ageing)", _cols([
        ("customer", "Customer", ""), ("phone", "Phone", ""), ("owed", "Owed", "money"), ("0-30 days", "0-30 days", "money"),
        ("31-60 days", "31-60", "money"), ("61-90 days", "61-90", "money"), ("over 90 days", "90+", "money"),
        ("overdue", "Overdue", "money"), ("oldest_unpaid", "Oldest unpaid", "")]), finance.customer_ageing(conn)


def supplier_ageing_report(conn, start, end) -> Report:
    from . import finance
    return "What the shop owes suppliers (ageing)", _cols([
        ("supplier", "Supplier", ""), ("owed", "Owed", "money"), ("0-30 days", "0-30 days", "money"),
        ("31-60 days", "31-60", "money"), ("61-90 days", "61-90", "money"), ("over 90 days", "90+", "money"),
        ("consignment_owed", "Consignment", "money")]), finance.supplier_ageing(conn)


def supplier_invoice_report(conn, start, end) -> Report:
    from . import finance
    return "Supplier invoice check", _cols([
        ("received_at", "Received", ""), ("supplier", "Supplier", ""), ("grn_no", "GRN", ""),
        ("supplier_invoice_no", "Their invoice", ""), ("supplier_invoice_amount", "Invoice total", "money"),
        ("total", "Goods received", "money"), ("difference", "Difference", "money"), ("status", "Status", "")]), \
        finance.supplier_invoice_check(conn, start, end)


def settlement_report(conn, start, end) -> Report:
    from . import finance
    return "Card / bank / LankaQR settlements", _cols([
        ("method", "Method", ""), ("period_from", "From", ""), ("period_to", "To", ""),
        ("amount_received", "Paid in", "money"), ("fees", "Fees", "money"), ("till_takings", "Till takings", "money"),
        ("difference", "Difference", "money"), ("status", "Status", "")]), finance.settlement_check(conn)


def cash_alert_report(conn, start, end) -> Report:
    from . import finance
    return "Cash count differences", _cols([
        ("at", "When", ""), ("kind", "Count", ""), ("staff", "Staff", ""), ("expected_cash", "Expected", "money"),
        ("counted_cash", "Counted", "money"), ("variance", "Difference", "money"),
        ("repeat_shortages", "Shortages by this person", "int")]), finance.cash_discrepancies(conn, days=365)


def valuation_report(conn, start, end) -> Report:
    from . import stock_ext
    return "Stock valuation (batch cost and weighted average)", _cols([
        ("code", "Code", ""), ("name", "Item", ""), ("qty", "Qty", "num"), ("fifo_value", "Batch cost value", "money"),
        ("avg_cost", "Average cost", "money"), ("wac_value", "Weighted average value", "money")]), stock_ext.valuation(conn)


def consignment_report(conn, start, end) -> Report:
    from . import stock_ext
    return "Consignment stock", _cols([
        ("supplier", "Supplier", ""), ("sold_at_cost", "Sold (cost)", "money"), ("paid", "Paid", "money"),
        ("owed", "Owed", "money"), ("stock_in_shop_at_cost", "Still in shop", "money")]), stock_ext.consignment_balance(conn)


def orders_report(conn, start, end) -> Report:
    from . import stock_ext
    rows = stock_ext.open_orders(conn)
    for r in rows:
        r["items_text"] = ", ".join(f"{i['name_en']} x{i['qty']:g}" for i in r.pop("items"))
    return "Open customer orders (reserved stock)", _cols([
        ("id", "#", "int"), ("customer", "Customer", ""), ("due_date", "Due", ""), ("items_text", "Items", ""),
        ("note", "Note", "")]), rows


def profitability_report(conn, start, end) -> Report:
    from .intelligence import insights_ext
    return "Product profitability ranking", _cols([
        ("rank", "#", "int"), ("name", "Item", ""), ("category", "Category", ""), ("units", "Units", "num"),
        ("sales", "Sales", "money"), ("gross_profit", "Gross profit", "money"), ("margin_pct", "Margin %", "num"),
        ("share_of_profit_pct", "Share of profit %", "num")]), insights_ext.profitability(conn, start, end)


def price_sensitivity_report(conn, start, end) -> Report:
    from .intelligence import insights_ext
    return "Price sensitivity (after the shop's own price changes)", _cols([
        ("date", "Changed", ""), ("name", "Item", ""), ("old_price", "Old", "money"), ("new_price", "New", "money"),
        ("daily_units_before", "Units/day before", "num"), ("daily_units_after", "Units/day after", "num"),
        ("elasticity", "Elasticity", "num"), ("reading", "Meaning", "")]), insights_ext.price_sensitivity(conn)


def reorder_cash_report(conn, start, end) -> Report:
    from .intelligence import insights_ext
    plan = insights_ext.reorder_cash_plan(conn, 7)
    rows = plan["lines"] + [{"name": f"TOTAL ({s})", "value": v} for s, v in plan["by_supplier"].items()]
    return "Reorder for next week - money needed", _cols([
        ("name", "Item", ""), ("qty", "Qty", "num"), ("unit_cost", "Cost each", "money"), ("value", "Money", "money"),
        ("supplier", "Supplier", "")]), rows


def customer_value_report(conn, start, end) -> Report:
    from .intelligence import insights_ext
    return "Customer lifetime value", _cols([
        ("customer", "Customer", ""), ("first_purchase", "First", ""), ("last_purchase", "Last", ""),
        ("visits", "Visits", "int"), ("lifetime_spend", "Spent so far", "money"), ("avg_basket", "Avg bill", "money"),
        ("visits_per_month", "Visits/month", "num"), ("next_12m_estimate", "Next 12 months (est.)", "money")]), \
        insights_ext.customer_value(conn)


def retention_report(conn, start, end) -> Report:
    from .intelligence import insights_ext
    cols = [("cohort", "First month", ""), ("customers", "Customers", "int")] + \
           [(f"m{k}", f"Back after {k} mo %", "num") for k in range(1, 7)]
    return "Customer retention (cohorts)", cols, insights_ext.retention(conn)


def feedback_report(conn, start, end) -> Report:
    from . import crm
    return "Customer feedback", _cols([
        ("topic", "Topic", ""), ("n", "Answers", "int"), ("avg_rating", "Average (1-5)", "num"),
        ("unhappy", "Unhappy (1-2)", "int")]), crm.feedback_summary(conn, start, end)


def referral_report(conn, start, end) -> Report:
    from . import crm
    return "Referrals", _cols([("name", "Customer", ""), ("referred", "Referred", "int"),
                               ("bought", "Of whom bought", "int")]), crm.referral_summary(conn)


def voucher_money_report(conn, start, end) -> Report:
    from . import crm
    return "Voucher money held (by holder)", _cols([
        ("holder", "Holder", ""), ("batch", "Batch", ""), ("vouchers", "Vouchers", "int"),
        ("outstanding", "Outstanding", "money"), ("first_expiry", "First expiry", "")]), crm.voucher_liability_detail(conn)


def sscl_report(conn, start, end) -> Report:
    from . import finance
    d = date.fromisoformat(start[:10])
    rows = []
    y, q = d.year, (d.month - 1) // 3 + 1
    while date(y, 3 * q - 2, 1).isoformat() < end[:10]:
        rows.append(finance.sscl_estimate(conn, y, q))
        q += 1
        if q == 5:
            y, q = y + 1, 1
    return "SSCL estimate (confirm with your accountant)", _cols([
        ("quarter", "Quarter", ""), ("turnover", "Turnover", "money"), ("liable_share_pct", "Liable %", "num"),
        ("liable_turnover", "Liable turnover", "money"), ("rate_pct", "Rate %", "num"),
        ("estimated_levy", "Estimated levy", "money")]), rows


def jobs_report(conn, start, end) -> Report:
    from . import reliability
    return "Background jobs", _cols([
        ("name", "Job", ""), ("last_start", "Last start", ""), ("last_end", "Last end", ""), ("last_ok", "OK", "int"),
        ("runs", "Runs", "int"), ("failures", "Failures", "int"), ("last_error", "Last error", "")]), reliability.task_status(conn)


def research_results_report(conn, start, end) -> Report:
    from .intelligence import research_monitor
    res = research_monitor.latest(conn) or research_monitor.run(conn, quick=True)
    rows = [{"objective": o["objective"], "status": o["status"], "result": o["summary"], "needed": o.get("needs", "")}
            for o in res["objectives"]]
    return f"Research results from live data ({res['computed_at'][:16]})", [
        ("objective", "Objective", ""), ("status", "Status", ""), ("result", "Result so far", ""),
        ("needed", "Still needed", "")], rows


def research_findings_report(conn, start, end) -> Report:
    from .intelligence import findings
    checks = findings.verify()
    rows = []
    for f in findings.FINDINGS:
        mine = [c for c in checks if c["finding"] == f["id"]]
        rows.append({"id": f["id"], "objective": f["objective"], "finding": f["finding"], "software": f["rule"],
                     "where": f["where"], "ok": "yes" if mine and all(c["ok"] for c in mine) else "check"})
    return f"Research findings built into the software ({findings.DATASET})", [
        ("id", "#", ""), ("objective", "Objective", ""), ("finding", "Finding", ""), ("software", "What the software does", ""),
        ("where", "Where", ""), ("ok", "Code matches", "")], rows


def clearance_plan_report(conn, start, end) -> Report:
    from .intelligence import findings
    return "Slow movers - clearance plan (research Objective 4)", [
        ("name", "Product", ""), ("on_hand", "On hand", "num"), ("velocity_ratio", "Sales vs usual", "num"),
        ("action", "Action", ""), ("partner", "Bundle partner", ""), ("bundle_price", "Bundle price", "money"),
        ("normal_price", "Normal price", "money"), ("why", "Why", "")], findings.clearance_plan(conn)


def shift_report(conn, start, end) -> Report:
    rows = [dict(r) for r in conn.execute(
        """SELECT substr(sh.started_at,1,16) AS started, substr(COALESCE(sh.ended_at,''),1,16) AS ended,
                  s.name AS cashier, sh.expected_cash, sh.counted_cash, sh.variance
           FROM cashier_shifts sh LEFT JOIN staff s ON s.id = sh.staff_id
           WHERE sh.started_at >= ? AND sh.started_at < ? ORDER BY sh.id DESC""", (start, end))]
    return "Cashier shifts", [("started", "Started", ""), ("ended", "Ended", ""), ("cashier", "Cashier", ""),
                              ("expected_cash", "Expected", "money"), ("counted_cash", "Counted", "money"),
                              ("variance", "Over / short", "money")], rows


def cash_movement_report(conn, start, end) -> Report:
    rows = [dict(r) for r in conn.execute(
        """SELECT substr(m.created_at,1,16) AS at, m.kind, m.amount, m.reason, s.name AS staff
           FROM cash_movements m LEFT JOIN staff s ON s.id = m.staff_id
           WHERE m.created_at >= ? AND m.created_at < ? ORDER BY m.id""", (start, end))]
    return "Cash in / out", [("at", "When", ""), ("kind", "In/Out", ""), ("amount", "Amount", "money"),
                             ("reason", "Reason", ""), ("staff", "By", "")], rows


def discount_report(conn, start, end) -> Report:
    """Bill discounts and price overrides - who gave what and why."""
    rows = [dict(r) for r in conn.execute(
        """SELECT substr(i.datetime,1,16) AS at, i.invoice_no, s.name AS staff, 'Bill discount' AS kind,
                  i.bill_discount AS amount, COALESCE(i.discount_reason,'') AS reason
           FROM invoices i LEFT JOIN staff s ON s.id = i.staff_id
           WHERE i.bill_discount > 0 AND i.datetime >= ? AND i.datetime < ?
           UNION ALL
           SELECT substr(i.datetime,1,16), i.invoice_no, s.name, 'Price change: ' || p.name_en,
                  ROUND((ii.list_price - ii.unit_price) * ii.qty, 2), COALESCE(ii.override_reason,'')
           FROM invoice_items ii JOIN invoices i ON i.id = ii.invoice_id JOIN products p ON p.id = ii.product_id
           LEFT JOIN staff s ON s.id = i.staff_id
           WHERE ii.list_price IS NOT NULL AND i.datetime >= ? AND i.datetime < ? ORDER BY 1""",
        (start, end, start, end))]
    return "Discounts and price changes", [("at", "When", ""), ("invoice_no", "Invoice", ""), ("staff", "By", ""),
                                           ("kind", "What", ""), ("amount", "LKR", "money"),
                                           ("reason", "Reason", "")], rows


def price_change_report(conn, start, end) -> Report:
    rows = [dict(r) for r in conn.execute(
        """SELECT substr(h.changed_at,1,16) AS at, p.code, p.name_en AS name, h.field, h.old_value, h.new_value,
                  COALESCE(h.reason,'') AS reason FROM price_history h JOIN products p ON p.id = h.product_id
           WHERE h.changed_at >= ? AND h.changed_at < ? ORDER BY h.id DESC""", (start, end))]
    return "Price changes", [("at", "When", ""), ("code", "Code", ""), ("name", "Item", ""), ("field", "Price", ""),
                             ("old_value", "Old", "money"), ("new_value", "New", "money"), ("reason", "Reason", "")], rows


def purchase_order_report(conn, start, end) -> Report:
    rows = [dict(r) for r in conn.execute(
        """SELECT po.po_no, s.name AS supplier, substr(po.created_at,1,10) AS date, po.status,
                  (SELECT COALESCE(SUM(qty_ordered*unit_cost),0) FROM purchase_order_items WHERE po_id=po.id) AS ordered,
                  (SELECT COALESCE(SUM(qty_received*unit_cost),0) FROM purchase_order_items WHERE po_id=po.id) AS received
           FROM purchase_orders po JOIN suppliers s ON s.id = po.supplier_id
           WHERE po.created_at >= ? AND po.created_at < ? ORDER BY po.id DESC""", (start, end))]
    return "Purchase orders", [("po_no", "PO", ""), ("supplier", "Supplier", ""), ("date", "Date", ""),
                               ("status", "Status", ""), ("ordered", "Ordered", "money"),
                               ("received", "Received", "money")], rows


def audit_report(conn, start, end) -> Report:
    rows = [dict(r) for r in conn.execute(
        """SELECT substr(at,1,16) AS at, actor_name, actor_role, action, COALESCE(details,'') AS details
           FROM audit_log WHERE at >= ? AND at < ? ORDER BY id DESC""", (start, end))]
    return "Activity log", [("at", "When", ""), ("actor_name", "Who", ""), ("actor_role", "Role", ""),
                            ("action", "Action", ""), ("details", "Details", "")], rows


def forecast_report(conn, start, end) -> Report:
    """The research forecasts already worked out by the dashboard's
    analytics refresh (published SARIMA/ARIMA method, unchanged)."""
    rows = []
    if _has(conn, "analytics_cache"):
        import json
        row = conn.execute("SELECT payload_json FROM analytics_cache WHERE kind='purchase_list'").fetchone()
        if row:
            try:
                for r in json.loads(row[0]) or []:
                    if isinstance(r, dict):
                        rows.append({k: r.get(k) for k in ("name", "on_hand", "forecast_7d", "suggested_order")
                                     if k in r} or r)
            except (ValueError, TypeError):
                rows = []
    cols = [(k, k.replace("_", " ").capitalize(), "num" if k != "name" else "") for k in (rows[0].keys() if rows else ["name"])]
    return "Demand forecast (research model)", cols, rows


# key: (label, function, permission)
CATALOG = {
    "sales_by_day": ("Sales by day", sales_by_day, "reports.view"),
    "sales_by_product": ("Sales by product", sales_by_product, "reports.view"),
    "tenders": ("Payments by type", tenders, "reports.view"),
    "pnl": ("Profit and loss", profit_and_loss, "dashboard.finance"),
    "discounts": ("Discounts and price changes", discount_report, "reports.view"),
    "shifts": ("Cashier shifts", shift_report, "reports.view"),
    "cash_moves": ("Cash in / out", cash_movement_report, "reports.view"),
    "loyalty": ("Loyalty points", loyalty_report, "reports.view"),
    "vouchers": ("Vouchers", voucher_report, "reports.view"),
    "promotions": ("Promotion results", promotion_report, "reports.view"),
    "turnover": ("Inventory turnover", turnover_report, "reports.view"),
    "ageing": ("Stock ageing", ageing_report, "reports.view"),
    "reorder": ("Reorder list", reorder_report, "reports.view"),
    "price_changes": ("Price changes", price_change_report, "reports.view"),
    "purchase_orders": ("Purchase orders", purchase_order_report, "reports.view"),
    "supplier_prices": ("Supplier price comparison", supplier_prices_report, "reports.view"),
    "segments": ("Customer segments", segments_report, "reports.view"),
    "personal_offers": ("Personal offers", personal_offers_report, "reports.view"),
    "unusual_sales": ("Unusual sales today", unusual_sales_report, "reports.view"),
    "forecast": ("Demand forecast", forecast_report, "reports.view"),
    "expired_stock": ("Expired stock - remove from shelf", expired_stock_report, "reports.view"),
    "shelf_check": ("Shelf check (older packs, two prices)", shelf_check_report, "reports.view"),
    "customer_ageing": ("Customers who owe (ageing)", customer_ageing_report, "dashboard.finance"),
    "supplier_ageing": ("What we owe suppliers (ageing)", supplier_ageing_report, "dashboard.finance"),
    "supplier_invoices": ("Supplier invoice check", supplier_invoice_report, "dashboard.finance"),
    "settlements": ("Card / bank / LankaQR settlements", settlement_report, "dashboard.finance"),
    "cash_alerts": ("Cash count differences", cash_alert_report, "dashboard.finance"),
    "sscl": ("SSCL estimate", sscl_report, "dashboard.finance"),
    "valuation": ("Stock valuation (FIFO and average cost)", valuation_report, "dashboard.finance"),
    "consignment": ("Consignment stock", consignment_report, "reports.view"),
    "orders": ("Open customer orders", orders_report, "reports.view"),
    "profitability": ("Product profitability ranking", profitability_report, "dashboard.finance"),
    "price_sensitivity": ("Price sensitivity", price_sensitivity_report, "reports.view"),
    "reorder_cash": ("Reorder next week - money needed", reorder_cash_report, "reports.view"),
    "customer_value": ("Customer lifetime value", customer_value_report, "reports.view"),
    "retention": ("Customer retention", retention_report, "reports.view"),
    "feedback": ("Customer feedback", feedback_report, "reports.view"),
    "referrals": ("Referrals", referral_report, "reports.view"),
    "voucher_money": ("Voucher money held", voucher_money_report, "dashboard.finance"),
    "jobs": ("Background jobs", jobs_report, "reports.view"),
    "research": ("Research results (all objectives, live data)", research_results_report, "reports.view"),
    "research_findings": ("Research findings built into the software", research_findings_report, "reports.view"),
    "clearance_plan": ("Slow movers - clearance plan", clearance_plan_report, "reports.view"),
    "waste": ("Waste and write-offs", waste_report, "reports.view"),
    "batch_outcomes": ("Batch outcomes (research)", batch_outcomes_report, "reports.view"),
    "stockouts": ("Out-of-stock days and lost sales", stockout_report, "reports.view"),
    "offer_tests": ("Offer tests (control groups)", offer_tests_report, "reports.view"),
    "promotion_uplift": ("Promotion uplift", promotion_uplift_report, "reports.view"),
    "audit": ("Activity log", audit_report, "audit.view"),
}


def run(conn, key: str, start: str, end: str) -> Report:
    if key not in CATALOG:
        raise ValueError("Unknown report.")
    return CATALOG[key][1](conn, start, end)


def default_range(days: int = 30) -> tuple[str, str]:
    today = date.today()
    return (today - timedelta(days=days - 1)).isoformat(), (today + timedelta(days=1)).isoformat()


def stamp() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")
