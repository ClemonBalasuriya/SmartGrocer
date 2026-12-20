"""
SmartGrocer - cash drawer / day open-close.

A single-till shop's daily ritual: start the day by counting an opening
cash float, sell through the day, then close by counting the actual cash in
the drawer and comparing it to what the system expects - matching the
sample POS system's Cash Drawer control and giving the owner a concrete
over/short figure every single day rather than only at month-end.

Expected cash = opening float
              + cash portion of every sale during the session (invoice_payments)
              + cash credit-settlements collected during the session
              - cash refunds paid out during the session
(card/cheque/credit money never touches the physical drawer, so those are
excluded; a return against a credit/mixed sale is assumed to have been
absorbed as a credit-note reduction rather than paid out in cash - see
pos.return_items, which does exactly that.)
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

from . import expenses as expenses_module


def get_open_session(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM cash_sessions WHERE closed_at IS NULL ORDER BY id DESC LIMIT 1"
    ).fetchone()


def open_session(
    conn: sqlite3.Connection, staff_id: int, opening_float: float, note: str = ""
) -> int:
    if get_open_session(conn) is not None:
        raise ValueError("A cash drawer session is already open - close it before opening a new one.")
    cur = conn.execute(
        "INSERT INTO cash_sessions (staff_id, opened_at, opening_float, note) VALUES (?,?,?,?)",
        (staff_id, datetime.now().isoformat(timespec="seconds"), opening_float, note),
    )
    conn.commit()
    return cur.lastrowid


def _cash_refunds_since(conn, since: str, until: str | None) -> float:
    """Cash paid out for returns. 3.0 credit notes record exactly how much
    left the drawer (cash_refund); older returns fall back to the 2.0 rule
    (a return on a credit/mixed sale went onto the customer's account)."""
    until = until or "9999"
    new = conn.execute(
        "SELECT COALESCE((SUM(cash_refund_cents)/100.0),0) FROM credit_notes WHERE cash_refund IS NOT NULL "
        "AND issued_at >= ? AND issued_at < ?", (since, until)).fetchone()[0]
    old = conn.execute(
        """SELECT COALESCE((SUM(r.refund_amount_cents)/100.0),0) FROM returns r
           JOIN invoices i ON i.id = r.invoice_id
           LEFT JOIN credit_notes cn ON cn.id = r.credit_note_id
           WHERE r.returned_at >= ? AND r.returned_at < ? AND cn.cash_refund IS NULL
             AND (i.customer_id IS NULL OR i.payment_type NOT IN ('credit','mixed'))""",
        (since, until)).fetchone()[0]
    return round((new or 0) + (old or 0), 2)


def _cash_moves(conn, session_id: int, until: str | None = None) -> tuple[float, float]:
    try:
        rows = conn.execute(
            "SELECT kind, COALESCE((SUM(amount_cents)/100.0),0) FROM cash_movements WHERE session_id=? AND created_at < ? "
            "GROUP BY kind", (session_id, until or "9999")).fetchall()
    except sqlite3.OperationalError:
        return 0.0, 0.0
    d = {k: v for k, v in rows}
    return round(d.get("in", 0.0), 2), round(d.get("out", 0.0), 2)


def expected_cash(conn: sqlite3.Connection, session: sqlite3.Row, until: str | None = None) -> float:
    since = session["opened_at"]
    end = until or "9999"
    cash_sales = conn.execute(
        """SELECT COALESCE((SUM(ip.amount_cents)/100.0),0) v FROM invoice_payments ip
           JOIN invoices i ON i.id = ip.invoice_id
           WHERE ip.method='cash' AND i.voided=0 AND i.datetime >= ? AND i.datetime < ?""",
        (since, end),
    ).fetchone()["v"]
    cash_settlements = conn.execute(
        "SELECT COALESCE((SUM(amount_cents)/100.0),0) v FROM credit_settlements WHERE method='cash' AND settled_at >= ? "
        "AND settled_at < ?", (since, end),
    ).fetchone()["v"]
    cash_refunds = _cash_refunds_since(conn, since, until)
    # Cash paid out of the drawer for shop expenses (expenses.py, paid_from='cash_drawer').
    try:
        drawer_expenses = expenses_module.drawer_cash_out_since(conn, since)
    except Exception:  # a database from before expenses existed
        drawer_expenses = 0.0
    cash_in, cash_out = _cash_moves(conn, session["id"], until)
    return round(session["opening_float"] + cash_sales + cash_settlements - cash_refunds - drawer_expenses
                 + cash_in - cash_out, 2)


# ---------------------------------------------------------------------------
# Cash in / cash out (3.0)
# ---------------------------------------------------------------------------

class ApprovalNeeded(ValueError):
    """The amount is over the shop's limit and needs a manager's PIN."""


def add_cash_movement(conn, *, kind: str, amount: float, reason: str, staff_id: int,
                      approved_by: int | None = None) -> int:
    """Put cash into the drawer (float top-up) or take it out (petty cash,
    bank drop). Needs an open day. Cash out above the shop's limit
    (shop_settings.cash_out_approval_over, 0 = no limit) needs approval."""
    import uuid as _uuid
    session = get_open_session(conn)
    if session is None:
        raise ValueError("Open the day (cash drawer) first.")
    if kind not in ("in", "out"):
        raise ValueError("kind must be 'in' or 'out'")
    amount = round(float(amount), 2)
    if amount <= 0:
        raise ValueError("Enter an amount above zero.")
    if not (reason or "").strip():
        raise ValueError("Give a reason (e.g. 'float top-up', 'bank deposit', 'bought milk').")
    if kind == "out":
        try:
            limit = conn.execute("SELECT cash_out_approval_over FROM shop_settings WHERE id=1").fetchone()[0] or 0
        except Exception:
            limit = 0
        if limit and amount > limit and approved_by is None:
            raise ApprovalNeeded(f"Cash out over LKR {limit:,.2f} needs a manager's approval.")
        if amount > expected_cash(conn, session) + 0.001:
            raise ValueError("There isn't that much cash in the drawer.")
    cur = conn.execute(
        """INSERT INTO cash_movements (uuid, session_id, kind, amount, reason, staff_id, approved_by, created_at)
           VALUES (?,?,?,?,?,?,?,?)""",
        (_uuid.uuid4().hex, session["id"], kind, amount, reason.strip(), staff_id, approved_by,
         datetime.now().isoformat(timespec="seconds")),
    )
    conn.commit()
    return cur.lastrowid


def list_cash_movements(conn, session_id: int) -> list:
    return conn.execute(
        """SELECT m.*, s.name AS staff_name FROM cash_movements m LEFT JOIN staff s ON s.id = m.staff_id
           WHERE m.session_id=? ORDER BY m.id""", (session_id,)).fetchall()


# ---------------------------------------------------------------------------
# Cashier shifts / hand-over (3.0)
# ---------------------------------------------------------------------------

def current_shift(conn, session_id: int | None = None):
    session_id = session_id or (get_open_session(conn) or {"id": None})["id"]
    if session_id is None:
        return None
    return conn.execute(
        """SELECT sh.*, s.name AS staff_name FROM cashier_shifts sh LEFT JOIN staff s ON s.id = sh.staff_id
           WHERE sh.session_id=? AND sh.ended_at IS NULL ORDER BY sh.id DESC LIMIT 1""", (session_id,)).fetchone()


def start_shift(conn, staff_id: int, terminal: str | None = None) -> int:
    session = get_open_session(conn)
    if session is None:
        raise ValueError("Open the day (cash drawer) first.")
    if current_shift(conn, session["id"]) is not None:
        raise ValueError("A shift is already running - hand it over first.")
    cur = conn.execute(
        "INSERT INTO cashier_shifts (session_id, staff_id, terminal, started_at) VALUES (?,?,?,?)",
        (session["id"], staff_id, terminal, datetime.now().isoformat(timespec="seconds")))
    conn.commit()
    return cur.lastrowid


def hand_over(conn, *, counted_cash: float, next_staff_id: int | None, note: str = "",
              terminal: str | None = None) -> dict:
    """End the running shift: the outgoing cashier counts the drawer, the
    difference against what the system expects is recorded against them,
    and (optionally) the next cashier's shift starts at once."""
    session = get_open_session(conn)
    if session is None:
        raise ValueError("Open the day (cash drawer) first.")
    shift = current_shift(conn, session["id"])
    if shift is None:
        raise ValueError("No shift is running.")
    now = datetime.now().isoformat(timespec="seconds")
    expected = expected_cash(conn, session)
    variance = round(float(counted_cash) - expected, 2)
    conn.execute("UPDATE cashier_shifts SET ended_at=?, expected_cash=?, counted_cash=?, variance=?, note=? WHERE id=?",
                 (now, expected, round(float(counted_cash), 2), variance, note or None, shift["id"]))
    next_id = None
    if next_staff_id is not None:
        cur = conn.execute(
            "INSERT INTO cashier_shifts (session_id, staff_id, terminal, started_at) VALUES (?,?,?,?)",
            (session["id"], next_staff_id, terminal or shift["terminal"], now))
        next_id = cur.lastrowid
    conn.commit()
    return {"shift_id": shift["id"], "expected_cash": expected, "counted_cash": round(float(counted_cash), 2),
            "variance": variance, "next_shift_id": next_id}


def shift_history(conn, session_id: int) -> list:
    return conn.execute(
        """SELECT sh.*, s.name AS staff_name FROM cashier_shifts sh LEFT JOIN staff s ON s.id = sh.staff_id
           WHERE sh.session_id=? ORDER BY sh.id""", (session_id,)).fetchall()


# ---------------------------------------------------------------------------
# X report (any time, nothing closes) and Z report (end of day) - 3.0
# ---------------------------------------------------------------------------

def session_report(conn, session_id: int | None = None) -> dict:
    """Figures for one drawer session. For the open session this is the X
    report; for a closed one it is the Z report (with counted cash)."""
    session = (conn.execute("SELECT * FROM cash_sessions WHERE id=?", (session_id,)).fetchone()
               if session_id else get_open_session(conn))
    if session is None:
        raise ValueError("No cash drawer session.")
    since = session["opened_at"]
    until = session["closed_at"] or "9999"
    inv = conn.execute(
        """SELECT COUNT(*) n, COALESCE((SUM(subtotal_cents)/100.0),0) gross, COALESCE((SUM(discount_cents)/100.0),0) disc,
                  COALESCE((SUM(net_total_cents)/100.0),0) net FROM invoices WHERE voided=0 AND datetime >= ? AND datetime <= ?""",
        (since, until)).fetchone()
    voids = conn.execute(
        "SELECT COUNT(*) n, COALESCE((SUM(net_total_cents)/100.0),0) v FROM invoices WHERE voided=1 AND datetime >= ? "
        "AND datetime <= ?", (since, until)).fetchone()
    tenders = conn.execute(
        """SELECT ip.method, COALESCE((SUM(ip.amount_cents)/100.0),0) v FROM invoice_payments ip JOIN invoices i ON i.id = ip.invoice_id
           WHERE i.voided=0 AND i.datetime >= ? AND i.datetime <= ? GROUP BY ip.method ORDER BY v DESC""",
        (since, until)).fetchall()
    returns = conn.execute(
        "SELECT COUNT(*) n, COALESCE((SUM(amount_cents)/100.0),0) v FROM credit_notes WHERE issued_at >= ? AND issued_at <= ?",
        (since, until)).fetchone()
    by_cashier = conn.execute(
        """SELECT COALESCE(s.name,'-') name, COUNT(*) n, COALESCE((SUM(i.net_total_cents)/100.0),0) v FROM invoices i
           LEFT JOIN staff s ON s.id = i.staff_id WHERE i.voided=0 AND i.datetime >= ? AND i.datetime <= ?
           GROUP BY i.staff_id ORDER BY v DESC""", (since, until)).fetchall()
    cash_in, cash_out = _cash_moves(conn, session["id"], None if not session["closed_at"] else until)
    expected = session["expected_cash"] if session["closed_at"] else expected_cash(conn, session)
    return {
        "kind": "Z" if session["closed_at"] else "X",
        "session_id": session["id"], "opened_at": since, "closed_at": session["closed_at"],
        "opening_float": session["opening_float"],
        "sales_count": inv["n"], "gross": round(inv["gross"], 2), "discounts": round(inv["disc"], 2),
        "net": round(inv["net"], 2),
        "tenders": [(r["method"], round(r["v"], 2)) for r in tenders],
        "voids_count": voids["n"], "voids_value": round(voids["v"], 2),
        "returns_count": returns["n"], "returns_value": round(returns["v"], 2),
        "cash_in": cash_in, "cash_out": cash_out,
        "by_cashier": [(r["name"], r["n"], round(r["v"], 2)) for r in by_cashier],
        "expected_cash": expected,
        "counted_cash": session["counted_cash"], "variance": session["variance"],
        "printed_at": datetime.now().isoformat(timespec="seconds"),
    }


def report_text(rep: dict, width: int = 40) -> str:
    """Receipt-printer text for an X or Z report."""
    from .pos import PAYMENT_LABELS
    w = width
    line = lambda a, b: f"{a:<{w - 14}}{b:>14}"  # noqa: E731
    out = [f"{rep['kind']} REPORT".center(w), ("END OF DAY" if rep["kind"] == "Z" else "MID-DAY - DRAWER STAYS OPEN").center(w),
           "=" * w, f"Opened : {rep['opened_at']}"]
    if rep["closed_at"]:
        out.append(f"Closed : {rep['closed_at']}")
    out += [f"Printed: {rep['printed_at']}", "-" * w,
            line("Sales", f"{rep['sales_count']}"), line("Gross", f"{rep['gross']:,.2f}"),
            line("Discounts", f"{-rep['discounts']:,.2f}"), line("NET SALES", f"{rep['net']:,.2f}"), "-" * w]
    for method, v in rep["tenders"]:
        out.append(line(PAYMENT_LABELS.get(method, method), f"{v:,.2f}"))
    out += ["-" * w, line(f"Returns ({rep['returns_count']})", f"{-rep['returns_value']:,.2f}"),
            line(f"Voids ({rep['voids_count']})", f"{rep['voids_value']:,.2f}"),
            line("Cash in", f"{rep['cash_in']:,.2f}"), line("Cash out", f"{-rep['cash_out']:,.2f}"),
            line("Opening float", f"{rep['opening_float']:,.2f}"), line("EXPECTED CASH", f"{rep['expected_cash']:,.2f}")]
    if rep["counted_cash"] is not None:
        out += [line("Counted cash", f"{rep['counted_cash']:,.2f}"), line("Over / short", f"{rep['variance']:,.2f}")]
    if rep["by_cashier"]:
        out += ["-" * w, "By cashier"]
        out += [line(f"  {n[:18]} ({c})", f"{v:,.2f}") for n, c, v in rep["by_cashier"]]
    out.append("=" * w)
    return "\n".join(out)


def close_session(conn: sqlite3.Connection, session_id: int, counted_cash: float, note: str = "") -> dict:
    session = conn.execute("SELECT * FROM cash_sessions WHERE id=?", (session_id,)).fetchone()
    if session is None or session["closed_at"] is not None:
        raise ValueError("No such open cash drawer session.")
    expected = expected_cash(conn, session)
    variance = round(counted_cash - expected, 2)
    conn.execute(
        """UPDATE cash_sessions SET closed_at=?, counted_cash=?, expected_cash=?, variance=?, note=?
           WHERE id=?""",
        (datetime.now().isoformat(timespec="seconds"), counted_cash, expected, variance, note, session_id),
    )
    try:  # the last shift of the day ends with the day
        conn.execute("UPDATE cashier_shifts SET ended_at=?, expected_cash=?, counted_cash=?, variance=? "
                     "WHERE session_id=? AND ended_at IS NULL",
                     (datetime.now().isoformat(timespec="seconds"), expected, round(counted_cash, 2), variance,
                      session_id))
    except sqlite3.OperationalError:
        pass
    conn.commit()
    return {"expected_cash": expected, "counted_cash": round(counted_cash, 2), "variance": variance}


def session_history(conn: sqlite3.Connection, limit: int = 30) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT cs.*, s.name AS staff_name FROM cash_sessions cs LEFT JOIN staff s ON s.id = cs.staff_id
           ORDER BY cs.id DESC LIMIT ?""",
        (limit,),
    ).fetchall()
