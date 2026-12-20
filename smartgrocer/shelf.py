"""Shelf checks (3.3) - core layer.

The system books each sale against the batch that expires first (FEFO).
On the shop floor, customers often take a pack from the BACK of the shelf
(the newest, longest-dated one), and after a price rise the shelf can hold
packs with the old and the new printed price side by side. Then the
records say "old batch sold out" while old packs are still on the shelf -
they could expire unnoticed, or be sold at the wrong price.

How SmartGrocer handles it:

1. Rotation reminder at receiving - when a new delivery arrives and older
   stock is still in the shop, staff are told to put the older packs in
   front (rotation_note).
2. The till notices a mismatch - when the cashier picks the price printed
   on the pack, or the pack's QR code gives its lot/expiry, and the records
   have no stock from that batch, the sale still goes through and a
   shelf signal is saved for that product (pos.create_invoice).
3. Shelf-check list - products that need a look: two or more batches with
   different expiry dates where the oldest expires soon, packs at two
   prices, or signals from the till (check_list).
4. Count by date / price - staff count how many packs of each expiry date
   (and printed price) are actually on the shelf; the system moves the
   quantities between batches to match (recount). If the total differs,
   the difference is a normal stock-count adjustment. Every change is in
   the stock ledger (reason 'count', ref 'shelf check').

With QR codes on packs (GS1, AI 17/10), the till records the exact batch
for each sale and most of this becomes automatic.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from . import ledger
from . import money as m

SOON_DAYS = 14          # oldest batch expires within this many days -> check rotation
CANDIDATE_DAYS = 120    # recently sold-out batches still offered in the count form


def _today(as_of):
    return date.fromisoformat(as_of[:10]) if as_of else date.today()


def rotation_note(conn, product_id: int, new_batch_id: int) -> str | None:
    """Message for the receiving screen: older stock to bring to the front."""
    new = conn.execute("SELECT expiry_date, marked_price FROM stock_batches WHERE id=?", (new_batch_id,)).fetchone()
    older = conn.execute(
        """SELECT qty_remaining, expiry_date, marked_price FROM stock_batches
           WHERE product_id=? AND id<>? AND qty_remaining > 0
           ORDER BY (expiry_date IS NULL), expiry_date, received_date""", (product_id, new_batch_id)).fetchall()
    if not older:
        return None
    qty = m.total(r["qty_remaining"] for r in older)
    first = older[0]
    name = conn.execute("SELECT name_en FROM products WHERE id=?", (product_id,)).fetchone()[0]
    bits = [f"{name}: {qty:g} older pack(s) are still in the shop"]
    if first["expiry_date"] and (not new or not new["expiry_date"] or first["expiry_date"] <= new["expiry_date"]):
        bits.append(f"(earliest expiry {first['expiry_date']})")
    msg = " ".join(bits) + ". Put them IN FRONT of the new delivery."
    prices = {r["marked_price"] for r in older if r["marked_price"] is not None}
    if new and new["marked_price"] is not None and any(abs(p - new["marked_price"]) > 0.005 for p in prices):
        msg += " The packs show different printed prices - keep the two prices apart on the shelf."
    return msg


def open_signals(conn, product_id: int | None = None) -> list[dict]:
    sql = """SELECT s.*, p.name_en FROM shelf_signals s JOIN products p ON p.id=s.product_id
             WHERE s.resolved_at IS NULL"""
    params: tuple = ()
    if product_id is not None:
        sql += " AND s.product_id=?"
        params = (product_id,)
    return [dict(r) for r in conn.execute(sql + " ORDER BY s.at DESC", params)]


def check_list(conn, as_of: str | None = None, soon_days: int = SOON_DAYS) -> list[dict]:
    """Products to check on the shelf, most urgent first.
    reasons: 'till' (pack sold that the records didn't expect),
             'rotation' (older batch expiring soon while newer stock exists),
             'two_prices' (packs with different printed prices in stock)."""
    today = _today(as_of)
    soon = (today + timedelta(days=soon_days)).isoformat()
    signals: dict[int, int] = {}
    for r in conn.execute("SELECT product_id, COUNT(*) FROM shelf_signals WHERE resolved_at IS NULL GROUP BY product_id"):
        signals[r[0]] = r[1]
    rows = conn.execute(
        """SELECT b.*, p.name_en, p.code, p.cash_price FROM stock_batches b JOIN products p ON p.id=b.product_id
           WHERE b.qty_remaining > 0 AND p.active=1 ORDER BY b.product_id""").fetchall()
    by_product: dict[int, list] = {}
    for r in rows:
        by_product.setdefault(r["product_id"], []).append(r)
    out = []
    for pid in set(by_product) | set(signals):
        batches = by_product.get(pid, [])
        reasons, notes = [], []
        if signals.get(pid):
            reasons.append("till")
            notes.append(f"{signals[pid]} sale(s) of a pack the records didn't expect")
        dated = sorted({b["expiry_date"] for b in batches if b["expiry_date"]
                        and (b["expiry_source"] or "") != "default"})
        if len(dated) >= 2 and dated[0] <= soon:
            reasons.append("rotation")
            notes.append(f"oldest packs expire {dated[0]}, newer stock also in the shop")
        list_price = batches[0]["cash_price"] if batches else None
        prices = {m.money(min(b["marked_price"], list_price)) if b["marked_price"] is not None else m.money(list_price)
                  for b in batches if list_price is not None}
        if len(prices) >= 2:
            reasons.append("two_prices")
            notes.append("packs at " + " and ".join(f"LKR {p:,.2f}" for p in sorted(prices)))
        if not reasons:
            continue
        if batches:
            name, code = batches[0]["name_en"], batches[0]["code"]
        else:
            r = conn.execute("SELECT name_en, code FROM products WHERE id=?", (pid,)).fetchone()
            name, code = r["name_en"], r["code"]
        urgency = (0 if "till" in reasons else 1, dated[0] if dated else "9999")
        out.append({"product_id": pid, "name": name, "code": code, "reasons": reasons, "why": "; ".join(notes),
                    "qty": m.total(b["qty_remaining"] for b in batches), "oldest_expiry": dated[0] if dated else None,
                    "_sort": urgency})
    out.sort(key=lambda r: r.pop("_sort"))
    return out


def summary(conn, as_of: str | None = None) -> dict:
    items = check_list(conn, as_of)
    return {"count": len(items), "till_signals": sum(1 for i in items if "till" in i["reasons"])}


def recount_candidates(conn, product_id: int, as_of: str | None = None) -> list[dict]:
    """Batches staff may find on the shelf: everything in stock, plus recent
    batches the records already show as sold out (customers may have taken
    newer packs instead)."""
    today = _today(as_of)
    rows = conn.execute(
        """SELECT id, batch_no, received_date, expiry_date, expiry_source, marked_price, qty_received, qty_remaining
           FROM stock_batches WHERE product_id=?
             AND (qty_remaining > 0 OR (received_date >= ? AND (expiry_date IS NULL OR expiry_date >= ?)))
           ORDER BY (expiry_date IS NULL), expiry_date, received_date""",
        (product_id, (today - timedelta(days=CANDIDATE_DAYS)).isoformat(),
         (today - timedelta(days=30)).isoformat())).fetchall()
    return [dict(r) for r in rows]


def recount(conn, product_id: int, counts: dict[int, float], *, staff_id: int | None = None,
            note: str = "") -> dict:
    """Set each listed batch's quantity to what was counted on the shelf.
    Batches not listed keep their quantity. Returns
    {"before", "after", "moved", "difference"}. All-or-nothing."""
    if not counts:
        raise ValueError("Enter at least one count.")
    ids = list(counts)
    rows = {r["id"]: r for r in conn.execute(
        f"SELECT id, product_id, qty_remaining FROM stock_batches WHERE id IN ({','.join('?' * len(ids))})", ids)}
    for bid, qty in counts.items():
        if bid not in rows or rows[bid]["product_id"] != product_id:
            raise ValueError("That batch doesn't belong to this product.")
        if qty is None or float(qty) < 0:
            raise ValueError("Counts can't be negative.")
    before = m.total(r[0] for r in conn.execute(
        "SELECT qty_remaining FROM stock_batches WHERE product_id=? AND qty_remaining > 0", (product_id,)))
    moved = 0.0
    ref = "shelf check" + (f": {note.strip()[:60]}" if note.strip() else "")
    try:
        for bid, qty in counts.items():
            new = m.qty(float(qty))
            old = m.qty(rows[bid]["qty_remaining"])
            if abs(new - old) <= m.QTY_EPSILON:
                continue
            moved = m.qty(moved + abs(new - old))
            conn.execute("UPDATE stock_batches SET qty_remaining=?" + ledger.label_sql() + " WHERE id=?",
                         (new, *ledger.label_params("count", ref), bid))
        after = m.total(r[0] for r in conn.execute(
            "SELECT qty_remaining FROM stock_batches WHERE product_id=? AND qty_remaining > 0", (product_id,)))
        now = datetime.now().isoformat(timespec="seconds")
        conn.execute("UPDATE shelf_signals SET resolved_at=?, resolved_by=? WHERE product_id=? AND resolved_at IS NULL",
                     (now, staff_id, product_id))
        conn.execute(
            """INSERT INTO audit_log (at, actor_staff_id, actor_name, actor_role, action, details)
               SELECT ?, s.id, s.name, s.role, 'stock.shelf_check', ? FROM staff s WHERE s.id=?""",
            (now, f"product #{product_id}: {before:g} -> {after:g} ({moved:g} moved between batches/adjusted)", staff_id))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return {"before": before, "after": after, "moved": moved, "difference": m.qty(after - before)}


def dismiss(conn, product_id: int, *, staff_id: int | None = None) -> None:
    """Checked the shelf and it matches the records: clear the till signals."""
    conn.execute("UPDATE shelf_signals SET resolved_at=?, resolved_by=? WHERE product_id=? AND resolved_at IS NULL",
                 (datetime.now().isoformat(timespec="seconds"), staff_id, product_id))
    conn.commit()
