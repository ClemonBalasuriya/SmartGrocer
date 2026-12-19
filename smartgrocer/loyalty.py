"""Loyalty points and voucher ledgers for SmartGrocer."""

from __future__ import annotations

import secrets
import sqlite3
from datetime import datetime, timedelta

from .money import money


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript("""
CREATE TABLE IF NOT EXISTS loyalty_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    invoice_id INTEGER REFERENCES invoices(id),
    txn_uuid TEXT,
    entry_type TEXT NOT NULL,
    points INTEGER NOT NULL,
    expires_at TEXT,
    reason TEXT,
    created_at TEXT NOT NULL,
    reversed_by_id INTEGER REFERENCES loyalty_ledger(id)
);
CREATE INDEX IF NOT EXISTS idx_loyalty_ledger_customer ON loyalty_ledger(customer_id, created_at);
CREATE INDEX IF NOT EXISTS idx_loyalty_ledger_invoice ON loyalty_ledger(invoice_id);
CREATE INDEX IF NOT EXISTS idx_loyalty_ledger_uuid ON loyalty_ledger(txn_uuid);

CREATE TABLE IF NOT EXISTS vouchers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER REFERENCES customers(id),
    code TEXT UNIQUE NOT NULL,
    original_amount REAL NOT NULL,
    balance REAL NOT NULL,
    issued_reason TEXT,
    invoice_id INTEGER REFERENCES invoices(id),
    expires_at TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    voided_at TEXT,
    void_reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_vouchers_customer ON vouchers(customer_id, active);
CREATE INDEX IF NOT EXISTS idx_vouchers_code ON vouchers(code);

CREATE TABLE IF NOT EXISTS voucher_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    voucher_id INTEGER NOT NULL REFERENCES vouchers(id),
    invoice_id INTEGER REFERENCES invoices(id),
    txn_uuid TEXT,
    amount REAL NOT NULL,
    entry_type TEXT NOT NULL,
    reason TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_voucher_transactions_voucher ON voucher_transactions(voucher_id, created_at);
""")


def settings(conn: sqlite3.Connection) -> dict:
    ensure_schema(conn)
    row = conn.execute("""
        SELECT loyalty_enabled, loyalty_points_per_lkr, loyalty_min_purchase,
               loyalty_points_per_redemption, loyalty_redemption_value_lkr,
               loyalty_max_redeem_lkr, loyalty_points_expiry_days
        FROM shop_settings WHERE id=1
    """).fetchone()
    return dict(row) if row else {
        "loyalty_enabled": 0,
        "loyalty_points_per_lkr": 0,
        "loyalty_min_purchase": 0,
        "loyalty_points_per_redemption": 0,
        "loyalty_redemption_value_lkr": 0,
        "loyalty_max_redeem_lkr": 0,
        "loyalty_points_expiry_days": 0,
    }


def update_settings(
    conn: sqlite3.Connection,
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
        raise ValueError("Points-per-LKR values cannot be negative.")
    if min_purchase < 0 or redemption_value_lkr < 0 or max_redeem_lkr < 0:
        raise ValueError("Loyalty monetary values cannot be negative.")
    if points_expiry_days < 0:
        raise ValueError("Points expiry days cannot be negative.")
    conn.execute("""
        INSERT INTO shop_settings (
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
            loyalty_points_expiry_days=excluded.loyalty_points_expiry_days
    """, (1 if enabled else 0, points_per_lkr, min_purchase, points_per_redemption,
          redemption_value_lkr, max_redeem_lkr, points_expiry_days))
    conn.commit()


def balance(conn: sqlite3.Connection, customer_id: int, as_of: str | None = None) -> int:
    ensure_schema(conn)
    now = as_of or datetime.now().isoformat(timespec="seconds")
    row = conn.execute("""
        SELECT COALESCE(SUM(points), 0)
        FROM loyalty_ledger
        WHERE customer_id=? AND (expires_at IS NULL OR expires_at > ?)
          AND created_at <= ?
    """, (customer_id, now, now)).fetchone()
    total = int(row[0])
    return max(0, total)


def points_for_purchase(conn: sqlite3.Connection, customer_id: int | None, purchase_total: float) -> int:
    if customer_id is None:
        return 0
    cfg = settings(conn)
    if not cfg["loyalty_enabled"] or money(purchase_total) < money(cfg["loyalty_min_purchase"]):
        return 0
    rate = float(cfg["loyalty_points_per_lkr"] or 0)
    return max(0, int(money(purchase_total) * rate))


def earn_points(
    conn: sqlite3.Connection,
    *, customer_id: int,
    invoice_id: int,
    txn_uuid: str,
    points: int,
    reason: str = "Purchase",
) -> int:
    if points <= 0:
        return 0
    existing = conn.execute(
        "SELECT id FROM loyalty_ledger WHERE txn_uuid=? AND entry_type='earn'",
        (txn_uuid,),
    ).fetchone()
    if existing:
        return 0
    cfg = settings(conn)
    expires_at = None
    days = int(cfg["loyalty_points_expiry_days"] or 0)
    if days > 0:
        expires_at = (datetime.now() + timedelta(days=days)).isoformat(timespec="seconds")
    conn.execute("""
        INSERT INTO loyalty_ledger
            (customer_id, invoice_id, txn_uuid, entry_type, points, expires_at, reason, created_at)
        VALUES (?, ?, ?, 'earn', ?, ?, ?, ?)
    """, (customer_id, invoice_id, txn_uuid, points, expires_at, reason,
          datetime.now().isoformat(timespec="seconds")))
    return points


def redeem_value(conn: sqlite3.Connection, customer_id: int, points: int) -> float:
    cfg = settings(conn)
    if not cfg["loyalty_enabled"] or points <= 0:
        return 0.0
    cost = float(cfg["loyalty_points_per_redemption"] or 0)
    value = money(cfg["loyalty_redemption_value_lkr"] or 0)
    if cost <= 0 or value <= 0:
        return 0.0
    available = balance(conn, customer_id)
    if points > available:
        raise ValueError("Redemption points exceed the customer's available balance.")
    redeemable_units = int(points // cost)
    result = money(redeemable_units * value)
    maximum = money(cfg["loyalty_max_redeem_lkr"] or 0)
    if maximum > 0:
        result = money(min(result, maximum))
    return result


def redeem_points(
    conn: sqlite3.Connection,
    *, customer_id: int,
    invoice_id: int,
    txn_uuid: str,
    points: int,
) -> float:
    if points <= 0:
        return 0.0
    value = redeem_value(conn, customer_id, points)
    if value <= 0:
        return 0.0
    existing = conn.execute(
        "SELECT id FROM loyalty_ledger WHERE txn_uuid=? AND entry_type='redeem'",
        (txn_uuid,),
    ).fetchone()
    if existing:
        raise ValueError("This transaction has already redeemed loyalty points.")
    conn.execute("""
        INSERT INTO loyalty_ledger
            (customer_id, invoice_id, txn_uuid, entry_type, points, expires_at, reason, created_at)
        VALUES (?, ?, ?, 'redeem', ?, NULL, 'Checkout redemption', ?)
    """, (customer_id, invoice_id, txn_uuid, -points,
          datetime.now().isoformat(timespec="seconds")))
    return value


def reverse_by_invoice(conn: sqlite3.Connection, invoice_id: int, reason: str) -> None:
    rows = conn.execute("""
        SELECT id, customer_id, points, txn_uuid
        FROM loyalty_ledger
        WHERE invoice_id=? AND entry_type IN ('earn','redeem')
    """, (invoice_id,)).fetchall()
    for row in rows:
        already_reversed = conn.execute(
            "SELECT id FROM loyalty_ledger WHERE reversed_by_id=?",
            (row["id"],),
        ).fetchone()
        if already_reversed:
            continue
        cur = conn.execute("""
            INSERT INTO loyalty_ledger
                (customer_id, invoice_id, txn_uuid, entry_type, points, expires_at, reason, created_at, reversed_by_id)
            VALUES (?, ?, ?, 'reverse', ?, NULL, ?, ?, ?)
        """, (row["customer_id"], invoice_id, row["txn_uuid"], -row["points"], reason,
              datetime.now().isoformat(timespec="seconds"), row["id"]))
        conn.execute("UPDATE loyalty_ledger SET reversed_by_id=? WHERE id=?", (cur.lastrowid, row["id"]))


def issue_voucher(
    conn: sqlite3.Connection,
    *, customer_id: int | None,
    amount: float,
    reason: str,
    invoice_id: int | None = None,
    expires_at: str | None = None,
) -> sqlite3.Row:
    amount = money(amount)
    if amount <= 0:
        raise ValueError("Voucher amount must be positive.")
    code = secrets.token_hex(6).upper()
    now = datetime.now().isoformat(timespec="seconds")
    cur = conn.execute("""
        INSERT INTO vouchers
            (customer_id, code, original_amount, balance, issued_reason, invoice_id, expires_at, active, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
    """, (customer_id, code, amount, amount, reason, invoice_id, expires_at, now))
    voucher_id = cur.lastrowid
    conn.execute("""
        INSERT INTO voucher_transactions
            (voucher_id, invoice_id, txn_uuid, amount, entry_type, reason, created_at)
        VALUES (?, ?, NULL, ?, 'issue', ?, ?)
    """, (voucher_id, invoice_id, amount, reason, now))
    conn.commit()
    return conn.execute("SELECT * FROM vouchers WHERE id=?", (voucher_id,)).fetchone()


def use_voucher(
    conn: sqlite3.Connection,
    *, code: str,
    invoice_id: int,
    txn_uuid: str,
    amount: float,
) -> float:
    amount = money(amount)
    if amount <= 0:
        raise ValueError("Voucher amount must be positive.")
    voucher = conn.execute("SELECT * FROM vouchers WHERE code=?", (code.strip().upper(),)).fetchone()
    if voucher is None:
        raise ValueError("Voucher not found.")
    if not voucher["active"]:
        raise ValueError("Voucher is inactive.")
    if voucher["expires_at"] and voucher["expires_at"] <= datetime.now().isoformat(timespec="seconds"):
        raise ValueError("Voucher has expired.")
    if amount > money(voucher["balance"]):
        raise ValueError("Voucher balance is insufficient.")
    existing = conn.execute(
        "SELECT id FROM voucher_transactions WHERE txn_uuid=? AND entry_type='use'",
        (txn_uuid,),
    ).fetchone()
    if existing:
        raise ValueError("This transaction has already used the voucher.")
    new_balance = money(voucher["balance"] - amount)
    conn.execute("UPDATE vouchers SET balance=?, active=? WHERE id=?",
                 (new_balance, 1 if new_balance > 0 else 0, voucher["id"]))
    conn.execute("""
        INSERT INTO voucher_transactions
            (voucher_id, invoice_id, txn_uuid, amount, entry_type, reason, created_at)
        VALUES (?, ?, ?, ?, 'use', 'Checkout redemption', ?)
    """, (voucher["id"], invoice_id, txn_uuid, amount,
          datetime.now().isoformat(timespec="seconds")))
    conn.commit()
    return amount


def void_voucher(conn: sqlite3.Connection, voucher_id: int, reason: str) -> None:
    if not reason.strip():
        raise ValueError("A void reason is required.")
    voucher = conn.execute("SELECT * FROM vouchers WHERE id=?", (voucher_id,)).fetchone()
    if voucher is None:
        raise ValueError("Voucher not found.")
    if not voucher["active"]:
        raise ValueError("Voucher is already inactive.")
    conn.execute(
        "UPDATE vouchers SET active=0, voided_at=?, void_reason=? WHERE id=?",
        (datetime.now().isoformat(timespec="seconds"), reason.strip(), voucher_id),
    )
    conn.commit()
