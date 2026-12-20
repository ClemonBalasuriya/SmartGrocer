"""
SmartGrocer - live POS / checkout module.

This is what makes SmartGrocer an actual point-of-sale system rather than
just an analytics layer: it looks up items (by barcode/PLU code or name),
builds a cart, and posts a real invoice that deducts stock FIFO by expiry
date - the same stock_batches table every analytics module reads from.

A cart line can legitimately draw from more than one batch (e.g. 5 loaves
of bread where the oldest batch only has 2 left) - each batch drawn from
becomes its own invoice_items row, so batch-level cost/expiry stays exact
for margin and waste reporting.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime

from . import expiry as expiry_module
from . import customers as customers_module
from . import ledger
from . import loyalty as loyalty_module
from . import money as m
from . import netclient
from . import tax as tax_module
from . import suppliers as suppliers_module

PRICE_FIELD = {"cash": "cash_price", "credit": "credit_price", "wholesale": "wholesale_price"}

# Which till rang a sale up - this PC's network name (recorded on every
# invoice; kept from the original till when an offline sale is replayed).
import socket as _socket
THIS_TERMINAL = (_socket.gethostname() or "till")[:40]


class InsufficientStockError(Exception):
    def __init__(self, product_name: str, requested: float, available: float):
        self.product_name = product_name
        self.requested = requested
        self.available = available
        super().__init__(
            f"Not enough stock for '{product_name}': requested {requested}, available {available}"
        )


@dataclass
class CartLine:
    product_id: int
    qty: float
    discount: float = 0.0  # flat currency amount off this line
    unit_price: float | None = None   # manual price override (3.0); None = the tier price
    override_reason: str = ""
    # 3.3 - which pack the customer actually brought (they may pick from the
    # back of the shelf, or a pack with an old printed price):
    pack_price: float | None = None   # price printed on the pack, chosen at the till
    expiry_hint: str | None = None    # from the pack's QR code
    lot_hint: str | None = None       # from the pack's QR code


def _cart_dict(c: "CartLine") -> dict:
    return {"product_id": c.product_id, "qty": m.qty(c.qty), "discount": m.money(c.discount or 0),
            "unit_price": c.unit_price, "override_reason": c.override_reason, "pack_price": c.pack_price,
            "expiry_hint": c.expiry_hint, "lot_hint": c.lot_hint}


def cart_line_from_dict(d: dict) -> "CartLine":
    return CartLine(product_id=d["product_id"], qty=d["qty"], discount=d.get("discount", 0.0) or 0.0,
                    unit_price=d.get("unit_price"), override_reason=d.get("override_reason") or "",
                    pack_price=d.get("pack_price"), expiry_hint=d.get("expiry_hint"), lot_hint=d.get("lot_hint"))


PAYMENT_METHODS = ("cash", "card", "cheque", "credit", "bank", "qr", "points", "voucher")
PAYMENT_LABELS = {"cash": "Cash", "card": "Card", "cheque": "Cheque", "credit": "Credit", "bank": "Bank transfer",
                  "qr": "LankaQR", "points": "Loyalty points", "voucher": "Voucher"}


class PriceRuleError(ValueError):
    """A price is below the product's minimum price or below cost and the
    shop blocks that without approval (sale.below_cost)."""


@dataclass
class InvoiceResult:
    invoice_id: int
    invoice_no: str
    subtotal: float
    discount: float
    net_total: float
    cash_paid: float
    balance: float
    lines: list = field(default_factory=list)
    # What was still to pay after loyalty points and vouchers (Phase 0).
    amount_due: float | None = None
    points_redeemed: int = 0
    points_value: float = 0.0
    voucher_value: float = 0.0
    points_earned: int = 0


def search_products(
    conn: sqlite3.Connection, query: str, limit: int = 25, category: str | None = None,
) -> list[sqlite3.Row]:
    """Matches on code, English name, or Sinhala name. `query` may be blank
    (used by the POS search box's live-as-you-type list to show something
    the moment a category is picked, before any letters are typed) as long
    as `category` narrows it down - a blank query with no category would
    just return the whole catalog, so that combination returns nothing
    instead. `category` (optional) narrows to an exact category, matching
    the value the POS screen's category filter shows in its dropdown."""
    query = (query or "").strip()
    if not query and not category:
        return []
    like = f"%{query}%"
    sql = """SELECT * FROM products WHERE active=1 AND
             (code LIKE ? OR name_en LIKE ? OR name_si LIKE ?)"""
    params: list = [like, like, like]
    if category:
        sql += " AND category=?"
        params.append(category)
    sql += " ORDER BY name_en LIMIT ?"
    params.append(limit)
    return conn.execute(sql, params).fetchall()


def search_products_by_code(conn: sqlite3.Connection, query: str, limit: int = 8) -> list[sqlite3.Row]:
    """Live suggestions for a dedicated barcode-entry box: matches active
    products whose CODE starts with what's typed/scanned so far.
    Deliberately code-only (unlike search_products, which also matches
    name) - a box that's explicitly for a barcode shouldn't surface name
    matches as if they were the same kind of thing."""
    query = (query or "").strip()
    if not query:
        return []
    return conn.execute(
        "SELECT * FROM products WHERE active=1 AND code LIKE ? ORDER BY code LIMIT ?",
        (f"{query}%", limit),
    ).fetchall()


def list_categories(conn: sqlite3.Connection) -> list[str]:
    """Distinct categories currently in use by an active product, for the
    POS search box's category filter dropdown - there's no separate
    categories table, `products.category` is free text, so this is just
    whatever values are actually out there right now."""
    rows = conn.execute(
        "SELECT DISTINCT category FROM products WHERE active=1 AND category != '' ORDER BY category"
    ).fetchall()
    return [r["category"] for r in rows]


def _barcode_variants(code: str) -> list[str]:
    """A UPC-A barcode (12 digits) and its EAN-13 form (13 digits, same
    number with a leading zero) are physically the same barcode, but the
    phone camera's decoder doesn't always report the same one from scan to
    scan (the manufacturer's printed barcode is UPC-A; some reads come
    back as its EAN-13-equivalent with a leading zero added). Without this,
    a product saved from one reading could fail to match a later scan that
    decodes to the other, equally valid, form. Only kicks in for all-digit
    12/13-length codes, so short PLU/manual codes are never affected."""
    code = (code or "").strip()
    variants = [code]
    if code.isdigit():
        if len(code) == 12:
            variants.append("0" + code)
        elif len(code) == 13 and code.startswith("0"):
            variants.append(code[1:])
    return variants


def get_product_by_code(conn: sqlite3.Connection, code: str) -> sqlite3.Row | None:
    """Find an active product by its main code OR any extra barcode added
    with add_barcode (e.g. the same rice sold under two suppliers' barcodes,
    or a multipack's own barcode)."""
    for variant in _barcode_variants(code):
        row = conn.execute("SELECT * FROM products WHERE code=? AND active=1", (variant,)).fetchone()
        if row is not None:
            return row
    for variant in _barcode_variants(code):
        row = conn.execute(
            """SELECT p.* FROM product_barcodes b JOIN products p ON p.id=b.product_id
               WHERE b.barcode=? AND p.active=1""",
            (variant,),
        ).fetchone()
        if row is not None:
            return row
    return None


def scan_code(conn: sqlite3.Connection, text: str) -> tuple[sqlite3.Row | None, dict | None]:
    """What the till/receiving screen should do with a scanned string (3.2).

    A plain barcode is looked up as before. A GS1 2-D code (QR/DataMatrix
    or a GS1 Digital Link URL) is read for its GTIN, expiry, production
    date and lot - the GTIN is matched against the product codes the shop
    already uses (EAN-13/UPC-12/EAN-8 forms). Returns (product, gs1_info);
    gs1_info is None for a plain barcode. gs1_info["expired"] is True when
    the code's own expiry date has passed, so the till can warn."""
    info = expiry_module.parse_gs1(text)
    if info is None:
        return get_product_by_code(conn, text), None
    product = None
    for cand in expiry_module.gtin_candidates(info["gtin"]):
        product = get_product_by_code(conn, cand)
        if product is not None:
            break
    info["expired"] = bool(info["expiry"] and info["expiry"] < datetime.now().date().isoformat())
    return product, info


def add_barcode(conn: sqlite3.Connection, product_id: int, barcode: str) -> None:
    """Give a product an extra barcode. Refuses a barcode that already
    belongs to any product (as its main code or an extra one)."""
    barcode = (barcode or "").strip()
    if not barcode:
        raise ValueError("Barcode can't be blank.")
    if conn.execute("SELECT 1 FROM products WHERE id=?", (product_id,)).fetchone() is None:
        raise ValueError("Product not found.")
    if get_product_by_code_any(conn, barcode) is not None or conn.execute(
        "SELECT 1 FROM product_barcodes WHERE barcode=?", (barcode,)
    ).fetchone():
        raise ValueError(f"Barcode {barcode} is already used by another product.")
    conn.execute("INSERT INTO product_barcodes (product_id, barcode) VALUES (?,?)", (product_id, barcode))
    conn.commit()


def remove_barcode(conn: sqlite3.Connection, barcode: str) -> None:
    conn.execute("DELETE FROM product_barcodes WHERE barcode=?", ((barcode or "").strip(),))
    conn.commit()


def list_barcodes(conn: sqlite3.Connection, product_id: int) -> list[str]:
    return [r["barcode"] for r in conn.execute(
        "SELECT barcode FROM product_barcodes WHERE product_id=? ORDER BY barcode", (product_id,)
    )]


def get_product_by_code_any(conn: sqlite3.Connection, code: str) -> sqlite3.Row | None:
    """Like get_product_by_code but also matches inactive/deleted products
    (used to give a clear "already exists" error when adding a new product)."""
    for variant in _barcode_variants(code):
        row = conn.execute("SELECT * FROM products WHERE code=?", (variant,)).fetchone()
        if row is not None:
            return row
    return None


def add_product(
    conn: sqlite3.Connection,
    *,
    code: str,
    name_en: str,
    name_si: str = "",
    category: str,
    unit: str = "pcs",
    cost_price: float,
    cash_price: float,
    credit_price: float | None = None,
    wholesale_price: float | None = None,
    pack_size: int = 1,
    reorder_level: int = 10,
    is_perishable: bool = False,
    is_staple: bool = False,
    child_target: bool = False,
    initial_qty: float = 0.0,
    expiry_date: str | None = None,
    supplier_id: int | None = None,
    payment_method: str = "cash",
    cheque_number: str = "",
    cheque_date: str | None = None,
    shelf_life_days: int | None = None,
    mfg_date: str | None = None,
    expiry_period_days: int | None = None,
    lot_no: str | None = None,
    expiry_source: str | None = None,
    marked_price: float | None = None,
) -> int:
    """Register a brand-new product in the catalog.

    code is the barcode/PLU - it can be typed on the keyboard or filled in by
    scanning it with a USB barcode scanner (a scanner just types the digits
    into the focused field, same as a keyboard) or the phone scanner. Raises
    ValueError on bad/duplicate input. If initial_qty > 0, also creates an
    opening stock batch so the product shows stock on hand immediately -
    supplier_id (optional) records who that opening batch came from, same
    as any other batch receive_stock creates for a restock.

    payment_method covers how that OPENING stock was paid for - same
    meaning as receive_stock's own payment_method, and only relevant at
    all when initial_qty > 0 (a brand-new product with no opening stock
    hasn't actually cost anything yet, so payment_method is ignored in
    that case, whatever it's set to). 'cheque'/'credit' need a real
    supplier_id, same reasoning as receive_stock.
    """
    code = (code or "").strip()
    name_en = (name_en or "").strip()
    category = (category or "").strip()
    unit = (unit or "pcs").strip() or "pcs"

    if not code:
        raise ValueError("Barcode / code cannot be blank")
    if not name_en:
        raise ValueError("Product name cannot be blank")
    if not category:
        raise ValueError("Category cannot be blank")

    existing = get_product_by_code_any(conn, code)
    if existing is not None:
        raise ValueError(f"A product with code '{code}' already exists ({existing['name_en']})")

    if cost_price < 0:
        raise ValueError("Cost price cannot be negative")
    if cash_price <= 0:
        raise ValueError("Selling (cash) price must be greater than zero")
    if credit_price is None:
        credit_price = cash_price
    if wholesale_price is None:
        wholesale_price = cost_price
    if pack_size < 1:
        raise ValueError("Pack size must be at least 1")
    if reorder_level < 0:
        raise ValueError("Reorder level cannot be negative")
    if initial_qty < 0:
        raise ValueError("Initial quantity cannot be negative")
    if expiry_date:
        datetime.strptime(expiry_date, "%Y-%m-%d")  # raises ValueError if malformed
    if shelf_life_days is not None and int(shelf_life_days) <= 0:
        raise ValueError("Shelf life must be more than zero days.")
    if payment_method not in ("cash", "cheque", "credit"):
        raise ValueError(f"Unknown payment method: {payment_method}")
    if initial_qty > 0 and payment_method != "cash" and supplier_id is None:
        raise ValueError("A cheque or credit purchase needs a supplier selected - who is it owed to?")

    cur = conn.execute(
        """INSERT INTO products
           (code, name_en, name_si, category, unit, cost_price, cash_price,
            credit_price, wholesale_price, pack_size, reorder_level,
            is_perishable, is_staple, child_target, active)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)""",
        (code, name_en, name_si.strip(), category, unit, cost_price, cash_price,
         credit_price, wholesale_price, pack_size, reorder_level,
         1 if is_perishable else 0, 1 if is_staple else 0, 1 if child_target else 0),
    )
    product_id = cur.lastrowid
    if shelf_life_days:
        conn.execute("UPDATE products SET shelf_life_days=? WHERE id=?", (int(shelf_life_days), product_id))

    if initial_qty > 0:
        product_row = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        try:
            expiry_date, exp_source = expiry_module.resolve(
                conn, product_row, expiry_date=expiry_date, mfg_date=mfg_date,
                period_days=expiry_period_days, source_hint=expiry_source)
        except ValueError:
            conn.rollback()   # don't leave a half-created product behind
            raise
        payment_status = "credit" if payment_method == "credit" else "paid"
        batch_cur = conn.execute(
            """INSERT INTO stock_batches (product_id,batch_no,qty_received,qty_remaining,
               received_date,expiry_date,cost_price,supplier_id,payment_status,expiry_source,mfg_date,lot_no,
               marked_price)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (product_id, f"OPENING-{datetime.now().date().isoformat()}", initial_qty, initial_qty,
             datetime.now().date().isoformat(), expiry_date, cost_price, supplier_id, payment_status,
             exp_source, mfg_date or None, lot_no or None, _clean_marked(marked_price)),
        )
        if supplier_id is not None and payment_method != "cash":
            suppliers_module.record_purchase_payment(
                conn, supplier_id=supplier_id, batch_id=batch_cur.lastrowid, amount=initial_qty * cost_price,
                method=payment_method, cheque_number=cheque_number, cheque_date=cheque_date,
            )

    conn.commit()
    return product_id


def update_product(
    conn: sqlite3.Connection,
    product_id: int,
    *,
    name_en: str,
    name_si: str = "",
    category: str,
    unit: str = "pcs",
    cost_price: float,
    cash_price: float,
    credit_price: float | None = None,
    wholesale_price: float | None = None,
    pack_size: int = 1,
    reorder_level: int = 10,
    is_perishable: bool = False,
    is_staple: bool = False,
    child_target: bool = False,
) -> None:
    """Edit an existing product's details - name, category, prices, pack
    size, reorder level, shelf-placement flags. The barcode/code itself is
    NOT editable here: it's how every scan and every past stock batch/
    invoice line identifies the product, so changing it could silently
    disconnect history from the item it belongs to - add a new product
    instead if the code was genuinely wrong. Available to Admin/Owner from
    the Inventory screen's "Edit Item" button; unlike deactivate_product,
    this doesn't touch stock levels at all."""
    product = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
    if product is None:
        raise ValueError("Product not found")

    name_en = (name_en or "").strip()
    category = (category or "").strip()
    unit = (unit or "pcs").strip() or "pcs"

    if not name_en:
        raise ValueError("Product name cannot be blank")
    if not category:
        raise ValueError("Category cannot be blank")
    if cost_price < 0:
        raise ValueError("Cost price cannot be negative")
    if cash_price <= 0:
        raise ValueError("Selling (cash) price must be greater than zero")
    if credit_price is None:
        credit_price = cash_price
    if wholesale_price is None:
        wholesale_price = cost_price
    if pack_size < 1:
        raise ValueError("Pack size must be at least 1")
    if reorder_level < 0:
        raise ValueError("Reorder level cannot be negative")

    conn.execute(
        """UPDATE products SET name_en=?, name_si=?, category=?, unit=?, cost_price=?,
           cash_price=?, credit_price=?, wholesale_price=?, pack_size=?, reorder_level=?,
           is_perishable=?, is_staple=?, child_target=? WHERE id=?""",
        (name_en, (name_si or "").strip(), category, unit, cost_price, cash_price,
         credit_price, wholesale_price, pack_size, reorder_level,
         1 if is_perishable else 0, 1 if is_staple else 0, 1 if child_target else 0, product_id),
    )
    conn.commit()


def deactivate_product(conn: sqlite3.Connection, product_id: int) -> None:
    """Take a product off the active catalog/Inventory list - WITHOUT ever
    deleting its row. stock_batches and invoice_items reference a product
    by id, so a real DELETE would either break those references or
    silently orphan historical stock/sales figures against an item nobody
    can look up anymore (the same reasoning staff.py already applies to
    staff: deactivate, never delete). Also zeroes remaining quantity on
    every stock batch rather than leaving stale "phantom" stock on hand for
    an item nobody can sell anymore - the batch rows themselves stay
    untouched otherwise, so received-stock/cost history is preserved.
    Owner-only from the GUI (see gui/screens.py's InventoryScreen)."""
    product = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
    if product is None:
        raise ValueError("Product not found")
    conn.execute("UPDATE products SET active=0 WHERE id=?", (product_id,))
    conn.execute("UPDATE stock_batches SET qty_remaining=0" + ledger.label_sql() + " WHERE product_id=? AND qty_remaining<>0",
                 (*ledger.label_params("deactivate", product["code"]), product_id))
    conn.commit()


def reactivate_product(conn: sqlite3.Connection, product_id: int) -> None:
    """Undo deactivate_product - brings a removed item back onto the active
    catalog/Inventory list. Stock stays at zero (it was zeroed on
    deactivation, on purpose) - use Receive Stock (GRN) or the Add/Scan
    Item dialog afterwards to bring in fresh stock, same as for any other
    restock. Owner-only from the GUI."""
    product = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
    if product is None:
        raise ValueError("Product not found")
    conn.execute("UPDATE products SET active=1 WHERE id=?", (product_id,))
    conn.commit()


def receive_stock(
    conn: sqlite3.Connection,
    *,
    product_id: int,
    qty: float,
    cost_price: float | None = None,
    expiry_date: str | None = None,
    supplier_id: int | None = None,
    batch_no: str | None = None,
    payment_method: str = "cash",
    cheque_number: str = "",
    cheque_date: str | None = None,
    reason: str = "receive",
    commit: bool = True,
    mfg_date: str | None = None,
    expiry_period_days: int | None = None,
    lot_no: str | None = None,
    expiry_source: str | None = None,
    marked_price: float | None = None,
) -> int:
    """Add stock for a product that ALREADY exists in the catalog (a
    restock / GRN) - as opposed to add_product, which creates the catalog
    entry in the first place. Shared by the Inventory screen's "Receive
    Stock (GRN)" dialog and the "Add / Scan Item" dialog's existing-product
    path, so both go through the same validated, tested code.

    payment_method covers how THIS delivery is being paid for - 'cash'
    (the default, and the only option the Add/Scan Item dialog uses, to
    keep that already heavily-used flow simple) means paid in full on the
    spot, same as every restock before this existed. 'cheque' still marks
    the batch paid, but logs the cheque's date/amount as a reminder (see
    suppliers.record_purchase_payment / the Suppliers screen's "Cheques
    Due"). 'credit' ("not paid yet") raises the supplier's payable balance
    instead, to be settled later - see suppliers.pay_supplier. A
    cheque/credit purchase needs a real supplier_id to attach the payment
    to; skip payment_method (or pass 'cash') when there's no supplier on
    the batch."""
    product = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
    if product is None:
        raise ValueError("Product not found")
    if qty <= 0:
        raise ValueError("Quantity received must be greater than zero")
    if cost_price is None:
        cost_price = product["cost_price"]
    if cost_price < 0:
        raise ValueError("Cost price cannot be negative")
    # 3.2: every batch gets an expiry and a record of where it came from
    # (expiry.py). Perishables without any date information are refused.
    expiry_date, expiry_source = expiry_module.resolve(
        conn, product, expiry_date=expiry_date, mfg_date=mfg_date, period_days=expiry_period_days,
        source_hint=expiry_source)
    if payment_method not in ("cash", "cheque", "credit", "consignment"):
        raise ValueError(f"Unknown payment method: {payment_method}")
    if payment_method != "cash" and supplier_id is None:
        raise ValueError("A cheque, credit or consignment delivery needs a supplier selected - who is it owed to?")

    batch_no = batch_no or f"GRN-MANUAL-{datetime.now().date().isoformat()}"
    # 3.4: consignment stock belongs to the supplier until sold (stock_ext.py) -
    # nothing is owed at receiving.
    payment_status = {"credit": "credit", "consignment": "consignment"}.get(payment_method, "paid")
    cur = conn.execute(
        """INSERT INTO stock_batches (product_id,batch_no,qty_received,qty_remaining,
           received_date,expiry_date,cost_price,supplier_id,payment_status,change_reason,change_ref,
           expiry_source,mfg_date,lot_no,marked_price)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (product_id, batch_no, qty, qty, datetime.now().date().isoformat(), expiry_date, cost_price,
         supplier_id, payment_status, reason, batch_no, expiry_source, mfg_date or None, lot_no or None,
         _clean_marked(marked_price)),
    )
    batch_id = cur.lastrowid
    if supplier_id is not None and payment_method not in ("cash", "consignment"):
        suppliers_module.record_purchase_payment(
            conn, supplier_id=supplier_id, batch_id=batch_id, amount=qty * cost_price,
            method=payment_method, cheque_number=cheque_number, cheque_date=cheque_date, commit=commit,
        )
    if commit:
        conn.commit()
    return batch_id


def get_stock_on_hand(conn: sqlite3.Connection, product_id: int) -> float:
    row = conn.execute(
        "SELECT COALESCE(SUM(qty_remaining),0) q FROM stock_batches WHERE product_id=?",
        (product_id,),
    ).fetchone()
    return row["q"]


def _next_invoice_no(conn: sqlite3.Connection) -> str:
    row = conn.execute(
        "SELECT invoice_no FROM invoices ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if row is None:
        return "INV0000001"
    last_n = int(row["invoice_no"].replace("INV", ""))
    return f"INV{last_n + 1:07d}"


def _clean_marked(price) -> float | None:
    """Price printed on the pack (MRP) for a batch; None when not given."""
    if price in (None, ""):
        return None
    price = m.money(price)
    if price <= 0:
        raise ValueError("The price printed on the pack must be more than zero.")
    return price


def _pack_cap(batch) -> float | None:
    try:
        v = batch["marked_price"]
    except (IndexError, KeyError):
        return None
    return float(v) if v is not None else None


def _batches_for_line(conn, line: "CartLine", list_price: float | None = None) -> tuple[list, bool]:
    """Batches to take this line from, and whether the pack the customer
    brought matched a batch the system has in stock.

    Normal order is first-expiring first (expired last). When the till knows
    which pack it is - a lot or expiry date from the pack's QR code, or the
    price printed on the pack chosen by the cashier - matching batches go
    first. No match means the shelf and the records differ (for example the
    customer took an older pack the system thought was already sold): the
    sale still goes through and the product is flagged for a shelf check."""
    batches = _fifo_batches(conn, line.product_id)
    if not (line.lot_hint or line.expiry_hint or line.pack_price is not None):
        return batches, True

    def matches(b) -> bool:
        if line.lot_hint and (b["lot_no"] or "") == line.lot_hint:
            return True
        if line.expiry_hint and b["expiry_date"] == line.expiry_hint:
            return True
        if line.pack_price is not None and list_price is not None:
            cap = _pack_cap(b)
            batch_price = min(cap, list_price) if cap is not None else list_price
            return abs(batch_price - min(m.money(line.pack_price), list_price)) < 0.005
        return False

    first = [b for b in batches if matches(b)]
    rest = [b for b in batches if not matches(b)]
    enough = m.total(b["qty_remaining"] for b in first) + m.QTY_EPSILON >= m.qty(line.qty)
    return first + rest, bool(first) and enough


def price_choices(conn, product_id: int, price_tier: str = "cash", customer_id: int | None = None) -> list[dict]:
    """The different prices packs of this product can have on the shelf
    right now (3.3): the shelf price, or a lower price printed on an older
    batch. Never above the printed price. One entry per price, cheapest
    first: {price, qty, expiry, label}. More than one entry -> the till asks
    the cashier which price is on the pack."""
    p = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
    if p is None:
        return []
    special = _customer_prices(conn, customer_id, [product_id])
    list_price = m.money(special.get(product_id, p[PRICE_FIELD[price_tier]]))
    out: dict[float, dict] = {}
    for b in conn.execute("SELECT * FROM stock_batches WHERE product_id=? AND qty_remaining > 0", (product_id,)):
        cap = _pack_cap(b)
        price = m.money(min(cap, list_price)) if cap is not None else list_price
        e = out.setdefault(price, {"price": price, "qty": 0.0, "expiry": None, "printed": cap is not None})
        e["qty"] = m.qty(e["qty"] + b["qty_remaining"])
        if b["expiry_date"] and (e["expiry"] is None or b["expiry_date"] < e["expiry"]):
            e["expiry"] = b["expiry_date"]
    rows = sorted(out.values(), key=lambda e: e["price"])
    for e in rows:
        e["label"] = (f"LKR {e['price']:,.2f}" + (" (shelf price)" if e["price"] == list_price else " (older packs)")
                      + f" - {e['qty']:g} in stock")
    return rows


def keep_old_price_for_stock(conn, product_id: int, old_price: float, *, exclude_batch: int | None = None,
                             commit: bool = True) -> float:
    """After a price rise, the packs already in the shop still show the old
    printed price: record it on those batches (where no printed price was
    entered) so the till charges it until they are sold. Returns the units
    kept at the old price."""
    rows = conn.execute(
        "SELECT id, qty_remaining FROM stock_batches WHERE product_id=? AND qty_remaining > 0 AND marked_price IS NULL"
        + (" AND id <> ?" if exclude_batch else ""),
        (product_id, exclude_batch) if exclude_batch else (product_id,)).fetchall()
    for r in rows:
        conn.execute("UPDATE stock_batches SET marked_price=? WHERE id=?", (m.money(old_price), r["id"]))
    if commit:
        conn.commit()
    return m.total(r["qty_remaining"] for r in rows)


def raise_price_with_new_stock(conn, product_id: int, new_price: float, new_batch_id: int | None = None) -> float:
    """A delivery arrives with a higher printed price: make it the shelf
    (cash) price, and keep the packs already in the shop at the old price
    until they are sold. The credit price moves too when it was the same as
    the cash price. Returns the units kept at the old price."""
    p = conn.execute("SELECT cash_price, credit_price FROM products WHERE id=?", (product_id,)).fetchone()
    if p is None:
        raise ValueError("Product not found")
    new_price = m.money(new_price)
    old = m.money(p["cash_price"])
    if new_price <= old:
        return 0.0
    kept = keep_old_price_for_stock(conn, product_id, old, exclude_batch=new_batch_id, commit=False)
    same_credit = p["credit_price"] is not None and abs(float(p["credit_price"]) - old) < 0.005
    conn.execute("UPDATE products SET cash_price=?" + (", credit_price=?" if same_credit else "") + " WHERE id=?",
                 (new_price, new_price, product_id) if same_credit else (new_price, product_id))
    conn.commit()
    return kept


def _fifo_batches(conn: sqlite3.Connection, product_id: int) -> list[sqlite3.Row]:
    """Batches to sell from: first-expiring first, but batches already past
    their expiry come LAST (3.2) - the sale is booked against good stock, and
    what is left in an expired batch is then real waste, which keeps the
    expired-stock check and the waste data accurate."""
    return conn.execute(
        """SELECT * FROM stock_batches WHERE product_id=? AND qty_remaining>0
           ORDER BY (expiry_date IS NOT NULL AND expiry_date < ?), (expiry_date IS NULL), expiry_date, received_date""",
        (product_id, datetime.now().date().isoformat()),
    ).fetchall()


def _safe_rollback(conn) -> None:
    """Undo whatever the current transaction wrote. Never raises - it is
    only ever called while another error is already on its way up, and
    that original error is the one the cashier needs to see."""
    try:
        conn.rollback()
    except Exception:
        pass


def _is_invoice_no_clash(error: Exception) -> bool:
    return "invoice_no" in str(error)


def _insert_invoice_header(conn, values: tuple, invoice_no_hint: str | None) -> tuple[int, str]:
    """Insert the invoices row, picking the next free invoice number.

    Two tills checking out at the same instant can both read the same "last
    invoice number" - the UNIQUE constraint then rejects the second insert.
    Instead of failing that sale, take the next number and try again. A
    rejected INSERT only cancels that one statement, not the transaction,
    so the stock already deducted for this sale stays in place."""
    candidates = [invoice_no_hint] if invoice_no_hint else []
    last_error = None
    for attempt in range(8):
        invoice_no = candidates.pop(0) if candidates else _next_invoice_no(conn)
        try:
            cur = conn.execute(
                """INSERT INTO invoices (invoice_no, uuid, datetime, staff_id, customer_name, customer_id,
                   price_tier, payment_type, subtotal, discount, net_total, cash_paid, balance,
                   tax_total, prices_include_vat, customer_tin, terminal, origin_ref)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (invoice_no, *values, invoice_no_hint if invoice_no_hint and invoice_no_hint != invoice_no else None),
            )
            return cur.lastrowid, invoice_no
        except (sqlite3.IntegrityError, netclient.RemoteIntegrityError) as e:
            if not _is_invoice_no_clash(e):
                raise
            last_error = e
    raise ValueError(f"Could not get a free invoice number, please try again ({last_error}).")


def _invoice_result_from_row(conn, inv) -> InvoiceResult:
    items = conn.execute(
        "SELECT product_id, batch_id, qty, unit_price, discount, line_total FROM invoice_items WHERE invoice_id=?",
        (inv["id"],),
    ).fetchall()
    return InvoiceResult(
        invoice_id=inv["id"], invoice_no=inv["invoice_no"], subtotal=inv["subtotal"],
        discount=inv["discount"], net_total=inv["net_total"], cash_paid=inv["cash_paid"],
        balance=inv["balance"],
        lines=[(r["product_id"], r["batch_id"], r["qty"], r["unit_price"], r["discount"], r["line_total"]) for r in items],
    )


def _customer_prices(conn, customer_id, product_ids) -> dict:
    """Customer-specific prices (3.0, Customers -> Special Prices)."""
    if customer_id is None or not product_ids:
        return {}
    try:
        marks = ",".join("?" * len(product_ids))
        return {r[0]: r[1] for r in conn.execute(
            f"SELECT product_id, price FROM customer_prices WHERE customer_id=? AND product_id IN ({marks})",
            (customer_id, *product_ids))}
    except sqlite3.OperationalError:
        return {}


def _unit_cost(conn, product) -> float:
    """Latest cost the shop paid (newest batch), else the product's cost price."""
    row = conn.execute(
        "SELECT cost_price FROM stock_batches WHERE product_id=? AND cost_price > 0 ORDER BY id DESC LIMIT 1",
        (product["id"],)).fetchone()
    if row and row[0]:
        return float(row[0])
    try:
        return float(product["cost_price"] or 0)
    except (IndexError, KeyError):
        return 0.0


def price_warnings(conn, item_rows_or_cart, price_tier: str = "cash") -> list[str]:
    """Plain-language warnings for lines sold below cost or below the
    product's minimum price. Accepts invoice item rows or CartLines."""
    out = []
    for r in item_rows_or_cart:
        if isinstance(r, CartLine):
            p = conn.execute("SELECT * FROM products WHERE id=?", (r.product_id,)).fetchone()
            if p is None or not r.qty:
                continue
            price = m.money(r.unit_price if r.unit_price is not None else p[PRICE_FIELD[price_tier]])
            each = m.money((m.mul(price, r.qty) - m.money(r.discount or 0)) / m.qty(r.qty))
        else:
            p = conn.execute("SELECT * FROM products WHERE id=?", (r[0],)).fetchone()
            if p is None or not r[2]:
                continue
            each = m.money(r[5] / r[2])
        cost = _unit_cost(conn, p)
        min_price = float(p["min_price"]) if "min_price" in p.keys() and p["min_price"] else 0.0
        if min_price and each + 0.001 < min_price:
            out.append(f"{p['name_en']}: LKR {each:,.2f} is below the minimum price LKR {min_price:,.2f}")
        elif cost and each + 0.001 < cost:
            out.append(f"{p['name_en']}: LKR {each:,.2f} is below cost LKR {cost:,.2f}")
    return out


def _check_price_rules(conn, item_rows, products) -> None:
    """Below the minimum price is always refused without approval. Below
    cost is refused only when the shop switched on 'block below cost'."""
    try:
        row = conn.execute("SELECT block_below_cost FROM shop_settings WHERE id=1").fetchone()
        block_cost = bool(row and row[0])
    except sqlite3.OperationalError:
        block_cost = False
    problems = []
    for w in price_warnings(conn, item_rows):
        if "minimum price" in w or block_cost:
            problems.append(w)
    if problems:
        raise PriceRuleError("Needs manager approval:\n" + "\n".join(problems))


def quote_redemptions(conn, customer_id, points: int, voucher_code: str | None, amount_due: float) -> tuple[float, float]:
    """(points value, voucher value) that checkout would take off
    `amount_due` - for the till to show the amount still to pay before the
    sale is posted. Read-only; raises ValueError with a plain message."""
    points_value = 0.0
    due = m.money(amount_due)
    if points:
        if customer_id is None:
            raise ValueError("Choose the customer before redeeming loyalty points.")
        points_value, _ = loyalty_module.redemption_quote(conn, customer_id, points, due)
        due = m.money(due - points_value)
    voucher_value = 0.0
    if voucher_code:
        v = loyalty_module.check_voucher(conn, voucher_code)
        voucher_value = m.money(min(v["balance"], due))
    return points_value, voucher_value


def _avg_price(parts, prices) -> float:
    q = m.total(t for _, t in parts)
    return m.money(m.total(m.mul(pr, t) for (_, t), pr in zip(parts, prices)) / q) if q else (prices[0] if prices else 0.0)


def get_invoice_by_uuid(conn, txn_uuid: str):
    return conn.execute("SELECT * FROM invoices WHERE uuid=?", (txn_uuid,)).fetchone()


def create_invoice(
    conn: sqlite3.Connection,
    staff_id: int,
    cart: list[CartLine],
    price_tier: str = "cash",
    payment_type: str = "cash",
    customer_name: str = "Walk-in",
    customer_id: int | None = None,
    cash_paid: float | None = None,
    allow_backorder: bool = False,
    payments: list[tuple[str, float]] | None = None,
    *,
    txn_uuid: str | None = None,
    sold_at: str | None = None,
    invoice_no_hint: str | None = None,
    enforce_credit_limit: bool = True,
    terminal: str | None = None,
    loyalty_points_redeem: int = 0,
    voucher_code: str | None = None,
    voucher_amount: float | None = None,
    bill_discount: float = 0.0,
    discount_reason: str = "",
    price_approved: bool = False,
    apply_promotions: bool = False,
) -> InvoiceResult:
    """Post a sale. Raises InsufficientStockError unless allow_backorder=True
    (backorder still sells, just without a batch reference / expiry deduction -
    useful for a shop still entering its opening stock).

    Two ways to pay:
    - Simple (default): payment_type is one of cash/card/cheque/credit and
      cash_paid is how much was actually handed over now (defaults to the
      full net_total, or 0 for a pure credit sale).
    - Split/mixed: pass `payments` as a list of (method, amount) tuples, e.g.
      [("cash", 500.0), ("card", 1200.0)] or [("cash", 300.0), ("credit", 900.0)]
      for part-cash/part-credit. Each row is recorded in invoice_payments.

    A sale with any "credit" portion requires customer_id, and raises
    customers.CreditLimitExceededError if it would push that customer's
    outstanding balance over their credit limit.

    Safety guarantees (core-hardening, Dec 2026):
    - All-or-nothing: everything is checked BEFORE anything is written, and
      the writes happen in one transaction that is rolled back on any error,
      so a refused sale (credit limit, stock, bad discount) never changes stock.
    - Stock is reduced relatively (qty_remaining = qty_remaining - n), never
      overwritten with a value read earlier, so two tills selling the same
      item at the same time can't erase each other's sale.
    - Every sale has a txn_uuid. Posting the same txn_uuid twice returns
      the first sale instead of creating a duplicate - this is what makes
      replaying an offline till's sales safe.
    - On a Cashier Till that is offline, the whole sale is queued as ONE
      "sale" command (see offline_sync.OfflineConnection.command_scope), not
      as raw SQL, and replayed through this same function on the Main Till."""
    if price_tier not in PRICE_FIELD:
        raise ValueError(f"Unknown price_tier: {price_tier}")
    if not cart:
        raise ValueError("The cart is empty.")
    price_field = PRICE_FIELD[price_tier]
    txn_uuid = txn_uuid or uuid.uuid4().hex

    existing = get_invoice_by_uuid(conn, txn_uuid)
    if existing is not None:
        return _invoice_result_from_row(conn, existing)

    # ---- 1. Read and plan. Nothing is written in this step. ----
    mismatches = []  # (product_id, kind, detail) - pack on the counter not in the records (3.3)
    batch_caps = {}  # batch id -> price printed on its packs (3.3)
    plan = []  # (product row, [(batch_id or None, qty)], line discount)
    overrides = []  # per cart line: (override price or None, reason)
    for line in cart:
        line_qty = m.qty(line.qty)
        if line_qty <= 0:
            raise ValueError("Quantity must be more than zero.")
        p = conn.execute("SELECT * FROM products WHERE id=?", (line.product_id,)).fetchone()
        if p is None:
            raise ValueError(f"Unknown product_id {line.product_id}")
        available = get_stock_on_hand(conn, line.product_id)
        if not m.qty_enough(available, line_qty) and not allow_backorder:
            raise InsufficientStockError(p["name_en"], line_qty, m.qty(available))
        parts = []
        left = line_qty
        special_lp = _customer_prices(conn, customer_id, [p["id"]]).get(p["id"])
        lp_for_match = m.money(special_lp if special_lp is not None else p[price_field])
        ordered, matched = _batches_for_line(conn, line, lp_for_match)
        if not matched:
            kind = ("price" if line.pack_price is not None and not (line.lot_hint or line.expiry_hint) else "pack")
            mismatches.append((p["id"], kind, (
                f"Pack at LKR {line.pack_price:,.2f} sold, but the records had no stock at that price"
                if kind == "price" else
                f"Pack {'lot ' + line.lot_hint if line.lot_hint else 'expiry ' + str(line.expiry_hint)} sold, "
                "but the records had no stock from that batch")))
        caps = {b["id"]: _pack_cap(b) for b in ordered}
        for b in ordered:
            if left <= 0:
                break
            take = m.qty(min(b["qty_remaining"], left))
            if take <= 0:
                continue
            parts.append((b["id"], take))
            left = m.qty(left - take)
        if left > m.QTY_EPSILON:
            if not allow_backorder:
                raise InsufficientStockError(p["name_en"], line_qty, m.qty(line_qty - left))
            parts.append((None, left))  # backorder remainder with no batch reference
        plan.append((p, parts, m.money(line.discount or 0)))
        batch_caps.update(caps)
        overrides.append((m.money(line.unit_price) if line.unit_price is not None else None,
                          (line.override_reason or "").strip(),
                          m.money(line.pack_price) if line.pack_price is not None else None))

    # ---- 2. Amounts, in decimal, rounded once per stored line. ----
    item_rows = []  # (product_id, batch_id, qty, unit_price, discount, line_total)
    item_extra = []  # per item row: (list_price or None, override reason or None)
    gross_parts = []
    special = _customer_prices(conn, customer_id, [p["id"] for p, _, _ in plan])
    priced = []  # per cart line: (list price, unit price charged, override reason)
    for (p, _parts, _d), (override, why, _pack) in zip(plan, overrides):
        list_price = m.money(special.get(p["id"], p[price_field]))
        unit_price = list_price
        if override is not None and abs(override - list_price) > 0.0001:
            if override < 0:
                raise ValueError(f"Price for '{p['name_en']}' can't be negative.")
            if not why:
                raise ValueError(f"Give a reason for changing the price of '{p['name_en']}'.")
            unit_price = override
        priced.append((list_price, unit_price, why))

    def part_prices(i: int) -> list[float]:
        """Price charged for each batch part of cart line i (3.3). Never
        more than the price printed on the pack: the cashier's choice of
        pack price, else each batch's own printed price. A manual price
        change (with its reason) still wins."""
        p_, parts_, _d = plan[i]
        list_price_, unit_price_, _w = priced[i]
        override_, _why, pack_ = overrides[i]
        if override_ is not None and abs(override_ - list_price_) > 0.0001:
            return [unit_price_ for _ in parts_]
        if pack_ is not None:
            return [m.money(min(unit_price_, pack_)) for _ in parts_]
        out_ = []
        for bid, _t in parts_:
            cap = batch_caps.get(bid)
            out_.append(m.money(min(unit_price_, cap)) if cap is not None else unit_price_)
        return out_

    # Promotion rules (3.0, promotions_engine.py) on top of the till's own
    # line discounts. The engine only reads; usage is written with the sale.
    promo_applied, promo_line_rule = [], {}
    if apply_promotions:
        from . import promotions_engine
        promo_lines = [promotions_engine.Line(product_id=p["id"], qty=m.total(t for _, t in parts),
                                              unit_price=_avg_price(parts, part_prices(i)),
                                              category=p["category"], discount=d)
                       for i, (p, parts, d) in enumerate(plan)]
        promo_applied = promotions_engine.evaluate(
            conn, promo_lines, customer_id=customer_id, tier=loyalty_module.customer_tier(conn, customer_id),
            at=datetime.fromisoformat(sold_at) if sold_at else None)
        if promo_applied:
            plan = [(p, parts, m.money(d + pl.extra)) for (p, parts, d), pl in zip(plan, promo_lines)]
            promo_line_rule = {i: pl.rule_ids[0] for i, pl in enumerate(promo_lines) if pl.rule_ids}

    item_promo = []  # per item row: promotion id or None
    pack_priced_rows = set()  # item rows charged the price printed on the pack (exempt from minimum price)
    for idx, ((p, parts, line_discount), (list_price, unit_price, why)) in enumerate(zip(plan, priced)):
        prices = part_prices(idx)
        gross = [m.mul(pr, take) for (_, take), pr in zip(parts, prices)]
        if line_discount < 0:
            raise ValueError(f"Discount on '{p['name_en']}' can't be negative.")
        if line_discount > m.total(gross) + 0.001:
            raise ValueError(f"Discount on '{p['name_en']}' is more than that line's total.")
        shares = m.split(line_discount, gross)  # spread over every part, backorder included
        for (batch_id, take), g, share, pr in zip(parts, gross, shares, prices):
            if pr != unit_price:
                pack_priced_rows.add(len(item_rows))
            item_rows.append((p["id"], batch_id, take, pr, share, m.money(g - share)))
            if pr != unit_price:
                item_extra.append((list_price, "price printed on the pack"))
            else:
                item_extra.append((list_price, why) if unit_price != list_price else (None, None))
            item_promo.append(promo_line_rule.get(idx))
        gross_parts.extend(gross)

    # Bill discount (3.0): kept on the invoice with its reason, and also
    # spread over the lines so each line still shows what was really paid
    # (returns refund that price).
    bill_discount = m.money(bill_discount or 0)
    if bill_discount < 0:
        raise ValueError("The bill discount can't be negative.")
    if bill_discount:
        lines_total = m.total(r[5] for r in item_rows)
        if bill_discount > lines_total + 0.001:
            raise ValueError("The bill discount is more than the bill.")
        shares = m.split(bill_discount, [r[5] for r in item_rows])
        item_rows = [(pid, bid, q, up, m.money(d + sh), m.money(lt - sh))
                     for (pid, bid, q, up, d, lt), sh in zip(item_rows, shares)]

    if not price_approved:
        _check_price_rules(conn, [r for i, r in enumerate(item_rows) if i not in pack_priced_rows],
                           {p["id"]: p for p, _, _ in plan})

    subtotal = m.total(gross_parts)
    net_total = m.total(r[5] for r in item_rows)  # the invoice IS the sum of its lines
    discount_total = m.money(subtotal - net_total)

    # VAT (tax.py) - all zeros unless the shop is VAT-registered. With
    # VAT-inclusive prices (normal retail) the total doesn't change; with
    # exclusive prices the VAT is added on top of the lines.
    sold_at = sold_at or datetime.now().isoformat(timespec="seconds")
    from . import finance
    finance.assert_open(conn, sold_at, "This sale")   # 3.4: closed periods can't change
    terminal = terminal or THIS_TERMINAL
    line_tax, tax_added, prices_include_vat = tax_module.line_taxes(
        conn, item_rows, {p["id"]: p for p, _, _ in plan}, sold_at)
    tax_total = m.total(t for _, t in line_tax)
    net_total = m.money(net_total + tax_added)

    # Loyalty points and vouchers are tenders: they pay part of the bill and
    # are recorded in invoice_payments. net_total stays the sum of the lines.
    due = net_total
    points_value, points_used, voucher_value = 0.0, 0, 0.0
    if (loyalty_points_redeem or voucher_code) and getattr(conn, "_online", True) is False:
        raise ValueError("Points and vouchers can only be used while this till is connected to the Main Till.")
    if loyalty_points_redeem:
        if customer_id is None:
            raise ValueError("Choose the customer before redeeming loyalty points.")
        points_value, points_used = loyalty_module.redemption_quote(conn, customer_id, loyalty_points_redeem, due)
        due = m.money(due - points_value)
    if voucher_code:
        v = loyalty_module.check_voucher(conn, voucher_code)
        voucher_value = m.money(min(m.money(voucher_amount) if voucher_amount else v["balance"], v["balance"], due))
        if voucher_value <= 0:
            raise ValueError("Nothing left to pay with the voucher.")
        voucher_code = v["code"]
    due = m.money(due - voucher_value)
    redeemed_total = m.money(points_value + voucher_value)

    customer_tin = None
    if customer_id is not None and tax_total:
        row = conn.execute("SELECT tin FROM customers WHERE id=?", (customer_id,)).fetchone()
        customer_tin = row["tin"] if row else None

    credit_amount = 0.0
    references: dict[str, str] = {}
    if payments:
        cleaned = []
        for entry in payments:
            method, amount = entry[0], entry[1]
            ref = (entry[2] if len(entry) > 2 else "") or ""
            if method not in PAYMENT_METHODS or method in ("points", "voucher"):
                raise ValueError(f"Unknown payment method: {method}")
            if m.money(amount) < 0:
                raise ValueError("A payment amount can't be negative.")
            if ref.strip():
                references[method] = ref.strip()
            cleaned.append((method, m.money(amount)))
        payments = cleaned
        total_paid = m.total(a for _, a in payments)
        credit_amount = m.total(a for meth, a in payments if meth == "credit")
        paid = m.money(total_paid - credit_amount)
        balance = m.money(total_paid - due)
        methods = {meth for meth, _ in payments}
        if redeemed_total:
            methods |= {loyalty_module.POINTS_METHOD} if points_value else set()
            methods |= {loyalty_module.VOUCHER_METHOD} if voucher_value else set()
        payment_type = "mixed" if len(methods) > 1 else next(iter(methods))
    else:
        paid = m.money(cash_paid) if cash_paid is not None else (due if payment_type != "credit" else 0.0)
        balance = m.money(paid - due)
        if payment_type == "credit":
            credit_amount = m.money(due - paid)
        if redeemed_total and (paid > 0 or credit_amount > 0):
            payment_type = "mixed"
        elif redeemed_total:
            payment_type = loyalty_module.VOUCHER_METHOD if voucher_value and not points_value else (
                loyalty_module.POINTS_METHOD if points_value and not voucher_value else "mixed")

    if credit_amount > 0:
        if customer_id is None:
            raise ValueError("customer_id is required when part of a sale is on credit.")
        if enforce_credit_limit:
            customers_module.check_credit_limit(conn, customer_id, credit_amount)

    if payments:
        recorded_payments = list(payments)
    elif credit_amount > 0 or (payment_type == "credit"):
        recorded_payments = []
        if paid > 0:
            recorded_payments.append(("cash", paid))
        if credit_amount > 0:
            recorded_payments.append(("credit", credit_amount))
    else:
        # The amount recorded is what the shop RETAINS, not what was
        # tendered - change handed back leaves the same drawer.
        simple_method = payment_type if payment_type not in ("mixed", loyalty_module.POINTS_METHOD,
                                                              loyalty_module.VOUCHER_METHOD) else "cash"
        recorded_payments = [(simple_method, m.money(min(paid, due)))]
    if points_value:
        recorded_payments.append((loyalty_module.POINTS_METHOD, points_value))
    if voucher_value:
        recorded_payments.append((loyalty_module.VOUCHER_METHOD, voucher_value))
    paid = m.money(paid + redeemed_total)   # invoices.cash_paid = everything except credit
    points_earned = loyalty_module.points_for_purchase(conn, customer_id, due,
                                                       loyalty_module.tier_multiplier(conn, customer_id))

    # ---- 3. Write everything in one transaction. ----
    command_payload = {
        "staff_id": staff_id,
        "cart": [_cart_dict(c) for c in cart],
        "bill_discount": bill_discount, "discount_reason": discount_reason, "price_approved": True,
        "apply_promotions": apply_promotions,
        "price_tier": price_tier, "payment_type": payment_type, "customer_name": customer_name,
        "customer_id": customer_id, "cash_paid": cash_paid,
        "payments": [(meth, a, references.get(meth, "")) for meth, a in payments] if payments else None,
        "txn_uuid": txn_uuid, "sold_at": sold_at, "terminal": terminal,
        "loyalty_points_redeem": loyalty_points_redeem, "voucher_code": voucher_code,
        "voucher_amount": voucher_value or None,
    }
    scope = getattr(conn, "command_scope", None)
    try:
        with (scope("sale", command_payload) if scope else nullcontext()) as queued:
            for product_id, batch_id, take, *_ in item_rows:
                if batch_id is None:
                    continue
                cur = conn.execute(
                    """UPDATE stock_batches SET qty_remaining = ROUND(qty_remaining - ?, 3)""" + ledger.label_sql()
                    + """ WHERE id=? AND qty_remaining + ? >= ?""",
                    (take, *ledger.label_params("sale", txn_uuid), batch_id, m.QTY_EPSILON, take),
                )
                if cur.rowcount == 0:
                    name = next(p["name_en"] for p, _, _ in plan if p["id"] == product_id)
                    raise InsufficientStockError(name, take, 0.0)  # another till sold it a moment ago
            invoice_id, invoice_no = _insert_invoice_header(
                conn,
                (txn_uuid, sold_at, staff_id, customer_name, customer_id, price_tier, payment_type,
                 subtotal, discount_total, net_total, paid, balance, tax_total,
                 1 if prices_include_vat else 0, customer_tin, terminal),
                invoice_no_hint,
            )
            conn.executemany(
                """INSERT INTO invoice_items (invoice_id,product_id,batch_id,qty,unit_price,discount,line_total,
                   tax_rate,tax_amount,list_price,override_reason,promotion_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                [(invoice_id, *row, rate, tax, lp, why, promo)
                 for row, (rate, tax), (lp, why), promo in zip(item_rows, line_tax, item_extra, item_promo)],
            )
            if promo_applied:
                from . import promotions_engine
                promotions_engine.record_usage(conn, invoice_id, customer_id, promo_applied)
            for pid_, kind_, detail_ in mismatches:   # 3.3: the shelf and the records differ
                conn.execute("INSERT INTO shelf_signals (product_id, at, kind, detail, invoice_id) VALUES (?,?,?,?,?)",
                             (pid_, sold_at, kind_, detail_, invoice_id))
            conn.executemany(
                "INSERT INTO invoice_payments (invoice_id, method, amount, reference) VALUES (?,?,?,?)",
                [(invoice_id, meth, a, references.get(meth)) for meth, a in recorded_payments if a > 0],
            )
            if bill_discount:
                conn.execute("UPDATE invoices SET bill_discount=?, discount_reason=? WHERE id=?",
                             (bill_discount, (discount_reason or "").strip() or None, invoice_id))
            if credit_amount > 0:
                conn.execute(
                    "UPDATE customers SET credit_balance = ROUND(credit_balance + ?, 2) WHERE id=?",
                    (credit_amount, customer_id),
                )
            if points_used:
                loyalty_module.redeem_points(conn, customer_id=customer_id, invoice_id=invoice_id,
                                             txn_uuid=txn_uuid, points=points_used)
            if voucher_value:
                loyalty_module.apply_voucher(conn, code=voucher_code, invoice_id=invoice_id,
                                             txn_uuid=txn_uuid, amount=voucher_value)
            if customer_id is not None and points_earned:
                loyalty_module.earn_points(conn, customer_id=customer_id, invoice_id=invoice_id,
                                           txn_uuid=txn_uuid, points=points_earned)
            conn.commit()
    except BaseException:
        _safe_rollback(conn)
        raise

    return InvoiceResult(
        invoice_id=invoice_id, invoice_no=invoice_no, subtotal=subtotal,
        discount=discount_total, net_total=net_total, cash_paid=paid,
        balance=balance, lines=item_rows, amount_due=due, points_redeemed=points_used,
        points_value=points_value, voucher_value=voucher_value, points_earned=points_earned,
    )


def void_invoice(conn: sqlite3.Connection, invoice_id: int, staff_id: int | None = None, reason: str = "") -> None:
    """Reverse an invoice: restore stock to the batches it was drawn from,
    reverse any credit-account charge it created, and mark it voided.
    All-or-nothing: rolled back on any error.

    The invoice's own figures are never changed - an `invoice_voids` row
    records who voided it, when and why, and every stock movement it
    causes is labelled 'void' in the ledger."""
    void_uuid = uuid.uuid4().hex
    inv = conn.execute("SELECT * FROM invoices WHERE id=?", (invoice_id,)).fetchone()
    if inv is None or inv["voided"]:
        return
    from . import finance
    finance.assert_open(conn, inv["datetime"], "This bill")   # 3.4
    items = conn.execute("SELECT * FROM invoice_items WHERE invoice_id=?", (invoice_id,)).fetchall()
    returned = conn.execute(
        "SELECT product_id, batch_id, COALESCE(SUM(qty),0) q FROM returns WHERE invoice_id=? GROUP BY product_id, batch_id",
        (invoice_id,),
    ).fetchall()
    already_back = {(r["product_id"], r["batch_id"]): r["q"] for r in returned}
    try:
        for it in items:
            if it["batch_id"] is None:
                continue
            # Anything already returned against this line went back to stock then - don't add it twice.
            key = (it["product_id"], it["batch_id"])
            back = min(it["qty"], already_back.get(key, 0.0))
            already_back[key] = already_back.get(key, 0.0) - back
            restore = m.qty(it["qty"] - back)
            if restore > 0:
                conn.execute(
                    "UPDATE stock_batches SET qty_remaining = ROUND(qty_remaining + ?, 3)" + ledger.label_sql()
                    + " WHERE id=?",
                    (restore, *ledger.label_params("void", inv["invoice_no"]), it["batch_id"]),
                )
        credit_charged = m.money(inv["net_total"] - inv["cash_paid"])
        if inv["customer_id"] is not None and credit_charged > 0:
            conn.execute(
                "UPDATE customers SET credit_balance = ROUND(credit_balance - ?, 2) WHERE id=?",
                (credit_charged, inv["customer_id"]),
            )
        # Points earned are taken back; points and voucher money spent are given back.
        loyalty_module.reverse_by_invoice(conn, invoice_id, reason=f"Void {inv['invoice_no']}")
        loyalty_module.restore_voucher_for_invoice(conn, invoice_id, 1.0, reason=f"Void {inv['invoice_no']}")
        from . import promotions_engine
        promotions_engine.reverse_usage(conn, invoice_id)
        conn.execute("UPDATE invoices SET voided=1 WHERE id=?", (invoice_id,))
        conn.execute(
            "INSERT INTO invoice_voids (invoice_id, uuid, voided_at, staff_id, reason) VALUES (?,?,?,?,?)",
            (invoice_id, void_uuid, datetime.now().isoformat(timespec="seconds"), staff_id, reason or None),
        )
        conn.commit()
    except BaseException:
        _safe_rollback(conn)
        raise


# ---------------------------------------------------------------------------
# Item return / refund - a dedicated flow against a past invoice, matching
# the "Item Return" button on the sample POS system's invoice screen. Unlike
# a full void, a return can cover just some of the lines/quantity on an
# invoice (a customer keeping 3 of the 5 items they bought).
# ---------------------------------------------------------------------------

def returnable_items(conn: sqlite3.Connection, invoice_id: int) -> list[dict]:
    """Invoice lines with how much of each is still eligible to be returned
    (original qty minus whatever has already been returned against it)."""
    items = conn.execute(
        """SELECT ii.id AS invoice_item_id, ii.product_id, ii.batch_id, ii.qty, ii.unit_price,
                  p.name_en
           FROM invoice_items ii JOIN products p ON p.id = ii.product_id
           WHERE ii.invoice_id=?""",
        (invoice_id,),
    ).fetchall()
    already = conn.execute(
        """SELECT ii.id AS invoice_item_id, COALESCE(SUM(r.qty),0) AS returned
           FROM invoice_items ii LEFT JOIN returns r
             ON r.invoice_id=ii.invoice_id AND r.product_id=ii.product_id AND
                (r.batch_id IS ii.batch_id)
           WHERE ii.invoice_id=? GROUP BY ii.id""",
        (invoice_id,),
    ).fetchall()
    returned_by_item = {r["invoice_item_id"]: r["returned"] for r in already}
    result = []
    for it in items:
        returned = returned_by_item.get(it["invoice_item_id"], 0.0)
        remaining = round(it["qty"] - returned, 4)
        if remaining > 1e-6:
            result.append(
                {
                    "invoice_item_id": it["invoice_item_id"],
                    "product_id": it["product_id"],
                    "batch_id": it["batch_id"],
                    "name_en": it["name_en"],
                    "unit_price": it["unit_price"],
                    "returnable_qty": remaining,
                }
            )
    return result


def _next_credit_note_no(conn) -> str:
    row = conn.execute("SELECT note_no FROM credit_notes ORDER BY id DESC LIMIT 1").fetchone()
    n = int(row["note_no"].replace("CN", "")) + 1 if row else 1
    return f"CN{n:07d}"


def return_items(
    conn: sqlite3.Connection, invoice_id: int, lines: list[tuple[int, int | None, float]], reason: str = "",
    staff_id: int | None = None,
) -> float:
    """Return some quantity of one or more lines from an invoice: restocks
    the batch it came from (if any) and logs the refund value. `lines` is a
    list of (product_id, batch_id, qty) tuples - batch_id may be None for a
    backorder line. Returns the total refund amount.

    All-or-nothing, and refuses to return more than is still returnable on
    that line (so the same item can't be refunded twice). The refund uses
    the price actually charged after that line's discount, not the list price."""
    inv = conn.execute("SELECT * FROM invoices WHERE id=?", (invoice_id,)).fetchone()
    if inv is None:
        raise ValueError(f"Unknown invoice_id {invoice_id}")
    if inv["voided"]:
        raise ValueError("This invoice was voided, so nothing on it can be returned.")
    returnable = {}
    for r in returnable_items(conn, invoice_id):
        key = (r["product_id"], r["batch_id"])
        returnable[key] = returnable.get(key, 0.0) + r["returnable_qty"]
    refunds = []
    now = datetime.now().isoformat(timespec="seconds")
    try:
        # One credit note per return; its amount is filled in once the lines are priced.
        note_no = _next_credit_note_no(conn)
        note_cur = conn.execute(
            "INSERT INTO credit_notes (note_no, uuid, invoice_id, issued_at, staff_id, amount, reason) VALUES (?,?,?,?,?,0,?)",
            (note_no, uuid.uuid4().hex, invoice_id, now, staff_id, reason or None),
        )
        credit_note_id = note_cur.lastrowid
        for product_id, batch_id, qty in lines:
            qty = m.qty(qty)
            if qty <= 0:
                continue
            key = (product_id, batch_id)
            if not m.qty_enough(returnable.get(key, 0.0), qty):
                raise ValueError(
                    f"Can't return {qty} of product {product_id}: only {m.qty(returnable.get(key, 0.0))} left to return on this invoice."
                )
            returnable[key] = returnable.get(key, 0.0) - qty
            item = conn.execute(
                """SELECT SUM(qty) q, SUM(line_total) lt FROM invoice_items WHERE invoice_id=? AND product_id=? AND
                   (batch_id IS ?)""",
                (invoice_id, product_id, batch_id),
            ).fetchone()
            paid_per_unit = (item["lt"] / item["q"]) if item and item["q"] else 0.0
            refund = m.mul(paid_per_unit, qty)
            refunds.append(refund)
            if batch_id is not None:
                conn.execute(
                    "UPDATE stock_batches SET qty_remaining = ROUND(qty_remaining + ?, 3)" + ledger.label_sql()
                    + " WHERE id=?",
                    (qty, *ledger.label_params("return", note_no), batch_id),
                )
            conn.execute(
                """INSERT INTO returns (invoice_id, product_id, batch_id, qty, refund_amount, returned_at, reason,
                   credit_note_id) VALUES (?,?,?,?,?,?,?,?)""",
                (invoice_id, product_id, batch_id, qty, refund, now, reason, credit_note_id),
            )
        total_refund = m.total(refunds)
        if not refunds:
            raise ValueError("Nothing to return - choose at least one item and a quantity above zero.")
        conn.execute("UPDATE credit_notes SET amount=? WHERE id=?", (total_refund, credit_note_id))
        # Loyalty: take back the share of earned points, give back the share
        # of points/voucher used. The part of the bill that was paid with
        # points or a voucher goes back there, not out of the drawer.
        all_back = all(v <= m.QTY_EPSILON for v in returnable.values())
        fraction = 1.0 if all_back else (float(total_refund) / float(inv["net_total"]) if inv["net_total"] else 0.0)
        tenders = {r["method"]: r["a"] for r in conn.execute(
            "SELECT method, SUM(amount) a FROM invoice_payments WHERE invoice_id=? GROUP BY method", (invoice_id,))}
        note_ref = f"Return {note_no}"
        loyalty_module.reverse_fraction(conn, invoice_id, fraction, reason=note_ref)
        voucher_back = loyalty_module.restore_voucher_for_invoice(conn, invoice_id, fraction, reason=note_ref)
        points_back_value = m.money(float(tenders.get(loyalty_module.POINTS_METHOD) or 0) * fraction)
        redeemed_back = min(total_refund, m.money(voucher_back + points_back_value))
        money_refund = m.money(total_refund - redeemed_back)
        # If the original sale had a credit portion, reduce the customer's
        # outstanding balance by the refunded amount rather than handing back cash.
        credit_reduced = 0.0
        if inv["customer_id"] is not None and inv["payment_type"] in ("credit", "mixed"):
            credit_charged = m.money(inv["net_total"] - inv["cash_paid"])
            if credit_charged > 0 and money_refund > 0:
                credit_reduced = m.money(min(money_refund, credit_charged))
                conn.execute(
                    "UPDATE customers SET credit_balance = ROUND(credit_balance - ?, 2) WHERE id=?",
                    (credit_reduced, inv["customer_id"]),
                )
        # What actually left the drawer, for the cash-up (3.0).
        conn.execute("UPDATE credit_notes SET cash_refund=?, credit_reduced=?, redeemed_back=? WHERE id=?",
                     (m.money(money_refund - credit_reduced), credit_reduced, redeemed_back, credit_note_id))
        conn.commit()
    except BaseException:
        _safe_rollback(conn)
        raise
    # Money to hand back (or take off the customer's credit). Equal to the
    # credit note amount unless part of the sale was paid with points or a
    # voucher - that part was put back on the points/voucher above.
    return money_refund


# ---------------------------------------------------------------------------
# Hold / resume invoice - "park" an in-progress cart (e.g. a customer forgot
# their wallet, or the queue needs to move) and bring it back later, matching
# the "F9 Hold Invoice" button on the sample POS system.
# ---------------------------------------------------------------------------

def hold_cart(
    conn: sqlite3.Connection,
    staff_id: int,
    cart: list[CartLine],
    price_tier: str = "cash",
    customer_id: int | None = None,
    note: str = "",
) -> int:
    cart_json = json.dumps([_cart_dict(c) for c in cart])
    cur = conn.execute(
        """INSERT INTO held_invoices (held_at, staff_id, customer_id, price_tier, cart_json, note)
           VALUES (?,?,?,?,?,?)""",
        (datetime.now().isoformat(timespec="seconds"), staff_id, customer_id, price_tier, cart_json, note),
    )
    conn.commit()
    return cur.lastrowid


def list_held_invoices(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT h.*, COALESCE(c.name,'Walk-in') AS customer_name
           FROM held_invoices h LEFT JOIN customers c ON c.id = h.customer_id
           ORDER BY h.held_at"""
    ).fetchall()


def resume_held_invoice(conn: sqlite3.Connection, held_id: int) -> tuple[list[CartLine], str, int | None]:
    """Return (cart, price_tier, customer_id) for a held invoice without
    deleting it yet - the caller deletes it once the sale is actually posted
    or explicitly discarded, so a crash mid-checkout doesn't lose the cart."""
    row = conn.execute("SELECT * FROM held_invoices WHERE id=?", (held_id,)).fetchone()
    if row is None:
        raise ValueError(f"Unknown held invoice {held_id}")
    raw = json.loads(row["cart_json"])
    cart = [cart_line_from_dict(r) for r in raw]
    return cart, row["price_tier"], row["customer_id"]


def delete_held_invoice(conn: sqlite3.Connection, held_id: int) -> None:
    conn.execute("DELETE FROM held_invoices WHERE id=?", (held_id,))
    conn.commit()
