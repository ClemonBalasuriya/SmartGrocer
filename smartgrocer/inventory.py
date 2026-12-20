"""
SmartGrocer - stock corrections and write-offs (Phase 8, Dec 2026).

Two everyday jobs that previously had no screen:
- write_off: goods that are expired, damaged, spoiled or stolen. Removes the
  stock (oldest / soonest-to-expire first, the same order a sale uses),
  records the loss at cost in waste_events, and labels the movement 'waste'
  in the stock ledger.
- adjust_stock: a counted correction with a reason ("found 3 more in the
  back store", "entered 10 instead of 1"). Labelled 'adjust' in the ledger.

Both are all-or-nothing and need a reason, so every change of stock that
isn't a sale or a delivery can be explained later.
"""

from __future__ import annotations

from datetime import date, datetime

from . import ledger
from . import money as m

WRITE_OFF_REASONS = ("expired", "damaged", "spoiled", "theft", "missing", "other")  # 3.4: missing


def _fifo(conn, product_id: int):
    return conn.execute(
        """SELECT id, qty_remaining, cost_price FROM stock_batches WHERE product_id=? AND qty_remaining>0
           ORDER BY (expiry_date IS NULL), expiry_date, received_date""",
        (product_id,),
    ).fetchall()


def _product(conn, product_id: int):
    p = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
    if p is None:
        raise ValueError("Product not found.")
    return p


def write_off(conn, product_id: int, qty: float, reason: str, *, note: str = "", staff_id: int | None = None,
              batch_id: int | None = None, found_by: str = "staff") -> float:
    """Remove `qty` from stock as a loss. Returns the value lost at cost.
    With batch_id, takes it from that batch only (e.g. one expired delivery).
    found_by: 'staff' (noticed and written off by staff - the main record)
    or 'expiry_check' (removed from the automatic expired-stock list, 3.2)."""
    if reason not in WRITE_OFF_REASONS:
        raise ValueError(f"Reason must be one of: {', '.join(WRITE_OFF_REASONS)}")
    qty = m.qty(qty)
    if qty <= 0:
        raise ValueError("Quantity must be more than zero.")
    product = _product(conn, product_id)
    batches = _fifo(conn, product_id)
    if batch_id is not None:
        batches = [b for b in batches if b["id"] == batch_id]
    available = m.qty(sum(b["qty_remaining"] for b in batches))
    if not m.qty_enough(available, qty):
        raise ValueError(f"Only {available:g} of '{product['name_en']}' in stock to write off.")
    ref = f"{reason}: {note}".strip(": ") if note else reason
    lost = []
    try:
        left = qty
        for b in batches:
            if left <= 0:
                break
            take = m.qty(min(b["qty_remaining"], left))
            conn.execute(
                "UPDATE stock_batches SET qty_remaining = ROUND(qty_remaining - ?, 3)" + ledger.label_sql() + " WHERE id=?",
                (take, *ledger.label_params("waste", ref), b["id"]),
            )
            value = m.mul(take, b["cost_price"])
            lost.append(value)
            conn.execute(
                """INSERT INTO waste_events (product_id, batch_id, qty_wasted, value_lost, waste_date, reason, found_by)
                   VALUES (?,?,?,?,?,?,?)""",
                (product_id, b["id"], take, value, date.today().isoformat(), reason, found_by),
            )
            left = m.qty(left - take)
        conn.execute(
            """INSERT INTO audit_log (at, actor_staff_id, actor_name, actor_role, action, details)
               SELECT ?, s.id, s.name, s.role, 'stock.write_off', ? FROM staff s WHERE s.id=?""",
            (datetime.now().isoformat(timespec="seconds"),
             f"{product['name_en']}: {qty:g} written off ({ref})", staff_id),
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return m.total(lost)


def adjust_stock(conn, product_id: int, qty_change: float, *, reason: str, staff_id: int | None = None,
                 cost_price: float | None = None) -> None:
    """Correct stock up (positive) or down (negative) with a written reason."""
    if not (reason or "").strip():
        raise ValueError("Give a reason for the correction.")
    qty_change = m.qty(qty_change)
    if qty_change == 0:
        raise ValueError("The correction can't be zero.")
    product = _product(conn, product_id)
    try:
        if qty_change > 0:
            cost = m.money(cost_price if cost_price is not None else product["cost_price"])
            conn.execute(
                """INSERT INTO stock_batches (product_id, batch_no, qty_received, qty_remaining, received_date,
                   cost_price, payment_status, change_reason, change_ref) VALUES (?,?,?,?,?,?, 'paid', 'adjust', ?)""",
                (product_id, f"ADJ-{date.today().isoformat()}", qty_change, qty_change, date.today().isoformat(),
                 cost, reason.strip()),
            )
        else:
            need = -qty_change
            batches = _fifo(conn, product_id)
            available = m.qty(sum(b["qty_remaining"] for b in batches))
            if not m.qty_enough(available, need):
                raise ValueError(f"Only {available:g} of '{product['name_en']}' in stock.")
            for b in batches:
                if need <= 0:
                    break
                take = m.qty(min(b["qty_remaining"], need))
                conn.execute(
                    "UPDATE stock_batches SET qty_remaining = ROUND(qty_remaining - ?, 3)" + ledger.label_sql()
                    + " WHERE id=?",
                    (take, *ledger.label_params("adjust", reason.strip()), b["id"]),
                )
                need = m.qty(need - take)
        conn.execute(
            """INSERT INTO audit_log (at, actor_staff_id, actor_name, actor_role, action, details)
               SELECT ?, s.id, s.name, s.role, 'stock.adjust', ? FROM staff s WHERE s.id=?""",
            (datetime.now().isoformat(timespec="seconds"),
             f"{product['name_en']}: {qty_change:+g} ({reason.strip()})", staff_id),
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
