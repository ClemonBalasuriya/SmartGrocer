"""SmartGrocer 3.0 - purchase orders (Phase 5).

Draft -> approved -> partly received -> received (or cancelled).

- A PO above the shop's limit (shop_settings.purchase_approval_over,
  0 = no limit) needs someone with "purchase.approve"; smaller ones are
  approved as they are created by anyone allowed to order.
- Receiving against a PO books a normal delivery (purchases.receive_purchase,
  so stock, batches, supplier payable and GRN number all work as before)
  and moves the PO's received quantities on. Deliveries can come in parts.
- Receiving more than was ordered is refused unless `allow_over=True`.
"""

from __future__ import annotations

from datetime import datetime

from . import money as m
from . import permissions
from . import purchases


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _next_po_no(conn) -> str:
    row = conn.execute("SELECT po_no FROM purchase_orders ORDER BY id DESC LIMIT 1").fetchone()
    n = int(row[0][2:]) + 1 if row and row[0][2:].isdigit() else 1
    return f"PO{n:07d}"


def po_total(conn, po_id: int) -> float:
    return m.money(conn.execute("SELECT COALESCE(SUM(qty_ordered*unit_cost),0) FROM purchase_order_items WHERE po_id=?",
                                (po_id,)).fetchone()[0])


def _limit(conn) -> float:
    try:
        return float(conn.execute("SELECT purchase_approval_over FROM shop_settings WHERE id=1").fetchone()[0] or 0)
    except Exception:
        return 0.0


def create_po(conn, *, supplier_id: int, items: list[dict], created_by: int, note: str = "",
              expected_date: str | None = None) -> int:
    """items: [{"product_id", "qty", "unit_cost"}]."""
    permissions.require(conn, created_by, "purchase.order")
    if conn.execute("SELECT 1 FROM suppliers WHERE id=?", (supplier_id,)).fetchone() is None:
        raise ValueError("Choose the supplier.")
    if not items:
        raise ValueError("Add at least one item.")
    clean = []
    for it in items:
        q, c = m.qty(it["qty"]), m.money(it.get("unit_cost", 0) or 0)
        if q <= 0 or c < 0:
            raise ValueError("Each line needs a quantity above zero.")
        if conn.execute("SELECT 1 FROM products WHERE id=?", (it["product_id"],)).fetchone() is None:
            raise ValueError(f"Unknown product {it['product_id']}.")
        clean.append((it["product_id"], q, c))
    try:
        cur = conn.execute(
            "INSERT INTO purchase_orders (po_no, supplier_id, status, created_at, created_by, expected_date, note) "
            "VALUES (?,?,?,?,?,?,?)",
            (_next_po_no(conn), supplier_id, "draft", _now(), created_by, expected_date, (note or "").strip() or None))
        po_id = cur.lastrowid
        conn.executemany("INSERT INTO purchase_order_items (po_id, product_id, qty_ordered, unit_cost) VALUES (?,?,?,?)",
                         [(po_id, p, q, c) for p, q, c in clean])
        total = m.total(m.mul(q, c) for _, q, c in clean)
        limit = _limit(conn)
        if not limit or total <= limit or permissions.can(conn, created_by, "purchase.approve"):
            conn.execute("UPDATE purchase_orders SET status='approved', approved_by=?, approved_at=? WHERE id=?",
                         (created_by, _now(), po_id))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return po_id


def approve_po(conn, po_id: int, staff_id: int) -> None:
    permissions.require(conn, staff_id, "purchase.approve")
    po = get_po(conn, po_id)
    if po["status"] != "draft":
        raise ValueError(f"This order is already {po['status']}.")
    if po["created_by"] == staff_id and _limit(conn) and po_total(conn, po_id) > _limit(conn):
        raise ValueError("Someone else must approve an order you created.")
    conn.execute("UPDATE purchase_orders SET status='approved', approved_by=?, approved_at=? WHERE id=?",
                 (staff_id, _now(), po_id))
    conn.commit()


def cancel_po(conn, po_id: int, staff_id: int, reason: str = "") -> None:
    permissions.require(conn, staff_id, "purchase.order")
    po = get_po(conn, po_id)
    if po["status"] in ("received", "cancelled"):
        raise ValueError(f"This order is already {po['status']}.")
    conn.execute("UPDATE purchase_orders SET status='cancelled', note=COALESCE(note,'') || ? WHERE id=?",
                 (f" [cancelled: {reason.strip()}]" if reason else " [cancelled]", po_id))
    conn.commit()


def get_po(conn, po_id: int):
    po = conn.execute(
        """SELECT po.*, s.name AS supplier_name FROM purchase_orders po JOIN suppliers s ON s.id = po.supplier_id
           WHERE po.id=?""", (po_id,)).fetchone()
    if po is None:
        raise ValueError("Unknown purchase order.")
    return po


def po_items(conn, po_id: int) -> list:
    return conn.execute(
        """SELECT i.*, p.name_en, p.code, ROUND(i.qty_ordered - i.qty_received, 3) AS outstanding
           FROM purchase_order_items i JOIN products p ON p.id = i.product_id WHERE i.po_id=? ORDER BY i.id""",
        (po_id,)).fetchall()


def list_pos(conn, status: str | None = None, limit: int = 200) -> list:
    sql = """SELECT po.*, s.name AS supplier_name,
                    (SELECT COALESCE(SUM(qty_ordered*unit_cost),0) FROM purchase_order_items WHERE po_id=po.id) AS total
             FROM purchase_orders po JOIN suppliers s ON s.id = po.supplier_id"""
    params: list = []
    if status:
        sql += " WHERE po.status=?"
        params.append(status)
    return conn.execute(sql + " ORDER BY po.id DESC LIMIT ?", (*params, limit)).fetchall()


def receive_against_po(conn, po_id: int, lines: list[dict], *, staff_id: int, payment_method: str = "credit",
                       supplier_invoice_no: str = "", allow_over: bool = False, cheque_number: str = "",
                       cheque_date: str | None = None) -> int:
    """lines: [{"product_id", "qty", "cost_price" (optional, default PO cost),
    "expiry_date", "mfg_date"}]. Returns the purchase (GRN) id."""
    permissions.require(conn, staff_id, "stock.receive")
    po = get_po(conn, po_id)
    if po["status"] not in ("approved", "partial"):
        raise ValueError("Only an approved order can be received." if po["status"] == "draft"
                         else f"This order is {po['status']}.")
    items = {r["product_id"]: r for r in po_items(conn, po_id)}
    grn_lines = []
    for ln in lines:
        it = items.get(ln["product_id"])
        if it is None:
            raise ValueError("That item is not on this purchase order.")
        q = m.qty(ln["qty"])
        if q <= 0:
            continue
        if not allow_over and q > it["outstanding"] + m.QTY_EPSILON:
            raise ValueError(f"{it['name_en']}: only {it['outstanding']:g} still to come on this order.")
        grn_lines.append({"product_id": it["product_id"], "qty": q,
                          "cost_price": ln.get("cost_price", it["unit_cost"]),
                          "expiry_date": ln.get("expiry_date"), "mfg_date": ln.get("mfg_date"),
                          "expiry_period_days": ln.get("expiry_period_days"), "lot_no": ln.get("lot_no"),
                          "marked_price": ln.get("marked_price")})
    if not grn_lines:
        raise ValueError("Enter the quantities that arrived.")
    try:
        purchase_id = purchases.receive_purchase(
            conn, supplier_id=po["supplier_id"], lines=grn_lines, payment_method=payment_method,
            supplier_invoice_no=supplier_invoice_no, staff_id=staff_id, cheque_number=cheque_number,
            cheque_date=cheque_date, note=f"Against {po['po_no']}", po_id=po_id, commit=False)
        for ln in grn_lines:
            conn.execute("UPDATE purchase_order_items SET qty_received = ROUND(qty_received + ?, 3) "
                         "WHERE po_id=? AND product_id=?", (ln["qty"], po_id, ln["product_id"]))
        left = conn.execute("SELECT COUNT(*) FROM purchase_order_items WHERE po_id=? AND qty_received + ? < qty_ordered",
                            (po_id, m.QTY_EPSILON)).fetchone()[0]
        conn.execute("UPDATE purchase_orders SET status=? WHERE id=?", ("partial" if left else "received", po_id))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return purchase_id


def po_from_suggestions(conn, supplier_id: int, created_by: int, product_ids: list[int] | None = None) -> int:
    """Draft a PO from the reorder suggestions (catalog_ext.reorder_suggestions)."""
    from . import catalog_ext
    sugg = catalog_ext.reorder_suggestions(conn)
    if product_ids:
        sugg = [s for s in sugg if s["product_id"] in product_ids]
    if not sugg:
        raise ValueError("Nothing needs reordering right now.")
    items = [{"product_id": s["product_id"], "qty": s["suggested_qty"],
              "unit_cost": conn.execute("SELECT cost_price FROM products WHERE id=?", (s["product_id"],)).fetchone()[0]}
             for s in sugg]
    return create_po(conn, supplier_id=supplier_id, items=items, created_by=created_by, note="From reorder list")


def po_text(conn, po_id: int, width: int = 40) -> str:
    """Plain-text PO to print or send to the supplier."""
    po = get_po(conn, po_id)
    w = width
    out = ["PURCHASE ORDER".center(w), "=" * w, f"No      : {po['po_no']}", f"Supplier: {po['supplier_name']}",
           f"Date    : {po['created_at'][:10]}", f"Status  : {po['status']}"]
    if po["expected_date"]:
        out.append(f"Needed  : {po['expected_date']}")
    out.append("-" * w)
    for it in po_items(conn, po_id):
        out.append(it["name_en"][:w])
        out.append(f"  {it['qty_ordered']:g} x {it['unit_cost']:,.2f}".ljust(w - 12)
                   + f"{m.mul(it['qty_ordered'], it['unit_cost']):>12,.2f}")
    out += ["-" * w, f"{'TOTAL':<{w - 14}}{po_total(conn, po_id):>14,.2f}", "=" * w]
    return "\n".join(out)
