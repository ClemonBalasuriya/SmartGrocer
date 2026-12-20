"""
SmartGrocer - VAT (Phase 9, Dec 2026). OFF by default.

Most small grocery shops are below the VAT registration threshold
(LKR 60 million of taxable supplies a year, kept by the VAT (Amendment)
Act No. 14 of 2026), so a shop that isn't VAT-registered never sees any of
this: no tax lines, no change to prices or totals.

When the Owner switches VAT on (Reports -> Tax / VAT settings):
- every product has a tax category: STANDARD, ZERO (zero-rated) or EXEMPT.
  Products with none use the shop's default category; categories can be set
  for a whole product category at once.
- rates are effective-dated (tax_rates.valid_from / valid_to), so a sale is
  always taxed at the rate in force on the day it was made, and changing a
  rate never rewrites past invoices.
- prices can include VAT (normal for retail - the shelf price is what the
  customer pays) or exclude it (VAT added at the till).
- each invoice line stores its rate and VAT amount; receipts show the VAT
  and the shop's TIN / VAT number; the dashboard shows a VAT summary.

IMPORTANT - what still needs official confirmation before real use:
- which grocery items are exempt or zero-rated (the IRD's current schedule);
- the mandatory fields of the revised VAT tax-invoice format;
- rounding rules (this module rounds VAT per line, half-up to cents).
The seeded 18% standard rate is the rate in force since 1 January 2024;
check the IRD's current tax chart before switching VAT on.
"""

from __future__ import annotations

from datetime import date

from . import money as m

CATEGORIES = {
    "STANDARD": "Standard-rated",
    "ZERO": "Zero-rated (0%)",
    "EXEMPT": "Exempt (no VAT)",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS tax_rates (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    category    TEXT NOT NULL,              -- STANDARD | ZERO | EXEMPT
    rate_pct    REAL NOT NULL,
    valid_from  TEXT NOT NULL,              -- ISO date, inclusive
    valid_to    TEXT,                       -- ISO date, exclusive; NULL = still in force
    note        TEXT
);
CREATE TABLE IF NOT EXISTS debit_notes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    note_no     TEXT UNIQUE NOT NULL,
    invoice_id  INTEGER NOT NULL REFERENCES invoices(id),
    issued_at   TEXT NOT NULL,
    staff_id    INTEGER REFERENCES staff(id),
    amount      REAL NOT NULL,              -- extra amount charged, VAT included
    tax_amount  REAL NOT NULL DEFAULT 0,
    reason      TEXT NOT NULL
);
"""

_SETTINGS_COLUMNS = {
    "vat_registered": "INTEGER NOT NULL DEFAULT 0",
    "prices_include_vat": "INTEGER NOT NULL DEFAULT 1",
    "default_tax_category": "TEXT NOT NULL DEFAULT 'STANDARD'",
    "business_name": "TEXT",
    "business_address": "TEXT",
    "business_tin": "TEXT",
    "vat_reg_no": "TEXT",
    "ramis_enabled": "INTEGER NOT NULL DEFAULT 0",
}


def ensure_schema(conn) -> None:
    conn.executescript(SCHEMA)

    def add(table, col, decl):
        cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        if col not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")

    for col, decl in _SETTINGS_COLUMNS.items():
        add("shop_settings", col, decl)
    add("products", "tax_category", "TEXT")
    add("customers", "tin", "TEXT")
    add("invoice_items", "tax_rate", "REAL NOT NULL DEFAULT 0")
    add("invoice_items", "tax_amount", "REAL NOT NULL DEFAULT 0")
    add("invoices", "tax_total", "REAL NOT NULL DEFAULT 0")
    add("invoices", "prices_include_vat", "INTEGER")
    add("invoices", "customer_tin", "TEXT")
    if conn.execute("SELECT COUNT(*) FROM tax_rates").fetchone()[0] == 0:
        conn.executemany(
            "INSERT INTO tax_rates (category, rate_pct, valid_from, note) VALUES (?,?,?,?)",
            [("STANDARD", 18.0, "2024-01-01", "Standard VAT rate since 1 Jan 2024 - confirm with the IRD tax chart"),
             ("ZERO", 0.0, "2000-01-01", "Zero-rated supplies"),
             ("EXEMPT", 0.0, "2000-01-01", "Exempt supplies (not taxable)")],
        )
    conn.commit()


# ----------------------------------------------------------- settings ---

def settings(conn) -> dict:
    row = conn.execute("SELECT * FROM shop_settings WHERE id=1").fetchone()
    return dict(row) if row else {}


def is_vat_registered(conn) -> bool:
    try:
        return bool(settings(conn).get("vat_registered"))
    except Exception:
        return False


def update_settings(conn, **values) -> None:
    allowed = set(_SETTINGS_COLUMNS)
    bad = set(values) - allowed
    if bad:
        raise ValueError(f"Unknown tax setting(s): {', '.join(sorted(bad))}")
    if values.get("default_tax_category") and values["default_tax_category"] not in CATEGORIES:
        raise ValueError("Default tax category must be STANDARD, ZERO or EXEMPT.")
    if values.get("vat_registered"):
        current = {**settings(conn), **values}
        if not (current.get("business_tin") and current.get("vat_reg_no")):
            raise ValueError("Enter the business TIN and VAT registration number before switching VAT on.")
    for col, v in values.items():
        conn.execute(f"UPDATE shop_settings SET {col}=? WHERE id=1", (v,))
    conn.commit()


def set_category_for_product_category(conn, product_category: str, tax_category: str) -> int:
    """Set the tax category of every product in one product category (e.g. all 'Vegetables' EXEMPT)."""
    if tax_category not in CATEGORIES:
        raise ValueError("Tax category must be STANDARD, ZERO or EXEMPT.")
    cur = conn.execute("UPDATE products SET tax_category=? WHERE category=?", (tax_category, product_category))
    conn.commit()
    return cur.rowcount


def set_product_category(conn, product_id: int, tax_category: str | None) -> None:
    if tax_category is not None and tax_category not in CATEGORIES:
        raise ValueError("Tax category must be STANDARD, ZERO or EXEMPT.")
    conn.execute("UPDATE products SET tax_category=? WHERE id=?", (tax_category, product_id))
    conn.commit()


# -------------------------------------------------------------- rates ---

def rate_for(conn, category: str, on: str | date | None = None) -> float:
    """Rate (%) for a tax category on a date - the one whose validity covers that date."""
    on = (on or date.today())
    on = on.isoformat() if isinstance(on, date) else str(on)[:10]
    row = conn.execute(
        """SELECT rate_pct FROM tax_rates WHERE category=? AND valid_from<=? AND (valid_to IS NULL OR valid_to>?)
           ORDER BY valid_from DESC LIMIT 1""",
        (category, on, on),
    ).fetchone()
    if row is None:
        raise ValueError(f"No {category} VAT rate is set for {on}.")
    return float(row["rate_pct"])


def change_rate(conn, category: str, new_rate_pct: float, from_date: str, note: str = "") -> None:
    """A new rate from a date. The old rate stays on record for every earlier sale."""
    if category not in CATEGORIES:
        raise ValueError("Unknown tax category.")
    date.fromisoformat(from_date)
    if new_rate_pct < 0 or new_rate_pct > 100:
        raise ValueError("Rate must be between 0 and 100.")
    conn.execute("UPDATE tax_rates SET valid_to=? WHERE category=? AND valid_to IS NULL AND valid_from<?",
                 (from_date, category, from_date))
    conn.execute("INSERT INTO tax_rates (category, rate_pct, valid_from, note) VALUES (?,?,?,?)",
                 (category, new_rate_pct, from_date, note or None))
    conn.commit()


def rate_history(conn) -> list:
    return conn.execute("SELECT * FROM tax_rates ORDER BY category, valid_from").fetchall()


# --------------------------------------------------------- calculation ---

def tax_in_inclusive(amount: float, rate_pct: float) -> float:
    """VAT contained in a VAT-inclusive amount: amount x rate / (100 + rate)."""
    return m.money(m._dec(amount) * m._dec(rate_pct) / (m._dec(100) + m._dec(rate_pct))) if rate_pct else 0.0


def tax_on_exclusive(amount: float, rate_pct: float) -> float:
    """VAT to add on a VAT-exclusive amount: amount x rate / 100."""
    return m.money(m._dec(amount) * m._dec(rate_pct) / m._dec(100)) if rate_pct else 0.0


def line_taxes(conn, rows: list[tuple], products: dict, sold_at: str) -> tuple[list[tuple[float, float]], float, bool]:
    """For pos.create_invoice: given its item rows (product_id, batch_id, qty, unit_price, discount, line_total)
    returns ([(rate, tax)] per row, total tax to ADD to the invoice (0 when prices include VAT), prices_include_vat).
    A shop that isn't VAT-registered gets zeros everywhere."""
    if not is_vat_registered(conn):
        return [(0.0, 0.0)] * len(rows), 0.0, True
    st = settings(conn)
    inclusive = bool(st.get("prices_include_vat", 1))
    default = st.get("default_tax_category") or "STANDARD"
    out = []
    for product_id, _batch, _qty, _price, _disc, line_total in rows:
        p = products[product_id]
        category = (p["tax_category"] if "tax_category" in p.keys() else None) or default
        rate = rate_for(conn, category, sold_at)
        tax = tax_in_inclusive(line_total, rate) if inclusive else tax_on_exclusive(line_total, rate)
        out.append((rate, tax))
    added = 0.0 if inclusive else m.total(t for _, t in out)
    return out, added, inclusive


# ----------------------------------------------------------- documents ---

def receipt_lines(conn, invoice_id: int, w: int = 40) -> list[str]:
    inv = conn.execute("SELECT * FROM invoices WHERE id=?", (invoice_id,)).fetchone()
    if inv is None or not (inv["tax_total"] if "tax_total" in inv.keys() else 0):
        return []
    st = settings(conn)
    lines = []
    for r in conn.execute(
        """SELECT tax_rate, ROUND((SUM(line_total_cents)/100.0),2) amount, ROUND((SUM(tax_amount_cents)/100.0),2) tax
           FROM invoice_items WHERE invoice_id=? GROUP BY tax_rate ORDER BY tax_rate DESC""", (invoice_id,)):
        if r["tax"]:
            label = f"VAT {r['tax_rate']:g}% {'incl.' if inv['prices_include_vat'] else 'added'}"
            lines.append(f"{label:<28}{r['tax']:>10.2f}")
    if st.get("business_tin"):
        lines.append(f"TIN: {st['business_tin']}  VAT: {st.get('vat_reg_no') or '-'}")
    if inv["customer_tin"]:
        lines.append(f"Customer TIN: {inv['customer_tin']}")
    return lines


def tax_summary(conn, start: str, end: str) -> list[dict]:
    """VAT by rate for a period: taxable value (excluding VAT) and VAT, net of returns."""
    sold = conn.execute(
        """SELECT ii.tax_rate rate, (SUM(ii.line_total_cents)/100.0) gross, (SUM(ii.tax_amount_cents)/100.0) tax, MAX(i.prices_include_vat) incl
           FROM invoice_items ii JOIN invoices i ON i.id=ii.invoice_id
           WHERE i.voided=0 AND i.datetime>=? AND i.datetime<? GROUP BY ii.tax_rate""",
        (start, end),
    ).fetchall()
    returned = {r["rate"]: r for r in conn.execute(
        """SELECT ii.tax_rate rate, (SUM(r.refund_amount_cents)/100.0) refund,
                  SUM(r.refund_amount * CASE WHEN ii.line_total > 0 THEN ii.tax_amount / ii.line_total ELSE 0 END) tax
           FROM returns r JOIN invoice_items ii ON ii.invoice_id=r.invoice_id AND ii.product_id=r.product_id
                AND (ii.batch_id IS r.batch_id)
           WHERE r.returned_at>=? AND r.returned_at<? GROUP BY ii.tax_rate""",
        (start, end),
    )}
    out = []
    for r in sold:
        back = returned.get(r["rate"])
        tax = m.money((r["tax"] or 0) - (back["tax"] if back else 0))
        gross = m.money((r["gross"] or 0) - (back["refund"] if back else 0))
        taxable = m.money(gross - tax) if r["incl"] else gross
        out.append({"rate": r["rate"], "rate_label": f"{r['rate']:g}%", "taxable": taxable, "tax": tax})
    return sorted(out, key=lambda d: -d["rate"])


def issue_debit_note(conn, invoice_id: int, amount: float, reason: str, staff_id: int | None = None) -> str:
    """Record an extra charge on a past sale (e.g. an item was undercharged). VAT is
    worked out at that sale's rate mix. Returns the debit note number (DN0000001...)."""
    from datetime import datetime
    if not (reason or "").strip():
        raise ValueError("Give a reason for the debit note.")
    amount = m.money(amount)
    if amount <= 0:
        raise ValueError("Amount must be more than zero.")
    inv = conn.execute("SELECT * FROM invoices WHERE id=?", (invoice_id,)).fetchone()
    if inv is None:
        raise ValueError("Invoice not found.")
    ratio = (inv["tax_total"] / inv["net_total"]) if inv["net_total"] else 0.0
    row = conn.execute("SELECT note_no FROM debit_notes ORDER BY id DESC LIMIT 1").fetchone()
    note_no = f"DN{(int(row['note_no'][2:]) + 1) if row else 1:07d}"
    conn.execute(
        "INSERT INTO debit_notes (note_no, invoice_id, issued_at, staff_id, amount, tax_amount, reason) VALUES (?,?,?,?,?,?,?)",
        (note_no, invoice_id, datetime.now().isoformat(timespec="seconds"), staff_id, amount, m.money(amount * ratio),
         reason.strip()),
    )
    conn.commit()
    return note_no
