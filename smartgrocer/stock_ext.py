"""More stock features (3.4) - core layer.

- Stock locations and transfers: besides the shop floor, stock can sit in a
  store room or a warehouse. Each product's stock is split by location; the
  shop floor holds whatever is not in another location. Transfers move
  quantities between them (total stock never changes).
- Reservations: a customer order (phone order, bulk order for a function)
  reserves stock. "Available" = on hand - reserved; the till warns before
  selling reserved stock. An order becomes a bill at the till.
- Consignment stock: the supplier owns it until it is sold. Receiving it
  creates no supplier debt; each unit sold adds its cost to what the shop
  owes; consignment settlements pay it off.
- Weighted average cost valuation, next to the batch (FIFO) valuation.
"""

from __future__ import annotations

from datetime import date, datetime

from . import money as m

SHOP_FLOOR = "Shop floor"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _on_hand(conn, product_id: int) -> float:
    return float(conn.execute("SELECT COALESCE(SUM(qty_remaining),0) FROM stock_batches WHERE product_id=? "
                              "AND qty_remaining > 0", (product_id,)).fetchone()[0])


# ---------------------------------------------------------------------------
# Locations and transfers
# ---------------------------------------------------------------------------

def add_location(conn, name: str, kind: str = "store") -> int:
    name = (name or "").strip()
    if not name or name.lower() == SHOP_FLOOR.lower():
        raise ValueError("Give the location a name (the shop floor already exists).")
    if kind not in ("store", "warehouse", "other"):
        raise ValueError("Kind must be store, warehouse or other.")
    cur = conn.execute("INSERT INTO stock_locations (name, kind, active) VALUES (?,?,1)", (name, kind))
    conn.commit()
    return cur.lastrowid


def list_locations(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM stock_locations WHERE active=1 ORDER BY name")]


def location_stock(conn, product_id: int) -> dict[str, float]:
    """{location name: qty}, including the shop floor (the remainder)."""
    out = {}
    for r in conn.execute("""SELECT l.name, q.qty FROM stock_location_qty q JOIN stock_locations l ON l.id=q.location_id
                             WHERE q.product_id=? AND q.qty > 0""", (product_id,)):
        out[r["name"]] = float(r["qty"])
    out[SHOP_FLOOR] = m.qty(max(0.0, _on_hand(conn, product_id) - sum(out.values())))
    return out


def _loc_qty(conn, product_id, location_id) -> float:
    r = conn.execute("SELECT qty FROM stock_location_qty WHERE product_id=? AND location_id=?",
                     (product_id, location_id)).fetchone()
    return float(r[0]) if r else 0.0


def transfer(conn, product_id: int, qty: float, *, from_location: int | None, to_location: int | None,
             staff_id: int | None = None, note: str = "") -> int:
    """Move stock between locations. None = the shop floor."""
    qty = m.qty(qty)
    if qty <= 0:
        raise ValueError("Quantity must be more than zero.")
    if from_location == to_location:
        raise ValueError("Choose two different locations.")
    on_hand = _on_hand(conn, product_id)
    elsewhere = float(conn.execute("SELECT COALESCE(SUM(qty),0) FROM stock_location_qty WHERE product_id=?",
                                   (product_id,)).fetchone()[0])
    available = (on_hand - elsewhere) if from_location is None else _loc_qty(conn, product_id, from_location)
    if qty > available + m.QTY_EPSILON:
        raise ValueError(f"Only {available:g} there to move.")
    try:
        if from_location is not None:
            conn.execute("UPDATE stock_location_qty SET qty = ROUND(qty - ?, 3) WHERE product_id=? AND location_id=?",
                         (qty, product_id, from_location))
        if to_location is not None:
            conn.execute("""INSERT INTO stock_location_qty (product_id, location_id, qty) VALUES (?,?,?)
                            ON CONFLICT(product_id, location_id) DO UPDATE SET qty = ROUND(qty + excluded.qty, 3)""",
                         (product_id, to_location, qty))
        cur = conn.execute("""INSERT INTO stock_transfers (at, product_id, from_location_id, to_location_id, qty,
                              staff_id, note) VALUES (?,?,?,?,?,?,?)""",
                           (_now(), product_id, from_location, to_location, qty, staff_id, note or None))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return cur.lastrowid


def shop_floor_low(conn) -> list[dict]:
    """Items nearly gone from the shop floor but with stock in the store room:
    bring them out (a refill list)."""
    out = []
    for r in conn.execute("""SELECT p.id, p.name_en, p.reorder_level, SUM(q.qty) back
                             FROM stock_location_qty q JOIN products p ON p.id=q.product_id
                             WHERE q.qty > 0 AND p.active=1 GROUP BY p.id"""):
        floor = location_stock(conn, r["id"])[SHOP_FLOOR]
        need = max(float(r["reorder_level"] or 0), 1.0)
        if floor < need:
            out.append({"product_id": r["id"], "name": r["name_en"], "shop_floor": floor, "in_store": float(r["back"])})
    return out


def consume_from_locations_if_floor_short(conn, product_id: int) -> None:
    """After sales or write-offs the total can drop below what the locations
    hold (e.g. stock sold straight from the store room). Shrink the location
    figures so they never claim more than exists."""
    on_hand = _on_hand(conn, product_id)
    rows = conn.execute("SELECT location_id, qty FROM stock_location_qty WHERE product_id=? AND qty > 0 "
                        "ORDER BY qty", (product_id,)).fetchall()
    excess = sum(float(r["qty"]) for r in rows) - on_hand
    for r in rows:
        if excess <= m.QTY_EPSILON:
            break
        take = min(float(r["qty"]), excess)
        conn.execute("UPDATE stock_location_qty SET qty = ROUND(qty - ?, 3) WHERE product_id=? AND location_id=?",
                     (take, product_id, r["location_id"]))
        excess -= take


# ---------------------------------------------------------------------------
# Reservations (customer orders)
# ---------------------------------------------------------------------------

def create_order(conn, customer_id: int | None, items: list[tuple[int, float]], *, due_date: str | None = None,
                 note: str = "", staff_id: int | None = None) -> int:
    if not items:
        raise ValueError("Add at least one item.")
    for pid, q in items:
        if m.qty(q) <= 0:
            raise ValueError("Quantities must be more than zero.")
        if available(conn, pid) + m.QTY_EPSILON < m.qty(q):
            name = conn.execute("SELECT name_en FROM products WHERE id=?", (pid,)).fetchone()[0]
            raise ValueError(f"Only {available(conn, pid):g} of {name} available to reserve.")
    try:
        cur = conn.execute("""INSERT INTO customer_orders (customer_id, created_at, due_date, status, note, staff_id)
                              VALUES (?,?,?,'open',?,?)""", (customer_id, _now(), due_date, note or None, staff_id))
        oid = cur.lastrowid
        conn.executemany("INSERT INTO customer_order_items (order_id, product_id, qty) VALUES (?,?,?)",
                         [(oid, pid, m.qty(q)) for pid, q in items])
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return oid


def reserved(conn, product_id: int, exclude_order: int | None = None) -> float:
    return float(conn.execute(
        """SELECT COALESCE(SUM(i.qty),0) FROM customer_order_items i JOIN customer_orders o ON o.id=i.order_id
           WHERE o.status='open' AND i.product_id=?""" + (" AND o.id<>?" if exclude_order else ""),
        (product_id, exclude_order) if exclude_order else (product_id,)).fetchone()[0])


def available(conn, product_id: int, exclude_order: int | None = None) -> float:
    return m.qty(_on_hand(conn, product_id) - reserved(conn, product_id, exclude_order))


def selling_into_reserved(conn, product_id: int, qty: float) -> float:
    """How much of a sale of `qty` would come out of reserved stock (0 = fine)."""
    return m.qty(max(0.0, m.qty(qty) - max(0.0, available(conn, product_id))))


def open_orders(conn) -> list[dict]:
    rows = conn.execute("""SELECT o.*, c.name customer FROM customer_orders o LEFT JOIN customers c ON c.id=o.customer_id
                           WHERE o.status='open' ORDER BY COALESCE(o.due_date, o.created_at)""").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["items"] = [dict(i) for i in conn.execute(
            "SELECT i.product_id, p.name_en, i.qty FROM customer_order_items i JOIN products p ON p.id=i.product_id "
            "WHERE i.order_id=?", (r["id"],))]
        out.append(d)
    return out


def order_cart(conn, order_id: int):
    from . import pos
    o = conn.execute("SELECT * FROM customer_orders WHERE id=?", (order_id,)).fetchone()
    if o is None or o["status"] != "open":
        raise ValueError("That order is not open.")
    lines = [pos.CartLine(r["product_id"], r["qty"]) for r in
             conn.execute("SELECT product_id, qty FROM customer_order_items WHERE order_id=?", (order_id,))]
    return lines, o["customer_id"]


def close_order(conn, order_id: int, *, status: str = "fulfilled", invoice_id: int | None = None) -> None:
    if status not in ("fulfilled", "cancelled"):
        raise ValueError("Status must be fulfilled or cancelled.")
    cur = conn.execute("UPDATE customer_orders SET status=?, closed_at=?, invoice_id=? WHERE id=? AND status='open'",
                       (status, _now(), invoice_id, order_id))
    if cur.rowcount == 0:
        raise ValueError("That order is not open.")
    conn.commit()


# ---------------------------------------------------------------------------
# Consignment
# ---------------------------------------------------------------------------

def consignment_balance(conn, supplier_id: int | None = None) -> list[dict]:
    """Per supplier: value of consignment stock sold (owed), paid, and still owed;
    plus the value of consignment stock still in the shop (not owed yet)."""
    sql = """SELECT b.supplier_id, s.name,
                    SUM(CASE WHEN sm.reason IN ('sale','void','return') THEN -sm.qty_change * b.cost_price ELSE 0 END) sold_cost,
                    0 AS dummy
             FROM stock_batches b JOIN suppliers s ON s.id=b.supplier_id
             LEFT JOIN stock_movements sm ON sm.batch_id=b.id
             WHERE b.payment_status='consignment'""" + (" AND b.supplier_id=?" if supplier_id else "") + \
          " GROUP BY b.supplier_id"
    rows = conn.execute(sql, (supplier_id,) if supplier_id else ()).fetchall()
    out = []
    for r in rows:
        paid = float(conn.execute("SELECT COALESCE((SUM(amount_cents)/100.0),0) FROM consignment_settlements WHERE supplier_id=?",
                                  (r["supplier_id"],)).fetchone()[0])
        in_shop = float(conn.execute(
            "SELECT COALESCE(SUM(qty_remaining*cost_price),0) FROM stock_batches WHERE supplier_id=? "
            "AND payment_status='consignment' AND qty_remaining>0", (r["supplier_id"],)).fetchone()[0])
        sold = m.money(r["sold_cost"] or 0)
        out.append({"supplier_id": r["supplier_id"], "supplier": r["name"], "sold_at_cost": sold,
                    "paid": m.money(paid), "owed": m.money(sold - paid), "stock_in_shop_at_cost": m.money(in_shop)})
    return out


def settle_consignment(conn, supplier_id: int, amount: float, *, method: str = "cash", staff_id: int | None = None,
                       note: str = "") -> int:
    amount = m.money(amount)
    if amount <= 0:
        raise ValueError("Amount must be more than zero.")
    owed = next((r["owed"] for r in consignment_balance(conn, supplier_id)), 0.0)
    if amount > owed + 0.005:
        raise ValueError(f"Only LKR {owed:,.2f} is owed for consignment stock sold.")
    cur = conn.execute("""INSERT INTO consignment_settlements (supplier_id, amount, method, at, staff_id, note)
                          VALUES (?,?,?,?,?,?)""", (supplier_id, amount, method, _now(), staff_id, note or None))
    conn.commit()
    return cur.lastrowid


# ---------------------------------------------------------------------------
# Valuation
# ---------------------------------------------------------------------------

def valuation(conn) -> list[dict]:
    """Stock value per product two ways: batch cost (FIFO, what the books use)
    and weighted average cost of everything received."""
    out = []
    for p in conn.execute("SELECT id, code, name_en, category FROM products WHERE active=1 ORDER BY name_en"):
        r = conn.execute("""SELECT COALESCE(SUM(qty_remaining),0) q, COALESCE(SUM(qty_remaining*cost_price),0) fifo,
                                   COALESCE(SUM(qty_received*cost_price),0) rv, COALESCE(SUM(qty_received),0) rq
                            FROM stock_batches WHERE product_id=? AND COALESCE(payment_status,'') <> 'consignment'""",
                         (p["id"],)).fetchone()
        q = float(r["q"] or 0)
        if q <= 0:
            continue
        wac = float(r["rv"]) / float(r["rq"]) if r["rq"] else 0.0
        out.append({"product_id": p["id"], "code": p["code"], "name": p["name_en"], "category": p["category"],
                    "qty": m.qty(q), "fifo_value": m.money(r["fifo"]), "avg_cost": m.money(wac),
                    "wac_value": m.money(q * wac)})
    return out


def remove_for_transfer(conn, product_id: int, qty: float, *, ref: str, staff_id: int | None = None) -> None:
    """Stock leaving for another branch (3.7): taken from the first-expiring
    batches, recorded in the stock ledger as 'adjust' with the transfer as ref."""
    from . import ledger, pos
    qty = m.qty(qty)
    if qty <= 0:
        raise ValueError("Quantity must be more than zero.")
    if _on_hand(conn, product_id) + m.QTY_EPSILON < qty:
        raise ValueError(f"Only {_on_hand(conn, product_id):g} in stock here.")
    left = qty
    try:
        for b in pos._fifo_batches(conn, product_id):
            if left <= m.QTY_EPSILON:
                break
            take = min(float(b["qty_remaining"]), left)
            conn.execute("UPDATE stock_batches SET qty_remaining = ROUND(qty_remaining - ?, 3)" + ledger.label_sql()
                         + " WHERE id=?", (take, *ledger.label_params("adjust", ref[:80]), b["id"]))
            left = m.qty(left - take)
        consume_from_locations_if_floor_short(conn, product_id)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
