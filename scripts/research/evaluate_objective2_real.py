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

from smartgrocer.intelligence.research_eval import (  # noqa: E402,F401
    MIN_EACH_CLASS, auc, build_rows, evaluate, paired_permutation)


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
