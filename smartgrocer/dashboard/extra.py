"""Owner dashboard 3.0 additions: alerts (the bell) and the data for the
Loyalty, Promotions and Purchasing pages. Read-only."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from . import kpis


def alerts(conn) -> list[dict]:
    """Things that need someone's attention, most urgent first. Each:
    {"level": "bad"|"warn", "text": ..., "link": "/page"}"""
    out = []

    def add(level, text, link):
        out.append({"level": level, "text": text, "link": link})

    try:
        low = kpis.low_stock(conn, 500)
        if low:
            add("warn", f"{len(low)} item(s) below reorder level", "/stock")
        from .. import waste   # 3.2: expired stock still on the shelf
        gone = waste.summary(conn)
        if gone["count"]:
            add("bad", f"{gone['count']} expired batch(es) still in stock (LKR {gone['value']:,.0f}) - remove from shelf",
                "/stock")
        try:   # 3.4: background jobs failing, cash shortages
            from .. import finance, reliability
            bad = reliability.failing_tasks(conn)
            if bad:
                add("bad", f"Background job failing: {', '.join(t['name'] for t in bad)}", "/")
            cash = [r for r in finance.cash_discrepancies(conn, days=7) if (r["variance"] or 0) < 0]
            if cash:
                add("warn", f"{len(cash)} cash count shortage(s) this week", "/")
        except Exception:  # noqa: BLE001
            pass
        from .. import shelf   # 3.3
        sh = shelf.summary(conn)
        if sh["count"]:
            add("warn", f"{sh['count']} item(s) need a shelf check (older packs / two prices)", "/stock")
        exp = kpis.expiring(conn, 7)
        if exp:
            add("bad", f"{len(exp)} batch(es) expire within 7 days", "/stock")
        row = conn.execute("SELECT variance, closed_at FROM cash_sessions WHERE closed_at IS NOT NULL "
                           "ORDER BY id DESC LIMIT 1").fetchone()
        if row and row["variance"] is not None and abs(row["variance"]) >= 100:
            add("bad", f"Last day closed LKR {row['variance']:,.2f} {'over' if row['variance'] > 0 else 'short'}",
                "/finance")
        if kpis._has_table(conn, "stock_adjustment_requests"):
            n = conn.execute("SELECT COUNT(*) FROM stock_adjustment_requests WHERE status='pending'").fetchone()[0]
            if n:
                add("warn", f"{n} stock adjustment(s) waiting for approval", "/purchasing")
        if kpis._has_table(conn, "purchase_orders"):
            n = conn.execute("SELECT COUNT(*) FROM purchase_orders WHERE status='draft'").fetchone()[0]
            if n:
                add("warn", f"{n} purchase order(s) waiting for approval", "/purchasing")
        over = conn.execute("SELECT COUNT(*) FROM customers WHERE credit_limit > 0 AND credit_balance >= credit_limit"
                            ).fetchone()[0]
        if over:
            add("warn", f"{over} customer(s) at or over their credit limit", "/accounts")
        if kpis._has_table(conn, "ramis_submissions"):
            n = conn.execute("SELECT COUNT(*) FROM ramis_submissions WHERE status IN ('failed','review')").fetchone()[0]
            if n:
                add("bad", f"{n} tax submission(s) need attention", "/finance")
        if kpis._has_table(conn, "login_events"):
            since = (datetime.now() - timedelta(days=1)).isoformat(timespec="seconds")
            n = conn.execute("SELECT COUNT(*) FROM login_events WHERE success=0 AND at>=?", (since,)).fetchone()[0]
            if n >= 5:
                add("warn", f"{n} wrong PIN attempts in the last 24 hours", "/staff")
        from ..intelligence import anomalies   # 3.1 unusual sales
        for f in anomalies.find(conn)[:6]:
            add(f["level"], f"{f['kind']}: {f['subject']} - {f['seen']} (normal {f['normal']})", "/reports")
    except Exception:  # an alert must never break a page
        pass
    out.sort(key=lambda a: 0 if a["level"] == "bad" else 1)
    return out


def loyalty_page(conn, start: str, end: str) -> dict:
    from .. import loyalty
    cfg = loyalty.settings(conn)
    tiers = {t["name"]: 0 for t in loyalty.tiers(conn)}
    for r in conn.execute("SELECT tier, COUNT(*) n FROM customers WHERE tier IS NOT NULL GROUP BY tier"):
        tiers[r["tier"]] = r["n"]
    pts = conn.execute(
        "SELECT COALESCE(SUM(points),0) FROM loyalty_ledger WHERE expires_at IS NULL OR expires_at > ?",
        (datetime.now().isoformat(timespec="seconds"),)).fetchone()[0]
    step = float(cfg["loyalty_points_per_redemption"] or 0)
    value = float(cfg["loyalty_redemption_value_lkr"] or 0)
    points_liability = round(max(pts, 0) / step * value, 2) if step else 0.0
    earned = conn.execute("SELECT COALESCE(SUM(points),0) FROM loyalty_ledger WHERE entry_type IN ('earn','bonus') "
                          "AND created_at >= ? AND created_at < ?", (start, end)).fetchone()[0]
    redeemed = -conn.execute("SELECT COALESCE(SUM(points),0) FROM loyalty_ledger WHERE entry_type='redeem' "
                             "AND created_at >= ? AND created_at < ?", (start, end)).fetchone()[0]
    top = [dict(r) for r in conn.execute(
        """SELECT c.name, COALESCE(c.tier,'') AS tier, COUNT(i.id) AS visits, COALESCE((SUM(i.net_total_cents)/100.0),0) AS spend
           FROM invoices i JOIN customers c ON c.id = i.customer_id
           WHERE i.voided=0 AND i.datetime >= ? AND i.datetime < ? AND c.name <> 'Walk-in'
           GROUP BY c.id ORDER BY spend DESC LIMIT 20""", (start, end))]
    member_sales = conn.execute(
        """SELECT COALESCE(SUM(CASE WHEN c.name IS NOT NULL AND c.name <> 'Walk-in' THEN i.net_total END),0),
                  COALESCE((SUM(i.net_total_cents)/100.0),0)
           FROM invoices i LEFT JOIN customers c ON c.id = i.customer_id
           WHERE i.voided=0 AND i.datetime >= ? AND i.datetime < ?""", (start, end)).fetchone()
    today = date.today()
    days = [(today + timedelta(days=k)).strftime("%m-%d") for k in range(7)]
    birthdays = [dict(r) for r in conn.execute("SELECT name, phone, birthday FROM customers WHERE birthday IS NOT NULL")
                 if (r["birthday"] or "")[-5:] in days]
    from ..intelligence import personal_offers, segments
    seg_summary = segments.segment_summary(conn)
    offers = personal_offers.live_offers(conn)
    return {"segments": seg_summary, "live_offers": len(offers),
            "enabled": bool(cfg["loyalty_enabled"]), "tiers": tiers, "points_out": int(max(pts, 0)),
            "points_liability": points_liability, "voucher_liability": loyalty.voucher_liability(conn),
            "earned": int(earned), "redeemed": int(redeemed), "top": top, "birthdays": birthdays,
            "member_share": round(100 * member_sales[0] / member_sales[1], 1) if member_sales[1] else 0.0}


def purchasing_page(conn) -> dict:
    from .. import catalog_ext, purchase_orders
    open_pos = [dict(r) for r in purchase_orders.list_pos(conn) if r["status"] in ("draft", "approved", "partial")]
    from ..intelligence import supplier_prices
    return {"savings": supplier_prices.savings_opportunities(conn)[:30],
            "open_pos": open_pos, "reorder": catalog_ext.reorder_suggestions(conn)[:50],
            "requests": [dict(r) for r in catalog_ext.pending_adjustments(conn)]}
