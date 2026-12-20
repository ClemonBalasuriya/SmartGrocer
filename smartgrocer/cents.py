"""Integer cents for every money column (3.6, stage 1 of 2) - core layer.

Each money column (invoices.net_total, invoice_items.line_total,
products.cash_price, vouchers.balance, ...) gets a twin INTEGER column
holding the same amount in cents: net_total -> net_total_cents. Database
triggers keep the twin exact on every insert and update, whichever code
writes the row (the till, the offline queue replay, imports, the dashboard).

Totals are added up from the integer columns, so SUM() over thousands of
bills is exact to the cent - no floating-point drift is possible there.

Stage 2 (a later release, after weeks of real use with audit() always
clean): the decimal columns are dropped and the code reads and writes cents
directly. Keeping both for now means no existing screen, report or research
module (Pack & Save thesis code included) has to change at once, and the
upgrade can be undone by simply ignoring the extra columns.

Not money: tax rates, discount percentages, quantities (stock_take_lines.variance
is a quantity) and price_history (a log whose field can differ) are left alone.
"""

from __future__ import annotations

import re
import sqlite3
from decimal import ROUND_HALF_UP, Decimal

MONEY_COLUMNS: dict[str, tuple[str, ...]] = {
    "cash_movements": ("amount",),
    "cash_sessions": ("opening_float", "counted_cash", "expected_cash", "variance"),
    "cashier_shifts": ("expected_cash", "counted_cash", "variance"),
    "consignment_settlements": ("amount",),
    "credit_notes": ("amount", "cash_refund"),
    "credit_settlements": ("amount",),
    "customer_prices": ("price",),
    "customers": ("credit_limit", "credit_balance"),
    "debit_notes": ("amount", "tax_amount"),
    "expenses": ("amount",),
    "invoice_items": ("unit_price", "discount", "line_total", "tax_amount", "list_price"),
    "invoice_payments": ("amount",),
    "invoices": ("subtotal", "discount", "net_total", "cash_paid", "balance", "tax_total", "bill_discount"),
    "loyalty_tiers": ("min_spend_12m",),
    "payment_settlements": ("amount_received", "fees"),
    "products": ("cost_price", "cash_price", "credit_price", "wholesale_price", "min_price"),
    "promotion_usage": ("discount",),
    "purchase_items": ("cost_price", "line_total"),
    "purchase_order_items": ("unit_cost",),
    "purchases": ("total", "supplier_invoice_amount"),
    "returns": ("refund_amount",),
    "stock_adjustment_requests": ("value",),
    "stock_batches": ("cost_price", "marked_price"),
    "stock_take_lines": ("unit_cost", "value_variance"),
    "supplier_payments": ("amount",),
    "supplier_returns": ("credit_amount",),
    "suppliers": ("payable_balance",),
    "voucher_adjustments": ("amount_change",),
    "voucher_transactions": ("amount",),
    "vouchers": ("original_amount", "balance"),
    "waste_events": ("value_lost",),
}

SUFFIX = "_cents"


def to_cents(value) -> int | None:
    """Rupees -> integer cents, half-up (the same rule as money.money)."""
    if value is None:
        return None
    return int((Decimal(str(value)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def from_cents(cents) -> float | None:
    if cents is None:
        return None
    return float(Decimal(int(cents)) / 100)


def _sql_cents(expr: str) -> str:
    # ROUND() in SQLite rounds half away from zero, matching half-up for amounts
    return f"CASE WHEN {expr} IS NULL THEN NULL ELSE CAST(ROUND({expr} * 100) AS INTEGER) END"


def _columns(conn, table) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def apply(conn: sqlite3.Connection) -> None:
    """Add the cents columns, fill them, and install the triggers (safe to re-run)."""
    for table, cols in MONEY_COLUMNS.items():
        have = _columns(conn, table)
        if not have:
            continue
        cols = tuple(c for c in cols if c in have)
        if not cols:
            continue
        added = False
        for c in cols:
            if c + SUFFIX not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {c}{SUFFIX} INTEGER")
                added = True
        if added:
            conn.execute(f"UPDATE {table} SET " + ", ".join(f"{c}{SUFFIX} = {_sql_cents(c)}" for c in cols))
        sets = ", ".join(f"{c}{SUFFIX} = {_sql_cents('NEW.' + c)}" for c in cols)
        conn.execute(f"DROP TRIGGER IF EXISTS trg_cents_ins_{table}")
        conn.execute(f"DROP TRIGGER IF EXISTS trg_cents_upd_{table}")
        conn.execute(f"""CREATE TRIGGER trg_cents_ins_{table} AFTER INSERT ON {table}
                         BEGIN UPDATE {table} SET {sets} WHERE rowid = NEW.rowid; END""")
        conn.execute(f"""CREATE TRIGGER trg_cents_upd_{table} AFTER UPDATE OF {', '.join(cols)} ON {table}
                         BEGIN UPDATE {table} SET {sets} WHERE rowid = NEW.rowid; END""")


def audit(conn: sqlite3.Connection, limit: int = 50) -> dict:
    """Every decimal amount must equal its cents twin, and no stored amount may
    have fractions of a cent. Returns {"ok", "checked", "mismatches", "sub_cent"}."""
    mismatches, sub_cent, checked = [], [], 0
    for table, cols in MONEY_COLUMNS.items():
        have = _columns(conn, table)
        for c in cols:
            if c not in have or c + SUFFIX not in have:
                continue
            checked += conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {c} IS NOT NULL").fetchone()[0]
            for r in conn.execute(
                    f"""SELECT rowid, {c}, {c}{SUFFIX} FROM {table}
                        WHERE ({c} IS NULL) <> ({c}{SUFFIX} IS NULL)
                           OR ABS({c} * 100 - {c}{SUFFIX}) > 0.5 LIMIT ?""", (limit,)):
                mismatches.append({"table": table, "column": c, "rowid": r[0], "value": r[1], "cents": r[2]})
            for r in conn.execute(
                    f"SELECT rowid, {c} FROM {table} WHERE {c} IS NOT NULL AND ABS({c} * 100 - ROUND({c} * 100)) > 0.000001 "
                    "LIMIT ?", (limit,)):
                sub_cent.append({"table": table, "column": c, "rowid": r[0], "value": r[1]})
    return {"ok": not mismatches, "checked": checked, "mismatches": mismatches, "sub_cent": sub_cent}


_SUM = re.compile(r"\bSUM\(\s*((?:\w+\.)?)(\w+)\s*\)", re.I)


def exact_sums(sql: str, money_names: set[str] | None = None) -> str:
    """Rewrite SUM(col) / SUM(t.col) of money columns to an exact integer sum:
    SUM(t.col_cents)/100.0. Used by the reports and checks that add money up."""
    names = money_names or {c for cols in MONEY_COLUMNS.values() for c in cols}

    def sub(mt):
        prefix, col = mt.group(1), mt.group(2)
        if col in names:
            return f"(SUM({prefix}{col}{SUFFIX})/100.0)"
        return mt.group(0)
    return _SUM.sub(sub, sql)
