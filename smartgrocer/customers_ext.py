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


# ---------------------------------------------------------------------------
# Personal data requests (3.2) - Personal Data Protection Act, No. 9 of 2022
# ---------------------------------------------------------------------------
# A customer can ask (a) what the shop holds about them, and (b) for their
# personal details to be erased. Sales records stay - the shop must keep its
# invoices for tax and accounting - but they no longer say who the customer
# was. This is not legal advice: check the shop's duties with a lawyer or
# the Data Protection Authority.

ERASED_NAME = "Erased customer"

PRIVACY_NOTICE = """\
{shop} - how we use your details

If you join our loyalty scheme or buy on credit, we keep your name, phone
number and (if you give them) address, email and birthday, with what you
buy from us.

We use them to: give and track loyalty points and vouchers, keep credit
accounts, print your name on bills, and - only if you agree - send you
offers. We also look at buying patterns to plan stock and offers; for
research, any data that leaves the shop has names and numbers removed.

We do not sell your details. They are kept on the shop's computers and
backups, protected by staff PINs.

You can ask us at any time to: see what we hold about you, correct it,
stop offers, or erase your details (your past bills are kept for tax
records but without your name). Ask at the counter or contact {contact}.
"""


def privacy_notice(conn, contact: str = "") -> str:
    from . import settings_store
    shop = settings_store.shop(conn)
    name = shop.get("shop_name") or "Our shop"
    contact = contact or shop.get("shop_phone") or shop.get("shop_address") or "the shop owner"
    return PRIVACY_NOTICE.format(shop=name, contact=contact)


def export_customer_data(conn, customer_id: int) -> dict:
    """Everything held about one customer, as plain data (saved as JSON by the screen)."""
    c = conn.execute("SELECT * FROM customers WHERE id=?", (customer_id,)).fetchone()
    if c is None:
        raise ValueError("Unknown customer.")

    def rows(sql, *p):
        try:
            return [dict(r) for r in conn.execute(sql, p)]
        except Exception:
            return []
    invoices = rows("SELECT id, invoice_no, datetime, payment_type, net_total, voided FROM invoices "
                    "WHERE customer_id=? ORDER BY datetime", customer_id)
    for inv in invoices:
        inv["items"] = rows("SELECT p.name_en product, ii.qty, ii.unit_price, ii.line_total FROM invoice_items ii "
                            "JOIN products p ON p.id=ii.product_id WHERE ii.invoice_id=?", inv["id"])
    return {
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "customer": dict(c),
        "loyalty_points": rows("SELECT entry_type, points, reason, created_at, expires_at FROM loyalty_ledger "
                               "WHERE customer_id=? ORDER BY id", customer_id),
        "vouchers": rows("SELECT code, original_amount, balance, expires_at, active FROM vouchers WHERE customer_id=?",
                         customer_id),
        "special_prices": rows("SELECT p.name_en product, cp.price FROM customer_prices cp JOIN products p "
                               "ON p.id=cp.product_id WHERE cp.customer_id=?", customer_id),
        "credit_payments": rows("SELECT amount, method, settled_at FROM credit_settlements WHERE customer_id=?",
                                customer_id),
        "purchases": invoices,
    }


def erase_customer(conn, customer_id: int, *, staff_id: int | None = None, reason: str = "customer request") -> None:
    """Remove a customer's personal details (keeps anonymous sales history).

    Refused while the customer owes money on credit or holds a voucher with
    a balance - settle or refund those first, so nobody loses money."""
    from . import permissions
    c = conn.execute("SELECT * FROM customers WHERE id=?", (customer_id,)).fetchone()
    if c is None:
        raise ValueError("Unknown customer.")
    if (c["name"] or "") == ERASED_NAME:
        raise ValueError("This customer's details were already erased.")
    if staff_id is not None and not permissions.can(conn, staff_id, "customer.erase"):
        raise PermissionError("Only the Owner (or a role given 'customer.erase') can erase customer data.")
    if m.money(c["credit_balance"] or 0) > 0:
        raise ValueError(f"The customer still owes LKR {c['credit_balance']:,.2f} on credit - settle it first.")
    vb = conn.execute("SELECT COALESCE(SUM(balance),0) FROM vouchers WHERE customer_id=? AND active=1",
                      (customer_id,)).fetchone()[0]
    if m.money(vb or 0) > 0:
        raise ValueError(f"The customer has LKR {vb:,.2f} left on vouchers - use or refund them first.")
    try:
        conn.execute(
            """UPDATE customers SET name=?, phone=NULL, address=NULL, email=NULL, birthday=NULL, tin=NULL,
                   member_code=NULL, marketing_consent=0, consent_at=NULL, credit_limit=0, active=0 WHERE id=?""",
            (ERASED_NAME, customer_id))
        conn.execute("UPDATE invoices SET customer_name=?, customer_tin=NULL WHERE customer_id=?",
                     (ERASED_NAME, customer_id))
        conn.execute("DELETE FROM customer_prices WHERE customer_id=?", (customer_id,))
        conn.execute("DELETE FROM held_invoices WHERE customer_id=?", (customer_id,))
        # personal offers aimed at this customer stop
        for r in conn.execute("SELECT id, config_json FROM promotion_rules WHERE customer_only=1 AND active=1").fetchall():
            import json
            cfg = json.loads(r["config_json"] or "{}")
            if customer_id in (cfg.get("customers") or []):
                conn.execute("UPDATE promotion_rules SET active=0 WHERE id=?", (r["id"],))
        conn.execute("INSERT INTO customer_erasures (customer_id, erased_at, staff_id, reason) VALUES (?,?,?,?)",
                     (customer_id, _now(), staff_id, (reason or "")[:200]))
        conn.execute(
            """INSERT INTO audit_log (at, actor_staff_id, actor_name, actor_role, action, details)
               SELECT ?, s.id, s.name, s.role, 'customer.erase', ? FROM staff s WHERE s.id=?""",
            (_now(), f"customer #{customer_id} personal details erased", staff_id))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
