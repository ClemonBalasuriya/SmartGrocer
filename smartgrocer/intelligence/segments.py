"""Customer segmentation (3.1): which customers are new, regular, high-value,
at risk of leaving, or inactive - from how recently, how often and how
much each one buys (the classic RFM idea, kept simple enough to explain
to shop staff). Read-only.

Rules, applied in this order (thresholds in SEGMENT_RULES, editable):
  No purchases  - never bought on their account
  Inactive      - nothing for more than 90 days
  At risk       - used to come regularly (4+ visits in the year) but
                  nothing for 45-90 days
  New           - first purchase within the last 30 days
  High value    - top 20 % of active customers by 12-month spend, and
                  at least 6 visits in the year
  Regular       - at least 6 visits in the year
  Occasional    - everyone else who is still active
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

SEGMENTS = ("High value", "Regular", "New", "Occasional", "At risk", "Inactive", "No purchases")
SEGMENT_HELP = {
    "High value": "Your best customers - look after them",
    "Regular": "Come often - keep them coming",
    "New": "First visit in the last month - make them regulars",
    "Occasional": "Come now and then",
    "At risk": "Used to come often, gone quiet - win them back",
    "Inactive": "Nothing for over 90 days",
    "No purchases": "Registered but never bought on their account",
}
SEGMENT_RULES = {"inactive_days": 90, "at_risk_days": 45, "at_risk_min_visits": 4, "new_days": 30,
                 "regular_visits": 6, "high_value_top_share": 0.20}


def customer_stats(conn, as_of: str | None = None) -> list[dict]:
    """One row per named customer: recency (days), visits and spend in the
    last 365 days, lifetime spend, first and last visit."""
    today = date.fromisoformat((as_of or date.today().isoformat())[:10])
    start = (today - timedelta(days=365)).isoformat()
    end = (today + timedelta(days=1)).isoformat()
    rows = conn.execute(
        """SELECT c.id, c.name, c.phone, COALESCE(c.tier,'') AS tier,
                  MIN(i.datetime) AS first_visit, MAX(i.datetime) AS last_visit,
                  COUNT(CASE WHEN i.datetime >= ? AND i.datetime < ? THEN 1 END) AS visits_12m,
                  COALESCE(SUM(CASE WHEN i.datetime >= ? AND i.datetime < ? THEN i.net_total END),0) AS spend_12m,
                  COALESCE(SUM(i.net_total),0) AS lifetime
           FROM customers c LEFT JOIN invoices i ON i.customer_id = c.id AND i.voided = 0 AND i.datetime < ?
           WHERE c.name <> 'Walk-in'
           GROUP BY c.id""", (start, end, start, end, end)).fetchall()
    out = []
    for r in rows:
        last = r["last_visit"]
        recency = (today - date.fromisoformat(last[:10])).days if last else None
        out.append({"customer_id": r["id"], "name": r["name"], "phone": r["phone"], "tier": r["tier"],
                    "first_visit": (r["first_visit"] or "")[:10], "last_visit": (last or "")[:10],
                    "recency_days": recency, "visits_12m": r["visits_12m"],
                    "spend_12m": round(r["spend_12m"], 2), "lifetime": round(r["lifetime"], 2),
                    "avg_basket": round(r["spend_12m"] / r["visits_12m"], 2) if r["visits_12m"] else 0.0})
    return out


def segment_customers(conn, as_of: str | None = None, rules: dict | None = None) -> list[dict]:
    """customer_stats rows with a "segment" and a "why" (plain words)."""
    R = {**SEGMENT_RULES, **(rules or {})}
    today = date.fromisoformat((as_of or date.today().isoformat())[:10])
    stats = customer_stats(conn, as_of)
    active_spend = sorted((s["spend_12m"] for s in stats
                           if s["recency_days"] is not None and s["recency_days"] <= R["inactive_days"]
                           and s["spend_12m"] > 0), reverse=True)
    cut_n = max(1, int(round(len(active_spend) * R["high_value_top_share"]))) if active_spend else 0
    hv_threshold = active_spend[cut_n - 1] if cut_n else float("inf")
    for s in stats:
        rec, visits = s["recency_days"], s["visits_12m"]
        first_age = (today - date.fromisoformat(s["first_visit"])).days if s["first_visit"] else None
        if rec is None:
            seg, why = "No purchases", "no sales on their account yet"
        elif rec > R["inactive_days"]:
            seg, why = "Inactive", f"last visit {rec} days ago"
        elif rec > R["at_risk_days"] and visits >= R["at_risk_min_visits"]:
            seg, why = "At risk", f"{visits} visits this year but none for {rec} days"
        elif first_age is not None and first_age <= R["new_days"]:
            seg, why = "New", f"first visit {first_age} days ago"
        elif s["spend_12m"] >= hv_threshold and visits >= R["regular_visits"]:
            seg, why = "High value", f"top {int(R['high_value_top_share'] * 100)}% by spend, {visits} visits"
        elif visits >= R["regular_visits"]:
            seg, why = "Regular", f"{visits} visits this year"
        else:
            seg, why = "Occasional", f"{visits} visit(s) this year"
        s["segment"], s["why"] = seg, why
    order = {k: i for i, k in enumerate(SEGMENTS)}
    return sorted(stats, key=lambda s: (order[s["segment"]], -s["spend_12m"]))


def segment_summary(conn, as_of: str | None = None) -> list[dict]:
    rows = segment_customers(conn, as_of)
    out = []
    for seg in SEGMENTS:
        members = [r for r in rows if r["segment"] == seg]
        out.append({"segment": seg, "customers": len(members),
                    "spend_12m": round(sum(r["spend_12m"] for r in members), 2), "help": SEGMENT_HELP[seg]})
    return out


def segment_of(conn, customer_id: int, as_of: str | None = None) -> str | None:
    for r in segment_customers(conn, as_of):
        if r["customer_id"] == customer_id:
            return r["segment"]
    return None


def favourite_products(conn, customer_id: int, days: int = 180, limit: int = 3) -> list[dict]:
    since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
    return [dict(r) for r in conn.execute(
        """SELECT ii.product_id, p.name_en AS name, p.category, SUM(ii.qty) AS qty, COUNT(DISTINCT i.id) AS visits
           FROM invoice_items ii JOIN invoices i ON i.id = ii.invoice_id JOIN products p ON p.id = ii.product_id
           WHERE i.customer_id=? AND i.voided=0 AND i.datetime >= ? AND p.active=1
           GROUP BY ii.product_id ORDER BY visits DESC, qty DESC LIMIT ?""", (customer_id, since, limit))]
