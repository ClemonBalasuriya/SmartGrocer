"""Expiry dates for stock batches (3.2) - core layer.

Most shops today scan a 1-D barcode and type only the quantity, so expiry
dates are often missing. This module makes every batch get an expiry date,
and records *where it came from*, so the till can warn about old stock and
research can tell exact dates from estimates.

How a batch's expiry is decided, best source first (`expiry_source`):

  qr                 read from a GS1 2-D code (QR / DataMatrix) on the item:
                     AI (17) expiry, (11) production date, (10) lot
  entered            typed by staff from the pack
  mfg+shelf_life     staff typed the manufacture date; expiry = that date
                     + the product's shelf life
  period             staff picked a period from the receiving screen
                     (7 days, 1 month, 6 months, 1 year, 2 years...)
  product_shelf_life no date given; received date + the product's own
                     shelf life (products.shelf_life_days)
  default            nothing known; received date + a starting guess for
                     the product's kind (shelf_life_defaults), else 1 year

EXACT_SOURCES are real dates printed on the pack (batches from before 3.2,
with no source, were typed by staff, so they count as exact). The rest are
estimates:
alerts for them say "check the pack" rather than "expired", and research
exports keep the source so analysis can use exact dates only.

Perishable products (products.is_perishable = 1) must have an exact date, a
manufacture date, a chosen period or a product shelf life - a silent default
is refused for them (ExpiryRequired), because guessing milk's expiry would be
unsafe.

GS1 is the international barcode standard; its 2-D codes carry the GTIN in
AI (01) plus optional dates. Both "element string" form, with FNC1/GS (ASCII
29) separators or with (AI) brackets, and "GS1 Digital Link" URLs
(https://.../01/<gtin>/10/<lot>?17=YYMMDD) are read.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, urlparse

EXACT_SOURCES = ("qr", "entered", "mfg+shelf_life")
ESTIMATED_SOURCES = ("period", "product_shelf_life", "default")
SOURCE_LABELS = {
    "qr": "From QR code", "entered": "Typed from pack", "mfg+shelf_life": "Manufacture date + shelf life",
    "period": "Period chosen at receiving", "product_shelf_life": "Product shelf life",
    "default": "Default guess", None: "Typed by staff (before 3.2)",
}

# The periods offered on the receiving screen.
PERIODS = {"3 days": 3, "1 week": 7, "2 weeks": 14, "1 month": 30, "3 months": 91, "6 months": 182,
           "1 year": 365, "18 months": 548, "2 years": 730, "3 years": 1095}

GLOBAL_DEFAULT_DAYS = 365

# Starting guesses by word in the product's category or name - the shop
# should edit these (Inventory -> Shelf-life Defaults). Matched in order,
# first hit wins, case-insensitive.
DEFAULT_SHELF_LIFE = [
    ("fish", 2), ("meat", 2), ("chicken", 2), ("bread", 3), ("bun", 3), ("bakery", 3), ("cake", 5),
    ("vegetable", 5), ("fruit", 5), ("banana", 4), ("milk", 7), ("curd", 7), ("yoghurt", 14),
    ("yogurt", 14), ("dairy", 14), ("egg", 21), ("cheese", 60), ("butter", 90), ("juice", 180),
    ("biscuit", 180), ("snack", 180), ("noodle", 270), ("beverage", 365), ("tea", 540), ("coffee", 365),
    ("spice", 365), ("powder", 365), ("rice", 365), ("grain", 365), ("dhal", 365), ("flour", 180),
    ("sugar", 730), ("salt", 1095), ("oil", 365), ("tin", 730), ("canned", 730), ("soap", 1095),
    ("detergent", 1095), ("household", 1095), ("toilet", 1095), ("baby", 365),
]


class ExpiryRequired(ValueError):
    """A perishable product was received with no expiry information."""


# ---------------------------------------------------------------------------
# GS1 2-D codes
# ---------------------------------------------------------------------------

_GS = "\x1d"
# fixed-length AIs (number of data characters) we care about; others are skipped safely
_FIXED = {"00": 18, "01": 14, "02": 14, "11": 6, "12": 6, "13": 6, "15": 6, "16": 6, "17": 6}
_VARIABLE_MAX = {"10": 20, "21": 20, "30": 8, "37": 8}


def _yymmdd(s: str) -> str | None:
    """GS1 date YYMMDD -> ISO. DD=00 means the last day of the month.
    Years 51-99 -> 1951-1999, 00-50 -> 2000-2050 (GS1 General Spec rule, simplified)."""
    if not re.fullmatch(r"\d{6}", s or ""):
        return None
    yy, mm, dd = int(s[:2]), int(s[2:4]), int(s[4:])
    year = 2000 + yy if yy <= 50 else 1900 + yy
    if not 1 <= mm <= 12:
        return None
    if dd == 0:
        nxt = date(year + (mm == 12), mm % 12 + 1, 1)
        return (nxt - timedelta(days=1)).isoformat()
    try:
        return date(year, mm, dd).isoformat()
    except ValueError:
        return None


def parse_gs1(code: str) -> dict | None:
    """Read a GS1 element string or Digital Link URL. Returns
    {"gtin", "expiry", "production", "lot", "serial"} (missing keys = None),
    or None when the text is not a GS1 code (e.g. a plain EAN-13)."""
    text = (code or "").strip()
    if not text:
        return None
    out = {"gtin": None, "expiry": None, "production": None, "lot": None, "serial": None}
    if text.lower().startswith(("http://", "https://")):
        u = urlparse(text)
        parts = [p for p in u.path.split("/") if p]
        found = False
        for i in range(len(parts) - 1):
            ai, val = parts[i], parts[i + 1]
            if ai == "01" and re.fullmatch(r"\d{8,14}", val):
                out["gtin"], found = val.zfill(14), True
            elif ai == "10":
                out["lot"] = val
            elif ai == "21":
                out["serial"] = val
        q = parse_qs(u.query)
        out["expiry"] = _yymmdd((q.get("17") or [""])[0])
        out["production"] = _yymmdd((q.get("11") or [""])[0])
        return out if found else None
    if text.startswith("]d2") or text.startswith("]Q3") or text.startswith("]C1"):
        text = text[3:]   # symbology identifier some scanners add
    if "(" in text:
        pairs = re.findall(r"\((\d{2,4})\)([^(]*)", text)
        if not pairs:
            return None
    else:
        if not text.startswith(("01", "02", "00")):
            return None
        pairs, i = [], 0
        while i < len(text):
            ai = text[i:i + 2]
            if ai in _FIXED:
                n = _FIXED[ai]
                pairs.append((ai, text[i + 2:i + 2 + n]))
                i += 2 + n
            elif ai in _VARIABLE_MAX:
                end = text.find(_GS, i + 2)
                end = len(text) if end < 0 else end
                pairs.append((ai, text[i + 2:end][:_VARIABLE_MAX[ai]]))
                i = end + 1
            else:
                break   # unknown AI: keep what we have
            if i < len(text) and text[i] == _GS:
                i += 1
    found = False
    for ai, val in pairs:
        val = val.strip(_GS)
        if ai == "01" and re.fullmatch(r"\d{14}", val):
            out["gtin"], found = val, True
        elif ai == "17":
            out["expiry"] = _yymmdd(val)
        elif ai == "15" and not out["expiry"]:      # best before, if no expiry
            out["expiry"] = _yymmdd(val)
        elif ai == "11":
            out["production"] = _yymmdd(val)
        elif ai == "10":
            out["lot"] = val
        elif ai == "21":
            out["serial"] = val
    return out if found else None


def gtin_candidates(gtin14: str) -> list[str]:
    """The codes a shop may have typed for this item: GTIN-14 as-is, and
    without leading zeros (EAN-13 / UPC-12 / EAN-8)."""
    g = (gtin14 or "").strip()
    out = [g]
    s = g.lstrip("0")
    for n in (13, 12, 8):
        if len(s) <= n:
            out.append(s.zfill(n))
    return list(dict.fromkeys(out))


# ---------------------------------------------------------------------------
# Deciding a batch's expiry
# ---------------------------------------------------------------------------

def _defaults(conn) -> list[tuple[str, int]]:
    try:
        rows = conn.execute("SELECT keyword, days FROM shelf_life_defaults ORDER BY sort_order, keyword").fetchall()
        if rows:
            return [(r[0], int(r[1])) for r in rows]
    except sqlite3.OperationalError:
        pass
    return DEFAULT_SHELF_LIFE


def default_days_for(conn, product) -> int:
    text = f"{product['category'] or ''} {product['name_en'] or ''}".lower()
    for word, days in _defaults(conn):
        if word.lower() in text:
            return days
    return GLOBAL_DEFAULT_DAYS


def _iso(d: str | None, what: str) -> str | None:
    if not d:
        return None
    try:
        return datetime.strptime(d.strip()[:10], "%Y-%m-%d").date().isoformat()
    except ValueError:
        raise ValueError(f"{what} must be a date like 2027-03-31.") from None


def resolve(conn, product, *, expiry_date: str | None = None, mfg_date: str | None = None,
            period_days: int | None = None, received_date: str | None = None,
            source_hint: str | None = None) -> tuple[str, str]:
    """(expiry ISO date, expiry_source) for a batch being received."""
    received = _iso(received_date, "Received date") or date.today().isoformat()
    exp = _iso(expiry_date, "Expiry date")
    mfg = _iso(mfg_date, "Manufacture date")
    shelf = None
    try:
        shelf = product["shelf_life_days"]
    except (IndexError, KeyError):
        shelf = None
    if mfg and mfg > date.today().isoformat():
        raise ValueError("The manufacture date can't be in the future.")
    if exp:
        if mfg and exp < mfg:
            raise ValueError("The expiry date is before the manufacture date.")
        return exp, (source_hint if source_hint in ("qr", "entered") else "entered")
    if mfg and shelf:
        return (date.fromisoformat(mfg) + timedelta(days=int(shelf))).isoformat(), "mfg+shelf_life"
    if period_days:
        if int(period_days) <= 0:
            raise ValueError("Choose a period longer than zero days.")
        start = date.fromisoformat(mfg) if mfg else date.fromisoformat(received)
        return (start + timedelta(days=int(period_days))).isoformat(), "period"
    if shelf:
        return (date.fromisoformat(received) + timedelta(days=int(shelf))).isoformat(), "product_shelf_life"
    perishable = False
    try:
        perishable = bool(product["is_perishable"])
    except (IndexError, KeyError):
        pass
    if perishable:
        raise ExpiryRequired(
            f"{product['name_en']} is perishable: enter the expiry date, the manufacture date, or choose a period "
            "(or set the product's shelf life once in Inventory).")
    return (date.fromisoformat(received) + timedelta(days=default_days_for(conn, product))).isoformat(), "default"


def set_shelf_life(conn, product_id: int, days: int | None) -> None:
    if days is not None and int(days) <= 0:
        raise ValueError("Shelf life must be more than zero days.")
    conn.execute("UPDATE products SET shelf_life_days=? WHERE id=?", (int(days) if days else None, product_id))
    conn.commit()


def save_defaults(conn, rows: list[tuple[str, int]]) -> None:
    clean = [(w.strip().lower(), int(d), i) for i, (w, d) in enumerate(rows) if w.strip() and int(d) > 0]
    conn.execute("DELETE FROM shelf_life_defaults")
    conn.executemany("INSERT INTO shelf_life_defaults (keyword, days, sort_order) VALUES (?,?,?)", clean)
    conn.commit()


def seed_defaults(conn) -> None:
    """First start: copy the starting guesses into the editable table."""
    try:
        if conn.execute("SELECT COUNT(*) FROM shelf_life_defaults").fetchone()[0] == 0:
            conn.executemany("INSERT INTO shelf_life_defaults (keyword, days, sort_order) VALUES (?,?,?)",
                             [(w, d, i) for i, (w, d) in enumerate(DEFAULT_SHELF_LIFE)])
    except sqlite3.OperationalError:
        pass


def is_exact(source: str | None) -> bool:
    """Real dates from the pack. Batches from before 3.2 (no source) only
    had an expiry if staff typed one, so they count as exact too."""
    return source is None or source in EXACT_SOURCES
