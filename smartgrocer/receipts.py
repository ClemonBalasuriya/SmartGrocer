"""
SmartGrocer - printable sale receipts.

Builds a plain, 40-column receipt (the width a typical 3-inch thermal/POS
printer uses) and saves it under exports/receipts/. Actually spooling to a
specific physical printer varies too much by OS, driver and printer model
to automate reliably from a portable script, so `open_for_printing` opens
the saved receipt with the machine's own default handler (Notepad on
Windows, TextEdit on Mac) - the cashier can Ctrl+P/Cmd+P from there, which
works with whatever printer is already set up on that till.
"""

from __future__ import annotations

import os
import platform
import sqlite3
import subprocess
from pathlib import Path

from . import db

SHOP_NAME = "SmartGrocer"
SHOP_TAGLINE = "by Balasuriya Group"
RECEIPT_WIDTH = 40


def build_receipt_text(conn: sqlite3.Connection, invoice_id: int, *, duplicate: bool = False) -> str:
    """duplicate=True marks a reprint ("DUPLICATE COPY") so a second copy
    of a receipt can't be passed off as a new sale."""
    inv = conn.execute("SELECT * FROM invoices WHERE id=?", (invoice_id,)).fetchone()
    if inv is None:
        raise ValueError(f"Unknown invoice_id {invoice_id}")
    items = conn.execute(
        """SELECT p.name_en, ii.qty, ii.unit_price, ii.line_total FROM invoice_items ii
           JOIN products p ON p.id = ii.product_id WHERE ii.invoice_id=?""",
        (invoice_id,),
    ).fetchall()
    staff = conn.execute("SELECT name FROM staff WHERE id=?", (inv["staff_id"],)).fetchone()
    payments = conn.execute(
        "SELECT method, amount FROM invoice_payments WHERE invoice_id=?", (invoice_id,)
    ).fetchall()

    w = RECEIPT_WIDTH
    from . import settings_store
    shop = settings_store.shop(conn)
    lines = [shop["shop_name"].center(w)]
    lines += [x[:w].center(w) for x in (shop["shop_tagline"], shop["shop_address"],
                                        f"Tel {shop['shop_phone']}" if shop["shop_phone"] else "") if x]
    lines += [
        "=" * w,
        f"Invoice : {inv['invoice_no']}",
        f"Date    : {inv['datetime']}",
        f"Cashier : {staff['name'] if staff else '-'}",
        f"Customer: {inv['customer_name']}",
        "-" * w,
    ]
    head = lines.index("=" * w) + 1
    if duplicate:
        lines.insert(head, "*** DUPLICATE COPY ***".center(w))
    if inv["voided"]:
        lines.insert(head, "*** VOIDED ***".center(w))
    for it in items:
        name = it["name_en"][:22]
        lines.append(f"{name:<22}{it['qty']:>5g} x{it['unit_price']:>7.2f}")
        lines.append(f"{'':<28}{it['line_total']:>10.2f}")
    lines.append("-" * w)
    lines.append(f"{'Subtotal':<28}{inv['subtotal']:>10.2f}")
    if inv["discount"]:
        lines.append(f"{'Discount':<28}{-inv['discount']:>10.2f}")
    lines.append(f"{'NET TOTAL':<28}{inv['net_total']:>10.2f}")
    lines.append("-" * w)
    for p in payments:
        label = {"points": "Loyalty points", "voucher": "Voucher", "bank": "Bank transfer",
                 "qr": "LankaQR"}.get(p["method"], p["method"].capitalize())
        lines.append(f"{label:<28}{p['amount']:>10.2f}")
    if inv["balance"] > 0.01:
        lines.append(f"{'Change':<28}{inv['balance']:>10.2f}")
    tax_lines = _tax_summary_lines(conn, invoice_id, w)
    if tax_lines:
        lines.append("-" * w)
        lines.extend(tax_lines)
    lines.extend(_loyalty_lines(conn, inv, w))
    if inv["customer_id"] is not None:  # 3.1: personal offers, with or without points
        try:
            offers = _personal_offer_lines(conn, inv["customer_id"], w)
            lines.extend(["-" * w] + offers if offers else [])
        except Exception:
            pass
    lines.append("=" * w)
    lines.append(shop["receipt_footer"][:w].center(w))
    return "\n".join(lines)


def _personal_offer_lines(conn, customer_id, w: int) -> list[str]:
    """3.1: remind the customer of a personal offer waiting for them."""
    import json
    from . import promotions_engine
    lines = []
    for r in promotions_engine.personal_rules_for(conn, customer_id)[:2]:
        cfg = json.loads(r["config_json"])
        pid = (cfg.get("products") or [None])[0]
        p = conn.execute("SELECT name_en FROM products WHERE id=?", (pid,)).fetchone() if pid else None
        if p:
            lines += [f"Your offer: {cfg.get('percent', 0):g}% off {p[0]}"[:w], f"  until {(r['ends_at'] or '')[:10]}"]
    return lines


def _loyalty_lines(conn, inv, w: int) -> list[str]:
    """Points earned on this sale and the customer's balance (only when the
    shop uses loyalty points and the sale has a named customer)."""
    try:
        from . import loyalty
        if inv["customer_id"] is None or not loyalty.settings(conn)["loyalty_enabled"]:
            return []
        earned = conn.execute(
            "SELECT COALESCE(SUM(points),0) FROM loyalty_ledger WHERE invoice_id=? AND entry_type='earn'",
            (inv["id"],)).fetchone()[0]
        out = ["-" * w, f"{'Points earned':<28}{int(earned):>10,}",
               f"{'Points balance':<28}{loyalty.balance(conn, inv['customer_id']):>10,}"]
        return out
    except Exception:
        return []


def _tax_summary_lines(conn, invoice_id: int, w: int) -> list[str]:
    """VAT lines for a VAT-registered shop (see tax.py); nothing otherwise."""
    try:
        from . import tax
        return tax.receipt_lines(conn, invoice_id, w)
    except Exception:
        return []


def save_receipt(conn: sqlite3.Connection, invoice_id: int) -> Path:
    text = build_receipt_text(conn, invoice_id)
    out_dir = db.ensure_output_dir() / "receipts"
    out_dir.mkdir(parents=True, exist_ok=True)
    inv = conn.execute("SELECT invoice_no FROM invoices WHERE id=?", (invoice_id,)).fetchone()
    path = out_dir / f"{inv['invoice_no']}.txt"
    path.write_text(text, encoding="utf-8")
    return path


def open_for_printing(path: Path) -> None:
    """Best-effort: open the saved receipt with the OS default text handler
    so the cashier can print it. Never raises - printing is a convenience on
    top of an already-saved, already-completed sale, not a precondition for
    finishing the checkout."""
    system = platform.system()
    try:
        if system == "Windows":
            os.startfile(str(path))  # Windows-only API; guarded by the platform check above
        elif system == "Darwin":
            subprocess.run(["open", str(path)], check=False)
        else:
            subprocess.run(["xdg-open", str(path)], check=False)
    except Exception:
        pass
