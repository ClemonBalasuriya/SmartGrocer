"""More decision support (3.4) - intelligence layer.

- substitutes(): when an item is out of stock, similar items to offer -
  same category, similar price, in stock, and NOT usually bought together
  with it (things bought together are complements, not substitutes).
- price_sensitivity(): from the shop's own price changes (price_history),
  how much daily sales changed after each change - an arc elasticity.
  Only products whose price actually changed can be measured.
- profitability(): products ranked by gross profit over a period, with
  margin and share of total profit.
- reorder_cash_plan(): what to reorder for the next N days (research
  forecasts via forecasting.generate_purchase_list) and the money needed,
  by supplier (cheapest recent supplier).
- customer_value(): customer lifetime value so far, average basket, visits
  per month, and a simple 12-month projection.
- retention(): of customers who first bought in a month, how many came
  back in later months (cohorts).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta

from .. import money as m


def _on_hand(conn, pid) -> float:
    return float(conn.execute("SELECT COALESCE(SUM(qty_remaining),0) FROM stock_batches WHERE product_id=? "
                              "AND qty_remaining>0", (pid,)).fetchone()[0])


def substitutes(conn, product_id: int, limit: int = 3, price_band: float = 0.30) -> list[dict]:
    p = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
    if p is None:
        return []
    price = float(p["cash_price"] or 0)
    together = defaultdict(int)
    for r in conn.execute(
            """SELECT b.product_id, COUNT(*) n FROM invoice_items a JOIN invoice_items b
                 ON a.invoice_id=b.invoice_id AND b.product_id<>a.product_id
               WHERE a.product_id=? GROUP BY b.product_id""", (product_id,)):
        together[r["product_id"]] = r["n"]
    sold = {r[0]: r[1] for r in conn.execute(
        "SELECT ii.product_id, SUM(ii.qty) FROM invoice_items ii JOIN invoices i ON i.id=ii.invoice_id "
        "WHERE i.voided=0 AND date(i.datetime) >= date('now','-90 days') GROUP BY ii.product_id")}
    own_baskets = conn.execute("SELECT COUNT(DISTINCT invoice_id) FROM invoice_items WHERE product_id=?",
                               (product_id,)).fetchone()[0] or 1
    out = []
    for c in conn.execute("SELECT * FROM products WHERE active=1 AND id<>? AND category=?", (product_id, p["category"])):
        cp = float(c["cash_price"] or 0)
        if price and abs(cp - price) / price > price_band:
            continue
        stock = _on_hand(conn, c["id"])
        if stock <= 0:
            continue
        co_rate = together.get(c["id"], 0) / own_baskets
        if co_rate > 0.2:      # usually bought WITH it -> a complement, not a swap
            continue
        same_brand = p["brand_id"] is not None and p["brand_id"] == c["brand_id"]
        score = (1 - (abs(cp - price) / price if price else 0)) + 0.3 * same_brand + 0.0001 * sold.get(c["id"], 0)
        out.append({"product_id": c["id"], "name": c["name_en"], "price": cp, "in_stock": stock,
                    "price_diff": m.money(cp - price), "score": round(score, 4)})
    out.sort(key=lambda r: -r["score"])
    return out[:limit]


def _daily_units(conn, pid, start, end) -> float:
    days = max(1, (date.fromisoformat(end) - date.fromisoformat(start)).days)
    q = conn.execute("""SELECT COALESCE(SUM(ii.qty),0) FROM invoice_items ii JOIN invoices i ON i.id=ii.invoice_id
                        WHERE ii.product_id=? AND i.voided=0 AND date(i.datetime) >= ? AND date(i.datetime) < ?""",
                     (pid, start, end)).fetchone()[0]
    return float(q or 0) / days


def price_sensitivity(conn, window_days: int = 28, min_units: float = 0.2) -> list[dict]:
    """One row per cash-price change with enough sales either side.
    elasticity = %change in daily units / %change in price (arc / midpoint).
    Around -1 or lower: customers react strongly; near 0: they don't."""
    cols = {c[1] for c in conn.execute("PRAGMA table_info(price_history)")}
    if not cols:
        return []
    field_col = "field" if "field" in cols else None
    time_col = "changed_at" if "changed_at" in cols else ("at" if "at" in cols else None)
    if time_col is None or "old_value" not in cols:
        return []
    sql = f"SELECT ph.product_id, ph.old_value, ph.new_value, ph.{time_col} t, p.name_en FROM price_history ph " \
          "JOIN products p ON p.id=ph.product_id"
    if field_col:
        sql += " WHERE ph.field='cash_price'"
    out = []
    today = date.today()
    for r in conn.execute(sql + f" ORDER BY ph.{time_col}"):
        try:
            old, new = float(r["old_value"]), float(r["new_value"])
            day = date.fromisoformat(str(r["t"])[:10])
        except (TypeError, ValueError):
            continue
        if old <= 0 or new <= 0 or abs(new - old) < 0.005:
            continue
        after_end = min(day + timedelta(days=window_days), today)
        if (after_end - day).days < 7:
            continue          # too soon to tell
        before = _daily_units(conn, r["product_id"], (day - timedelta(days=window_days)).isoformat(), day.isoformat())
        after = _daily_units(conn, r["product_id"], day.isoformat(), after_end.isoformat())
        if before + after < min_units:
            continue
        dq = (after - before) / ((after + before) / 2)
        dp = (new - old) / ((new + old) / 2)
        e = dq / dp
        out.append({"product_id": r["product_id"], "name": r["name_en"], "date": day.isoformat(), "old_price": old,
                    "new_price": new, "daily_units_before": round(before, 2), "daily_units_after": round(after, 2),
                    "elasticity": round(e, 2),
                    "reading": "customers react strongly" if e <= -1 else
                               ("some reaction" if e < -0.3 else "little reaction to price")})
    return out


def profitability(conn, start: str, end: str) -> list[dict]:
    rows = conn.execute(
        """SELECT ii.product_id, p.name_en, p.category, SUM(ii.qty) units, (SUM(ii.line_total_cents)/100.0) sales,
                  SUM(ii.qty * COALESCE(b.cost_price, p.cost_price)) cost
           FROM invoice_items ii JOIN invoices i ON i.id=ii.invoice_id JOIN products p ON p.id=ii.product_id
           LEFT JOIN stock_batches b ON b.id=ii.batch_id
           WHERE i.voided=0 AND i.datetime >= ? AND i.datetime < ? GROUP BY ii.product_id""", (start, end)).fetchall()
    total = sum(float(r["sales"] or 0) - float(r["cost"] or 0) for r in rows) or 1.0
    out = []
    for r in rows:
        profit = float(r["sales"] or 0) - float(r["cost"] or 0)
        out.append({"product_id": r["product_id"], "name": r["name_en"], "category": r["category"],
                    "units": m.qty(r["units"]), "sales": m.money(r["sales"]), "gross_profit": m.money(profit),
                    "margin_pct": round(profit / float(r["sales"]) * 100, 1) if r["sales"] else None,
                    "share_of_profit_pct": round(profit / total * 100, 1)})
    out.sort(key=lambda r: -r["gross_profit"])
    for i, r in enumerate(out, 1):
        r["rank"] = i
    return out


def reorder_cash_plan(conn, days: int = 7, purchase_list: list[dict] | None = None) -> dict:
    """What to buy for the next `days` and the money needed. Pass
    purchase_list to reuse an already computed forecast."""
    if purchase_list is None:
        from .. import forecasting
        purchase_list = forecasting.generate_purchase_list(conn, horizon_days=days)
    lines, by_supplier = [], defaultdict(float)
    for it in purchase_list:
        qty = float(it.get("suggested_reorder_qty") or it.get("suggested_order_qty") or 0)
        if qty <= 0:
            continue
        pid = it.get("product_id")
        last = conn.execute(
            """SELECT b.cost_price, s.name FROM stock_batches b LEFT JOIN suppliers s ON s.id=b.supplier_id
               WHERE b.product_id=? ORDER BY b.cost_price ASC, b.received_date DESC LIMIT 1""", (pid,)).fetchone()
        cost = float(last["cost_price"]) if last else float(conn.execute(
            "SELECT cost_price FROM products WHERE id=?", (pid,)).fetchone()[0] or 0)
        supplier = (last["name"] if last and last["name"] else "Any supplier")
        value = m.mul(qty, cost)
        by_supplier[supplier] = m.money(by_supplier[supplier] + value)
        lines.append({"product_id": pid, "name": it.get("name") or it.get("name_en"), "qty": qty,
                      "unit_cost": m.money(cost), "value": value, "supplier": supplier})
    lines.sort(key=lambda r: -r["value"])
    return {"days": days, "lines": lines, "by_supplier": dict(sorted(by_supplier.items(), key=lambda kv: -kv[1])),
            "total": m.total(r["value"] for r in lines)}


def customer_value(conn, as_of: str | None = None) -> list[dict]:
    today = date.fromisoformat((as_of or date.today().isoformat())[:10])
    out = []
    for r in conn.execute(
            """SELECT c.id, c.name, MIN(i.datetime) first, MAX(i.datetime) last, COUNT(i.id) visits,
                      (SUM(i.net_total_cents)/100.0) spend
               FROM customers c JOIN invoices i ON i.customer_id=c.id AND i.voided=0
               GROUP BY c.id"""):
        first = date.fromisoformat(r["first"][:10])
        months = max(1.0, (today - first).days / 30.4)
        spend = float(r["spend"] or 0)
        idle = (today - date.fromisoformat(r["last"][:10])).days
        active_factor = 1.0 if idle <= 60 else (0.5 if idle <= 120 else 0.1)
        out.append({"customer_id": r["id"], "customer": r["name"], "first_purchase": r["first"][:10],
                    "last_purchase": r["last"][:10], "visits": r["visits"], "lifetime_spend": m.money(spend),
                    "avg_basket": m.money(spend / r["visits"]), "visits_per_month": round(r["visits"] / months, 2),
                    "next_12m_estimate": m.money(spend / months * 12 * active_factor)})
    out.sort(key=lambda r: -r["lifetime_spend"])
    return out


def retention(conn, months: int = 6) -> list[dict]:
    """Cohorts by first-purchase month: % of them who bought again 1, 2, 3...
    months later."""
    first = {}
    active = defaultdict(set)
    for r in conn.execute("SELECT customer_id, substr(datetime,1,7) ym FROM invoices WHERE voided=0 AND customer_id IS NOT NULL "
                          "ORDER BY datetime"):
        first.setdefault(r["customer_id"], r["ym"])
        active[r["customer_id"]].add(r["ym"])

    def add(ym, k):
        y, mo = int(ym[:4]), int(ym[5:7]) + k
        y += (mo - 1) // 12
        mo = (mo - 1) % 12 + 1
        return f"{y:04d}-{mo:02d}"
    cohorts = defaultdict(list)
    for cid, ym in first.items():
        cohorts[ym].append(cid)
    now = datetime.now().strftime("%Y-%m")
    out = []
    for ym in sorted(cohorts)[-12:]:
        ids = cohorts[ym]
        row = {"cohort": ym, "customers": len(ids)}
        for k in range(1, months + 1):
            target = add(ym, k)
            if target > now:
                row[f"m{k}"] = None
            else:
                row[f"m{k}"] = round(100 * sum(1 for c in ids if target in active[c]) / len(ids), 1)
        out.append(row)
    return out
