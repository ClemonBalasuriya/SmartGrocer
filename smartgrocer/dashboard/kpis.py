"""
Owner-dashboard figures. Every number on the dashboard comes from a
function here, and every function follows the definitions in
docs/KPI_DEFINITIONS.md. All functions only READ the database.

Dates: `start` / `end` are ISO dates; ranges are [start, end) - end is the
day AFTER the last day included.
"""

from __future__ import annotations

from datetime import date, timedelta

from .. import money as m


def _rows(conn, sql, params=()):
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def _one(conn, sql, params=()):
    row = conn.execute(sql, params).fetchone()
    return row[0] if row and row[0] is not None else 0


def _has_table(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


# ----------------------------------------------------------------- sales ---

def sales_summary(conn, start: str, end: str) -> dict:
    """Net sales, transactions, average basket, refunds, COGS, gross profit, margin."""
    gross_sales = _one(conn, "SELECT (SUM(net_total_cents)/100.0) FROM invoices WHERE voided=0 AND datetime>=? AND datetime<?",
                       (start, end))
    transactions = _one(conn, "SELECT COUNT(*) FROM invoices WHERE voided=0 AND datetime>=? AND datetime<?",
                        (start, end))
    refunds = _one(conn, "SELECT (SUM(refund_amount_cents)/100.0) FROM returns WHERE returned_at>=? AND returned_at<?", (start, end))
    cogs_sold = _one(
        conn,
        """SELECT SUM(ii.qty * COALESCE(b.cost_price, p.cost_price)) FROM invoice_items ii
           JOIN invoices i ON i.id=ii.invoice_id JOIN products p ON p.id=ii.product_id
           LEFT JOIN stock_batches b ON b.id=ii.batch_id
           WHERE i.voided=0 AND i.datetime>=? AND i.datetime<?""",
        (start, end),
    )
    cogs_returned = _one(
        conn,
        """SELECT SUM(r.qty * COALESCE(b.cost_price, p.cost_price)) FROM returns r
           JOIN products p ON p.id=r.product_id LEFT JOIN stock_batches b ON b.id=r.batch_id
           WHERE r.returned_at>=? AND r.returned_at<?""",
        (start, end),
    )
    net_sales = m.money(gross_sales - refunds)
    cogs = m.money(cogs_sold - cogs_returned)
    gross_profit = m.money(net_sales - cogs)
    return {
        "net_sales": net_sales, "transactions": int(transactions), "refunds": m.money(refunds),
        "avg_basket": m.money(gross_sales / transactions) if transactions else 0.0,
        "cogs": cogs, "gross_profit": gross_profit,
        "margin_pct": round(100 * gross_profit / net_sales, 1) if net_sales else 0.0,
    }


def daily_series(conn, start: str, end: str) -> list[dict]:
    """Per day: net sales (before refunds) and gross profit, every day present (0 if no sales)."""
    rows = {r["d"]: r for r in _rows(
        conn,
        """SELECT substr(i.datetime,1,10) d, (SUM(ii.line_total_cents)/100.0) sales,
                  SUM(ii.line_total - ii.qty * COALESCE(b.cost_price, p.cost_price)) profit
           FROM invoices i JOIN invoice_items ii ON ii.invoice_id=i.id JOIN products p ON p.id=ii.product_id
           LEFT JOIN stock_batches b ON b.id=ii.batch_id
           WHERE i.voided=0 AND i.datetime>=? AND i.datetime<? GROUP BY d""",
        (start, end),
    )}
    out, d = [], date.fromisoformat(start)
    last = date.fromisoformat(end)
    while d < last:
        r = rows.get(d.isoformat())
        out.append({"day": d.isoformat(), "sales": m.money(r["sales"]) if r else 0.0,
                    "profit": m.money(r["profit"]) if r else 0.0})
        d += timedelta(days=1)
    return out


def hourly_sales(conn, day: str) -> list[dict]:
    rows = {int(r["h"]): r["sales"] for r in _rows(
        conn,
        """SELECT substr(datetime,12,2) h, (SUM(net_total_cents)/100.0) sales FROM invoices
           WHERE voided=0 AND datetime>=? AND datetime<? GROUP BY h""",
        (day, (date.fromisoformat(day) + timedelta(days=1)).isoformat()),
    ) if r["h"]}
    return [{"hour": h, "sales": m.money(rows.get(h, 0))} for h in range(6, 23)]


def category_breakdown(conn, start: str, end: str) -> list[dict]:
    return _rows(
        conn,
        """SELECT p.category, ROUND((SUM(ii.line_total_cents)/100.0),2) sales,
                  ROUND(SUM(ii.line_total - ii.qty * COALESCE(b.cost_price, p.cost_price)),2) profit
           FROM invoices i JOIN invoice_items ii ON ii.invoice_id=i.id JOIN products p ON p.id=ii.product_id
           LEFT JOIN stock_batches b ON b.id=ii.batch_id
           WHERE i.voided=0 AND i.datetime>=? AND i.datetime<? GROUP BY p.category ORDER BY sales DESC""",
        (start, end),
    )


def payment_methods(conn, start: str, end: str) -> list[dict]:
    """What the shop actually took, by method (from invoice_payments; older
    sales without payment rows fall back to the invoice's payment type)."""
    paid = _rows(
        conn,
        """SELECT ip.method, ROUND((SUM(ip.amount_cents)/100.0),2) amount FROM invoice_payments ip
           JOIN invoices i ON i.id=ip.invoice_id WHERE i.voided=0 AND i.datetime>=? AND i.datetime<?
           GROUP BY ip.method""",
        (start, end),
    )
    legacy = _rows(
        conn,
        """SELECT payment_type method, ROUND((SUM(net_total_cents)/100.0),2) amount FROM invoices i
           WHERE voided=0 AND datetime>=? AND datetime<?
             AND NOT EXISTS (SELECT 1 FROM invoice_payments ip WHERE ip.invoice_id=i.id) GROUP BY payment_type""",
        (start, end),
    )
    totals: dict[str, float] = {}
    for r in paid + legacy:
        totals[r["method"]] = m.money(totals.get(r["method"], 0) + r["amount"])
    return [{"method": k, "amount": v} for k, v in sorted(totals.items(), key=lambda kv: -kv[1])]


def top_products(conn, start: str, end: str, limit: int = 15, by: str = "sales") -> list[dict]:
    order = {"sales": "sales", "profit": "profit", "qty": "qty"}[by]
    return _rows(
        conn,
        f"""SELECT p.id, p.code, p.name_en name, p.category, ROUND(SUM(ii.qty),3) qty, ROUND((SUM(ii.line_total_cents)/100.0),2) sales,
                   ROUND(SUM(ii.line_total - ii.qty * COALESCE(b.cost_price, p.cost_price)),2) profit
            FROM invoices i JOIN invoice_items ii ON ii.invoice_id=i.id JOIN products p ON p.id=ii.product_id
            LEFT JOIN stock_batches b ON b.id=ii.batch_id
            WHERE i.voided=0 AND i.datetime>=? AND i.datetime<? GROUP BY p.id ORDER BY {order} DESC LIMIT ?""",
        (start, end, limit),
    )


def pareto_share(conn, start: str, end: str) -> dict:
    """How few products make most of the profit (share of products giving 80% of gross profit)."""
    rows = [r["profit"] for r in top_products(conn, start, end, limit=100000, by="profit") if r["profit"] > 0]
    total = sum(rows)
    if not total:
        return {"products_for_80pct": 0, "products_with_profit": 0}
    running, n = 0.0, 0
    for p in rows:
        running += p
        n += 1
        if running >= 0.8 * total:
            break
    return {"products_for_80pct": n, "products_with_profit": len(rows)}


def cashier_performance(conn, start: str, end: str) -> list[dict]:
    return _rows(
        conn,
        """SELECT s.id, s.name, s.role,
                  (SELECT COUNT(*) FROM invoices i WHERE i.staff_id=s.id AND i.voided=0 AND i.datetime>=? AND i.datetime<?) sales_count,
                  (SELECT ROUND(COALESCE((SUM(net_total_cents)/100.0),0),2) FROM invoices i WHERE i.staff_id=s.id AND i.voided=0 AND i.datetime>=? AND i.datetime<?) sales,
                  (SELECT ROUND(COALESCE((SUM(discount_cents)/100.0),0),2) FROM invoices i WHERE i.staff_id=s.id AND i.voided=0 AND i.datetime>=? AND i.datetime<?) discounts,
                  (SELECT COUNT(*) FROM invoices i WHERE i.staff_id=s.id AND i.voided=1 AND i.datetime>=? AND i.datetime<?) voided,
                  (SELECT ROUND(COALESCE((SUM(variance_cents)/100.0),0),2) FROM cash_sessions c WHERE c.staff_id=s.id AND c.closed_at>=? AND c.closed_at<?) drawer_variance
           FROM staff s ORDER BY sales DESC""",
        (start, end) * 5,
    )


# ----------------------------------------------------------------- stock ---

def stock_value(conn) -> float:
    return m.money(_one(conn, "SELECT SUM(qty_remaining * cost_price) FROM stock_batches WHERE qty_remaining>0"))


def low_stock(conn, limit: int = 50) -> list[dict]:
    return _rows(
        conn,
        """SELECT p.id, p.code, p.name_en name, p.category, p.reorder_level, ROUND(COALESCE(SUM(b.qty_remaining),0),3) on_hand
           FROM products p LEFT JOIN stock_batches b ON b.product_id=p.id WHERE p.active=1
           GROUP BY p.id HAVING on_hand < p.reorder_level ORDER BY on_hand ASC LIMIT ?""",
        (limit,),
    )


def expiring(conn, within_days: int = 14, as_of: date | None = None) -> list[dict]:
    as_of = as_of or date.today()
    return _rows(
        conn,
        """SELECT p.name_en name, b.id batch_id, b.expiry_date, ROUND(b.qty_remaining,3) qty,
                  ROUND(b.qty_remaining*b.cost_price,2) value_at_cost,
                  CAST(julianday(b.expiry_date) - julianday(?) AS INTEGER) days_left
           FROM stock_batches b JOIN products p ON p.id=b.product_id
           WHERE b.qty_remaining>0 AND b.expiry_date IS NOT NULL AND b.expiry_date <= ? AND COALESCE(b.expiry_source,'') <> 'default'
           ORDER BY b.expiry_date""",
        (as_of.isoformat(), (as_of + timedelta(days=within_days)).isoformat()),
    )


def dead_stock(conn, days: int = 60, as_of: date | None = None) -> list[dict]:
    """In stock, but not sold in the last `days` days - money sitting on the shelf."""
    as_of = as_of or date.today()
    since = (as_of - timedelta(days=days)).isoformat()
    return _rows(
        conn,
        """SELECT p.id, p.name_en name, p.category, ROUND(SUM(b.qty_remaining),3) on_hand,
                  ROUND(SUM(b.qty_remaining*b.cost_price),2) value_at_cost,
                  (SELECT MAX(i.datetime) FROM invoice_items ii JOIN invoices i ON i.id=ii.invoice_id
                   WHERE ii.product_id=p.id AND i.voided=0) last_sold
           FROM products p JOIN stock_batches b ON b.product_id=p.id
           WHERE p.active=1 AND b.qty_remaining>0
           GROUP BY p.id
           HAVING last_sold IS NULL OR last_sold < ?
           ORDER BY value_at_cost DESC""",
        (since,),
    )


def days_of_cover(conn, product_id: int, window_days: int = 30, as_of: date | None = None) -> float | None:
    as_of = as_of or date.today()
    sold = _one(conn, """SELECT SUM(ii.qty) FROM invoice_items ii JOIN invoices i ON i.id=ii.invoice_id
                         WHERE ii.product_id=? AND i.voided=0 AND i.datetime>=?""",
                (product_id, (as_of - timedelta(days=window_days)).isoformat()))
    on_hand = _one(conn, "SELECT SUM(qty_remaining) FROM stock_batches WHERE product_id=?", (product_id,))
    per_day = sold / window_days
    return round(on_hand / per_day, 1) if per_day > 0 else None


def waste_summary(conn, start: str, end: str) -> dict:
    lost = _one(conn, "SELECT (SUM(value_lost_cents)/100.0) FROM waste_events WHERE waste_date>=? AND waste_date<?", (start, end))
    cogs = sales_summary(conn, start, end)["cogs"]
    return {"waste_value": m.money(lost), "waste_rate_pct": round(100 * lost / cogs, 2) if cogs else 0.0}


def stock_take_variance(conn, limit: int = 10) -> list[dict]:
    return _rows(
        conn,
        """SELECT t.id, t.category, t.finished_at, t.applied, ROUND((SUM(l.value_variance_cents)/100.0),2) variance_value
           FROM stock_takes t JOIN stock_take_lines l ON l.stock_take_id=t.id
           WHERE t.finished_at IS NOT NULL GROUP BY t.id ORDER BY t.finished_at DESC LIMIT ?""",
        (limit,),
    )


# -------------------------------------------------------------- accounts ---

def credit_ageing(conn, as_of: date | None = None) -> list[dict]:
    """Each customer with a balance, split by the age of their oldest credit sale
    still within the balance (approximation: oldest credit sale since the last
    day their balance was zero is not tracked, so the oldest credit sale is used)."""
    as_of = as_of or date.today()
    rows = _rows(
        conn,
        """SELECT c.id, c.name, c.phone, ROUND(c.credit_balance,2) balance, c.credit_limit,
                  (SELECT MIN(i.datetime) FROM invoices i WHERE i.customer_id=c.id AND i.voided=0
                     AND i.payment_type IN ('credit','mixed')) oldest_credit,
                  (SELECT MAX(s.settled_at) FROM credit_settlements s WHERE s.customer_id=c.id) last_payment
           FROM customers c WHERE c.credit_balance > 0.005 ORDER BY c.credit_balance DESC""",
    )
    for r in rows:
        age = (as_of - date.fromisoformat(r["oldest_credit"][:10])).days if r["oldest_credit"] else 0
        r["age_days"] = age
        r["bucket"] = "0-30 days" if age <= 30 else ("31-60 days" if age <= 60 else "Over 60 days")
        r["over_limit"] = r["balance"] > (r["credit_limit"] or 0) + 0.005
    return rows


def supplier_payables(conn) -> list[dict]:
    return _rows(conn, """SELECT id, name, phone, ROUND(payable_balance,2) owed FROM suppliers
                          WHERE payable_balance > 0.005 ORDER BY payable_balance DESC""")


def pending_cheques(conn) -> list[dict]:
    return _rows(conn, """SELECT p.id, s.name supplier, p.cheque_number, p.cheque_date, ROUND(p.amount,2) amount
                          FROM supplier_payments p JOIN suppliers s ON s.id=p.supplier_id
                          WHERE p.method='cheque' AND p.status='pending' ORDER BY p.cheque_date""")


# --------------------------------------------------------------- finance ---

def profit_and_loss(conn, start: str, end: str) -> dict:
    s = sales_summary(conn, start, end)
    exp_total, exp_rows = 0.0, []
    if _has_table(conn, "expenses"):
        exp_rows = _rows(conn, """SELECT c.name category, ROUND((SUM(e.amount_cents)/100.0),2) amount FROM expenses e
                                  JOIN expense_categories c ON c.id=e.category_id
                                  WHERE e.voided=0 AND e.expense_date>=? AND e.expense_date<?
                                  GROUP BY c.name ORDER BY amount DESC""", (start, end))
        exp_total = m.total(r["amount"] for r in exp_rows)
    waste = waste_summary(conn, start, end)["waste_value"]
    return {**s, "expenses": exp_total, "expense_lines": exp_rows, "waste": waste,
            "net_operating_result": m.money(s["gross_profit"] - exp_total - waste)}


def monthly_pnl(conn, months: int = 6, as_of: date | None = None) -> list[dict]:
    as_of = as_of or date.today()
    first = as_of.replace(day=1)
    out = []
    for i in range(months - 1, -1, -1):
        y, mo = first.year, first.month - i
        while mo <= 0:
            mo += 12
            y -= 1
        start = date(y, mo, 1)
        end = date(y + (mo == 12), mo % 12 + 1, 1)
        p = profit_and_loss(conn, start.isoformat(), end.isoformat())
        out.append({"month": start.strftime("%b %Y"), "net_sales": p["net_sales"], "gross_profit": p["gross_profit"],
                    "expenses": p["expenses"], "waste": p["waste"], "net": p["net_operating_result"]})
    return out


def cash_sessions(conn, limit: int = 14) -> list[dict]:
    return _rows(conn, """SELECT c.id, s.name staff, c.opened_at, c.closed_at, c.opening_float,
                                 c.expected_cash, c.counted_cash, c.variance
                          FROM cash_sessions c LEFT JOIN staff s ON s.id=c.staff_id
                          ORDER BY c.opened_at DESC LIMIT ?""", (limit,))


# ---------------------------------------------------------------- system ---

def activity(conn, limit: int = 30) -> list[dict]:
    return _rows(conn, "SELECT at, actor_name, actor_role, action, target_name, details FROM audit_log ORDER BY id DESC LIMIT ?",
                 (limit,))


def ledger_check(conn) -> int:
    """Number of stock batches whose ledger doesn't explain their quantity (0 = all good)."""
    if not _has_table(conn, "stock_movements"):
        return -1
    from .. import ledger
    return len(ledger.reconcile(conn))
