"""Offer experiments with a control group (3.2) - intelligence layer.

Why: if everyone who could get an offer gets it, there's no way to know
whether they bought more BECAUSE of the offer - they might have bought it
anyway. A fair test splits the eligible customers at random:

  offer group   - gets the personal offer (a one-use, customer-only rule)
  control group - gets nothing, but is recorded the same way

After the test window the two groups' purchases of the offered product are
compared. Example: offer group bought 15 units per 10 customers, control 10
units per 10 customers -> the offer added about 5 units per 10 customers.
A permutation test says how likely a gap that size is by chance alone.

Fairness and repeatability:
- the split is random WITHIN each customer segment (stratified), so both
  groups have the same mix of New / Regular / At-risk... customers;
- the random seed is stored, so the split can be checked or re-created;
- who got what is stored in offer_assignments before the test starts.

The offer itself is decided by the same policy as personal_offers.propose
(same products, same percentages) - only the "who gets it" changes.
"""

from __future__ import annotations

import json
import random
from datetime import date, datetime, timedelta

from . import personal_offers
from . import segments as seg_mod

MIN_PER_GROUP = 5   # below this the comparison means very little - warn


def create(conn, name: str, *, control_share: float = 0.5, days: int = 14, seed: int | None = None,
           segments: list[str] | None = None, created_by: int | None = None, note: str = "") -> dict:
    """Pick eligible customers, split them at random, create offers for the
    offer group only. Returns {"experiment_id", "offer", "control", "warning"}."""
    if not 0.1 <= control_share <= 0.9:
        raise ValueError("The control group should be between 10% and 90% of customers.")
    if days < 1:
        raise ValueError("The test must run at least one day.")
    props = personal_offers.propose(conn)
    if segments:
        props = [p for p in props if p["segment"] in segments]
    if len(props) < 2:
        raise ValueError("Not enough eligible customers for a test (need named customers with purchase history).")
    seed = int(seed if seed is not None else random.SystemRandom().randrange(1, 2**31))
    rng = random.Random(seed)
    by_seg: dict[str, list[dict]] = {}
    for p in sorted(props, key=lambda p: p["customer_id"]):
        by_seg.setdefault(p["segment"], []).append(p)
    offer, control = [], []
    for seg in sorted(by_seg):
        group = by_seg[seg]
        rng.shuffle(group)
        k = round(len(group) * control_share)
        if len(group) >= 2:
            k = min(max(k, 1), len(group) - 1)
        control += group[:k]
        offer += group[k:]
    start = date.today()
    end = start + timedelta(days=days)
    cur = conn.execute(
        """INSERT INTO offer_experiments (name, created_at, starts_at, ends_at, control_share, seed, created_by, note)
           VALUES (?,?,?,?,?,?,?,?)""",
        (name.strip() or f"Offer test {start}", datetime.now().isoformat(timespec="seconds"), start.isoformat(),
         end.isoformat(), control_share, seed, created_by, note or None))
    exp_id = cur.lastrowid
    from .. import promotions_engine
    for p in offer:
        rule_id = promotions_engine.save_rule(
            conn, name=f"{personal_offers.PREFIX}{p['label']} - {p['customer']} - {p['product']}"[:120],
            kind="percent",
            config={"products": [p["product_id"]], "percent": p["percent"], "customers": [p["customer_id"]],
                    "segment": p["segment"], "reason": p["reason"], "experiment_id": exp_id},
            starts_at=start.isoformat(), ends_at=end.isoformat(), priority=50, stackable=False,
            customer_only=True, max_uses_total=1, max_uses_per_customer=1, created_by=created_by)
        conn.execute(
            "INSERT INTO offer_assignments (experiment_id, customer_id, grp, product_id, segment, percent, rule_id) "
            "VALUES (?,?,?,?,?,?,?)", (exp_id, p["customer_id"], "offer", p["product_id"], p["segment"], p["percent"], rule_id))
    for p in control:
        conn.execute(
            "INSERT INTO offer_assignments (experiment_id, customer_id, grp, product_id, segment, percent) "
            "VALUES (?,?,?,?,?,?)", (exp_id, p["customer_id"], "control", p["product_id"], p["segment"], None))
    conn.commit()
    warning = ""
    if min(len(offer), len(control)) < MIN_PER_GROUP:
        warning = (f"Small groups ({len(offer)} offer / {len(control)} control): the result will be a rough "
                   "indication only. Run more tests and combine them.")
    return {"experiment_id": exp_id, "offer": len(offer), "control": len(control), "seed": seed, "warning": warning}


def list_experiments(conn) -> list[dict]:
    rows = conn.execute(
        """SELECT e.*, SUM(a.grp='offer') n_offer, SUM(a.grp='control') n_control
           FROM offer_experiments e LEFT JOIN offer_assignments a ON a.experiment_id=e.id
           GROUP BY e.id ORDER BY e.id DESC""").fetchall()
    return [dict(r) for r in rows]


def _outcomes(conn, exp) -> list[dict]:
    """Per assigned customer: units and spend on THEIR product during the window."""
    rows = conn.execute(
        """SELECT a.customer_id, a.grp, a.segment, a.product_id,
                  COALESCE((SELECT SUM(ii.qty) FROM invoice_items ii JOIN invoices i ON i.id=ii.invoice_id
                            WHERE i.customer_id=a.customer_id AND ii.product_id=a.product_id AND i.voided=0
                              AND date(i.datetime) >= ? AND date(i.datetime) < ?), 0) units,
                  COALESCE((SELECT SUM(ii.line_total) FROM invoice_items ii JOIN invoices i ON i.id=ii.invoice_id
                            WHERE i.customer_id=a.customer_id AND ii.product_id=a.product_id AND i.voided=0
                              AND date(i.datetime) >= ? AND date(i.datetime) < ?), 0) spend,
                  COALESCE((SELECT SUM(i.net_total) FROM invoices i WHERE i.customer_id=a.customer_id AND i.voided=0
                              AND date(i.datetime) >= ? AND date(i.datetime) < ?), 0) basket
           FROM offer_assignments a WHERE a.experiment_id=?""",
        (exp["starts_at"], exp["ends_at"]) * 3 + (exp["id"],)).fetchall()
    return [dict(r) for r in rows]


def _perm_test(a: list[float], b: list[float], n: int = 5000, seed: int = 7) -> float:
    """Two-sided permutation p-value for the difference in means a - b."""
    if not a or not b:
        return float("nan")
    obs = abs(sum(a) / len(a) - sum(b) / len(b))
    pool = a + b
    rng = random.Random(seed)
    hits = 0
    for _ in range(n):
        rng.shuffle(pool)
        x, y = pool[:len(a)], pool[len(a):]
        if abs(sum(x) / len(x) - sum(y) / len(y)) >= obs - 1e-12:
            hits += 1
    return (hits + 1) / (n + 1)


def analyse(conn, experiment_id: int, *, permutations: int = 5000) -> dict:
    exp = conn.execute("SELECT * FROM offer_experiments WHERE id=?", (experiment_id,)).fetchone()
    if exp is None:
        raise ValueError("Experiment not found.")
    rows = _outcomes(conn, exp)
    out = {"experiment": dict(exp), "finished": date.today().isoformat() >= exp["ends_at"], "metrics": {}}
    for metric in ("units", "spend", "basket"):
        a = [float(r[metric]) for r in rows if r["grp"] == "offer"]
        b = [float(r[metric]) for r in rows if r["grp"] == "control"]
        ma = sum(a) / len(a) if a else 0.0
        mb = sum(b) / len(b) if b else 0.0
        out["metrics"][metric] = {
            "offer_n": len(a), "control_n": len(b), "offer_mean": round(ma, 3), "control_mean": round(mb, 3),
            "uplift_per_customer": round(ma - mb, 3),
            "uplift_pct": round((ma - mb) / mb * 100, 1) if mb else None,
            "p_value": round(_perm_test(a, b, permutations), 4)}
    used = conn.execute(
        """SELECT COUNT(DISTINCT u.rule_id) FROM promotion_usage u JOIN offer_assignments a ON a.rule_id=u.rule_id
           WHERE a.experiment_id=?""", (experiment_id,)).fetchone()[0]
    out["offers_used"] = used
    by_seg = {}
    for r in rows:
        s = by_seg.setdefault(r["segment"] or "-", {"offer": [], "control": []})
        s[r["grp"]].append(float(r["units"]))
    out["by_segment"] = {k: {"offer_mean_units": round(sum(v["offer"]) / len(v["offer"]), 3) if v["offer"] else None,
                             "control_mean_units": round(sum(v["control"]) / len(v["control"]), 3) if v["control"] else None,
                             "n": len(v["offer"]) + len(v["control"])} for k, v in by_seg.items()}
    return out


def results_table(conn) -> list[dict]:
    """One line per experiment for the report catalogue."""
    rows = []
    for e in list_experiments(conn):
        r = analyse(conn, e["id"], permutations=2000)["metrics"]["units"]
        rows.append({"experiment": e["name"], "from": e["starts_at"], "to": e["ends_at"],
                     "offer_customers": r["offer_n"], "control_customers": r["control_n"],
                     "units_offer_avg": r["offer_mean"], "units_control_avg": r["control_mean"],
                     "extra_units_per_customer": r["uplift_per_customer"], "p_value": r["p_value"]})
    return rows


def config_of(rule_row) -> dict:
    try:
        return json.loads(rule_row["config_json"])
    except Exception:
        return {}


# ---------------------------------------------------------------------------
# Shop-wide promotions (bundles, multi-buys): before / during comparison
# ---------------------------------------------------------------------------

def _rule_products(conn, cfg: dict) -> list[int]:
    ids = set(cfg.get("products") or []) | set(cfg.get("get_products") or [])
    ids |= {int(i["product"]) for i in (cfg.get("items") or []) if "product" in i}
    for cat in cfg.get("categories") or []:
        ids |= {r[0] for r in conn.execute("SELECT id FROM products WHERE category=?", (cat,))}
    return sorted(ids)


def rule_uplift(conn, rule_id: int, *, as_of: str | None = None) -> dict:
    """Average daily units of the promoted products DURING the promotion vs
    the same number of days just BEFORE it (and the same days last year when
    there is history). This is the real-shop measurement of the "uplift"
    Objective 4 had to assume (0-20%).

    It is not a controlled test - weather, festivals and stock-outs also
    move sales - so the report shows both comparisons and flags festival
    days. Customer-only offers should use create()/analyse() instead."""
    r = conn.execute("SELECT * FROM promotion_rules WHERE id=?", (rule_id,)).fetchone()
    if r is None:
        raise ValueError("Promotion not found.")
    cfg = config_of(r)
    products = _rule_products(conn, cfg)
    today = date.fromisoformat((as_of or date.today().isoformat())[:10])
    start = date.fromisoformat((r["starts_at"] or r["created_at"] or today.isoformat())[:10])
    end = min(date.fromisoformat(r["ends_at"][:10]) if r["ends_at"] else today, today)
    days = (end - start).days + 1
    if days < 1 or not products:
        return {"rule": r["name"], "kind": r["kind"], "days": max(days, 0), "products": len(products),
                "note": "The promotion hasn't run yet or has no products."}
    ph = ",".join("?" * len(products))

    def units(a: date, b: date) -> float:
        q = conn.execute(
            f"""SELECT COALESCE(SUM(ii.qty),0) FROM invoice_items ii JOIN invoices i ON i.id=ii.invoice_id
                WHERE ii.product_id IN ({ph}) AND i.voided=0 AND date(i.datetime) BETWEEN ? AND ?""",
            (*products, a.isoformat(), b.isoformat())).fetchone()[0]
        return float(q or 0)

    during = units(start, end) / days
    before = units(start - timedelta(days=days), start - timedelta(days=1)) / days
    ly_a, ly_b = start - timedelta(days=364), end - timedelta(days=364)
    last_year = units(ly_a, ly_b) / days
    has_ly = conn.execute("SELECT 1 FROM invoices WHERE date(datetime) <= ? LIMIT 1", (ly_a.isoformat(),)).fetchone()
    used = conn.execute("SELECT COUNT(*) FROM promotion_usage WHERE rule_id=? AND reversed=0", (rule_id,)).fetchone()[0]
    festival = []
    try:
        from .. import calendar_sl
        d = start
        while d <= end:
            if calendar_sl.is_festival_window(d):
                festival.append(d.isoformat())
            d += timedelta(days=1)
    except Exception:
        festival = []
    return {"rule": r["name"], "kind": r["kind"], "from": start.isoformat(), "to": end.isoformat(), "days": days,
            "products": len(products), "times_used": used,
            "daily_units_during": round(during, 2), "daily_units_before": round(before, 2),
            "uplift_vs_before_pct": round((during - before) / before * 100, 1) if before else None,
            "daily_units_same_days_last_year": round(last_year, 2) if has_ly else None,
            "uplift_vs_last_year_pct": round((during - last_year) / last_year * 100, 1) if has_ly and last_year else None,
            "festival_days_in_window": len(festival)}


def promotion_uplift_table(conn) -> list[dict]:
    rows = []
    for r in conn.execute("SELECT id FROM promotion_rules WHERE customer_only=0 ORDER BY id DESC"):
        res = rule_uplift(conn, r[0])
        if res.get("days"):
            rows.append(res)
    return rows
