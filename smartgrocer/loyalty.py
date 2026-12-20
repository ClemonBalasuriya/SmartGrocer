"""Loyalty points and vouchers for SmartGrocer.

Rules that keep checkout safe (Phase 0 fix, Dec 2026):

- Nothing in this module creates tables at run time. The schema lives in
  db.SCHEMA / db._migrate only. (The first version called executescript()
  from settings(); in Python's sqlite3 that silently COMMITS any open
  transaction, which broke the all-or-nothing checkout, and the Cashier
  till's network connection has no executescript at all.)
- Functions called from pos.create_invoice / return_items / void_invoice
  never commit. The caller's transaction decides. The stand-alone admin
  functions (update_settings, issue_voucher, void_voucher, use_voucher)
  commit by default because they are called on their own from the GUI.
- Points and vouchers are recorded on the invoice as tenders (payment
  methods "points" and "voucher" in invoice_payments). The invoice total is
  still the sum of its lines, so receipts, reports and the Z-report add up.
"""

from __future__ import annotations

import secrets
import sqlite3
from datetime import datetime, timedelta

from .money import money

POINTS_METHOD = "points"
VOUCHER_METHOD = "voucher"

_DEFAULTS = {
    "loyalty_enabled": 0,
    "loyalty_points_per_lkr": 0,
    "loyalty_min_purchase": 0,
    "loyalty_points_per_redemption": 0,
    "loyalty_redemption_value_lkr": 0,
    "loyalty_max_redeem_lkr": 0,
    "loyalty_points_expiry_days": 0,
}

# Suggested starting values (editable in Customers -> Loyalty Settings).
# 1 point per LKR 100 spent; 100 points = LKR 50 off; points last a year.
SUGGESTED = {
    "points_per_lkr": 0.01,
    "min_purchase": 500,
    "points_per_redemption": 100,
    "redemption_value_lkr": 50,
    "max_redeem_lkr": 0,
    "points_expiry_days": 365,
}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Kept for compatibility. The tables are created by db._migrate."""
    return None


def settings(conn) -> dict:
    try:
        row = conn.execute(
            """SELECT loyalty_enabled, loyalty_points_per_lkr, loyalty_min_purchase,
                      loyalty_points_per_redemption, loyalty_redemption_value_lkr,
                      loyalty_max_redeem_lkr, loyalty_points_expiry_days
               FROM shop_settings WHERE id=1"""
        ).fetchone()
    except sqlite3.OperationalError:
        return dict(_DEFAULTS)
    if row is None:
        return dict(_DEFAULTS)
    return {k: row[k] for k in _DEFAULTS}


def update_settings(
    conn,
    *, enabled: bool,
    points_per_lkr: float,
    min_purchase: float,
    points_per_redemption: float,
    redemption_value_lkr: float,
    max_redeem_lkr: float,
    points_expiry_days: int,
) -> None:
    points_per_lkr = float(points_per_lkr)
    min_purchase = money(min_purchase)
    points_per_redemption = float(points_per_redemption)
    redemption_value_lkr = money(redemption_value_lkr)
    max_redeem_lkr = money(max_redeem_lkr)
    points_expiry_days = int(points_expiry_days)
    if points_per_lkr < 0 or points_per_redemption < 0:
        raise ValueError("Points values cannot be negative.")
    if min_purchase < 0 or redemption_value_lkr < 0 or max_redeem_lkr < 0:
        raise ValueError("Loyalty money values cannot be negative.")
    if points_expiry_days < 0:
        raise ValueError("Points expiry days cannot be negative.")
    if enabled and (points_per_redemption <= 0 or redemption_value_lkr <= 0):
        raise ValueError("Set how many points make one redemption and what it is worth.")
    conn.execute(
        """INSERT INTO shop_settings (
               id, loyalty_enabled, loyalty_points_per_lkr, loyalty_min_purchase,
               loyalty_points_per_redemption, loyalty_redemption_value_lkr,
               loyalty_max_redeem_lkr, loyalty_points_expiry_days
           ) VALUES (1, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(id) DO UPDATE SET
               loyalty_enabled=excluded.loyalty_enabled,
               loyalty_points_per_lkr=excluded.loyalty_points_per_lkr,
               loyalty_min_purchase=excluded.loyalty_min_purchase,
               loyalty_points_per_redemption=excluded.loyalty_points_per_redemption,
               loyalty_redemption_value_lkr=excluded.loyalty_redemption_value_lkr,
               loyalty_max_redeem_lkr=excluded.loyalty_max_redeem_lkr,
               loyalty_points_expiry_days=excluded.loyalty_points_expiry_days""",
        (1 if enabled else 0, points_per_lkr, min_purchase, points_per_redemption,
         redemption_value_lkr, max_redeem_lkr, points_expiry_days),
    )
    conn.commit()


# ---------------------------------------------------------------------------
# Points
# ---------------------------------------------------------------------------

def balance(conn, customer_id: int, as_of: str | None = None) -> int:
    """Spendable points. Earned points past their expiry date stop counting;
    redemptions and reversals never expire."""
    now = as_of or _now()
    try:
        row = conn.execute(
            """SELECT COALESCE(SUM(points), 0) FROM loyalty_ledger
               WHERE customer_id=? AND (expires_at IS NULL OR expires_at > ?) AND created_at <= ?""",
            (customer_id, now, now),
        ).fetchone()
    except sqlite3.OperationalError:
        return 0
    return max(0, int(row[0] or 0))


def history(conn, customer_id: int, limit: int = 200) -> list:
    return conn.execute(
        """SELECT l.*, i.invoice_no FROM loyalty_ledger l LEFT JOIN invoices i ON i.id = l.invoice_id
           WHERE l.customer_id=? ORDER BY l.id DESC LIMIT ?""",
        (customer_id, limit),
    ).fetchall()


def points_for_purchase(conn, customer_id: int | None, purchase_total: float, multiplier: float = 1.0) -> int:
    """Points earned on the amount the customer actually paid (not on the
    part paid with points or a voucher). `multiplier` comes from the
    customer's tier (Phase 3)."""
    if customer_id is None:
        return 0
    cfg = settings(conn)
    amount = money(purchase_total)
    if not cfg["loyalty_enabled"] or amount <= 0 or amount < money(cfg["loyalty_min_purchase"]):
        return 0
    rate = float(cfg["loyalty_points_per_lkr"] or 0)
    return max(0, int(amount * rate * float(multiplier or 1.0) + 1e-9))


def redemption_quote(conn, customer_id: int, points: int, amount_due: float | None = None) -> tuple[float, int]:
    """(value in LKR, points actually used) for a request to redeem `points`.
    Only whole redemption steps are used, so 150 points with a 100-point
    step uses 100 points, and the other 50 stay with the customer. The value
    is capped by the shop's maximum and by the amount due. Read-only."""
    points = int(points or 0)
    if points <= 0:
        return 0.0, 0
    cfg = settings(conn)
    if not cfg["loyalty_enabled"]:
        raise ValueError("Loyalty points are switched off in Loyalty Settings.")
    step = float(cfg["loyalty_points_per_redemption"] or 0)
    step_value = money(cfg["loyalty_redemption_value_lkr"] or 0)
    if step <= 0 or step_value <= 0:
        raise ValueError("Loyalty redemption is not set up (points per redemption and its value).")
    available = balance(conn, customer_id)
    if points > available:
        raise ValueError(f"The customer has only {available:,} points.")
    units = int(points // step)
    cap = money(cfg["loyalty_max_redeem_lkr"] or 0)
    if cap > 0:
        units = min(units, int(cap // step_value))
    if amount_due is not None:
        units = min(units, int(money(amount_due) // step_value))
    if units <= 0:
        raise ValueError(f"At least {int(step):,} points are needed for one redemption of LKR {step_value:,.2f}.")
    return money(units * step_value), int(units * step)


def redeem_value(conn, customer_id: int, points: int) -> float:
    """Compatibility wrapper: LKR value of redeeming `points`."""
    try:
        return redemption_quote(conn, customer_id, points)[0]
    except ValueError:
        return 0.0


def _insert_entry(conn, customer_id, invoice_id, txn_uuid, entry_type, points, reason,
                  expires_at=None, reverses_id=None) -> int:
    cur = conn.execute(
        """INSERT INTO loyalty_ledger
               (customer_id, invoice_id, txn_uuid, entry_type, points, expires_at, reason, created_at, reversed_by_id)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (customer_id, invoice_id, txn_uuid, entry_type, int(points), expires_at, reason, _now(), reverses_id),
    )
    return cur.lastrowid


def earn_points(conn, *, customer_id: int, invoice_id: int, txn_uuid: str, points: int,
                reason: str = "Purchase") -> int:
    """Record earned points (no commit). Idempotent per txn_uuid."""
    if points <= 0:
        return 0
    if conn.execute("SELECT 1 FROM loyalty_ledger WHERE txn_uuid=? AND entry_type='earn'", (txn_uuid,)).fetchone():
        return 0
    days = int(settings(conn)["loyalty_points_expiry_days"] or 0)
    expires_at = (datetime.now() + timedelta(days=days)).isoformat(timespec="seconds") if days > 0 else None
    _insert_entry(conn, customer_id, invoice_id, txn_uuid, "earn", points, reason, expires_at)
    return points


def award_bonus(conn, customer_id: int, points: int, reason: str, *, ref: str | None = None,
                commit: bool = True) -> int:
    """Owner-given or automatic bonus points (birthday, tier welcome). `ref`
    makes it idempotent (e.g. 'birthday-2026')."""
    if points <= 0:
        raise ValueError("Bonus points must be more than zero.")
    if ref and conn.execute(
            "SELECT 1 FROM loyalty_ledger WHERE customer_id=? AND entry_type='bonus' AND txn_uuid=?",
            (customer_id, ref)).fetchone():
        return 0
    days = int(settings(conn)["loyalty_points_expiry_days"] or 0)
    expires_at = (datetime.now() + timedelta(days=days)).isoformat(timespec="seconds") if days > 0 else None
    _insert_entry(conn, customer_id, None, ref, "bonus", points, reason, expires_at)
    if commit:
        conn.commit()
    return points


def redeem_points(conn, *, customer_id: int, invoice_id: int, txn_uuid: str, points: int) -> int:
    """Record a redemption of exactly `points` (no commit). The caller
    already priced it with redemption_quote. Returns points used."""
    if points <= 0:
        return 0
    if conn.execute("SELECT 1 FROM loyalty_ledger WHERE txn_uuid=? AND entry_type='redeem'", (txn_uuid,)).fetchone():
        raise ValueError("This sale has already redeemed loyalty points.")
    if points > balance(conn, customer_id):
        raise ValueError("The customer no longer has enough points.")
    _insert_entry(conn, customer_id, invoice_id, txn_uuid, "redeem", -points, "Checkout redemption")
    return points


def _invoice_entries(conn, invoice_id: int, entry_type: str):
    return conn.execute(
        "SELECT * FROM loyalty_ledger WHERE invoice_id=? AND entry_type=?", (invoice_id, entry_type)
    ).fetchall()


def _already_reversed(conn, entry_id: int) -> int:
    """Points already given back against one original entry (sign of the
    reversal rows, summed)."""
    row = conn.execute(
        "SELECT COALESCE(SUM(points),0) FROM loyalty_ledger WHERE entry_type='reverse' AND reversed_by_id=?",
        (entry_id,),
    ).fetchone()
    return int(row[0] or 0)


def reverse_fraction(conn, invoice_id: int, fraction: float, reason: str) -> dict:
    """Reverse `fraction` (0..1] of the points an invoice earned and give
    back the same fraction of the points it redeemed. Cumulative: after
    several partial returns the total never goes past the original entry.
    No commit. Returns {"earn_reversed": n, "redeem_restored": n}."""
    fraction = max(0.0, min(1.0, float(fraction)))
    out = {"earn_reversed": 0, "redeem_restored": 0}
    if fraction <= 0:
        return out
    for kind, key in (("earn", "earn_reversed"), ("redeem", "redeem_restored")):
        for e in _invoice_entries(conn, invoice_id, kind):
            original = int(e["points"])                       # +earned or -redeemed
            remaining = -original - _already_reversed(conn, e["id"])  # still to give back, opposite sign
            if remaining == 0:
                continue
            step = remaining if fraction >= 0.999999 else -int(original * fraction)  # int() truncates toward 0
            if abs(step) > abs(remaining):
                step = remaining
            if step:
                _insert_entry(conn, e["customer_id"], invoice_id, e["txn_uuid"], "reverse", step, reason,
                              reverses_id=e["id"])
                out[key] += abs(step)
    return out


def reverse_by_invoice(conn, invoice_id: int, reason: str) -> dict:
    """Reverse everything an invoice did to points (used by void). No commit."""
    return reverse_fraction(conn, invoice_id, 1.0, reason)


# ---------------------------------------------------------------------------
# Vouchers
# ---------------------------------------------------------------------------

_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I


def _new_code() -> str:
    body = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(10))
    check = _CODE_ALPHABET[sum((i + 1) * _CODE_ALPHABET.index(c) for i, c in enumerate(body)) % len(_CODE_ALPHABET)]
    return f"SG-{body[:5]}-{body[5:]}{check}"


def normalise_code(code: str) -> str:
    return (code or "").strip().upper().replace(" ", "")


def code_looks_valid(code: str) -> bool:
    code = normalise_code(code)
    raw = code.replace("SG-", "", 1).replace("-", "")
    if not code.startswith("SG-") or len(raw) != 11:
        return True  # older 12-hex codes from the first version are still accepted
    body, check = raw[:10], raw[10]
    if any(c not in _CODE_ALPHABET for c in raw):
        return False
    return _CODE_ALPHABET[sum((i + 1) * _CODE_ALPHABET.index(c) for i, c in enumerate(body)) % len(_CODE_ALPHABET)] == check


def get_voucher(conn, code: str):
    return conn.execute("SELECT * FROM vouchers WHERE code=?", (normalise_code(code),)).fetchone()


def check_voucher(conn, code: str, amount: float | None = None):
    """Validate a voucher for spending (read-only). Returns the row."""
    code = normalise_code(code)
    if not code_looks_valid(code):
        raise ValueError("That voucher code is mistyped (check digit does not match).")
    v = get_voucher(conn, code)
    if v is None:
        raise ValueError("Voucher not found.")
    if v["voided_at"]:
        raise ValueError("This voucher was cancelled.")
    if not v["active"] or money(v["balance"]) <= 0:
        raise ValueError("This voucher has no balance left.")
    if v["expires_at"] and v["expires_at"] <= _now():
        raise ValueError("This voucher has expired.")
    if amount is not None and money(amount) > money(v["balance"]) + 0.001:
        raise ValueError(f"Voucher balance is only LKR {money(v['balance']):,.2f}.")
    return v


def issue_voucher(conn, *, customer_id: int | None, amount: float, reason: str,
                  invoice_id: int | None = None, expires_at: str | None = None,
                  commit: bool = True, source: str = "issue"):
    amount = money(amount)
    if amount <= 0:
        raise ValueError("Voucher amount must be positive.")
    now = _now()
    for _ in range(5):
        code = _new_code()
        if not conn.execute("SELECT 1 FROM vouchers WHERE code=?", (code,)).fetchone():
            break
    cur = conn.execute(
        """INSERT INTO vouchers (customer_id, code, original_amount, balance, issued_reason, invoice_id,
               expires_at, active, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)""",
        (customer_id, code, amount, amount, reason, invoice_id, expires_at, now),
    )
    voucher_id = cur.lastrowid
    conn.execute(
        """INSERT INTO voucher_transactions (voucher_id, invoice_id, txn_uuid, amount, entry_type, reason, created_at)
           VALUES (?, ?, NULL, ?, ?, ?, ?)""",
        (voucher_id, invoice_id, amount, source, reason, now),
    )
    if commit:
        conn.commit()
    return conn.execute("SELECT * FROM vouchers WHERE id=?", (voucher_id,)).fetchone()


def apply_voucher(conn, *, code: str, invoice_id: int, txn_uuid: str, amount: float) -> float:
    """Spend `amount` of a voucher on a sale (no commit). Partial use leaves
    the rest on the voucher. Idempotent per txn_uuid."""
    amount = money(amount)
    if amount <= 0:
        raise ValueError("Voucher amount must be positive.")
    if conn.execute("SELECT 1 FROM voucher_transactions WHERE txn_uuid=? AND entry_type='use'", (txn_uuid,)).fetchone():
        raise ValueError("This sale has already used a voucher.")
    v = check_voucher(conn, code, amount)
    cur = conn.execute(
        """UPDATE vouchers SET balance = ROUND(balance - ?, 2),
               active = CASE WHEN ROUND(balance - ?, 2) > 0 THEN 1 ELSE 0 END
           WHERE id=? AND balance + 0.001 >= ?""",
        (amount, amount, v["id"], amount),
    )
    if cur.rowcount == 0:
        raise ValueError("The voucher balance changed - try again.")
    conn.execute(
        """INSERT INTO voucher_transactions (voucher_id, invoice_id, txn_uuid, amount, entry_type, reason, created_at)
           VALUES (?, ?, ?, ?, 'use', 'Checkout redemption', ?)""",
        (v["id"], invoice_id, txn_uuid, amount, _now()),
    )
    return amount


def use_voucher(conn, *, code: str, invoice_id: int, txn_uuid: str, amount: float, commit: bool = True) -> float:
    """Stand-alone voucher use (commits by default)."""
    used = apply_voucher(conn, code=code, invoice_id=invoice_id, txn_uuid=txn_uuid, amount=amount)
    if commit:
        conn.commit()
    return used


def restore_voucher_for_invoice(conn, invoice_id: int, fraction: float, reason: str) -> float:
    """Give back `fraction` of what an invoice took from vouchers (void or
    return). Cumulative and capped. No commit. Returns LKR restored."""
    fraction = max(0.0, min(1.0, float(fraction)))
    restored_total = 0.0
    for t in conn.execute(
            "SELECT * FROM voucher_transactions WHERE invoice_id=? AND entry_type='use'", (invoice_id,)).fetchall():
        done = conn.execute(
            "SELECT COALESCE((SUM(amount_cents)/100.0),0) FROM voucher_transactions WHERE voucher_id=? AND invoice_id=? "
            "AND entry_type='restore'", (t["voucher_id"], invoice_id)).fetchone()[0] or 0
        remaining = money(t["amount"] - done)
        step = remaining if fraction >= 0.999999 else min(remaining, money(t["amount"] * fraction))
        if step <= 0:
            continue
        conn.execute("UPDATE vouchers SET balance = ROUND(balance + ?, 2), active = CASE WHEN voided_at IS NULL "
                     "THEN 1 ELSE active END WHERE id=?", (step, t["voucher_id"]))
        conn.execute(
            """INSERT INTO voucher_transactions (voucher_id, invoice_id, txn_uuid, amount, entry_type, reason, created_at)
               VALUES (?, ?, ?, ?, 'restore', ?, ?)""",
            (t["voucher_id"], invoice_id, t["txn_uuid"], step, reason, _now()),
        )
        restored_total = money(restored_total + step)
    return restored_total


def void_voucher(conn, voucher_id: int, reason: str, commit: bool = True) -> None:
    if not (reason or "").strip():
        raise ValueError("A void reason is required.")
    v = conn.execute("SELECT * FROM vouchers WHERE id=?", (voucher_id,)).fetchone()
    if v is None:
        raise ValueError("Voucher not found.")
    if v["voided_at"]:
        raise ValueError("Voucher is already cancelled.")
    now = _now()
    conn.execute("UPDATE vouchers SET active=0, voided_at=?, void_reason=? WHERE id=?",
                 (now, reason.strip(), voucher_id))
    conn.execute(
        """INSERT INTO voucher_transactions (voucher_id, invoice_id, txn_uuid, amount, entry_type, reason, created_at)
           VALUES (?, NULL, NULL, ?, 'void', ?, ?)""",
        (voucher_id, money(v["balance"]), reason.strip(), now),
    )
    if commit:
        conn.commit()


def list_vouchers(conn, active_only: bool = False, customer_id: int | None = None) -> list:
    sql = """SELECT v.*, c.name AS customer_name FROM vouchers v LEFT JOIN customers c ON c.id = v.customer_id
             WHERE 1=1"""
    params: list = []
    if active_only:
        sql += " AND v.active=1 AND v.voided_at IS NULL"
    if customer_id is not None:
        sql += " AND v.customer_id=?"
        params.append(customer_id)
    return conn.execute(sql + " ORDER BY v.id DESC", params).fetchall()


def voucher_liability(conn) -> float:
    """Unspent balance on live, unexpired vouchers - money the shop owes."""
    row = conn.execute(
        "SELECT COALESCE((SUM(balance_cents)/100.0),0) FROM vouchers WHERE active=1 AND voided_at IS NULL "
        "AND (expires_at IS NULL OR expires_at > ?)", (_now(),)).fetchone()
    return money(row[0] or 0)


def points_to_voucher(conn, customer_id: int, points: int, *, commit: bool = True):
    """Turn points into a voucher (whole redemption steps only)."""
    value, used = redemption_quote(conn, customer_id, points)
    ref = f"p2v-{secrets.token_hex(6)}"
    _insert_entry(conn, customer_id, None, ref, "redeem", -used, "Converted to voucher")
    v = issue_voucher(conn, customer_id=customer_id, amount=value, reason=f"{used} points converted",
                      commit=False, source="from_points")
    if commit:
        conn.commit()
    return v


def voucher_to_points(conn, code: str, customer_id: int, *, commit: bool = True) -> int:
    """Turn a voucher's whole remaining balance back into points at the
    redemption rate (rounded down)."""
    v = check_voucher(conn, code)
    cfg = settings(conn)
    step = float(cfg["loyalty_points_per_redemption"] or 0)
    step_value = money(cfg["loyalty_redemption_value_lkr"] or 0)
    if not cfg["loyalty_enabled"] or step <= 0 or step_value <= 0:
        raise ValueError("Loyalty points are not set up.")
    pts = int(money(v["balance"]) / step_value * step)
    if pts <= 0:
        raise ValueError("The voucher balance is too small to convert.")
    amount = money(v["balance"])
    conn.execute("UPDATE vouchers SET balance=0, active=0 WHERE id=?", (v["id"],))
    conn.execute(
        """INSERT INTO voucher_transactions (voucher_id, invoice_id, txn_uuid, amount, entry_type, reason, created_at)
           VALUES (?, NULL, NULL, ?, 'to_points', 'Converted to points', ?)""", (v["id"], amount, _now()))
    award_bonus(conn, customer_id, pts, f"Voucher {v['code']} converted", ref=f"v2p-{v['id']}", commit=False)
    if commit:
        conn.commit()
    return pts


# ---------------------------------------------------------------------------
# Tiers (Silver / Gold / Platinum) and birthday rewards - 3.0
# ---------------------------------------------------------------------------

def tiers(conn) -> list:
    try:
        return conn.execute("SELECT * FROM loyalty_tiers ORDER BY sort_order").fetchall()
    except sqlite3.OperationalError:
        return []


def save_tier(conn, name: str, *, min_spend_12m: float, points_multiplier: float, birthday_points: int) -> None:
    if name not in ("silver", "gold", "platinum"):
        raise ValueError("Tier must be silver, gold or platinum.")
    if min_spend_12m < 0 or points_multiplier <= 0 or birthday_points < 0:
        raise ValueError("Tier values must be positive.")
    conn.execute("UPDATE loyalty_tiers SET min_spend_12m=?, points_multiplier=?, birthday_points=? WHERE name=?",
                 (money(min_spend_12m), float(points_multiplier), int(birthday_points), name))
    conn.commit()


def spend_12m(conn, customer_id: int, as_of: str | None = None) -> float:
    end = as_of or _now()
    start = (datetime.fromisoformat(end) - timedelta(days=365)).isoformat(timespec="seconds")
    row = conn.execute(
        "SELECT COALESCE((SUM(net_total_cents)/100.0),0) FROM invoices WHERE customer_id=? AND voided=0 AND datetime >= ? "
        "AND datetime <= ?", (customer_id, start, end)).fetchone()
    return money(row[0] or 0)


def tier_for_spend(conn, spend: float) -> str | None:
    best = None
    for t in tiers(conn):
        if spend >= t["min_spend_12m"]:
            best = t["name"]
    return best


def customer_tier(conn, customer_id: int | None) -> str | None:
    if customer_id is None:
        return None
    try:
        row = conn.execute("SELECT tier FROM customers WHERE id=?", (customer_id,)).fetchone()
    except sqlite3.OperationalError:
        return None
    return row[0] if row else None


def tier_multiplier(conn, customer_id: int | None) -> float:
    tier = customer_tier(conn, customer_id)
    for t in tiers(conn):
        if t["name"] == tier:
            return float(t["points_multiplier"] or 1)
    return 1.0


def refresh_tiers(conn, as_of: str | None = None) -> dict:
    """Re-work every customer's tier from their last 12 months of spending.
    Safe to run any time (the till runs it a few times a day)."""
    changed = {}
    for c in conn.execute("SELECT id, tier FROM customers").fetchall():
        new = tier_for_spend(conn, spend_12m(conn, c["id"], as_of))
        if new != c["tier"]:
            conn.execute("UPDATE customers SET tier=? WHERE id=?", (new, c["id"]))
            changed[c["id"]] = new
    conn.commit()
    return changed


def birthday_rewards(conn, today: str | None = None) -> int:
    """Give birthday points (by tier; customers without a tier get the
    Silver amount) to customers whose birthday is today. Once a year each.
    Only when loyalty is switched on. Returns how many were rewarded."""
    if not settings(conn)["loyalty_enabled"]:
        return 0
    day = (today or _now())[:10]
    mmdd = day[5:10]
    by_tier = {t["name"]: int(t["birthday_points"] or 0) for t in tiers(conn)}
    default = by_tier.get("silver", 0)
    n = 0
    for c in conn.execute("SELECT id, birthday, tier FROM customers WHERE birthday IS NOT NULL").fetchall():
        b = (c["birthday"] or "").strip()
        if b[-5:] != mmdd:
            continue
        pts = by_tier.get(c["tier"], default)
        if pts > 0 and award_bonus(conn, c["id"], pts, "Happy birthday!", ref=f"birthday-{day[:4]}", commit=False):
            n += 1
    conn.commit()
    return n
