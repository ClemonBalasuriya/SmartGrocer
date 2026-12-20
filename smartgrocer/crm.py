"""Customer relationship features (3.4) - core layer.

- Referrals: a customer can be recorded as referred by another. When the
  new customer makes their first purchase, the referrer gets bonus points
  (once). Uses the loyalty ledger, so it only works when loyalty is on.
- Feedback: a 1-5 rating with an optional topic and comment, linked to a
  bill when given at the counter.
- Digital receipts: the receipt as text (to save or send), and a WhatsApp
  link that opens WhatsApp with the receipt typed in - sent by the cashier
  from the shop's own WhatsApp, only to customers who agreed. No WhatsApp
  Business API account or message service is used.
- Bulk and company vouchers, and voucher balance changes that need the
  Owner's approval.
"""

from __future__ import annotations

import re
from datetime import datetime
from urllib.parse import quote

from . import money as m

REFERRAL_POINTS_KEY = "referral_bonus_points"
REFERRAL_POINTS_DEFAULT = 200
FEEDBACK_TOPICS = ("service", "prices", "freshness", "availability", "cleanliness", "other")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _setting(conn, key, default):
    r = conn.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
    return r[0] if r and r[0] not in (None, "") else default


# ---------------------------------------------------------------------------
# Referrals
# ---------------------------------------------------------------------------

def set_referrer(conn, customer_id: int, referrer_id: int) -> None:
    if customer_id == referrer_id:
        raise ValueError("A customer can't refer themselves.")
    if conn.execute("SELECT 1 FROM customers WHERE id=?", (referrer_id,)).fetchone() is None:
        raise ValueError("Referring customer not found.")
    first = conn.execute("SELECT 1 FROM invoices WHERE customer_id=? AND voided=0 LIMIT 1", (customer_id,)).fetchone()
    if first:
        raise ValueError("Referrals are recorded before the new customer's first purchase.")
    conn.execute("UPDATE customers SET referred_by=? WHERE id=?", (referrer_id, customer_id))
    conn.commit()


def reward_referrals(conn) -> int:
    """Give the referrer their bonus once the new customer has bought
    something. Safe to run repeatedly. Returns rewards given."""
    from . import loyalty
    if not loyalty.settings(conn).get("loyalty_enabled"):
        return 0
    points = int(_setting(conn, REFERRAL_POINTS_KEY, REFERRAL_POINTS_DEFAULT))
    given = 0
    for r in conn.execute(
            """SELECT c.id, c.name, c.referred_by FROM customers c
               WHERE c.referred_by IS NOT NULL AND c.active=1
                 AND EXISTS (SELECT 1 FROM invoices i WHERE i.customer_id=c.id AND i.voided=0)""").fetchall():
        if loyalty.award_bonus(conn, r["referred_by"], points, f"Referral bonus - {r['name']} joined",
                               ref=f"referral-{r['id']}"):
            given += 1
    return given


def referral_summary(conn) -> list[dict]:
    rows = conn.execute(
        """SELECT r.id, r.name, COUNT(c.id) referred,
                  SUM(CASE WHEN EXISTS (SELECT 1 FROM invoices i WHERE i.customer_id=c.id AND i.voided=0) THEN 1 ELSE 0 END) bought
           FROM customers c JOIN customers r ON r.id=c.referred_by GROUP BY r.id ORDER BY referred DESC""").fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Feedback
# ---------------------------------------------------------------------------

def add_feedback(conn, rating: int, *, customer_id: int | None = None, invoice_id: int | None = None,
                 topic: str = "other", comment: str = "", staff_id: int | None = None) -> int:
    if not 1 <= int(rating) <= 5:
        raise ValueError("Rating must be 1 to 5.")
    if topic not in FEEDBACK_TOPICS:
        raise ValueError("Unknown topic.")
    cur = conn.execute("""INSERT INTO customer_feedback (customer_id, invoice_id, rating, topic, comment, at, staff_id)
                          VALUES (?,?,?,?,?,?,?)""",
                       (customer_id, invoice_id, int(rating), topic, (comment or "").strip()[:500] or None, _now(), staff_id))
    conn.commit()
    return cur.lastrowid


def feedback_summary(conn, since: str, until: str) -> list[dict]:
    rows = conn.execute("""SELECT topic, COUNT(*) n, ROUND(AVG(rating),2) avg_rating,
                                  SUM(rating <= 2) unhappy FROM customer_feedback
                           WHERE at >= ? AND at < ? GROUP BY topic ORDER BY avg_rating""", (since, until)).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Digital receipts / WhatsApp
# ---------------------------------------------------------------------------

def receipt_text(conn, invoice_id: int) -> str:
    from . import receipts
    for name in ("build_receipt_text", "receipt_text", "invoice_text"):
        fn = getattr(receipts, name, None)
        if fn:
            try:
                return fn(conn, invoice_id)
            except TypeError:
                continue
    inv = conn.execute("SELECT * FROM invoices WHERE id=?", (invoice_id,)).fetchone()
    lines = [f"Bill {inv['invoice_no']}  {inv['datetime'][:16]}"]
    for it in conn.execute("SELECT p.name_en, ii.qty, ii.line_total FROM invoice_items ii JOIN products p ON p.id=ii.product_id "
                           "WHERE ii.invoice_id=?", (invoice_id,)):
        lines.append(f"{it['name_en'][:24]:24} {it['qty']:>5g} {it['line_total']:>10,.2f}")
    lines.append(f"TOTAL LKR {inv['net_total']:,.2f}")
    return "\n".join(lines)


def sl_whatsapp_number(phone: str) -> str | None:
    """Sri Lankan mobile number -> international digits for wa.me (07X... -> 947X...)."""
    d = re.sub(r"\D", "", phone or "")
    if d.startswith("0") and len(d) == 10:
        d = "94" + d[1:]
    elif len(d) == 9 and d.startswith("7"):
        d = "94" + d
    return d if re.fullmatch(r"947\d{8}", d) else None


def whatsapp_receipt_link(conn, invoice_id: int, *, staff_id: int | None = None) -> str:
    """https://wa.me/<number>?text=<receipt>. Only for customers who agreed
    to receive receipts on WhatsApp (customers.whatsapp_consent)."""
    inv = conn.execute("SELECT customer_id, invoice_no FROM invoices WHERE id=?", (invoice_id,)).fetchone()
    if inv is None or inv["customer_id"] is None:
        raise ValueError("Only bills with a named customer can be sent.")
    c = conn.execute("SELECT name, phone, whatsapp_consent FROM customers WHERE id=?", (inv["customer_id"],)).fetchone()
    if not c["whatsapp_consent"]:
        raise PermissionError("This customer hasn't agreed to receive receipts on WhatsApp.")
    number = sl_whatsapp_number(c["phone"])
    if number is None:
        raise ValueError("The customer's phone number isn't a Sri Lankan mobile number.")
    text = receipt_text(conn, invoice_id)
    conn.execute(
        """INSERT INTO audit_log (at, actor_staff_id, actor_name, actor_role, action, details)
           SELECT ?, s.id, s.name, s.role, 'receipt.whatsapp', ? FROM staff s WHERE s.id=?""",
        (_now(), f"bill {inv['invoice_no']} to customer #{inv['customer_id']}", staff_id))
    conn.commit()
    return f"https://wa.me/{number}?text={quote(text)}"


def set_whatsapp_consent(conn, customer_id: int, agreed: bool) -> None:
    conn.execute("UPDATE customers SET whatsapp_consent=? WHERE id=?", (1 if agreed else 0, customer_id))
    conn.commit()


# ---------------------------------------------------------------------------
# Vouchers: bulk / company issue, approved adjustments
# ---------------------------------------------------------------------------

def bulk_issue_vouchers(conn, count: int, amount: float, *, reason: str, company: str | None = None,
                        expires_at: str | None = None, staff_id: int | None = None) -> list[str]:
    """Many vouchers of one value at once - gift cards for sale, or a
    company buying vouchers for its staff. Returns the codes."""
    from . import loyalty
    if not 1 <= int(count) <= 500:
        raise ValueError("Issue between 1 and 500 vouchers at a time.")
    if m.money(amount) <= 0:
        raise ValueError("Amount must be more than zero.")
    batch = f"B{datetime.now():%Y%m%d%H%M%S}"
    codes = []
    try:
        for _ in range(int(count)):
            v = loyalty.issue_voucher(conn, customer_id=None, amount=amount, reason=reason, expires_at=expires_at,
                                      commit=False)
            vid = v if isinstance(v, int) else (v["id"] if hasattr(v, "keys") else None)
            row = (conn.execute("SELECT id, code FROM vouchers WHERE id=?", (vid,)).fetchone() if vid
                   else conn.execute("SELECT id, code FROM vouchers ORDER BY id DESC LIMIT 1").fetchone())
            conn.execute("UPDATE vouchers SET batch_ref=?, company=? WHERE id=?", (batch, company or None, row["id"]))
            codes.append(row["code"])
        conn.execute(
            """INSERT INTO audit_log (at, actor_staff_id, actor_name, actor_role, action, details)
               SELECT ?, s.id, s.name, s.role, 'voucher.bulk_issue', ? FROM staff s WHERE s.id=?""",
            (_now(), f"{count} x LKR {m.money(amount):,.2f} batch {batch}" + (f" for {company}" if company else ""), staff_id))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return codes


def request_voucher_adjustment(conn, voucher_id: int, amount_change: float, *, reason: str,
                               staff_id: int | None = None) -> int:
    if not (reason or "").strip():
        raise ValueError("Give a reason.")
    v = conn.execute("SELECT balance, active FROM vouchers WHERE id=?", (voucher_id,)).fetchone()
    if v is None:
        raise ValueError("Voucher not found.")
    if m.money(float(v["balance"]) + amount_change) < 0:
        raise ValueError("The balance can't go below zero.")
    cur = conn.execute("""INSERT INTO voucher_adjustments (voucher_id, amount_change, reason, requested_by, requested_at)
                          VALUES (?,?,?,?,?)""", (voucher_id, m.money(amount_change), reason.strip(), staff_id, _now()))
    conn.commit()
    return cur.lastrowid


def decide_voucher_adjustment(conn, adjustment_id: int, *, approve: bool, staff_id: int) -> None:
    from . import permissions
    if not permissions.can(conn, staff_id, "customer.loyalty"):
        raise PermissionError("Only the Owner (or a role with loyalty rights) can approve voucher changes.")
    a = conn.execute("SELECT * FROM voucher_adjustments WHERE id=? AND status='pending'", (adjustment_id,)).fetchone()
    if a is None:
        raise ValueError("No pending change with that number.")
    if a["requested_by"] == staff_id:
        raise PermissionError("Someone else must approve a change you asked for.")
    try:
        if approve:
            cur = conn.execute(
                """UPDATE vouchers SET balance = ROUND(balance + ?, 2),
                       active = CASE WHEN ROUND(balance + ?, 2) > 0 THEN 1 ELSE 0 END
                   WHERE id=? AND ROUND(balance + ?, 2) >= 0""",
                (a["amount_change"], a["amount_change"], a["voucher_id"], a["amount_change"]))
            if cur.rowcount == 0:
                raise ValueError("The voucher balance changed and this would make it negative.")
            conn.execute("""INSERT INTO voucher_transactions (voucher_id, invoice_id, txn_uuid, amount, entry_type, reason, created_at)
                            VALUES (?,NULL,?,?,'adjust',?,?)""",
                         (a["voucher_id"], f"adj-{adjustment_id}", a["amount_change"], a["reason"], _now()))
        conn.execute("UPDATE voucher_adjustments SET status=?, decided_by=?, decided_at=? WHERE id=?",
                     ("approved" if approve else "rejected", staff_id, _now(), adjustment_id))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def pending_voucher_adjustments(conn) -> list[dict]:
    return [dict(r) for r in conn.execute(
        """SELECT a.*, v.code, v.balance, s.name requested_by_name FROM voucher_adjustments a
           JOIN vouchers v ON v.id=a.voucher_id LEFT JOIN staff s ON s.id=a.requested_by
           WHERE a.status='pending' ORDER BY a.requested_at""")]


def voucher_liability_detail(conn) -> list[dict]:
    """Money owed to voucher holders, by batch / company - kept apart from
    loyalty points (points are a promise of a discount, vouchers are money
    already paid to the shop)."""
    return [dict(r) for r in conn.execute(
        """SELECT COALESCE(company, CASE WHEN customer_id IS NULL THEN 'Gift / unnamed' ELSE 'Customer vouchers' END) holder,
                  COALESCE(batch_ref,'-') batch, COUNT(*) vouchers, ROUND((SUM(balance_cents)/100.0),2) outstanding,
                  MIN(expires_at) first_expiry
           FROM vouchers WHERE active=1 AND balance > 0 GROUP BY holder, batch ORDER BY outstanding DESC""")]
