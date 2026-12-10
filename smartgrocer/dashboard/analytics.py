"""
Research results for the dashboard's Insights page, computed in the
background and cached (Phase 7, Dec 2026).

Forecasting every product with SARIMA can take minutes on a real
catalogue, far too slow for a page load. So `refresh()` runs each
research module once - unchanged, imported exactly as the thesis
evaluated it - and stores its output as JSON in `analytics_cache`, with
when it was computed and on what data window. The Insights page only
reads that cache. The Main Till runs `refresh_if_stale()` once a night
(and the Owner can press "Refresh insights").

Nothing here changes prices, offers or stock: these are suggestions.
"""

from __future__ import annotations

import json
import traceback
from datetime import date, datetime, timedelta

SCHEMA = """
CREATE TABLE IF NOT EXISTS analytics_cache (
    kind          TEXT PRIMARY KEY,
    payload_json  TEXT NOT NULL,
    computed_at   TEXT NOT NULL,
    data_from     TEXT,
    data_to       TEXT,
    seconds       REAL,
    error         TEXT
);
"""

# Fast results first, so the Insights page fills in within seconds of a
# refresh; the two that fit a forecasting model per product (SARIMA when
# statsmodels is installed - minutes on a real catalogue) run last.
KINDS = ("insights", "bundles", "promotions", "slow_movers", "forecasts", "purchase_list")
SLOW_KINDS = ("forecasts", "purchase_list")
FORECAST_TOP_N = 12          # products shown with a forecast chart
PURCHASE_LIST_MAX_PRODUCTS = 300  # cap the per-product model fits on a very large catalogue


def ensure_schema(conn) -> None:
    conn.executescript(SCHEMA)


def _store(conn, kind: str, payload, started: datetime, data_from: str | None, data_to: str | None,
           error: str | None = None) -> None:
    conn.execute(
        """INSERT INTO analytics_cache (kind, payload_json, computed_at, data_from, data_to, seconds, error)
           VALUES (?,?,?,?,?,?,?)
           ON CONFLICT(kind) DO UPDATE SET payload_json=excluded.payload_json, computed_at=excluded.computed_at,
             data_from=excluded.data_from, data_to=excluded.data_to, seconds=excluded.seconds, error=excluded.error""",
        (kind, json.dumps(payload, default=str), datetime.now().isoformat(timespec="seconds"), data_from, data_to,
         round((datetime.now() - started).total_seconds(), 2), error),
    )
    conn.commit()


def _jsonable(rows):
    out = []
    for r in rows or []:
        d = dict(r)
        for k, v in list(d.items()):
            if isinstance(v, (frozenset, set, tuple)):
                d[k] = list(v)
            elif hasattr(v, "item"):
                d[k] = v.item()
        out.append(d)
    return out


def _data_window(conn):
    row = conn.execute("SELECT MIN(datetime) a, MAX(datetime) b FROM invoices WHERE voided=0").fetchone()
    return (row["a"] or "")[:10] or None, (row["b"] or "")[:10] or None


def refresh(conn, kinds=KINDS) -> dict:
    """Recompute the requested kinds. One failing module never stops the others;
    its error is stored and shown on the page. Returns {kind: seconds or error}."""
    ensure_schema(conn)
    data_from, data_to = _data_window(conn)
    done = {}
    for kind in kinds:
        started = datetime.now()
        try:
            payload = _compute(conn, kind)
            _store(conn, kind, payload, started, data_from, data_to)
            done[kind] = round((datetime.now() - started).total_seconds(), 2)
        except Exception as e:  # keep the rest going; show the problem on the page
            _store(conn, kind, [], started, data_from, data_to, error=f"{type(e).__name__}: {e}")
            done[kind] = f"error: {e}"
            traceback.print_exc()
    return done


def _compute(conn, kind: str):
    if kind == "insights":
        from .. import rag_insights
        return _jsonable(rag_insights.dashboard_insights(conn))
    if kind == "bundles":
        from .. import association
        return _jsonable(association.get_bundle_recommendations(conn, top_n=15))
    if kind == "promotions":
        from .. import promotions
        return _jsonable(promotions.compute_promotions(conn)[:30])
    if kind == "slow_movers":
        from .. import clearance
        return _jsonable(clearance.detect_slow_movers(conn)[:30])
    if kind == "purchase_list":
        from .. import forecasting
        n = conn.execute("SELECT COUNT(*) FROM products WHERE active=1").fetchone()[0]
        if n > PURCHASE_LIST_MAX_PRODUCTS:
            return _purchase_list_for_top_sellers(conn, forecasting)
        return _jsonable(forecasting.generate_purchase_list(conn, horizon_days=7))
    if kind == "forecasts":
        return _forecasts(conn)
    raise ValueError(f"unknown kind {kind}")


def _top_sellers(conn, limit: int, days: int = 90) -> list:
    since = (date.today() - timedelta(days=days)).isoformat()
    rows = conn.execute(
        """SELECT p.id, p.name_en FROM invoice_items ii JOIN invoices i ON i.id=ii.invoice_id
           JOIN products p ON p.id=ii.product_id WHERE i.voided=0 AND i.datetime>=? AND p.active=1
           GROUP BY p.id ORDER BY SUM(ii.qty) DESC LIMIT ?""",
        (since, limit),
    ).fetchall()
    if not rows:  # no recent sales: fall back to all-time
        rows = conn.execute(
            """SELECT p.id, p.name_en FROM invoice_items ii JOIN products p ON p.id=ii.product_id
               WHERE p.active=1 GROUP BY p.id ORDER BY SUM(ii.qty) DESC LIMIT ?""", (limit,)).fetchall()
    return rows


def _purchase_list_for_top_sellers(conn, forecasting):
    from ..pos import get_stock_on_hand
    out = []
    for p in _top_sellers(conn, PURCHASE_LIST_MAX_PRODUCTS):
        row = conn.execute("SELECT * FROM products WHERE id=?", (p["id"],)).fetchone()
        result = forecasting.select_best_model(conn, p["id"], horizon=7)
        if result.get("forecast") is None:
            continue
        demand = float(sum(result["forecast"]))
        on_hand = get_stock_on_hand(conn, p["id"])
        safety = max(row["reorder_level"] * 0.3, demand * 0.15)
        qty = max(0.0, demand + safety - on_hand)
        if qty > 0.5 or on_hand < row["reorder_level"]:
            out.append({"product_id": p["id"], "code": row["code"], "name": row["name_en"], "on_hand": round(on_hand, 1),
                        "forecast_demand_next_period": round(demand, 1), "suggested_reorder_qty": round(qty, 1),
                        "best_model": result["best_model"]})
    out.sort(key=lambda r: -r["suggested_reorder_qty"])
    return out


def _forecasts(conn) -> list[dict]:
    """Next 14 days for the top sellers, with a 95% interval where the chosen
    model provides one (forecasting.MODEL_INTERVAL_REGISTRY)."""
    from .. import forecasting
    out = []
    for p in _top_sellers(conn, FORECAST_TOP_N):
        series = forecasting.daily_sales_series(conn, p["id"])
        if len(series) < 30:
            continue
        history = series[-42:]
        result = forecasting.select_best_model(conn, p["id"], horizon=14)
        model = result.get("best_model")
        point = result.get("forecast")
        if point is None:
            continue
        lower = upper = None
        interval_fn = getattr(forecasting, "MODEL_INTERVAL_REGISTRY", {}).get(model)
        if interval_fn is not None:
            try:
                # Registry signature: (train, horizon, exog_variants, alpha) -> (point, lower, upper) or None.
                # SARIMAX needs festival regressors, so with no exog it simply gives no band.
                iv = interval_fn(series, 14, {}, 0.05)
                if iv is not None:
                    _, lower, upper = iv
            except Exception:
                lower = upper = None
        start = series.index[-1] + timedelta(days=1)
        out.append({
            "product_id": p["id"], "name": p["name_en"], "model": model,
            "history": [{"day": d.date().isoformat(), "qty": float(v)} for d, v in history.items()],
            "forecast": [{"day": (start + timedelta(days=i)).date().isoformat(), "qty": max(0.0, float(v)),
                          "lower": None if lower is None else max(0.0, float(lower[i])),
                          "upper": None if upper is None else float(upper[i])}
                         for i, v in enumerate(point)],
        })
    return out


def read(conn, kind: str) -> dict:
    """{'payload': [...], 'computed_at': str|None, 'error': str|None, ...} - never raises."""
    try:
        row = conn.execute("SELECT * FROM analytics_cache WHERE kind=?", (kind,)).fetchone()
    except Exception:
        row = None
    if row is None:
        return {"payload": [], "computed_at": None, "error": None, "data_from": None, "data_to": None}
    return {"payload": json.loads(row["payload_json"]), "computed_at": row["computed_at"], "error": row["error"],
            "data_from": row["data_from"], "data_to": row["data_to"]}


def refresh_if_stale(db_path, max_age_hours: int = 20) -> dict | None:
    """Nightly job entry point: open its own connection, refresh if the cache is older than max_age_hours."""
    from .. import db
    conn = db.get_conn(db_path, check_same_thread=False)
    try:
        ensure_schema(conn)
        row = conn.execute("SELECT MIN(computed_at) t, COUNT(*) n FROM analytics_cache").fetchone()
        if row["n"] >= len(KINDS) and row["t"] and \
                datetime.now() - datetime.fromisoformat(row["t"]) < timedelta(hours=max_age_hours):
            return None
        return refresh(conn)
    finally:
        conn.close()
