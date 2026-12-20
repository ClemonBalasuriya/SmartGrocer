"""Unusual-sales alerts (3.1). Read-only; feeds the dashboard's alert bell
and the "Unusual sales" report.

Checks (thresholds in RULES, editable):
- Product spike: an item has sold far more today than on a normal day in
  the last 28 days (at least 3 standard deviations above its daily
  average, and at least 5 units) - a price mistake, a bulk buyer, or a
  shelf about to run empty.
- Product went quiet: an item that normally sells every day (sold on 20+
  of the last 28 days, 5+ units a day on average) sold nothing yesterday -
  out of stock, mis-shelved or a scanning problem.
- Shop day drop / jump: yesterday's sales were 40 % below or 60 % above
  the average of the same weekday over the previous 4 weeks.
- Cashier pattern: one cashier with 3+ voids, or discounts over 10 % of
  their sales, today.
Each finding says what was seen, what is normal, and how unusual it is.
"""

from __future__ import annotations

import statistics
from datetime import date, timedelta

RULES = {"spike_sd": 3.0, "spike_min_units": 5, "quiet_min_days": 20, "quiet_min_avg": 5.0,
         "day_drop": 0.40, "day_jump": 0.60, "void_count": 3, "discount_share": 0.10, "history_days": 28}


def _daily_qty(conn, start: str, end: str) -> dict:
    """{product_id: {day: qty}} for non-voided sales between start (incl) and end (excl)."""
    out: dict = {}
    for r in conn.execute(
            """SELECT ii.product_id, substr(i.datetime,1,10) d, SUM(ii.qty) q FROM invoice_items ii
               JOIN invoices i ON i.id = ii.invoice_id WHERE i.voided=0 AND i.datetime >= ? AND i.datetime < ?
               GROUP BY ii.product_id, d""", (start, end)):
        out.setdefault(r[0], {})[r[1]] = float(r[2] or 0)
    return out


def find(conn, today: str | None = None, rules: dict | None = None) -> list[dict]:
    R = {**RULES, **(rules or {})}
    d0 = date.fromisoformat((today or date.today().isoformat())[:10])
    yesterday = d0 - timedelta(days=1)
    hist_start = d0 - timedelta(days=R["history_days"])
    hist = _daily_qty(conn, hist_start.isoformat(), d0.isoformat())
    now = _daily_qty(conn, d0.isoformat(), (d0 + timedelta(days=1)).isoformat())
    names = {r[0]: r[1] for r in conn.execute("SELECT id, name_en FROM products")}
    days = [(hist_start + timedelta(days=k)).isoformat() for k in range(R["history_days"])]
    found = []
    for pid, today_q in ((p, sum(v.values())) for p, v in now.items()):
        series = [hist.get(pid, {}).get(d, 0.0) for d in days]
        mean = statistics.fmean(series)
        sd = statistics.pstdev(series)
        if today_q >= R["spike_min_units"] and today_q > mean + R["spike_sd"] * max(sd, 1.0):
            found.append({"level": "warn", "kind": "Product spike", "subject": names.get(pid, pid),
                          "seen": f"{today_q:g} sold today", "normal": f"about {mean:.1f} a day",
                          "detail": f"{(today_q - mean) / max(sd, 1.0):.1f} standard deviations above normal"})
    yd = yesterday.isoformat()
    for pid, by_day in hist.items():
        series = [by_day.get(d, 0.0) for d in days if d != yd]
        sold_days = sum(1 for q in series if q > 0)
        avg = statistics.fmean(series) if series else 0
        if sold_days >= R["quiet_min_days"] and avg >= R["quiet_min_avg"] and by_day.get(yd, 0) == 0:
            found.append({"level": "warn", "kind": "Product went quiet", "subject": names.get(pid, pid),
                          "seen": "none sold yesterday", "normal": f"about {avg:.1f} a day, sold on {sold_days} of "
                          f"{len(series)} days", "detail": "check stock on the shelf and the barcode"})
    same_days = [(yesterday - timedelta(weeks=k)).isoformat() for k in range(1, 5)]
    totals = {r[0]: r[1] for r in conn.execute(
        "SELECT substr(datetime,1,10) d, SUM(net_total) FROM invoices WHERE voided=0 AND substr(datetime,1,10) IN "
        f"({','.join('?' * 5)}) GROUP BY d", (yd, *same_days))}
    base = [totals.get(d, 0.0) for d in same_days]
    if sum(1 for b in base if b > 0) >= 3:
        avg = statistics.fmean(base)
        y = totals.get(yd, 0.0)
        if avg > 0 and y < avg * (1 - R["day_drop"]):
            found.append({"level": "bad", "kind": "Sales drop", "subject": f"Shop, {yesterday:%A %d %b}",
                          "seen": f"LKR {y:,.0f}", "normal": f"LKR {avg:,.0f} on recent {yesterday:%A}s",
                          "detail": f"{(1 - y / avg) * 100:.0f}% lower"})
        elif avg > 0 and y > avg * (1 + R["day_jump"]):
            found.append({"level": "warn", "kind": "Sales jump", "subject": f"Shop, {yesterday:%A %d %b}",
                          "seen": f"LKR {y:,.0f}", "normal": f"LKR {avg:,.0f} on recent {yesterday:%A}s",
                          "detail": f"{(y / avg - 1) * 100:.0f}% higher"})
    t0, t1 = d0.isoformat(), (d0 + timedelta(days=1)).isoformat()
    for r in conn.execute(
            """SELECT s.name, SUM(i.voided) voids, SUM(CASE WHEN i.voided=0 THEN i.discount END) disc,
                      SUM(CASE WHEN i.voided=0 THEN i.subtotal END) gross
               FROM invoices i JOIN staff s ON s.id = i.staff_id WHERE i.datetime >= ? AND i.datetime < ?
               GROUP BY i.staff_id""", (t0, t1)):
        if (r["voids"] or 0) >= R["void_count"]:
            found.append({"level": "bad", "kind": "Many voids", "subject": r["name"], "seen": f"{r['voids']} voids today",
                          "normal": f"fewer than {R['void_count']}", "detail": "check the activity log"})
        if r["gross"] and (r["disc"] or 0) / r["gross"] > R["discount_share"]:
            found.append({"level": "warn", "kind": "High discounts", "subject": r["name"],
                          "seen": f"{(r['disc'] or 0) / r['gross'] * 100:.0f}% of sales discounted today",
                          "normal": f"under {R['discount_share'] * 100:.0f}%", "detail": "see the discounts report"})
    found.sort(key=lambda f: 0 if f["level"] == "bad" else 1)
    return found
