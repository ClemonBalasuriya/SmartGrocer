"""Research findings put to work (3.9).

The research (University of Ruhuna FYP, "SmartGrocer: An Automated
Analytics and Decision Support System for Independent Grocery Retailers")
was evaluated on 25 months of real Pack & Save sales (Nov 2024 - Nov 2026).
The software's scope is to build from those findings. This module:

* FINDINGS - each published finding, its numbers, and the rule the
  software follows because of it;
* verify() - checks the running code still matches every finding (model
  candidates, urgency weights, Apriori and clearance thresholds, offline
  selling), so a later change can't quietly drift away from the thesis;
* clearance_plan() - Objective 4 for the shop: every slow mover with the
  action the research supports (bundle with a real fast-moving partner;
  no blanket discounts, because discounts raised revenue but not profit);
* markdown_offer() / bundle_offer() - turn a suggestion into a real
  promotion rule in one step (the "automated expiry markdowns" and
  "product bundles" boxes of the methodology slide).

Nothing here changes a published algorithm; it only reads their outputs.
"""
from __future__ import annotations

import inspect
import sqlite3
from datetime import date, timedelta

from .. import association, clearance, forecasting, promotions
from .. import promotions_engine as pe

DATASET = "Pack & Save, 25 months (Nov 2024 - Nov 2026)"

FINDINGS = [
    {
        "id": "F1", "objective": "1 - Demand forecasting",
        "finding": "SARIMAX (festival) 0.4172, SARIMA 0.4176, Holt-Winters 0.4525, Seasonal Naive 0.5641 mean nRMSE "
                   "(50 top products, 3-fold rolling origin). Every real model beats the baseline and no single model "
                   "wins every product (22/21/7 of 50); picking per product gives 0.4151, lower than any single model.",
        "rule": "Each product gets its own model, chosen by lowest rolling-origin nRMSE against the Seasonal Naive "
                "baseline; the purchase list uses that forecast.",
        "where": "forecasting.select_best_model -> generate_purchase_list (Forecasting screen, dashboard)",
    },
    {
        "id": "F1b", "objective": "1 - Slow movers",
        "finding": "On 25 slow movers Croston 0.4837 and SBA 0.4838 mean nRMSE (10/25 wins each) match SARIMA "
                   "(0.4852) and beat Holt-Winters (0.5221).",
        "rule": "For intermittent products (30%+ days without a sale) Croston and SBA join the candidates in the "
                "purchase list.",
        "where": "forecasting.is_intermittent / INTERMITTENT_MODEL_REGISTRY in generate_purchase_list",
    },
    {
        "id": "F1c", "objective": "1 - Forecast uncertainty",
        "finding": "95% intervals: Holt-Winters 98.0%, Seasonal Naive 97.5%, SARIMA/SARIMAX 91.0% coverage; with "
                   "per-product selection 92.5%.",
        "rule": "Purchase list keeps a safety margin on top of the forecast (intervals run a little narrow).",
        "where": "forecasting.generate_purchase_list safety stock; MODEL_INTERVAL_REGISTRY",
    },
    {
        "id": "F2", "objective": "2 - Expiry alerts and promotion urgency",
        "finding": "Urgency U = 0.5 Se + 0.3 Sv + 0.2 Sm ranks waste-risk batches better than expiry alone "
                   "(AUC 0.6937 vs 0.6449, p = 0.0033); nearby weights are no better (best 0.4/0.4/0.2, +0.4 pts).",
        "rule": "Batches are ranked by U with weights 0.5/0.3/0.2; markdowns are margin-positive and can be "
                "launched as an offer that ends on the expiry date.",
        "where": "promotions.compute_promotions (Promotions & Expiry screen -> Create markdown offer)",
    },
    {
        "id": "F3", "objective": "3 - Product bundles (Apriori)",
        "finding": "12 significant rules at support 2%, confidence 30%, lift 1.1; mean lift 3.885 vs 2.364 for "
                   "popularity pairing; all pass the permutation test. Lift order and profit order disagree for half "
                   "of the top 5.",
        "rule": "Bundles are mined at 0.02 / 0.3 / 1.1, ranked by real profit, priced above cost, and can be "
                "launched as a bundle-price offer.",
        "where": "association.get_bundle_recommendations (Bundles screen -> Create bundle offer)",
    },
    {
        "id": "F4", "objective": "4 - Slow-mover clearance",
        "finding": "Category-relative detection is valid at all 7 cutoffs (p 0.0033-0.0066). At support 0.002 six "
                   "slow movers have a real fast-moving partner. Discounting raised revenue (+759.36 LKR/day, "
                   "p = 0.0033) but not profit (p = 0.3721); bundling was preferred in 83.3% of cases (0-20% uplift).",
        "rule": "Slow movers get a bundle with a real partner when one exists; otherwise no blanket discount - "
                "only a markdown to clear stock that would otherwise expire. Items with no stock are skipped.",
        "where": "intelligence.findings.clearance_plan (Bundles screen -> Slow movers)",
    },
    {
        "id": "F5", "objective": "5 - Offline-first selling",
        "finding": "The till must keep selling with no internet; sales queue and sync once (idempotent ids).",
        "rule": "Local SQLite on every till, outbox with txn_uuid, cloud only for summaries.",
        "where": "offline_sync, netserver/netclient, cloud_sync",
    },
]

# Objective 6a (weather) and store layout were descoped on 22 Oct 2026 and
# their features removed; Objective 6b (offline field test) is a shop-floor
# check recorded through the field-test report, not a model.
DESCOPED = ["6a - weather/festival regressors as a separate objective", "Store layout optimisation"]

# The thesis numbers clearance_plan quotes back to the owner.
DISCOUNT_REVENUE_GAIN = 759.36
DISCOUNT_PROFIT_P = 0.3721
BUNDLE_PREFERRED_SHARE = 0.833


def _default(fn, name):
    return inspect.signature(fn).parameters[name].default


def verify() -> list[dict]:
    """Does the code still do what the research found? One row per check."""
    checks = []

    def add(fid, what, ok, detail):
        checks.append({"finding": fid, "check": what, "ok": bool(ok), "detail": detail})

    models = set(forecasting.MODEL_REGISTRY)
    add("F1", "Candidate models", {"Seasonal Naive", "Holt-Winters", "SARIMA", "SARIMAX (festival)"} <= models,
        ", ".join(sorted(models)))
    add("F1", "Selection by lowest nRMSE", "min(scores, key=scores.get)" in inspect.getsource(
        forecasting.select_best_model), "argmin over rolling-origin nRMSE")
    add("F1b", "Croston/SBA for intermittent items", set(forecasting.INTERMITTENT_MODEL_REGISTRY) == {"Croston", "SBA"}
        and _default(forecasting.generate_purchase_list, "include_intermittent") is True,
        f"zero-day share >= {forecasting.INTERMITTENT_ZERO_SHARE:.0%}")
    add("F1c", "Interval models", set(forecasting.MODEL_INTERVAL_REGISTRY) == set(forecasting.MODEL_REGISTRY),
        "intervals for every candidate")
    src = inspect.getsource(promotions.compute_promotions)
    add("F2", "Urgency weights 0.5/0.3/0.2", "0.5 * se + 0.3 * sv + 0.2 * sm" in src, "U = 0.5 Se + 0.3 Sv + 0.2 Sm")
    gb = association.get_bundle_recommendations
    vals = tuple(_default(gb, k) for k in ("min_support", "min_confidence", "min_lift"))
    add("F3", "Apriori thresholds", vals == (0.02, 0.3, 1.1), f"support {vals[0]}, confidence {vals[1]}, lift {vals[2]}")
    ms = _default(clearance.match_bundle_partner, "min_support")
    add("F4", "Slow-mover partner support", ms == 0.002, f"min_support {ms}")
    add("F4", "Clearance chosen by profit", "projected_daily_profit" in inspect.getsource(clearance.revenue_options),
        "recommended_action = highest daily profit")
    try:
        from .. import offline_sync
        add("F5", "Offline outbox with sale ids", hasattr(offline_sync, "OfflineConnection")
            and "txn_uuid" in inspect.getsource(offline_sync), "queued sales replay once by txn_uuid")
    except Exception as e:  # pragma: no cover
        add("F5", "Offline outbox", False, str(e))
    return checks


def _on_hand(conn, pid) -> float:
    from ..pos import get_stock_on_hand
    try:
        return float(get_stock_on_hand(conn, pid))
    except Exception:
        return 0.0


def _expiring_soon(conn, pid, as_of: date, days: int = 14) -> bool:
    try:
        row = conn.execute(
            "SELECT 1 FROM stock_batches WHERE product_id=? AND qty_remaining>0 AND expiry_date IS NOT NULL "
            "AND expiry_date<=? LIMIT 1", (pid, (as_of + timedelta(days=days)).isoformat())).fetchone()
        return row is not None
    except sqlite3.Error:
        return False


def clearance_plan(conn: sqlite3.Connection, as_of: date | None = None, limit: int = 30) -> list[dict]:
    """Objective 4 applied to this shop: what to do with each slow mover."""
    as_of = as_of or date.today()
    slow = clearance.detect_slow_movers(conn, as_of=as_of)
    products = None
    out = []
    for s in slow:
        if len(out) >= limit:
            break
        pid = s["product_id"]
        stock = _on_hand(conn, pid)
        if stock <= 0:
            continue   # stock-level guard: nothing on the shelf to clear
        partner = clearance.match_bundle_partner(conn, pid, as_of=as_of)
        natural = clearance.discount_natural_experiment(conn, pid, as_of)
        options = clearance.revenue_options(s, partner, natural, assumed_bundle_uplift=0.0)
        row = {"product_id": pid, "code": s["code"], "name": s["name"], "category": s["category"],
               "on_hand": round(stock, 1), "velocity_ratio": s["velocity_ratio"],
               "recent_per_day": s["recent_velocity"], "partner_id": None, "partner": "",
               "bundle_price": None, "normal_price": None, "lift": None,
               "expiring": _expiring_soon(conn, pid, as_of)}
        if partner:
            products = products or association._product_lookup(conn)
            price = association.bundle_price_suggestion(
                conn, frozenset({pid, partner["partner_product_id"]}), partner["lift"], products=products)
            row.update(action="bundle", partner_id=partner["partner_product_id"], partner=partner["partner_name"],
                       bundle_price=price["bundle_price_lkr"], normal_price=price["sum_price_lkr"],
                       lift=partner["lift"],
                       why=f"Bought together {partner['lift']:.2f}x more than chance with a fast seller. "
                           f"Bundles beat discounts in {BUNDLE_PREFERRED_SHARE:.0%} of research cases.")
        elif row["expiring"]:
            row.update(action="markdown",
                       why="Stock expires within 14 days - use the expiry markdown (Promotions & Expiry) "
                           "so it is sold, not wasted.")
        else:
            row.update(action="hold",
                       why=f"No real bundle partner. Don't discount: in the research discounts raised revenue "
                           f"(+{DISCOUNT_REVENUE_GAIN:,.0f} LKR/day) but not profit (p = {DISCOUNT_PROFIT_P}). "
                           f"Move it to a better spot, order less next time.")
        row["profit_best"] = options["recommended_action"]
        out.append(row)
    order = {"bundle": 0, "markdown": 1, "hold": 2}
    out.sort(key=lambda r: (order[r["action"]], r["velocity_ratio"]))
    return out


def markdown_offer(conn: sqlite3.Connection, batch: dict, created_by: int | None = None,
                   today: date | None = None) -> int:
    """Turn one compute_promotions() row into a percent-off offer that ends on its expiry date."""
    pct = float(batch.get("suggested_discount_pct") or 0)
    if pct <= 0:
        raise ValueError("This batch has no margin-positive markdown to offer.")
    today = today or date.today()
    end = batch.get("expiry_date") or (today + timedelta(days=7)).isoformat()
    if str(end) < today.isoformat():
        raise ValueError("This batch has already expired - take it off the shelf instead.")
    return pe.save_rule(conn, name=f"Expiry markdown: {batch['name']}"[:80], kind="percent",
                        config={"products": [int(batch["product_id"])], "categories": [], "percent": round(pct, 1)},
                        starts_at=today.isoformat(), ends_at=str(end), priority=50, created_by=created_by)


def bundle_offer(conn: sqlite3.Connection, product_ids: list[int], price: float, name: str,
                 days: int = 14, created_by: int | None = None, today: date | None = None) -> int:
    """A bundle-price offer (one of each item) for `days` days, never below cost."""
    ids = [int(p) for p in product_ids]
    if len(set(ids)) < 2:
        raise ValueError("A bundle needs two different products.")
    cost = conn.execute(f"SELECT COALESCE(SUM(cost_price),0) FROM products WHERE id IN ({','.join('?' * len(ids))})",
                        ids).fetchone()[0]
    if price < float(cost or 0):
        raise ValueError(f"Bundle price {price:.2f} is below cost {cost:.2f}.")
    today = today or date.today()
    return pe.save_rule(conn, name=f"Bundle: {name}"[:80], kind="bundle_price",
                        config={"items": [{"product": p, "qty": 1} for p in ids], "price": round(float(price), 2)},
                        starts_at=today.isoformat(), ends_at=(today + timedelta(days=days)).isoformat(),
                        priority=60, created_by=created_by)


def as_text(checks: list[dict] | None = None) -> str:
    checks = checks if checks is not None else verify()
    lines = [f"Research findings built into SmartGrocer (evaluated on {DATASET})", ""]
    for f in FINDINGS:
        mine = [c for c in checks if c["finding"] == f["id"]]
        mark = "OK" if mine and all(c["ok"] for c in mine) else ("CHECK" if mine else "-")
        lines += [f"[{mark}] {f['id']}  Objective {f['objective']}",
                  f"   Finding: {f['finding']}", f"   Software: {f['rule']}", f"   Where: {f['where']}"]
        for c in mine:
            lines.append(f"     {'ok ' if c['ok'] else 'NO '} {c['check']}: {c['detail']}")
        lines.append("")
    lines.append("Descoped (22 Oct 2026, features removed): " + "; ".join(DESCOPED))
    ok = sum(c["ok"] for c in checks)
    lines.append(f"Checks passed: {ok}/{len(checks)}")
    return "\n".join(lines)
