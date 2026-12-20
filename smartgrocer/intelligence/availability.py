"""Out-of-stock days (3.2) - intelligence layer.

A day with zero sales because the shelf was empty is NOT a day of zero
demand. Training a forecast on those zeros teaches it to under-order, which
causes more stock-outs. This module rebuilds each product's stock level day
by day from the stock ledger (stock_movements) and marks:

  out_all_day  - no stock all day (nothing could be sold)
  ran_out      - stock reached zero during the day (sales were cut short)
A day that started empty but was restocked counts as available.

Both are "unavailable" days: their sales don't show true demand.

The ledger exists from the 2.0 upgrade onwards, so days before the first
recorded movement are reported as "unknown", never guessed.

Uses: forecasting.select_best_model(mask_unavailable=True) replaces those
days' sales with the product's typical sales before fitting (the same way it
already treats anomaly days). The thesis results used no masking, so it is
OFF unless the app setting 'forecast_mask_unavailable' = '1' (Settings ->
Forecasts), and the research scripts call forecasting without it.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from .. import pos


def ledger_start(conn) -> str | None:
    r = conn.execute("SELECT MIN(substr(at,1,10)) FROM stock_movements").fetchone()
    return r[0] if r and r[0] else None


def daily_levels(conn, product_id: int, start: str | None = None, end: str | None = None) -> list[dict]:
    """[{date, opening, closing, sold, status}] for each day in the ledger window."""
    first = ledger_start(conn)
    if first is None:
        return []
    start = max(start or first, first)
    end = end or date.today().isoformat()
    if start > end:
        return []
    on_hand = float(pos.get_stock_on_hand(conn, product_id))
    changes = defaultdict(float)
    received = defaultdict(float)
    sold = defaultdict(float)
    for r in conn.execute(
            "SELECT substr(at,1,10) d, reason, SUM(qty_change) q FROM stock_movements WHERE product_id=? "
            "AND substr(at,1,10) >= ? GROUP BY d, reason", (product_id, start)):
        changes[r["d"]] += r["q"] or 0
        if (r["q"] or 0) > 0 and r["reason"] in ("receive", "adjust", "count", "return", "void"):
            received[r["d"]] += r["q"]
        if r["reason"] in ("sale", "void", "return"):
            sold[r["d"]] -= r["q"] or 0
    # walk backwards from today's stock
    days, d = [], date.fromisoformat(end)
    after = sum(q for k, q in changes.items() if k > end)
    closing = on_hand - after
    s = date.fromisoformat(start)
    while d >= s:
        k = d.isoformat()
        opening = closing - changes.get(k, 0.0)
        if closing <= 1e-9:
            status = "ran_out" if opening > 1e-9 or received.get(k) else "out_all_day"
        elif opening <= 1e-9 and not received.get(k):
            status = "out_all_day"
        else:
            status = "available"      # includes "restocked during the day"
        days.append({"date": k, "opening": round(opening, 3), "closing": round(closing, 3),
                     "sold": round(sold.get(k, 0.0), 3), "status": status})
        closing = opening
        d -= timedelta(days=1)
    days.reverse()
    return days


def unavailable_days(conn, product_id: int, start: str | None = None, end: str | None = None) -> set[str]:
    return {r["date"] for r in daily_levels(conn, product_id, start, end) if r["status"] != "available"}


def mask_enabled(conn) -> bool:
    try:
        r = conn.execute("SELECT value FROM app_settings WHERE key='forecast_mask_unavailable'").fetchone()
        return bool(r) and str(r[0]) == "1"
    except Exception:
        return False


def stockout_report(conn, days: int = 30, as_of: str | None = None) -> list[dict]:
    """Products with unavailable days in the last `days`, with an estimate of
    sales lost (unavailable days x average sales on available days)."""
    end = as_of or date.today().isoformat()
    start = (date.fromisoformat(end) - timedelta(days=days - 1)).isoformat()
    out = []
    for p in conn.execute("SELECT id, name_en, code, cash_price FROM products WHERE active=1"):
        levels = daily_levels(conn, p["id"], start, end)
        if not levels:
            continue
        bad = [r for r in levels if r["status"] != "available"]
        if not bad:
            continue
        good = [r["sold"] for r in levels if r["status"] == "available"]
        if not good and not any(r["sold"] for r in levels):
            continue   # never sells: being out of it costs nothing measurable
        avg = sum(good) / len(good) if good else 0.0
        lost_units = sum(max(0.0, avg - r["sold"]) for r in bad)
        out.append({"product_id": p["id"], "code": p["code"], "name": p["name_en"],
                    "out_all_day": sum(1 for r in bad if r["status"] == "out_all_day"),
                    "ran_out": sum(1 for r in bad if r["status"] == "ran_out"),
                    "avg_daily_when_available": round(avg, 2), "est_lost_units": round(lost_units, 1),
                    "est_lost_sales": round(lost_units * (p["cash_price"] or 0), 2)})
    out.sort(key=lambda r: -r["est_lost_sales"])
    return out
