"""Supplier price comparison (3.1): what each supplier charged for each
product, who is cheapest, and how far the others are from that. Built from
the stock batches every delivery creates (each keeps its supplier and cost).
Read-only."""

from __future__ import annotations

from datetime import date, timedelta


def comparison(conn, days: int = 365, product_id: int | None = None) -> list[dict]:
    """One row per (product, supplier): last cost, average cost, times
    bought, last date, cheapest flag and % above the cheapest last cost."""
    since = (date.today() - timedelta(days=days)).isoformat()
    sql = """SELECT b.product_id, p.code, p.name_en, b.supplier_id, s.name AS supplier,
                    COUNT(*) n, ROUND(AVG(b.cost_price), 2) avg_cost, MAX(b.received_date) last_date, MAX(b.id) last_id,
                    (SELECT b2.cost_price FROM stock_batches b2 WHERE b2.product_id=b.product_id
                       AND b2.supplier_id=b.supplier_id ORDER BY b2.received_date DESC, b2.id DESC LIMIT 1) last_cost
             FROM stock_batches b JOIN products p ON p.id = b.product_id JOIN suppliers s ON s.id = b.supplier_id
             WHERE b.supplier_id IS NOT NULL AND b.cost_price > 0 AND b.received_date >= ?"""
    params: list = [since]
    if product_id is not None:
        sql += " AND b.product_id=?"
        params.append(product_id)
    rows = [dict(r) for r in conn.execute(sql + " GROUP BY b.product_id, b.supplier_id ORDER BY p.name_en, last_cost",
                                          params)]
    best: dict = {}
    for r in rows:
        if r["product_id"] not in best or r["last_cost"] < best[r["product_id"]]:
            best[r["product_id"]] = r["last_cost"]
    counts: dict = {}
    for r in rows:
        counts[r["product_id"]] = counts.get(r["product_id"], 0) + 1
    for r in rows:
        b = best[r["product_id"]]
        r["cheapest"] = "yes" if r["last_cost"] == b else ""
        r["above_cheapest_pct"] = round((r["last_cost"] / b - 1) * 100, 1) if b else 0.0
        r["suppliers_for_item"] = counts[r["product_id"]]
    return rows


def cheapest_supplier(conn, product_id: int, days: int = 365) -> dict | None:
    rows = [r for r in comparison(conn, days, product_id) if r["cheapest"]]
    return rows[0] if rows else None


def savings_opportunities(conn, days: int = 365) -> list[dict]:
    """Items bought from 2+ suppliers where the last purchase was NOT from
    the cheapest - what it would save per unit."""
    rows = comparison(conn, days)
    by_item: dict = {}
    for r in rows:
        by_item.setdefault(r["product_id"], []).append(r)
    out = []
    for pid, rs in by_item.items():
        if len(rs) < 2:
            continue
        latest = max(rs, key=lambda r: (r["last_date"] or "", r["last_id"]))
        cheap = min(rs, key=lambda r: r["last_cost"])
        if latest["supplier_id"] != cheap["supplier_id"] and latest["last_cost"] > cheap["last_cost"]:
            out.append({"product_id": pid, "name": latest["name_en"], "bought_from": latest["supplier"],
                        "paid": latest["last_cost"], "cheapest": cheap["supplier"], "cheapest_cost": cheap["last_cost"],
                        "saving_per_unit": round(latest["last_cost"] - cheap["last_cost"], 2)})
    return sorted(out, key=lambda r: -r["saving_per_unit"])
