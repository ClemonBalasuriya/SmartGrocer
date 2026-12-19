"""SmartGrocer 3.0 - shelf labels and barcode stickers (Phase 9).

Makes a PDF that prints on any printer: A4 sticker sheets (3 x 8 = 24
labels, the common 70 x 37 mm sheet) or one label per page for a label
printer installed in Windows (e.g. 50 x 30 mm). Barcodes are Code 128
(works for any product code) or EAN-13 when the code is a valid 13-digit
EAN. Needs reportlab (in requirements.txt).
"""

from __future__ import annotations

import io

LAYOUTS = {
    "a4_24": {"page": "A4", "cols": 3, "rows": 8, "w_mm": 70, "h_mm": 37},
    "a4_40": {"page": "A4", "cols": 4, "rows": 10, "w_mm": 52.5, "h_mm": 29.7},
    "roll_50x30": {"page": (50, 30), "cols": 1, "rows": 1, "w_mm": 50, "h_mm": 30},
    "roll_40x25": {"page": (40, 25), "cols": 1, "rows": 1, "w_mm": 40, "h_mm": 25},
}


def _ean13_ok(code: str) -> bool:
    if len(code) != 13 or not code.isdigit():
        return False
    total = sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(code[:12]))
    return (10 - total % 10) % 10 == int(code[12])


def make_labels_pdf(items: list[dict], *, layout: str = "a4_24", show_price: bool = True,
                    currency: str = "Rs.") -> bytes:
    """items: [{"code", "name", "price", "copies"(optional), "unit"(optional)}]."""
    from reportlab.graphics.barcode import createBarcodeDrawing
    from reportlab.graphics import renderPDF
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas

    if layout not in LAYOUTS:
        raise ValueError("Unknown label layout.")
    lay = LAYOUTS[layout]
    page = A4 if lay["page"] == "A4" else (lay["page"][0] * mm, lay["page"][1] * mm)
    lw, lh = lay["w_mm"] * mm, lay["h_mm"] * mm
    margin_x = (page[0] - lay["cols"] * lw) / 2
    margin_y = (page[1] - lay["rows"] * lh) / 2
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=page)
    slots = lay["cols"] * lay["rows"]
    n = 0
    labels = [it for it in items for _ in range(max(1, int(it.get("copies", 1))))]
    if not labels:
        raise ValueError("Choose at least one item to print.")
    for it in labels:
        if n and n % slots == 0:
            c.showPage()
        i = n % slots
        col, row = i % lay["cols"], i // lay["cols"]
        x = margin_x + col * lw
        y = page[1] - margin_y - (row + 1) * lh
        pad = 2 * mm
        name = str(it["name"])
        size = 8 if lh < 32 * mm else 9
        c.setFont("Helvetica-Bold", size)
        max_chars = int(lw / (size * 0.5))
        c.drawString(x + pad, y + lh - pad - size, name[:max_chars])
        if show_price and it.get("price") is not None:
            c.setFont("Helvetica-Bold", 14 if lh >= 30 * mm else 11)
            unit = f"/{it['unit']}" if it.get("unit") and it["unit"] not in ("pcs", "") else ""
            c.drawRightString(x + lw - pad, y + lh - pad - size - 15, f"{currency} {float(it['price']):,.2f}{unit}")
        code = str(it["code"]).strip()
        kind = "EAN13" if _ean13_ok(code) else "Code128"
        try:
            d = createBarcodeDrawing(kind, value=code[:12] if kind == "EAN13" else code, barHeight=lh * 0.33,
                                     humanReadable=True, fontSize=6)
            scale = min((lw - 2 * pad) / d.width, 1.6)
            d.scale(scale, 1)
            d.width *= scale
            renderPDF.draw(d, c, x + (lw - d.width) / 2, y + pad)
        except Exception:
            c.setFont("Helvetica", 7)
            c.drawString(x + pad, y + pad, code)
        n += 1
    c.save()
    return buf.getvalue()


def items_for_products(conn, product_ids: list[int], copies: int = 1, price_field: str = "cash_price") -> list[dict]:
    if not product_ids:
        return []
    marks = ",".join("?" * len(product_ids))
    return [{"code": r["code"], "name": r["name_en"], "price": r[price_field], "unit": r["unit"], "copies": copies}
            for r in conn.execute(f"SELECT * FROM products WHERE id IN ({marks}) ORDER BY name_en", list(product_ids))]


def recently_repriced(conn, days: int = 7) -> list[int]:
    """Products whose shelf price changed lately - their labels need reprinting."""
    from datetime import datetime, timedelta
    since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
    try:
        return [r[0] for r in conn.execute(
            "SELECT DISTINCT product_id FROM price_history WHERE field='cash_price' AND changed_at >= ?", (since,))]
    except Exception:
        return []
