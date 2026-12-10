"""
Upgrading a real shop's database. tests/fixtures/pre_v2_shop.db was made by
SmartGrocer as it was before December 2026 (commit 9bc1dd7) and holds
sales, stock and customer credit. Opening it with today's code must keep
every figure and leave a fully working, consistent database.
"""
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from smartgrocer import db, ledger, pos

FIXTURE = Path(__file__).parent / "fixtures" / "pre_v2_shop.db"


def _figures(conn):
    q = lambda s: conn.execute(s).fetchone()[0]
    return {"invoices": q("SELECT COUNT(*) FROM invoices"), "items": q("SELECT COUNT(*) FROM invoice_items"),
            "sales": round(q("SELECT SUM(net_total) FROM invoices WHERE voided=0"), 2),
            "stock": round(q("SELECT SUM(qty_remaining) FROM stock_batches"), 3),
            "credit": round(q("SELECT SUM(credit_balance) FROM customers"), 2)}


def test_old_database_upgrades_without_changing_any_figure():
    path = Path(tempfile.mkdtemp()) / "shop.db"
    shutil.copy(FIXTURE, path)
    raw = sqlite3.connect(path)
    before = _figures(raw)
    raw.close()
    conn = db.get_conn(path)
    db.init_db(conn)
    assert _figures(conn) == before
    assert db.schema_version(conn) == db.SCHEMA_VERSION
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert ledger.reconcile(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM invoices WHERE uuid IS NULL").fetchone()[0] == 0
    assert all(r[0].startswith("pbkdf2_sha256$") for r in conn.execute("SELECT pin FROM staff"))
    db.init_db(conn)  # running it again changes nothing
    assert _figures(conn) == before
    pid = conn.execute("SELECT product_id FROM stock_batches WHERE qty_remaining >= 1 LIMIT 1").fetchone()[0]
    sale = pos.create_invoice(conn, 1, [pos.CartLine(product_id=pid, qty=1)])
    assert sale.invoice_no and ledger.reconcile(conn) == []
