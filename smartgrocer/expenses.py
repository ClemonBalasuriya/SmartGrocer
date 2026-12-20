"""
SmartGrocer - shop expenses (Phase 8, Dec 2026).

Rent, electricity, wages, transport... anything the shop pays that isn't
stock. Needed for the net operating result (profit after expenses) and for
an honest cash-drawer count: an expense paid out of the till drawer lowers
the cash expected at day close.

Expenses are never edited or deleted - a mistake is cancelled with
void_expense (who, why) and entered again, so the record always shows what
happened.
"""

from __future__ import annotations

import sqlite3
import uuid
from datetime import date, datetime

from . import money as m

DEFAULT_CATEGORIES = (
    "Rent", "Electricity", "Water", "Salaries & wages", "Transport", "Repairs & maintenance",
    "Packaging & bags", "Telephone & internet", "Licences & taxes", "Bank charges", "Other",
)
PAID_FROM = ("cash_drawer", "bank", "owner")

SCHEMA = """
CREATE TABLE IF NOT EXISTS expense_categories (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    name    TEXT UNIQUE NOT NULL,
    active  INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS expenses (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    uuid          TEXT UNIQUE NOT NULL,
    expense_date  TEXT NOT NULL,             -- ISO date the expense belongs to
    category_id   INTEGER NOT NULL REFERENCES expense_categories(id),
    amount        REAL NOT NULL CHECK (amount > 0),
    description   TEXT,
    paid_from     TEXT NOT NULL DEFAULT 'cash_drawer',  -- cash_drawer | bank | owner
    staff_id      INTEGER REFERENCES staff(id),
    created_at    TEXT NOT NULL,
    voided        INTEGER NOT NULL DEFAULT 0,
    void_reason   TEXT,
    voided_by     INTEGER REFERENCES staff(id)
);
CREATE INDEX IF NOT EXISTS idx_expenses_date ON expenses(expense_date);
CREATE INDEX IF NOT EXISTS idx_expenses_created ON expenses(created_at);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    if conn.execute("SELECT COUNT(*) c FROM expense_categories").fetchone()["c"] == 0:
        conn.executemany("INSERT INTO expense_categories (name) VALUES (?)", [(c,) for c in DEFAULT_CATEGORIES])
    conn.commit()


def list_categories(conn) -> list:
    return conn.execute("SELECT * FROM expense_categories WHERE active=1 ORDER BY name").fetchall()


def add_category(conn, name: str) -> int:
    name = (name or "").strip()
    if not name:
        raise ValueError("Category name can't be blank.")
    cur = conn.execute("INSERT INTO expense_categories (name) VALUES (?)", (name,))
    conn.commit()
    return cur.lastrowid


def add_expense(conn, *, category: str, amount: float, description: str = "", paid_from: str = "cash_drawer",
                staff_id: int | None = None, expense_date: str | None = None) -> int:
    amount = m.money(amount)
    if amount <= 0:
        raise ValueError("Expense amount must be more than zero.")
    if paid_from not in PAID_FROM:
        raise ValueError(f"paid_from must be one of {', '.join(PAID_FROM)}")
    row = conn.execute("SELECT id FROM expense_categories WHERE name=?", (category,)).fetchone()
    if row is None:
        raise ValueError(f"Unknown expense category: {category}")
    expense_date = expense_date or date.today().isoformat()
    datetime.strptime(expense_date, "%Y-%m-%d")  # ValueError if malformed
    from . import finance
    finance.assert_open(conn, expense_date, "This expense")   # 3.4: closed periods can't change
    cur = conn.execute(
        """INSERT INTO expenses (uuid, expense_date, category_id, amount, description, paid_from, staff_id, created_at)
           VALUES (?,?,?,?,?,?,?,?)""",
        (uuid.uuid4().hex, expense_date, row["id"], amount, (description or "").strip() or None, paid_from,
         staff_id, datetime.now().isoformat(timespec="seconds")),
    )
    conn.commit()
    return cur.lastrowid


def void_expense(conn, expense_id: int, *, staff_id: int | None, reason: str) -> None:
    if not (reason or "").strip():
        raise ValueError("Give a reason for cancelling this expense.")
    row = conn.execute("SELECT expense_date FROM expenses WHERE id=?", (expense_id,)).fetchone()
    if row is not None:
        from . import finance
        finance.assert_open(conn, row["expense_date"], "This expense")   # 3.4
    cur = conn.execute(
        "UPDATE expenses SET voided=1, void_reason=?, voided_by=? WHERE id=? AND voided=0",
        (reason.strip(), staff_id, expense_id),
    )
    if cur.rowcount == 0:
        raise ValueError("That expense doesn't exist or was already cancelled.")
    conn.commit()


def list_expenses(conn, since: str, until: str, include_voided: bool = False) -> list:
    """Expenses with expense_date in [since, until) (ISO dates), newest first."""
    return conn.execute(
        f"""SELECT e.*, c.name AS category, s.name AS staff_name FROM expenses e
            JOIN expense_categories c ON c.id=e.category_id LEFT JOIN staff s ON s.id=e.staff_id
            WHERE e.expense_date >= ? AND e.expense_date < ? {'' if include_voided else 'AND e.voided=0'}
            ORDER BY e.expense_date DESC, e.id DESC""",
        (since, until),
    ).fetchall()


def total(conn, since: str, until: str) -> float:
    row = conn.execute(
        "SELECT COALESCE((SUM(amount_cents)/100.0),0) v FROM expenses WHERE voided=0 AND expense_date >= ? AND expense_date < ?",
        (since, until),
    ).fetchone()
    return m.money(row["v"])


def by_category(conn, since: str, until: str) -> list:
    return conn.execute(
        """SELECT c.name category, ROUND((SUM(e.amount_cents)/100.0),2) amount, COUNT(*) n FROM expenses e
           JOIN expense_categories c ON c.id=e.category_id
           WHERE e.voided=0 AND e.expense_date >= ? AND e.expense_date < ?
           GROUP BY c.name ORDER BY amount DESC""",
        (since, until),
    ).fetchall()


def drawer_cash_out_since(conn, since_iso_datetime: str) -> float:
    """Cash taken out of the till drawer for expenses since a moment (for cash_drawer.expected_cash)."""
    row = conn.execute(
        "SELECT COALESCE((SUM(amount_cents)/100.0),0) v FROM expenses WHERE voided=0 AND paid_from='cash_drawer' AND created_at >= ?",
        (since_iso_datetime,),
    ).fetchone()
    return m.money(row["v"])
