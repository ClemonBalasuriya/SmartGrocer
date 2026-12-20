"""Offline field test report (3.2, Objective 6b) - management layer.

The offline-first design is tested automatically (tests/test_offline_sync*),
but the thesis needs evidence from the real shop: a Cashier Till that
loses its network during trading, keeps selling, and reconciles when the
network returns. The physical part (unplugging the cable / turning off
the Wi-Fi during real sales) must be done at the shop - see
the field-test protocol (kept with the research documents). This module produces the measurements.

Inputs: the Cashier Till's offline mirror database (offline_mirror_*.db,
holding _offline_outbox) and the Main Till's database.

Measured (for a time window, default: everything in the outbox):
  - sales made offline, and how many reached the Main Till (synced),
    are still waiting (pending/failed) or need a person (review)
  - how long each sale waited before it reached the Main Till
  - duplicates: each offline sale's txn_uuid must appear on the Main
    Till exactly once (the database refuses a second copy - this checks it)
  - missing: synced sales not found on the Main Till (must be zero)
  - reconciliation: quantities per sale in the queued command vs the
    invoice lines on the Main Till, and the till's own offline total vs the
    Main Till's total for the same sale
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from statistics import median


def _dt(s):
    try:
        return datetime.fromisoformat(str(s)[:19])
    except (TypeError, ValueError):
        return None


def report(mirror_path: str | Path, main_conn, *, start: str | None = None, end: str | None = None) -> dict:
    mpath = Path(mirror_path)
    if not mpath.exists():
        raise FileNotFoundError(f"No offline mirror database at {mpath}")
    mc = sqlite3.connect(f"file:{mpath}?mode=ro", uri=True)
    mc.row_factory = sqlite3.Row
    try:
        cols = {r[1] for r in mc.execute("PRAGMA table_info(_offline_outbox)")}
        if "kind" not in cols:
            raise ValueError("This mirror database has no command outbox (made by a version before core-hardening).")
        sql = "SELECT * FROM _offline_outbox WHERE kind='sale'"
        params: list = []
        if start:
            sql += " AND queued_at >= ?"
            params.append(start)
        if end:
            sql += " AND queued_at <= ?"
            params.append(end + "T23:59:59" if len(end) == 10 else end)
        rows = mc.execute(sql + " ORDER BY id", params).fetchall()
        local_totals = {}
        try:
            for r in mc.execute("SELECT uuid, net_total FROM invoices"):
                local_totals[r["uuid"]] = r["net_total"]
        except sqlite3.Error:
            pass
    finally:
        mc.close()

    status_counts: dict[str, int] = {}
    waits, problems, per_sale = [], [], []
    duplicates = missing = qty_mismatch = total_mismatch = 0
    for r in rows:
        status_counts[r["status"]] = status_counts.get(r["status"], 0) + 1
        payload = json.loads(r["payload_json"] or "{}")
        uid = r["txn_uuid"] or payload.get("txn_uuid")
        q, s = _dt(r["queued_at"]), _dt(r["synced_at"])
        if q and s:
            waits.append((s - q).total_seconds())
        found = main_conn.execute("SELECT id, invoice_no, net_total FROM invoices WHERE uuid=?", (uid,)).fetchall()
        line = {"txn_uuid": uid, "status": r["status"], "queued_at": r["queued_at"], "synced_at": r["synced_at"],
                "local_invoice_no": payload.get("local_invoice_no"), "main_invoice_no": r["main_ref"],
                "attempts": r["attempts"], "check": "ok"}
        if len(found) > 1:
            duplicates += 1
            line["check"] = "DUPLICATE on Main Till"
        if r["status"] == "synced":
            if not found:
                missing += 1
                line["check"] = "MISSING on Main Till"
            else:
                want = round(sum(float(c["qty"]) for c in payload.get("cart", [])), 3)
                got = main_conn.execute("SELECT COALESCE(SUM(qty),0) FROM invoice_items WHERE invoice_id=?",
                                        (found[0]["id"],)).fetchone()[0]
                if abs(float(got) - want) > 1e-6:
                    qty_mismatch += 1
                    line["check"] = f"quantity differs (till {want:g}, main {float(got):g})"
                lt = local_totals.get(uid)
                if lt is not None and abs(float(lt) - float(found[0]["net_total"])) > 0.005:
                    total_mismatch += 1
                    line["check"] = (f"total differs (till {float(lt):,.2f}, main {float(found[0]['net_total']):,.2f}) - "
                                     "usually a price or offer changed on the Main Till while offline")
        if r["status"] == "review":
            problems.append({"txn_uuid": uid, "error": r["last_error"]})
        per_sale.append(line)
    n = len(rows)
    first = min((r["queued_at"] for r in rows), default=None)
    last = max((r["queued_at"] for r in rows), default=None)
    return {
        "mirror": str(mpath), "window": {"start": start or first, "end": end or last},
        "offline_sales": n, "status": status_counts,
        "synced": status_counts.get("synced", 0),
        "waiting": sum(status_counts.get(k, 0) for k in ("pending", "processing", "failed")),
        "review": status_counts.get("review", 0),
        "retries": sum(1 for r in rows if (r["attempts"] or 0) > 1),
        "wait_seconds": {"median": round(median(waits), 1) if waits else None,
                         "max": round(max(waits), 1) if waits else None},
        "duplicates": duplicates, "missing": missing, "quantity_mismatches": qty_mismatch,
        "total_mismatches": total_mismatch,
        "passed": n > 0 and duplicates == 0 and missing == 0 and qty_mismatch == 0
                  and status_counts.get("review", 0) == 0
                  and sum(status_counts.get(k, 0) for k in ("pending", "processing", "failed")) == 0,
        "problems": problems, "sales": per_sale,
    }


def as_text(rep: dict) -> str:
    lines = [
        "SMARTGROCER OFFLINE FIELD TEST", "=" * 40,
        f"Window: {rep['window']['start']} -> {rep['window']['end']}",
        f"Sales made while offline : {rep['offline_sales']}",
        f"Reached the Main Till    : {rep['synced']}",
        f"Still waiting            : {rep['waiting']}",
        f"Need review              : {rep['review']}",
        f"Needed a retry           : {rep['retries']}",
        f"Wait before sync (median / max seconds): {rep['wait_seconds']['median']} / {rep['wait_seconds']['max']}",
        f"Duplicates on Main Till  : {rep['duplicates']}",
        f"Missing on Main Till     : {rep['missing']}",
        f"Quantity mismatches      : {rep['quantity_mismatches']}",
        f"Total mismatches         : {rep['total_mismatches']}",
        "", "RESULT: " + ("PASSED" if rep["passed"] else "NOT PASSED - see the lines below"), "",
    ]
    for s in rep["sales"]:
        if s["check"] != "ok" or s["status"] != "synced":
            lines.append(f"  {s['local_invoice_no'] or s['txn_uuid']}: {s['status']} - {s['check']}")
    for p in rep["problems"]:
        lines.append(f"  review: {p['txn_uuid']} - {p['error']}")
    return "\n".join(lines)
