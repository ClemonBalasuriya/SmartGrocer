"""
SmartGrocer - stock movement ledger (Phase 4, Dec 2026).

Every change to stock on hand is recorded as one row in `stock_movements`
(product, batch, signed quantity, reason, reference, time). Stock on hand
can then be proven: for every batch, the sum of its movements equals its
`qty_remaining`. `reconcile()` checks exactly that.

How rows get written: database TRIGGERS on `stock_batches` (created in
db._migrate) insert the movement whenever a batch is created, its
quantity changes, or it is deleted. Because the database itself does it,
no code path can forget - the till, a Cashier Till over the LAN, an
offline sale replayed later, a script.

What a trigger can't know is WHY the quantity changed, so each code path
labels its change in the same statement with `label_sql()` / `label_params()`:

    conn.execute("UPDATE stock_batches SET qty_remaining = qty_remaining - ?"
                 + ledger.label_sql() + " WHERE id=?",
                 (qty, *ledger.label_params("sale", txn_uuid), batch_id))

A change made without a label is still recorded, with reason 'unlabelled',
so it shows up in the ledger and can be traced.
"""

from __future__ import annotations

import sqlite3
import uuid

REASONS = (
    "opening",          # balance carried in when the ledger was switched on
    "receive",          # goods received (GRN / add product with opening stock)
    "sale",
    "void",             # sale cancelled, stock returned
    "return",           # customer return
    "supplier_return",  # sent back to the supplier
    "count",            # stock-take variance
    "adjust",           # manual correction with a reason
    "waste",            # expired / damaged / written off
    "deactivate",       # product removed from sale
    "unlabelled",
    "batch_deleted",
)


def label_sql() -> str:
    """Extra SET clause that labels a stock_batches UPDATE for the ledger."""
    return ", change_reason=?, change_ref=?, change_token=?"


def label_params(reason: str, ref: str | None = None) -> tuple:
    if reason not in REASONS:
        raise ValueError(f"Unknown stock movement reason: {reason}")
    return (reason, ref, uuid.uuid4().hex)


def movements(conn, product_id: int | None = None, limit: int = 500) -> list:
    sql = """SELECT m.*, p.name_en FROM stock_movements m JOIN products p ON p.id=m.product_id"""
    params: tuple = ()
    if product_id is not None:
        sql += " WHERE m.product_id=?"
        params = (product_id,)
    sql += " ORDER BY m.id DESC LIMIT ?"
    return conn.execute(sql, (*params, limit)).fetchall()


def reconcile(conn) -> list[dict]:
    """Batches whose movement total doesn't match their recorded quantity.
    An empty list means stock on hand is fully explained by the ledger."""
    rows = conn.execute(
        """SELECT b.id batch_id, b.product_id, b.qty_remaining,
                  COALESCE((SELECT ROUND(SUM(qty_change), 3) FROM stock_movements m WHERE m.batch_id=b.id), 0) ledger_qty
           FROM stock_batches b"""
    ).fetchall()
    return [
        {"batch_id": r["batch_id"], "product_id": r["product_id"],
         "qty_remaining": r["qty_remaining"], "ledger_qty": r["ledger_qty"]}
        for r in rows if abs((r["qty_remaining"] or 0) - (r["ledger_qty"] or 0)) > 0.0005
    ]


def summary_by_reason(conn, since: str, until: str) -> list:
    """Units and value at cost moved per reason in a date range (for reports)."""
    return conn.execute(
        """SELECT m.reason, ROUND(SUM(m.qty_change),3) qty,
                  ROUND(SUM(m.qty_change * COALESCE(b.cost_price, p.cost_price)),2) value_at_cost
           FROM stock_movements m JOIN products p ON p.id=m.product_id
           LEFT JOIN stock_batches b ON b.id=m.batch_id
           WHERE m.at >= ? AND m.at < ? GROUP BY m.reason ORDER BY m.reason""",
        (since, until),
    ).fetchall()


TRIGGERS_SQL = """
CREATE TRIGGER IF NOT EXISTS trg_stock_ledger_insert AFTER INSERT ON stock_batches
WHEN NEW.qty_remaining <> 0
BEGIN
    INSERT INTO stock_movements (product_id, batch_id, qty_change, reason, ref, at)
    VALUES (NEW.product_id, NEW.id, ROUND(NEW.qty_remaining, 3), COALESCE(NEW.change_reason, 'receive'),
            COALESCE(NEW.change_ref, NEW.batch_no), strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime'));
END;

CREATE TRIGGER IF NOT EXISTS trg_stock_ledger_update AFTER UPDATE OF qty_remaining ON stock_batches
WHEN ROUND(NEW.qty_remaining, 3) <> ROUND(OLD.qty_remaining, 3)
BEGIN
    INSERT INTO stock_movements (product_id, batch_id, qty_change, reason, ref, at)
    VALUES (NEW.product_id, NEW.id, ROUND(NEW.qty_remaining - OLD.qty_remaining, 3),
            CASE WHEN NEW.change_token IS OLD.change_token THEN 'unlabelled' ELSE NEW.change_reason END,
            CASE WHEN NEW.change_token IS OLD.change_token THEN NULL ELSE NEW.change_ref END,
            strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime'));
END;

CREATE TRIGGER IF NOT EXISTS trg_stock_ledger_delete AFTER DELETE ON stock_batches
WHEN OLD.qty_remaining <> 0
BEGIN
    INSERT INTO stock_movements (product_id, batch_id, qty_change, reason, ref, at)
    VALUES (OLD.product_id, OLD.id, ROUND(-OLD.qty_remaining, 3), 'batch_deleted', NULL,
            strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime'));
END;
"""
