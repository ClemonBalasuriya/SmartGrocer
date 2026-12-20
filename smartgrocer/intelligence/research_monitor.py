"""Research monitor (3.8) - intelligence layer.

The till's own sales keep the research going. Once a week (and on "Run
now") this re-evaluates each thesis objective on the LIVE shop data with the
unchanged research models, and says for each one: the result so far, whether
there is enough data yet, and what is still needed. Results are saved, shown
in Network -> Research -> Research Results and in the report list (export to
Excel/PDF for the thesis).

  Objective 1  Demand forecasting: rolling-origin nRMSE of every model
               (SARIMA / SARIMAX / Holt-Winters / Seasonal Naive) on the top
               sellers; how often the selected model beats Seasonal Naive.
  Objective 2  Expiry urgency score vs expiry-only on real batch outcomes
               (AUC + paired permutation test) - research_eval.py.
  Objective 3  Association rules (Apriori) on live baskets: rules found,
               strongest pairs.
  Objective 4  Promotions: measured uplift of shop-wide promotions/bundles,
               and offer tests with control groups (permutation p-values).
  Objective 6b Offline field test: the last saved field-test result.

Thresholds for "enough data" are stated in each result. Nothing here
changes the research algorithms; it only runs them on new data.
"""

from __future__ import annotations

import json
import statistics
from datetime import date, datetime, timedelta

SETTING_KEY = "research_results"
FIELD_TEST_KEY = "research_field_test"
EVERY_DAYS = 7
MIN_FORECAST_PRODUCTS = 5


def _setting(conn, key):
    r = conn.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
    return r[0] if r else None


def _save(conn, key, value) -> None:
    conn.execute("INSERT INTO app_settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, value))
    conn.commit()


def data_window(conn) -> dict:
    r = conn.execute("SELECT MIN(datetime), MAX(datetime), COUNT(*) FROM invoices WHERE voided=0").fetchone()
    if not r[0]:
        return {"from": None, "to": None, "bills": 0, "days": 0}
    days = (date.fromisoformat(r[1][:10]) - date.fromisoformat(r[0][:10])).days + 1
    return {"from": r[0][:10], "to": r[1][:10], "bills": r[2], "days": days}


# ---------------------------------------------------------------- objectives

def _last_sale_day(conn) -> date:
    r = conn.execute("SELECT MAX(datetime) FROM invoices WHERE voided=0").fetchone()[0]
    return min(date.fromisoformat(r[:10]), date.today()) if r else date.today()


def objective1(conn, top_n: int = 12) -> dict:
    from .. import forecasting
    tops = conn.execute(
        """SELECT ii.product_id, p.name_en, SUM(ii.qty) q FROM invoice_items ii JOIN invoices i ON i.id=ii.invoice_id
           JOIN products p ON p.id=ii.product_id WHERE i.voided=0 AND i.datetime >= ?
           GROUP BY ii.product_id ORDER BY q DESC LIMIT ?""",
        ((_last_sale_day(conn) - timedelta(days=90)).isoformat(), top_n)).fetchall()
    rows, best_counts, beats, best_scores, naive_scores = [], {}, 0, [], []
    for t in tops:
        res = forecasting.select_best_model(conn, t["product_id"], horizon=7)
        scores = res.get("model_scores") or {}
        if not scores:
            continue
        best = min(scores, key=scores.get)
        best_counts[best] = best_counts.get(best, 0) + 1
        naive = scores.get("Seasonal Naive")
        if naive is not None:
            naive_scores.append(naive)
            if scores[best] < naive - 1e-9:
                beats += 1
        best_scores.append(scores[best])
        rows.append({"product": t["name_en"], "best_model": best, "best_nrmse": round(scores[best], 4),
                     "seasonal_naive_nrmse": round(naive, 4) if naive is not None else None})
    n = len(rows)
    enough = n >= MIN_FORECAST_PRODUCTS
    summary = (f"{n} top sellers evaluated; best model beat Seasonal Naive on {beats}/{len(naive_scores)}; "
               f"median nRMSE {statistics.median(best_scores):.3f} (naive {statistics.median(naive_scores):.3f})"
               if n and naive_scores else f"{n} products with enough history (need 60+ days each)")
    return {"objective": "1 - Demand forecasting", "status": "result" if enough else "collecting data",
            "summary": summary, "best_model_counts": best_counts, "products": rows,
            "needs": "" if enough else f"At least {MIN_FORECAST_PRODUCTS} products with 60+ days of sales."}


def objective2(conn, permutations: int = 2000) -> dict:
    from . import research_eval
    rows = research_eval.build_rows(conn)
    res = research_eval.evaluate(rows, permutations) if rows else {
        "batches": 0, "wasted": 0, "not_wasted": 0, "enough_data": False}
    if res.get("batches"):
        summary = (f"{res['batches']} real batches ({res['wasted']} wasted): AUC urgency {res['auc_urgency']} vs "
                   f"expiry-only {res['auc_expiry_only']}"
                   + (f", difference {res['auc_difference']:+}, p = {res['p_value']}" if res.get("p_value") is not None else ""))
    else:
        summary = "No finished batches with real expiry dates yet."
    return {"objective": "2 - Expiry urgency score", "status": "result" if res.get("enough_data") else "collecting data",
            "summary": summary, "detail": res,
            "needs": "" if res.get("enough_data") else
                     f"At least {research_eval.MIN_EACH_CLASS} wasted and {research_eval.MIN_EACH_CLASS} not-wasted batches "
                     "with expiry dates (keep entering expiry dates and write-offs; ~3-6 months)."}


def objective3(conn) -> dict:
    from .. import association
    rules = association.get_bundle_recommendations(conn, top_n=50)
    baskets = conn.execute("SELECT COUNT(*) FROM invoices WHERE voided=0").fetchone()[0]
    top = [{"if_bought": " + ".join(r["antecedent"]), "also_bought": " + ".join(r["consequent"]),
            "support": r["support"], "confidence": r["confidence"], "lift": r["lift"]} for r in rules[:10]]
    enough = baskets >= 500
    return {"objective": "3 - Basket analysis (association rules)", "status": "result" if enough else "collecting data",
            "summary": f"{len(rules)} rules passing support/confidence/lift thresholds from {baskets} bills",
            "rules": top, "needs": "" if enough else "At least 500 bills."}


def objective4(conn) -> dict:
    from . import experiments
    uplift = experiments.promotion_uplift_table(conn)
    tests = experiments.results_table(conn)
    finished = [t for t in tests if t["to"] <= date.today().isoformat()]
    measured = [u for u in uplift if u.get("uplift_vs_before_pct") is not None]
    parts = []
    if measured:
        vals = [u["uplift_vs_before_pct"] for u in measured]
        parts.append(f"{len(measured)} promotion(s) measured: uplift vs before median {statistics.median(vals):+.1f}%")
    if finished:
        sig = sum(1 for t in finished if t["p_value"] is not None and t["p_value"] < 0.05)
        parts.append(f"{len(finished)} offer test(s) with control groups, {sig} significant (p < 0.05)")
    enough = bool(finished)
    return {"objective": "4 - Promotions and bundle uplift", "status": "result" if enough else "collecting data",
            "summary": "; ".join(parts) or "No promotions or offer tests measured yet.",
            "promotions": uplift[:20], "offer_tests": tests,
            "needs": "" if enough else "Run at least one offer test with a control group (Loyalty -> Offer Test), "
                                       "ideally 2-3 tests of 14 days."}


def objective6b(conn) -> dict:
    saved = _setting(conn, FIELD_TEST_KEY)
    if not saved:
        return {"objective": "6b - Offline field test", "status": "pending",
                "summary": "Not run yet.", "needs": "Run the field test at the shop (three planned network outages, 10+ offline sales), "
                                                    "then Network -> Offline Field Test Report saves the result here."}
    r = json.loads(saved)
    return {"objective": "6b - Offline field test", "status": "result" if r.get("passed") else "failed - see detail",
            "summary": (f"{r.get('offline_sales')} offline sales, {r.get('synced')} synced, duplicates {r.get('duplicates')}, "
                        f"missing {r.get('missing')}, median wait {r.get('wait_seconds', {}).get('median')} s - "
                        + ("PASSED" if r.get("passed") else "NOT PASSED")),
            "detail": r, "needs": "" if r.get("passed") else "Fix the problems listed and repeat the test."}


def save_field_test(conn, report: dict) -> None:
    keep = {k: report.get(k) for k in ("window", "offline_sales", "synced", "waiting", "review", "retries",
                                       "wait_seconds", "duplicates", "missing", "quantity_mismatches",
                                       "total_mismatches", "passed")}
    keep["saved_at"] = datetime.now().isoformat(timespec="seconds")
    _save(conn, FIELD_TEST_KEY, json.dumps(keep))


# ---------------------------------------------------------------- run / read

def run(conn, *, quick: bool = False) -> dict:
    started = datetime.now()
    out = {"computed_at": started.isoformat(timespec="seconds"), "data": data_window(conn), "objectives": []}
    for fn in (objective1, objective2, objective3, objective4, objective6b):
        try:
            if quick and fn is objective1:
                out["objectives"].append(objective1(conn, top_n=5))
            else:
                out["objectives"].append(fn(conn))
        except Exception as e:  # noqa: BLE001 - one objective failing must not hide the others
            out["objectives"].append({"objective": fn.__name__, "status": "error", "summary": str(e)[:300], "needs": ""})
    out["seconds"] = round((datetime.now() - started).total_seconds(), 1)
    _save(conn, SETTING_KEY, json.dumps(out, default=str))
    return out


def latest(conn) -> dict | None:
    v = _setting(conn, SETTING_KEY)
    return json.loads(v) if v else None


def due(conn, every_days: int = EVERY_DAYS) -> bool:
    last = latest(conn)
    return last is None or datetime.fromisoformat(last["computed_at"]) < datetime.now() - timedelta(days=every_days)


def as_text(res: dict) -> str:
    d = res["data"]
    lines = ["SMARTGROCER - RESEARCH RESULTS FROM LIVE SHOP DATA", "=" * 52,
             f"Computed {res['computed_at'][:16]}  ({res.get('seconds')} s)",
             f"Data: {d['bills']} bills, {d['from']} to {d['to']} ({d['days']} days)", ""]
    for o in res["objectives"]:
        lines.append(f"Objective {o['objective']}")
        lines.append(f"  Status : {o['status'].upper()}")
        lines.append(f"  Result : {o['summary']}")
        if o.get("needs"):
            lines.append(f"  Needed : {o['needs']}")
        lines.append("")
    lines.append("Same research models as the thesis; only the data is new. Export from Reports -> Research results.")
    return "\n".join(lines)
