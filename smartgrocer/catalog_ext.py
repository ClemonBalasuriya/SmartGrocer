"""SmartGrocer 3.0 - products and inventory additions (Phase 4) and the
scan lookup used by the till (case barcodes, scale labels).

- Brands and sub-categories
- Price history (recorded automatically by triggers in schema_v3.py)
- Bulk price update with a preview before anything changes
- Pack units: a case barcode adds 12 pieces, etc.
- Scale-label barcodes (EAN-13 starting 20-29) with weight or price inside
- Max stock and reorder suggestions
- Stock adjustments above a value threshold wait for approval
- Excel (.xlsx) product import with a dry run
- Inventory turnover and stock ageing
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

from . import money as m

PRICE_FIELDS = ("cost_price", "cash_price", "credit_price", "wholesale_price")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Brands and categories
# ---------------------------------------------------------------------------

def add_brand(conn, name: str) -> int:
    name = (name or "").strip()
    if not name:
        raise ValueError("Brand name can't be blank.")
    row = conn.execute("SELECT id FROM brands WHERE name=?", (name,)).fetchone()
    if row:
        return row[0]
    cur = conn.execute("INSERT INTO brands (name) VALUES (?)", (name,))
    conn.commit()
    return cur.lastrowid


def list_brands(conn) -> list:
    return conn.execute("SELECT * FROM brands ORDER BY name").fetchall()


def set_brand(conn, product_id: int, brand_name: str | None) -> None:
    brand_id = add_brand(conn, brand_name) if brand_name and brand_name.strip() else None
    conn.execute("UPDATE products SET brand_id=? WHERE id=?", (brand_id, product_id))
    conn.commit()


def add_category(conn, name: str, parent: str | None = None) -> int:
    """Category tree. Products keep their plain `category` text (the
    research modules group by it); sub-categories hang underneath."""
    name = (name or "").strip()
    if not name:
        raise ValueError("Category name can't be blank.")
    parent_id = add_category(conn, parent) if parent else None
    row = conn.execute("SELECT id FROM product_categories WHERE name=? AND parent_id IS ?", (name, parent_id)).fetchone()
    if row:
        return row[0]
    cur = conn.execute("INSERT INTO product_categories (name, parent_id) VALUES (?,?)", (name, parent_id))
    conn.commit()
    return cur.lastrowid


def set_subcategory(conn, product_id: int, subcategory: str | None) -> None:
    p = conn.execute("SELECT category FROM products WHERE id=?", (product_id,)).fetchone()
    if p is None:
        raise ValueError("Unknown product.")
    cid = add_category(conn, subcategory, parent=p["category"]) if subcategory and subcategory.strip() else None
    conn.execute("UPDATE products SET category_id=? WHERE id=?", (cid, product_id))
    conn.commit()


def category_tree(conn) -> dict[str, list[str]]:
    tree: dict[str, list[str]] = {}
    for r in conn.execute("SELECT DISTINCT category FROM products ORDER BY category"):
        tree.setdefault(r[0], [])
    for r in conn.execute(
            """SELECT p.name parent, c.name child FROM product_categories c
               JOIN product_categories p ON p.id = c.parent_id ORDER BY p.name, c.name"""):
        tree.setdefault(r["parent"], []).append(r["child"])
    return tree


# ---------------------------------------------------------------------------
# Prices
# ---------------------------------------------------------------------------

def price_history(conn, product_id: int, limit: int = 50) -> list:
    return conn.execute("SELECT * FROM price_history WHERE product_id=? ORDER BY id DESC LIMIT ?",
                        (product_id, limit)).fetchall()


def bulk_price_plan(conn, *, field: str, mode: str, value: float, category: str | None = None,
                    product_ids: list[int] | None = None, round_to: float = 0.0) -> list[dict]:
    """What a bulk update WOULD do (nothing is written). mode: 'percent'
    (+5 = 5 % up), 'amount' (+10 = LKR 10 up) or 'set'. round_to rounds the
    new price to the nearest 1, 5, 10..."""
    if field not in PRICE_FIELDS:
        raise ValueError("Choose which price to change.")
    if mode not in ("percent", "amount", "set"):
        raise ValueError("mode must be percent, amount or set")
    sql, params = f"SELECT id, code, name_en, {field} AS old FROM products WHERE active=1", []
    if category:
        sql += " AND category=?"
        params.append(category)
    if product_ids:
        sql += f" AND id IN ({','.join('?' * len(product_ids))})"
        params += list(product_ids)
    if not category and not product_ids:
        raise ValueError("Choose a category or some products - not the whole shop at once.")
    plan = []
    for r in conn.execute(sql + " ORDER BY name_en", params):
        old = float(r["old"] or 0)
        new = old * (1 + value / 100.0) if mode == "percent" else old + value if mode == "amount" else value
        if round_to and round_to > 0:
            new = round(new / round_to) * round_to
        new = m.money(max(new, 0))
        if new != m.money(old):
            plan.append({"id": r["id"], "code": r["code"], "name": r["name_en"], "old": m.money(old), "new": new})
    return plan


def apply_bulk_price(conn, plan: list[dict], *, field: str, reason: str, staff_id: int | None = None) -> int:
    if field not in PRICE_FIELDS:
        raise ValueError("Choose which price to change.")
    if not (reason or "").strip():
        raise ValueError("Give a reason (e.g. 'supplier price rise Dec 2026').")
    last = conn.execute("SELECT COALESCE(MAX(id),0) FROM price_history").fetchone()[0]
    try:
        for p in plan:
            conn.execute(f"UPDATE products SET {field}=? WHERE id=?", (p["new"], p["id"]))
        conn.execute("UPDATE price_history SET reason=? WHERE id > ?", (reason.strip(), last))
        conn.execute(
            """INSERT INTO audit_log (at, actor_staff_id, actor_name, actor_role, action, details)
               SELECT ?, s.id, s.name, s.role, 'product.bulk_price', ? FROM staff s WHERE s.id=?""",
            (_now(), f"{len(plan)} products, {field}: {reason.strip()}", staff_id))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return len(plan)


# ---------------------------------------------------------------------------
# Scanning: pack units and scale labels
# ---------------------------------------------------------------------------

def add_unit(conn, product_id: int, unit_name: str, factor: float, barcode: str | None = None) -> int:
    if m.qty(factor) <= 0:
        raise ValueError("A pack must hold more than zero items.")
    if barcode:
        from . import pos
        other = pos.get_product_by_code_any(conn, barcode)
        if other is not None:
            raise ValueError(f"Barcode {barcode} already belongs to {other['name_en']}.")
    cur = conn.execute(
        "INSERT INTO product_units (product_id, unit_name, factor, barcode) VALUES (?,?,?,?)",
        (product_id, unit_name.strip(), m.qty(factor), (barcode or "").strip() or None))
    conn.commit()
    return cur.lastrowid


def list_units(conn, product_id: int) -> list:
    return conn.execute("SELECT * FROM product_units WHERE product_id=? ORDER BY factor", (product_id,)).fetchall()


def _ean13_ok(code: str) -> bool:
    if len(code) != 13 or not code.isdigit():
        return False
    total = sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(code[:12]))
    return (10 - total % 10) % 10 == int(code[12])


def scale_settings(conn) -> dict:
    """Scale-label format, saved in app_settings. Default: prefix 20-29,
    5-digit item code, 5-digit weight in grams (the common Sri Lankan /
    CAS / DIGI default). 'price' mode reads cents instead of grams."""
    out = {"scale_enabled": "1", "scale_mode": "weight", "scale_code_digits": "5"}
    try:
        for r in conn.execute("SELECT key, value FROM app_settings WHERE key LIKE 'scale_%'"):
            out[r[0]] = r[1]
    except sqlite3.OperationalError:
        pass
    return out


def parse_scale_barcode(conn, code: str):
    """(product row, qty, price_override) for a scale label, else None.
    Weight labels give the quantity in kg; price labels give the line
    price, turned into a quantity at the product's price."""
    code = (code or "").strip()
    cfg = scale_settings(conn)
    if cfg.get("scale_enabled") != "1" or not _ean13_ok(code) or code[0] != "2":
        return None
    digits = int(cfg.get("scale_code_digits") or 5)
    item = code[2:2 + digits]
    value = int(code[2 + digits:12])
    from . import pos
    p = None
    for candidate in (item, item.lstrip("0"), code[:2 + digits]):
        if candidate:
            p = conn.execute("SELECT * FROM products WHERE code=? AND active=1", (candidate,)).fetchone()
            if p is not None:
                break
    if p is None:
        p = pos.get_product_by_code(conn, item)
    if p is None:
        return None
    if cfg.get("scale_mode") == "price":
        price = value / 100.0
        qty = m.qty(price / p["cash_price"]) if p["cash_price"] else 0
        return p, qty, None
    return p, m.qty(value / 1000.0), None


def lookup_scan(conn, code: str):
    """What the till does with one scan: (product row, qty) or (None, 0).
    Tries the product code / extra barcodes, then pack-unit barcodes (a
    case of 12 adds 12), then scale labels."""
    from . import expiry, pos
    code = (code or "").strip()
    if expiry.parse_gs1(code) is not None:   # 3.2: GS1 QR / DataMatrix / Digital Link
        p, _info = pos.scan_code(conn, code)
        return (p, 1.0) if p is not None else (None, 0.0)
    p = pos.get_product_by_code(conn, code)
    if p is not None:
        return p, 1.0
    try:
        u = conn.execute(
            """SELECT p.*, u.factor AS _factor FROM product_units u JOIN products p ON p.id = u.product_id
               WHERE u.barcode=? AND p.active=1""", (code,)).fetchone()
    except sqlite3.OperationalError:
        u = None
    if u is not None:
        return conn.execute("SELECT * FROM products WHERE id=?", (u["id"],)).fetchone(), float(u["_factor"])
    scaled = parse_scale_barcode(conn, code)
    if scaled is not None:
        return scaled[0], scaled[1]
    return None, 0.0


# ---------------------------------------------------------------------------
# Stock levels and adjustments needing approval
# ---------------------------------------------------------------------------

def set_stock_levels(conn, product_id: int, *, reorder_level: int | None = None, max_stock: float | None = None,
                     min_price: float | None = None) -> None:
    if reorder_level is not None and reorder_level < 0 or max_stock is not None and max_stock < 0:
        raise ValueError("Stock levels can't be negative.")
    if max_stock and reorder_level and max_stock < reorder_level:
        raise ValueError("Maximum stock must be at least the reorder level.")
    sets, params = [], []
    for col, val in (("reorder_level", reorder_level), ("max_stock", max_stock), ("min_price", min_price)):
        if val is not None:
            sets.append(f"{col}=?")
            params.append(val)
    if sets:
        conn.execute(f"UPDATE products SET {', '.join(sets)} WHERE id=?", (*params, product_id))
        conn.commit()


def reorder_suggestions(conn) -> list[dict]:
    """Products at or under their reorder level, with how many to order to
    reach max stock (or twice the reorder level when no max is set)."""
    rows = conn.execute(
        """SELECT p.id, p.code, p.name_en, p.category, p.reorder_level, p.max_stock, p.cost_price,
                  COALESCE((SELECT SUM(qty_remaining) FROM stock_batches b WHERE b.product_id=p.id), 0) AS stock
           FROM products p WHERE p.active=1""").fetchall()
    out = []
    for r in rows:
        if r["stock"] <= r["reorder_level"]:
            target = r["max_stock"] if r["max_stock"] else max(r["reorder_level"] * 2, 1)
            qty = max(m.qty(target - r["stock"]), 0)
            if qty > 0:
                out.append({"product_id": r["id"], "code": r["code"], "name": r["name_en"], "category": r["category"],
                            "stock": m.qty(r["stock"]), "reorder_level": r["reorder_level"],
                            "suggested_qty": qty, "est_cost": m.mul(r["cost_price"], qty)})
    return sorted(out, key=lambda x: x["stock"] - x["reorder_level"])


class AdjustmentPending(Exception):
    """The adjustment was saved as a request and waits for approval."""

    def __init__(self, request_id: int, value: float):
        super().__init__(f"Adjustment worth LKR {value:,.2f} sent for approval (request #{request_id}).")
        self.request_id = request_id


def request_adjustment(conn, product_id: int, qty_change: float, *, reason: str, staff_id: int) -> None:
    """Adjust stock now if it is small or the person may approve
    adjustments; otherwise save a request (raises AdjustmentPending)."""
    from . import inventory, permissions
    p = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
    if p is None:
        raise ValueError("Unknown product.")
    value = m.money(abs(m.qty(qty_change)) * float(p["cost_price"] or 0))
    try:
        limit = conn.execute("SELECT adjustment_approval_over FROM shop_settings WHERE id=1").fetchone()[0] or 0
    except sqlite3.OperationalError:
        limit = 0
    if limit and value > limit and not permissions.can(conn, staff_id, "stock.approve"):
        if not (reason or "").strip():
            raise ValueError("Give a reason for the correction.")
        cur = conn.execute(
            """INSERT INTO stock_adjustment_requests (product_id, qty_change, reason, value, requested_by, requested_at)
               VALUES (?,?,?,?,?,?)""", (product_id, m.qty(qty_change), reason.strip(), value, staff_id, _now()))
        conn.commit()
        raise AdjustmentPending(cur.lastrowid, value)
    inventory.adjust_stock(conn, product_id, qty_change, reason=reason, staff_id=staff_id)


def pending_adjustments(conn) -> list:
    return conn.execute(
        """SELECT r.*, p.name_en, s.name AS requested_by_name FROM stock_adjustment_requests r
           JOIN products p ON p.id = r.product_id LEFT JOIN staff s ON s.id = r.requested_by
           WHERE r.status='pending' ORDER BY r.id""").fetchall()


def decide_adjustment(conn, request_id: int, *, approve: bool, staff_id: int) -> None:
    from . import inventory, permissions
    permissions.require(conn, staff_id, "stock.approve")
    r = conn.execute("SELECT * FROM stock_adjustment_requests WHERE id=? AND status='pending'", (request_id,)).fetchone()
    if r is None:
        raise ValueError("That request was already decided.")
    if r["requested_by"] == staff_id:
        raise ValueError("Someone else must approve your own request.")
    if approve:
        inventory.adjust_stock(conn, r["product_id"], r["qty_change"], reason=f"{r['reason']} (approved)",
                               staff_id=staff_id)
    conn.execute("UPDATE stock_adjustment_requests SET status=?, decided_by=?, decided_at=? WHERE id=?",
                 ("approved" if approve else "rejected", staff_id, _now(), request_id))
    conn.commit()


# ---------------------------------------------------------------------------
# Excel import with a dry run
# ---------------------------------------------------------------------------

IMPORT_COLUMNS = ("code", "name_en", "category", "cost_price", "cash_price")
OPTIONAL_COLUMNS = ("name_si", "unit", "credit_price", "wholesale_price", "reorder_level", "max_stock",
                    "min_price", "brand", "pack_size", "is_perishable")


def read_product_sheet(path: str | Path) -> list[dict]:
    """Rows from an .xlsx (first sheet) or .csv file, header names in the
    first row (case and spaces ignored)."""
    path = Path(path)
    if path.suffix.lower() == ".csv":
        import csv
        with path.open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        return [{(k or "").strip().lower().replace(" ", "_"): v for k, v in r.items()} for r in rows]
    from openpyxl import load_workbook
    ws = load_workbook(path, read_only=True, data_only=True).worksheets[0]
    it = ws.iter_rows(values_only=True)
    header = [str(h or "").strip().lower().replace(" ", "_") for h in next(it)]
    return [dict(zip(header, r)) for r in it if any(v not in (None, "") for v in r)]


def import_products(conn, rows: list[dict], *, dry_run: bool = True) -> dict:
    """Check every row first; with dry_run=False write them in one go (all
    or nothing). Existing codes are updated (prices recorded in price
    history), new codes added with zero stock."""
    missing = [c for c in IMPORT_COLUMNS if rows and c not in rows[0]]
    if missing:
        raise ValueError("The sheet is missing columns: " + ", ".join(missing))
    errors, adds, updates = [], [], []
    seen = set()
    for i, r in enumerate(rows, start=2):
        code = str(r.get("code") or "").strip()
        if code.endswith(".0"):
            code = code[:-2]
        try:
            if not code or not str(r.get("name_en") or "").strip():
                raise ValueError("code and name_en are required")
            if code in seen:
                raise ValueError("code appears twice in the sheet")
            seen.add(code)
            cost, cash = m.money(float(r["cost_price"])), m.money(float(r["cash_price"]))
            if cost < 0 or cash < 0:
                raise ValueError("prices can't be negative")
            clean = {
                "code": code, "name_en": str(r["name_en"]).strip(), "category": str(r.get("category") or "General").strip(),
                "cost_price": cost, "cash_price": cash,
                "credit_price": m.money(float(r.get("credit_price") or cash)),
                "wholesale_price": m.money(float(r.get("wholesale_price") or cash)),
                "name_si": str(r.get("name_si") or "").strip(), "unit": str(r.get("unit") or "pcs").strip(),
                "reorder_level": int(float(r.get("reorder_level") or 10)),
                "max_stock": float(r.get("max_stock") or 0), "min_price": m.money(float(r.get("min_price") or 0)),
                "brand": str(r.get("brand") or "").strip(),
            }
        except (ValueError, TypeError, KeyError) as e:
            errors.append(f"Row {i}: {e}")
            continue
        exists = conn.execute("SELECT id FROM products WHERE code=?", (code,)).fetchone()
        (updates if exists else adds).append((exists[0] if exists else None, clean))
    result = {"add": len(adds), "update": len(updates), "errors": errors}
    if dry_run or errors:
        return result
    try:
        for pid, c in adds + updates:
            brand_id = None
            if c["brand"]:
                row = conn.execute("SELECT id FROM brands WHERE name=?", (c["brand"],)).fetchone()
                brand_id = row[0] if row else conn.execute("INSERT INTO brands (name) VALUES (?)", (c["brand"],)).lastrowid
            if pid is None:
                conn.execute(
                    """INSERT INTO products (code, name_en, name_si, category, unit, cost_price, cash_price, credit_price,
                       wholesale_price, reorder_level, max_stock, min_price, brand_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (c["code"], c["name_en"], c["name_si"], c["category"], c["unit"], c["cost_price"], c["cash_price"],
                     c["credit_price"], c["wholesale_price"], c["reorder_level"], c["max_stock"], c["min_price"], brand_id))
            else:
                conn.execute(
                    """UPDATE products SET name_en=?, name_si=?, category=?, unit=?, cost_price=?, cash_price=?,
                       credit_price=?, wholesale_price=?, reorder_level=?, max_stock=?, min_price=?,
                       brand_id=COALESCE(?, brand_id), price_verified=1 WHERE id=?""",
                    (c["name_en"], c["name_si"], c["category"], c["unit"], c["cost_price"], c["cash_price"],
                     c["credit_price"], c["wholesale_price"], c["reorder_level"], c["max_stock"], c["min_price"],
                     brand_id, pid))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return result


# ---------------------------------------------------------------------------
# Turnover and ageing
# ---------------------------------------------------------------------------

def inventory_turnover(conn, days: int = 90) -> list[dict]:
    """Cost of goods sold over `days` divided by today's stock value, per
    product - how many times the stock 'turned'. Days of cover = stock /
    average daily units sold."""
    since = (date.today() - timedelta(days=days)).isoformat()
    rows = conn.execute(
        """SELECT p.id, p.name_en, p.category, p.cost_price,
                  COALESCE((SELECT SUM(b.qty_remaining) FROM stock_batches b WHERE b.product_id=p.id),0) stock,
                  COALESCE((SELECT SUM(b.qty_remaining*b.cost_price) FROM stock_batches b WHERE b.product_id=p.id),0) value,
                  COALESCE((SELECT SUM(ii.qty) FROM invoice_items ii JOIN invoices i ON i.id=ii.invoice_id
                            WHERE ii.product_id=p.id AND i.voided=0 AND i.datetime >= ?),0) sold
           FROM products p WHERE p.active=1""", (since,)).fetchall()
    out = []
    for r in rows:
        cogs = float(r["sold"]) * float(r["cost_price"] or 0)
        turns = round(cogs / r["value"], 2) if r["value"] else None
        per_day = float(r["sold"]) / days
        cover = round(float(r["stock"]) / per_day, 1) if per_day else None
        out.append({"product_id": r["id"], "name": r["name_en"], "category": r["category"], "stock": m.qty(r["stock"]),
                    "stock_value": m.money(r["value"]), "sold": m.qty(r["sold"]), "turns": turns, "days_cover": cover})
    return sorted(out, key=lambda x: (x["turns"] is None, -(x["turns"] or 0)))


def stock_ageing(conn, buckets=(30, 60, 90, 180)) -> dict:
    """Stock value by how long it has sat in the shop (from each batch's
    received date). Returns {"0-30": value, ..., "180+": value, "rows": [...]}"""
    today = date.today()
    labels = []
    prev = 0
    for b in buckets:
        labels.append(f"{prev}-{b}")
        prev = b
    labels.append(f"{buckets[-1]}+")
    totals = {lab: 0.0 for lab in labels}
    rows = []
    for r in conn.execute(
            """SELECT b.id, p.name_en, p.category, b.received_date, b.qty_remaining, b.cost_price, b.expiry_date
               FROM stock_batches b JOIN products p ON p.id = b.product_id WHERE b.qty_remaining > 0"""):
        try:
            age = (today - date.fromisoformat(str(r["received_date"])[:10])).days
        except ValueError:
            age = 0
        lab = next((labels[i] for i, b in enumerate(buckets) if age <= b), labels[-1])
        value = m.mul(r["qty_remaining"], r["cost_price"])
        totals[lab] = m.money(totals[lab] + value)
        rows.append({"name": r["name_en"], "category": r["category"], "age_days": age, "qty": r["qty_remaining"],
                     "value": value, "bucket": lab, "expiry": r["expiry_date"]})
    rows.sort(key=lambda x: -x["age_days"])
    return {**totals, "rows": rows}
