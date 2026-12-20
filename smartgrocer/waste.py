"""Waste: expired-stock check, remove-from-shelf list, batch outcomes (3.2) - core layer.

Two ways waste is recorded, used together:

  A. Staff write-offs (primary) - inventory.write_off with a reason
     (expired / damaged / spoiled / theft / other). waste_events.found_by = 'staff'.
  B. Automatic expired-stock check (secondary) - every batch that still has
     stock after its expiry date is listed here. Staff confirm the list
     ("Remove from shelf"): each line is written off as 'expired' with
     found_by = 'expiry_check'. Anything they say is still sellable (the
     date was only a guess, or the pack shows a later date) is fixed with
     correct_expiry, which records the real date as 'entered'.

The list is shown as a red alert on the till at login, in the Inventory
screen ("Expired Stock") and in the dashboard's alert bell, so the items
are physically taken off the shelf - not only written off in the system.

batch_outcomes() turns batches into the outcome labels the thesis used for
Objective 2 (a batch is "wasted" when more than 10% of what was received
was thrown away or left unsold at expiry), now from REAL shop records.
"""

from __future__ import annotations

from datetime import date, timedelta

from . import expiry as expiry_module
from . import inventory
from . import money as m

WASTE_SHARE = 0.10   # thesis label: >10% of received quantity unsold


def expired_stock(conn, as_of: str | None = None, *, exact_only: bool = False) -> list[dict]:
    """Batches past their expiry that still have stock, worst (oldest) first."""
    today = as_of or date.today().isoformat()
    rows = conn.execute(
        """SELECT b.id batch_id, b.product_id, p.name_en, p.code, p.category, b.batch_no, b.lot_no,
                  b.expiry_date, b.expiry_source, b.received_date, b.qty_remaining, b.cost_price
           FROM stock_batches b JOIN products p ON p.id=b.product_id
           WHERE b.qty_remaining > 0 AND b.expiry_date IS NOT NULL AND b.expiry_date < ?
           ORDER BY b.expiry_date, p.name_en""",
        (today,),
    ).fetchall()
    out = []
    for r in rows:
        if exact_only and not expiry_module.is_exact(r["expiry_source"]):
            continue
        d = dict(r)
        d["days_over"] = (date.fromisoformat(today) - date.fromisoformat(r["expiry_date"])).days
        d["value"] = m.mul(r["qty_remaining"], r["cost_price"])
        d["exact"] = expiry_module.is_exact(r["expiry_source"])
        d["action"] = ("Remove from shelf and write off" if d["exact"] or r["expiry_source"] is None
                       else "Check the pack date - the expiry was estimated")
        out.append(d)
    return out


def expiring_soon(conn, days: int = 3, as_of: str | None = None) -> list[dict]:
    today = date.fromisoformat(as_of) if as_of else date.today()
    rows = conn.execute(
        """SELECT b.id batch_id, b.product_id, p.name_en, b.expiry_date, b.expiry_source, b.qty_remaining, b.cost_price
           FROM stock_batches b JOIN products p ON p.id=b.product_id
           WHERE b.qty_remaining > 0 AND b.expiry_date >= ? AND b.expiry_date <= ?
           ORDER BY b.expiry_date""",
        (today.isoformat(), (today + timedelta(days=days)).isoformat()),
    ).fetchall()
    return [dict(r, value=m.mul(r["qty_remaining"], r["cost_price"])) for r in rows]


def summary(conn, as_of: str | None = None) -> dict:
    items = expired_stock(conn, as_of)
    return {"count": len(items), "value": m.total(i["value"] for i in items),
            "exact": sum(1 for i in items if i["exact"]), "estimated": sum(1 for i in items if not i["exact"])}


def remove_expired(conn, batch_ids: list[int], *, staff_id: int | None = None) -> float:
    """Write off the whole remaining quantity of each listed expired batch
    (the staff confirmed it's off the shelf). Returns the value lost."""
    lost = []
    for bid in batch_ids:
        b = conn.execute("SELECT product_id, qty_remaining, expiry_date FROM stock_batches WHERE id=?", (bid,)).fetchone()
        if b is None or b["qty_remaining"] <= 0:
            continue
        lost.append(inventory.write_off(
            conn, b["product_id"], b["qty_remaining"], "expired", note=f"expired {b['expiry_date']}",
            staff_id=staff_id, batch_id=bid, found_by="expiry_check"))
    return m.total(lost)


def correct_expiry(conn, batch_id: int, new_date: str, *, staff_id: int | None = None) -> None:
    """The pack shows a different date than the system had (often an
    estimate): store the real one, marked as typed from the pack."""
    new_date = expiry_module._iso(new_date, "Expiry date")
    old = conn.execute("SELECT expiry_date, expiry_source FROM stock_batches WHERE id=?", (batch_id,)).fetchone()
    if old is None:
        raise ValueError("Batch not found.")
    conn.execute("UPDATE stock_batches SET expiry_date=?, expiry_source='entered' WHERE id=?", (new_date, batch_id))
    conn.execute(
        """INSERT INTO audit_log (at, actor_staff_id, actor_name, actor_role, action, details)
           SELECT datetime('now','localtime'), s.id, s.name, s.role, 'stock.expiry_corrected', ? FROM staff s WHERE s.id=?""",
        (f"batch {batch_id}: {old['expiry_date']} ({old['expiry_source']}) -> {new_date}", staff_id),
    )
    conn.commit()


def batch_outcomes(conn, as_of: str | None = None, *, exact_only: bool = False) -> list[dict]:
    """One row per received batch with a known expiry, labelled:
         sold_out         - all sold before expiry
         wasted / ok      - expiry passed; wasted when > 10% of the received qty
                            was written off or left unsold at expiry
         open             - not expired yet and stock remains (no outcome yet)
    wasted_qty = qty written off for the batch + qty still on hand after its
    expiry. Stock sold after its expiry left the shop, so it counts as sold
    (the sales order in pos._fifo_batches makes that rare)."""
    today = as_of or date.today().isoformat()
    batches = conn.execute(
        """SELECT b.id, b.product_id, p.name_en, p.category, p.is_perishable, b.received_date, b.expiry_date,
                  b.expiry_source, b.qty_received, b.qty_remaining, b.cost_price
           FROM stock_batches b JOIN products p ON p.id=b.product_id
           WHERE b.expiry_date IS NOT NULL AND b.qty_received > 0 AND b.received_date <= ?""",
        (today,),
    ).fetchall()
    written = {r[0]: r[1] for r in conn.execute("SELECT batch_id, SUM(qty_wasted) FROM waste_events GROUP BY batch_id")}
    out = []
    for b in batches:
        if exact_only and not expiry_module.is_exact(b["expiry_source"]):
            continue
        w = float(written.get(b["id"], 0) or 0)
        left = max(0.0, float(b["qty_remaining"]))
        if b["expiry_date"] < today:
            # written off + still on hand after expiry (not yet written off)
            wasted_qty = w + left
            if wasted_qty == 0:
                label = "sold_out"
            else:
                label = "wasted" if wasted_qty > WASTE_SHARE * b["qty_received"] + 1e-9 else "ok"
        else:
            wasted_qty = w
            label = "sold_out" if left <= 0 else "open"
        out.append({**dict(b), "written_off": w, "wasted_qty": round(wasted_qty, 3),
                    "wasted_share": round(wasted_qty / b["qty_received"], 4), "label": label,
                    "exact": expiry_module.is_exact(b["expiry_source"])})
    return out
