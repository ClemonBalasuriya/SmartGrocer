"""
SmartGrocer - purchase documents / GRN (Phase 8, Dec 2026).

A delivery from a supplier usually has several items on one supplier
invoice. `receive_purchase` records it as ONE document - a GRN number
(GRN0000001...), the supplier's own invoice number, the lines and the
total - and creates a stock batch per line through pos.receive_stock, so
FIFO, expiry tracking and the stock ledger work exactly as before. The
single-item "Receive Stock" dialog keeps working unchanged.

Payment for the whole delivery: 'cash' (paid now), 'credit' (owed - raises
the supplier's payable balance by the total) or 'cheque' (paid by one
cheque - one reminder for the cheque's date and total).
"""

from __future__ import annotations

import uuid
from datetime import datetime

from . import money as m
from . import pos as pos_module
from . import suppliers as suppliers_module

SCHEMA = """
CREATE TABLE IF NOT EXISTS purchases (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    grn_no               TEXT UNIQUE NOT NULL,
    uuid                 TEXT UNIQUE NOT NULL,
    supplier_id          INTEGER NOT NULL REFERENCES suppliers(id),
    supplier_invoice_no  TEXT,
    received_at          TEXT NOT NULL,
    staff_id             INTEGER REFERENCES staff(id),
    payment_method       TEXT NOT NULL,
    total                REAL NOT NULL,
    note                 TEXT
);
CREATE TABLE IF NOT EXISTS purchase_items (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    purchase_id  INTEGER NOT NULL REFERENCES purchases(id),
    product_id   INTEGER NOT NULL REFERENCES products(id),
    batch_id     INTEGER REFERENCES stock_batches(id),
    qty          REAL NOT NULL,
    cost_price   REAL NOT NULL,
    line_total   REAL NOT NULL,
    expiry_date  TEXT
);
CREATE INDEX IF NOT EXISTS idx_purchases_supplier ON purchases(supplier_id, received_at);
CREATE INDEX IF NOT EXISTS idx_purchaseitems_purchase ON purchase_items(purchase_id);
CREATE INDEX IF NOT EXISTS idx_purchaseitems_product ON purchase_items(product_id);
"""


def ensure_schema(conn) -> None:
    conn.executescript(SCHEMA)


def _next_grn_no(conn) -> str:
    row = conn.execute("SELECT grn_no FROM purchases ORDER BY id DESC LIMIT 1").fetchone()
    n = int(row["grn_no"].replace("GRN", "")) + 1 if row else 1
    return f"GRN{n:07d}"


def receive_purchase(conn, *, supplier_id: int, lines: list[dict], payment_method: str = "cash",
                     supplier_invoice_no: str = "", staff_id: int | None = None, cheque_number: str = "",
                     cheque_date: str | None = None, note: str = "", po_id: int | None = None,
                     commit: bool = True, supplier_invoice_amount: float | None = None) -> int:
    """lines: [{"product_id", "qty", "cost_price", "expiry_date" (optional), "mfg_date" (optional)}].
    Returns the purchase id. The same supplier invoice number can't be
    entered twice for one supplier (3.0)."""
    if payment_method not in ("cash", "credit", "cheque", "consignment"):
        raise ValueError("Payment must be cash, credit, cheque or consignment.")
    if not lines:
        raise ValueError("Add at least one item to the delivery.")
    if suppliers_module.get_supplier(conn, supplier_id) is None:
        raise ValueError("Choose the supplier this delivery came from.")
    inv_no = (supplier_invoice_no or "").strip()
    if inv_no and conn.execute(
            "SELECT grn_no FROM purchases WHERE supplier_id=? AND UPPER(TRIM(supplier_invoice_no))=UPPER(?)",
            (supplier_id, inv_no)).fetchone():
        raise ValueError(f"Supplier invoice {inv_no} was already entered for this supplier.")
    clean = []
    for ln in lines:
        if conn.execute("SELECT 1 FROM products WHERE id=?", (ln["product_id"],)).fetchone() is None:
            raise ValueError(f"Unknown product id {ln['product_id']}.")
        qty, cost = m.qty(ln["qty"]), m.money(ln["cost_price"])
        if qty <= 0 or cost < 0:
            raise ValueError("Each line needs a quantity above zero and a cost of zero or more.")
        if ln.get("expiry_date"):
            datetime.strptime(ln["expiry_date"], "%Y-%m-%d")
        if ln.get("mfg_date"):
            datetime.strptime(ln["mfg_date"], "%Y-%m-%d")
        clean.append((ln["product_id"], qty, cost, ln.get("expiry_date") or None, ln.get("mfg_date") or None,
                      ln.get("expiry_period_days"), ln.get("lot_no"), ln.get("expiry_source"), ln.get("marked_price")))
    total = m.total(m.mul(c[1], c[2]) for c in clean)
    try:
        return _write_purchase(conn, supplier_id, clean, total, payment_method, inv_no, staff_id, cheque_number,
                               cheque_date, note, po_id, commit, supplier_invoice_amount)
    except BaseException:
        conn.rollback()
        raise


def _write_purchase(conn, supplier_id, clean, total, payment_method, supplier_invoice_no, staff_id, cheque_number,
                    cheque_date, note, po_id, commit, supplier_invoice_amount=None) -> int:
    """All lines of one delivery are saved together or not at all (3.0)."""
    grn_no = _next_grn_no(conn)
    now = datetime.now().isoformat(timespec="seconds")
    cur = conn.execute(
        """INSERT INTO purchases (grn_no, uuid, supplier_id, supplier_invoice_no, received_at, staff_id,
           payment_method, total, note) VALUES (?,?,?,?,?,?,?,?,?)""",
        (grn_no, uuid.uuid4().hex, supplier_id, (supplier_invoice_no or "").strip() or None, now, staff_id,
         payment_method, total, (note or "").strip() or None),
    )
    purchase_id = cur.lastrowid
    first_batch = None
    for product_id, qty, cost, expiry, mfg, period, lot, src, marked in clean:
        # Each line becomes a batch. Credit is raised per line (it adds up to
        # the total); a cheque is recorded once for the whole delivery below.
        # receive_stock decides the expiry (typed / QR / mfg+shelf life /
        # period / default) - see expiry.py.
        batch_id = pos_module.receive_stock(
            conn, product_id=product_id, qty=qty, cost_price=cost, expiry_date=expiry,
            supplier_id=supplier_id, batch_no=grn_no,
            payment_method=payment_method if payment_method in ("credit", "consignment") else "cash", commit=False,
            mfg_date=mfg, expiry_period_days=period, lot_no=lot, expiry_source=src, marked_price=marked,
        )
        first_batch = first_batch or batch_id
        expiry = conn.execute("SELECT expiry_date FROM stock_batches WHERE id=?", (batch_id,)).fetchone()[0]
        conn.execute(
            """INSERT INTO purchase_items (purchase_id, product_id, batch_id, qty, cost_price, line_total, expiry_date)
               VALUES (?,?,?,?,?,?,?)""",
            (purchase_id, product_id, batch_id, qty, cost, m.mul(qty, cost), expiry),
        )
    if payment_method == "cheque":
        suppliers_module.record_purchase_payment(
            conn, supplier_id=supplier_id, batch_id=first_batch, amount=total, method="cheque",
            cheque_number=cheque_number, cheque_date=cheque_date, commit=False,
        )
    if po_id is not None:
        conn.execute("UPDATE purchases SET po_id=? WHERE id=?", (po_id, purchase_id))
    if supplier_invoice_amount not in (None, ""):
        # 3.4: the total printed on the supplier's invoice, checked against what was received (finance.py)
        conn.execute("UPDATE purchases SET supplier_invoice_amount=? WHERE id=?",
                     (m.money(supplier_invoice_amount), purchase_id))
    if commit:
        conn.commit()
    return purchase_id


def list_purchases(conn, since: str, until: str, supplier_id: int | None = None) -> list:
    sql = """SELECT p.*, s.name supplier_name, (SELECT COUNT(*) FROM purchase_items i WHERE i.purchase_id=p.id) n_lines
             FROM purchases p JOIN suppliers s ON s.id=p.supplier_id WHERE p.received_at >= ? AND p.received_at < ?"""
    params: list = [since, until]
    if supplier_id is not None:
        sql += " AND p.supplier_id=?"
        params.append(supplier_id)
    return conn.execute(sql + " ORDER BY p.received_at DESC", params).fetchall()


def cost_history(conn, product_id: int, limit: int = 20) -> list:
    """What this product cost on each delivery, newest first (from every batch, GRN or not)."""
    return conn.execute(
        """SELECT b.received_date, b.cost_price, b.qty_received, s.name supplier_name, b.batch_no
           FROM stock_batches b LEFT JOIN suppliers s ON s.id=b.supplier_id
           WHERE b.product_id=? ORDER BY b.received_date DESC, b.id DESC LIMIT ?""",
        (product_id, limit),
    ).fetchall()
