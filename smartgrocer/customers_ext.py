"""SmartGrocer 3.0 - customer additions (Phase 6).

- Customer category (Retail, Wholesale, Hotel/Restaurant, Staff...)
- Membership number with a check digit (printed as a QR on the member card),
  accepted at the till instead of the phone number
- Marketing consent, with the date it was given or withdrawn
- Birthday and email
- Customer-specific prices (used by pos.create_invoice)

Customer messages (SMS / WhatsApp) are NOT sent by this module: no provider
has been chosen. notifications.py only messages shop staff, and any future
customer message must check `marketing_consent` first.
"""

from __future__ import annotations

import re
from datetime import date, datetime

from . import money as m

CATEGORIES = ("Retail", "Wholesale", "Hotel / Restaurant", "Staff", "Other")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _check_digit(n: str) -> str:
    total = sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(reversed(n)))
    return str((10 - total % 10) % 10)


def member_code_for(customer_id: int) -> str:
    body = f"{customer_id:07d}"
    return f"M{body}{_check_digit(body)}"


def valid_member_code(code: str) -> bool:
    code = (code or "").strip().upper()
    return bool(re.fullmatch(r"M\d{8}", code)) and _check_digit(code[1:8]) == code[8]


def ensure_member_code(conn, customer_id: int) -> str:
    row = conn.execute("SELECT member_code FROM customers WHERE id=?", (customer_id,)).fetchone()
    if row is None:
        raise ValueError("Unknown customer.")
    if row[0]:
        return row[0]
    code = member_code_for(customer_id)
    conn.execute("UPDATE customers SET member_code=? WHERE id=?", (code, customer_id))
    conn.commit()
    return code


def find_by_member_code(conn, code: str):
    code = (code or "").strip().upper()
    if not valid_member_code(code):
        return None
    return conn.execute("SELECT * FROM customers WHERE member_code=?", (code,)).fetchone()


def update_details(conn, customer_id: int, *, category: str | None = None, birthday: str | None = None,
                   email: str | None = None, marketing_consent: bool | None = None) -> None:
    """Only the fields given are changed. Birthday: 'YYYY-MM-DD' or 'MM-DD'."""
    c = conn.execute("SELECT * FROM customers WHERE id=?", (customer_id,)).fetchone()
    if c is None:
        raise ValueError("Unknown customer.")
    sets, params = [], []
    if category is not None:
        if category and category not in CATEGORIES:
            raise ValueError("Unknown customer category.")
        sets.append("category=?")
        params.append(category or None)
    if birthday is not None:
        b = birthday.strip()
        if b:
            try:
                if len(b) == 5:
                    date(2000, int(b[:2]), int(b[3:]))
                else:
                    date.fromisoformat(b)
            except ValueError:
                raise ValueError("Birthday must be YYYY-MM-DD or MM-DD.") from None
        sets.append("birthday=?")
        params.append(b or None)
    if email is not None:
        e = email.strip()
        if e and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", e):
            raise ValueError("That email address doesn't look right.")
        sets.append("email=?")
        params.append(e or None)
    if marketing_consent is not None and bool(marketing_consent) != bool(c["marketing_consent"]):
        sets += ["marketing_consent=?", "consent_at=?"]
        params += [1 if marketing_consent else 0, _now()]
    if sets:
        conn.execute(f"UPDATE customers SET {', '.join(sets)} WHERE id=?", (*params, customer_id))
        conn.commit()


def set_special_price(conn, customer_id: int, product_id: int, price: float | None) -> None:
    """price=None removes the special price."""
    if price is None:
        conn.execute("DELETE FROM customer_prices WHERE customer_id=? AND product_id=?", (customer_id, product_id))
    else:
        price = m.money(price)
        if price < 0:
            raise ValueError("Price can't be negative.")
        conn.execute(
            """INSERT INTO customer_prices (customer_id, product_id, price, updated_at) VALUES (?,?,?,?)
               ON CONFLICT(customer_id, product_id) DO UPDATE SET price=excluded.price, updated_at=excluded.updated_at""",
            (customer_id, product_id, price, _now()))
    conn.commit()


def special_prices(conn, customer_id: int) -> list:
    return conn.execute(
        """SELECT cp.*, p.code, p.name_en, p.cash_price FROM customer_prices cp JOIN products p ON p.id = cp.product_id
           WHERE cp.customer_id=? ORDER BY p.name_en""", (customer_id,)).fetchall()


def marketing_list(conn) -> list:
    """Customers who agreed to receive offers (for a future SMS/email tool)."""
    return conn.execute(
        "SELECT id, name, phone, email, tier FROM customers WHERE marketing_consent=1 AND COALESCE(active,1)=1 "
        "ORDER BY name").fetchall()


def member_card_text(conn, customer_id: int, width: int = 40) -> str:
    from . import settings_store
    shop_name = settings_store.get(conn, "shop_name")
    c = conn.execute("SELECT * FROM customers WHERE id=?", (customer_id,)).fetchone()
    code = ensure_member_code(conn, customer_id)
    w = width
    return "\n".join([shop_name.center(w), "MEMBER CARD".center(w), "=" * w, c["name"][:w].center(w),
                      code.center(w), (f"{(c['tier'] or '').capitalize()} member".center(w) if c["tier"] else ""),
                      "Show this at the till to earn points".center(w), "=" * w])


def customer_summary(conn, customer_id: int) -> dict:
    from . import loyalty
    row = conn.execute(
        """SELECT COUNT(*) n, COALESCE(SUM(net_total),0) spend, MAX(datetime) last FROM invoices
           WHERE customer_id=? AND voided=0""", (customer_id,)).fetchone()
    return {"visits": row["n"], "lifetime_spend": m.money(row["spend"]), "last_visit": row["last"],
            "spend_12m": loyalty.spend_12m(conn, customer_id), "points": loyalty.balance(conn, customer_id),
            "tier": loyalty.customer_tier(conn, customer_id)}
