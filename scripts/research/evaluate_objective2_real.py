"""Objective 2 on REAL shop batches (3.2).

The thesis evaluated the urgency score on semi-synthetic batches (real
sales speed, simulated expiry and waste; AUC 0.6937 vs 0.6449, p = 0.0033).
Once the shop records expiry dates and write-offs (version 3.2), this
script repeats the comparison on real batch outcomes:

  Method 1  expiry only      score = Se
  Method 2  urgency score    U = 0.5*Se + 0.3*Sv + 0.2*Sm   (promotions.py, unchanged)

For each finished batch (expired, or sold out after the checkpoint) the
scores are computed AS THEY WOULD HAVE BEEN at a checkpoint before expiry
(default: 7 days before, the "warning" tier), using only sales up to that
day. Outcome: wasted = more than 10% of the received quantity written off
or left unsold at expiry (waste.batch_outcomes, the thesis definition).

Reports AUC for both methods (Mann-Whitney) and a paired permutation test
of the AUC difference. By default only EXACT expiry dates are used (typed
from the pack, QR code, or manufacture date + shelf life); estimated dates
can be included with --all-sources and are reported separately.

Usage (on a COPY of the shop database, or an anonymised research export):
    python scripts/research/evaluate_objective2_real.py path/to/copy.db [--checkpoint-days 7]
        [--all-sources] [--permutations 5000] [--json out.json]

The live shop database is opened read-only.

Limitations to state in any write-up: margins use today's prices (no
price history before 3.0); sales speed counts only recorded sales; the
number of wasted batches is small until several months of records exist
(~3 months for short-life items such as bread and milk, ~6 months for
medium-life items).
"""

from __future__ import annotations

import argparse
import json
import random
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from smartgrocer import promotions, waste  # noqa: E402

MIN_EACH_CLASS = 20


def auc(scores: list[float], labels: list[int]) -> float:
    """Mann-Whitney AUC with average ranks for ties."""
    pairs = sorted(zip(scores, labels))
    n_pos = sum(labels)
    n_neg = len(labels) - n_pos
    if n_pos == 0 or n_neg == 0:
        return float("nan")
    ranks = [0.0] * len(pairs)
    i = 0
    while i < len(pairs):
        j = i
        while j + 1 < len(pairs) and pairs[j + 1][0] == pairs[i][0]:
            j += 1
        r = (i + j) / 2 + 1
        for k in range(i, j + 1):
            ranks[k] = r
        i = j + 1
    rank_pos = sum(r for r, (_, y) in zip(ranks, pairs) if y == 1)
    return (rank_pos - n_pos * (n_pos + 1) / 2) / (n_pos * n_neg)


def paired_permutation(s1, s2, labels, n=5000, seed=42) -> float:
    """p-value (two-sided) for AUC(s2) - AUC(s1), swapping the two methods'
    scores per batch at random."""
    obs = auc(s2, labels) - auc(s1, labels)
    rng = random.Random(seed)
    hits = 0
    for _ in range(n):
        a, b = [], []
        for x, y in zip(s1, s2):
            if rng.random() < 0.5:
                a.append(x); b.append(y)
            else:
                a.append(y); b.append(x)
        if abs(auc(b, labels) - auc(a, labels)) >= abs(obs) - 1e-12:
            hits += 1
    return (hits + 1) / (n + 1)


def _stock_at(conn, batch_id: int, qty_received: float, day: str) -> float | None:
    """Batch stock at the END of `day` from the ledger (None if no ledger then)."""
    first = conn.execute("SELECT MIN(substr(at,1,10)) FROM stock_movements WHERE batch_id=?", (batch_id,)).fetchone()[0]
    if first is None:
        return None
    q = conn.execute("SELECT COALESCE(SUM(qty_change),0) FROM stock_movements WHERE batch_id=? AND reason<>'receive' "
                     "AND substr(at,1,10) <= ?", (batch_id, day)).fetchone()[0]
    return float(qty_received) + float(q)


def build_rows(conn, checkpoint_days: int = 7, all_sources: bool = False, as_of: str | None = None) -> list[dict]:
    outcomes = [o for o in waste.batch_outcomes(conn, as_of, exact_only=not all_sources)
                if o["label"] in ("wasted", "ok", "sold_out")]
    margin = promotions._margin_scores(conn)
    shelf = promotions._shelf_life_map(conn, sorted({o["product_id"] for o in outcomes}))
    rows = []
    cache: dict[str, tuple[dict, dict]] = {}
    for o in outcomes:
        exp = date.fromisoformat(o["expiry_date"])
        cp = max(date.fromisoformat(o["received_date"]), exp - timedelta(days=checkpoint_days))
        left = _stock_at(conn, o["id"], o["qty_received"], cp.isoformat())
        if left is None or left <= 1e-9:
            continue   # no ledger then, or already sold out - nothing to decide at the checkpoint
        key = cp.isoformat()
        if key not in cache:
            pids = sorted({x["product_id"] for x in outcomes})
            cache[key] = (promotions._velocity_map(conn, pids, 7, cp), promotions._velocity_map(conn, pids, 90, cp))
        recent, hist = cache[key]
        # --- the formula exactly as in promotions.compute_promotions ---
        days_to_expiry = (exp - cp).days
        sl = shelf[o["product_id"]]
        se = max(0.0, min(1.0, 1 - max(days_to_expiry, 0) / sl)) if sl > 0 else 1.0
        if days_to_expiry <= 0:
            se = 1.0
        rv, hv = recent[o["product_id"]], hist[o["product_id"]]
        if hv <= 1e-6:
            sv = 1.0 if rv <= 1e-6 else 0.0
        else:
            sv = max(0.0, min(1.0, 1 - rv / hv))
        sm = margin.get(o["product_id"], 0.5)
        u = 0.5 * se + 0.3 * sv + 0.2 * sm
        rows.append({"batch_id": o["id"], "product": o["name_en"], "checkpoint": key, "expiry": o["expiry_date"],
                     "expiry_source": o["expiry_source"], "exact": o["exact"], "se": round(se, 4),
                     "sv": round(sv, 4), "sm": round(sm, 4), "urgency": round(u, 4),
                     "wasted": 1 if o["label"] == "wasted" else 0, "wasted_share": o["wasted_share"]})
    return rows


def evaluate(rows: list[dict], permutations: int = 5000) -> dict:
    labels = [r["wasted"] for r in rows]
    s1 = [r["se"] for r in rows]
    s2 = [r["urgency"] for r in rows]
    n_pos = sum(labels)
    res = {"batches": len(rows), "wasted": n_pos, "not_wasted": len(rows) - n_pos,
           "auc_expiry_only": round(auc(s1, labels), 4), "auc_urgency": round(auc(s2, labels), 4)}
    res["auc_difference"] = round(res["auc_urgency"] - res["auc_expiry_only"], 4) if n_pos and len(rows) - n_pos else None
    res["p_value"] = round(paired_permutation(s1, s2, labels, permutations), 4) if res["auc_difference"] is not None else None
    res["enough_data"] = n_pos >= MIN_EACH_CLASS and (len(rows) - n_pos) >= MIN_EACH_CLASS
    if not res["enough_data"]:
        res["note"] = (f"Fewer than {MIN_EACH_CLASS} batches in a class - keep recording expiry dates and "
                       "write-offs and run this again later; treat the numbers as indicative only.")
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("db")
    ap.add_argument("--checkpoint-days", type=int, default=7)
    ap.add_argument("--all-sources", action="store_true", help="also use estimated expiry dates")
    ap.add_argument("--permutations", type=int, default=5000)
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    conn = sqlite3.connect(f"file:{Path(a.db).resolve()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    out = {"exact_only": evaluate(build_rows(conn, a.checkpoint_days, False), a.permutations)}
    if a.all_sources:
        out["all_sources"] = evaluate(build_rows(conn, a.checkpoint_days, True), a.permutations)
    print(json.dumps(out, indent=2))
    if a.json:
        Path(a.json).write_text(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
