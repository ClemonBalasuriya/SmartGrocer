"""Rehearse the SmartGrocer upgrade on a COPY of a shop database.

    python scripts/rehearse_upgrade.py path/to/COPY_of_smartgrocer.db

Makes its own temporary copy of the file you give (so even that copy is left as it was),
upgrades it with db.init_db, and prints the key figures before and after. Exit code 1 if
anything that must not change did change.
"""
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from smartgrocer import db, ledger  # noqa: E402


def figures(path: Path) -> dict:
    c = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        q = lambda sql: c.execute(sql).fetchone()[0]  # noqa: E731
        return {"invoices": q("SELECT COUNT(*) FROM invoices"),
                "invoice lines": q("SELECT COUNT(*) FROM invoice_items"),
                "sales total": round(q("SELECT COALESCE(SUM(net_total),0) FROM invoices WHERE voided=0"), 2),
                "stock on hand": round(q("SELECT COALESCE(SUM(qty_remaining),0) FROM stock_batches"), 3),
                "customer credit": round(q("SELECT COALESCE(SUM(credit_balance),0) FROM customers"), 2),
                "products": q("SELECT COUNT(*) FROM products"), "staff": q("SELECT COUNT(*) FROM staff"),
                "integrity": q("PRAGMA integrity_check")}
    finally:
        c.close()


def main(src: str) -> int:
    src_path = Path(src)
    tmp = Path(tempfile.mkdtemp()) / "rehearsal.db"
    shutil.copy2(src_path, tmp)
    for extra in ("-wal", "-shm"):
        if Path(str(src_path) + extra).exists():
            shutil.copy2(str(src_path) + extra, str(tmp) + extra)
    before = figures(tmp)
    conn = db.get_conn(tmp)
    db.init_db(conn)
    version = db.schema_version(conn)
    try:
        recon = ledger.reconcile(conn)
        ledger_ok = not recon if isinstance(recon, (list, dict)) else bool(recon)
    except Exception as e:  # report, don't hide
        ledger_ok = f"error: {e}"
    try:   # 3.6: every amount must equal its integer-cents twin
        from smartgrocer import cents
        ca = cents.audit(conn)
        cents_line = (f"{ca['checked']} amounts, {len(ca['mismatches'])} cents mismatches, "
                      f"{len(ca['sub_cent'])} with fractions of a cent")
        cents_ok = ca["ok"]
    except Exception as e:  # noqa: BLE001
        cents_line, cents_ok = f"error: {e}", False
    conn.close()
    after = figures(tmp)
    bad = [k for k in before if k not in ("staff",) and before[k] != after[k]]
    print(f"Rehearsal copy: {tmp}\nSchema version after upgrade: {version}")
    for k in before:
        flag = "  <-- CHANGED" if k in bad else ""
        print(f"  {k:<16} {before[k]!s:>16}  ->  {after[k]!s:<16}{flag}")
    print(f"  stock ledger reconciles: {ledger_ok}")
    print(f"  integer cents: {cents_line}")
    if not cents_ok:
        bad.append("cents")
    print("RESULT:", "OK - safe to upgrade" if not bad else "STOP - figures changed, do not upgrade")
    return 1 if bad else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
