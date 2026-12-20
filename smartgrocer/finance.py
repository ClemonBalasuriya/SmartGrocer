"""Bookkeeping checks (3.4) - core layer.

- Ageing: what customers owe (credit sales) and what the shop owes
  suppliers, split by how old it is (0-30, 31-60, 61-90, over 90 days).
- Supplier invoice check: the total on the supplier's invoice against the
  goods actually received (GRN).
- Payment settlements: money the bank / card company / LankaQR provider
  actually paid in, against what the tills took by that method.
- Period closing: once a month (or day) is closed, sales, voids and
  expenses dated in it are refused, so reported figures can't change.
- Cash alerts: drawer counts that differ from the expected cash by more
  than a set amount.
- SSCL estimate: Social Security Contribution Levy on liable turnover.
  Rate, retail share and threshold are settings (law changes) - an
  estimate for the accountant, not a tax return.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from . import money as m

BUCKETS = ((0, 30, "0-30 days"), (31, 60, "31-60 days"), (61, 90, "61-90 days"), (91, 10**6, "over 90 days"))


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _setting(conn, key, default):
    try:
        r = conn.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
        return r[0] if r and r[0] not in (None, "") else default
    except Exception:
        return default


def _set(conn, key, value):
    conn.execute("INSERT INTO app_settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, str(value)))


def _bucket(days: int) -> str:
    for lo, hi, label in BUCKETS:
        if lo <= days <= hi:
            return label
    return BUCKETS[-1][2]


# ---------------------------------------------------------------------------
# Ageing
# ---------------------------------------------------------------------------

def customer_ageing(conn, as_of: str | None = None) -> list[dict]:
    """What each credit customer owes, oldest unpaid bills first (payments
    are applied to the oldest bills)."""
    today = date.fromisoformat((as_of or date.today().isoformat())[:10])
    out = []
    for c in conn.execute("SELECT id, name, phone, credit_balance, credit_limit FROM customers WHERE credit_balance > 0.004"):
        bills = conn.execute(
            "SELECT datetime, net_total FROM invoices WHERE customer_id=? AND payment_type='credit' AND voided=0 "
            "ORDER BY datetime DESC", (c["id"],)).fetchall()
        left = float(c["credit_balance"])
        row = {"customer_id": c["id"], "customer": c["name"], "phone": c["phone"], "owed": m.money(left),
               "credit_limit": c["credit_limit"], **{b[2]: 0.0 for b in BUCKETS}, "oldest_unpaid": None}
        for b in bills:   # newest first: the balance is made of the most recent bills
            if left <= 0.004:
                break
            take = min(left, float(b["net_total"]))
            days = (today - date.fromisoformat(b["datetime"][:10])).days
            row[_bucket(days)] = m.money(row[_bucket(days)] + take)
            row["oldest_unpaid"] = b["datetime"][:10]
            left -= take
        if left > 0.004:   # opening balances with no bill behind them
            row[BUCKETS[-1][2]] = m.money(row[BUCKETS[-1][2]] + left)
        row["overdue"] = m.money(row["owed"] - row[BUCKETS[0][2]])
        out.append(row)
    out.sort(key=lambda r: -r["overdue"])
    return out


def supplier_ageing(conn, as_of: str | None = None) -> list[dict]:
    """What the shop owes each supplier: unpaid credit deliveries by age,
    plus consignment stock sold and not yet settled."""
    today = date.fromisoformat((as_of or date.today().isoformat())[:10])
    out = {}
    for sup in conn.execute("SELECT id, name, payable_balance FROM suppliers WHERE payable_balance > 0.004"):
        left = float(sup["payable_balance"])
        row = out.setdefault(sup["id"], {"supplier_id": sup["id"], "supplier": sup["name"], "owed": m.money(left),
                                         **{b[2]: 0.0 for b in BUCKETS}, "consignment_owed": 0.0})
        for b in conn.execute("SELECT received_date, qty_received*cost_price v FROM stock_batches "
                              "WHERE supplier_id=? AND payment_status='credit' ORDER BY received_date DESC", (sup["id"],)):
            if left <= 0.004:
                break
            take = min(left, float(b["v"]))
            days = (today - date.fromisoformat(b["received_date"][:10])).days
            row[_bucket(days)] = m.money(row[_bucket(days)] + take)
            left -= take
        if left > 0.004:
            row[BUCKETS[-1][2]] = m.money(row[BUCKETS[-1][2]] + left)
    try:
        from . import stock_ext
        for c in stock_ext.consignment_balance(conn):
            if c["owed"] > 0.004:
                row = out.setdefault(c["supplier_id"], {"supplier_id": c["supplier_id"], "supplier": c["supplier"],
                                                        "owed": 0.0, **{b[2]: 0.0 for b in BUCKETS},
                                                        "consignment_owed": 0.0})
                row["consignment_owed"] = c["owed"]
                row["owed"] = m.money(row["owed"] + c["owed"])
    except Exception:
        pass
    return sorted(out.values(), key=lambda r: -r["owed"])


# ---------------------------------------------------------------------------
# Supplier invoice check
# ---------------------------------------------------------------------------

def supplier_invoice_check(conn, since: str | None = None, until: str | None = None, tolerance: float = 1.0) -> list[dict]:
    """Deliveries where the supplier's invoice total was entered: difference
    against the goods received (positive = invoice asks for more)."""
    sql = """SELECT p.id, p.grn_no, p.received_at, p.supplier_invoice_no, p.supplier_invoice_amount, p.total,
                    s.name supplier FROM purchases p JOIN suppliers s ON s.id=p.supplier_id
             WHERE p.supplier_invoice_amount IS NOT NULL"""
    params: list = []
    if since:
        sql += " AND p.received_at >= ?"
        params.append(since)
    if until:
        sql += " AND p.received_at < ?"
        params.append(until)
    out = []
    for r in conn.execute(sql + " ORDER BY p.received_at DESC", params):
        diff = m.money(float(r["supplier_invoice_amount"]) - float(r["total"]))
        out.append({**dict(r), "difference": diff,
                    "status": "matches" if abs(diff) <= tolerance else
                              ("invoice higher - check before paying" if diff > 0 else "invoice lower - check what is missing")})
    return out


def set_supplier_invoice_amount(conn, purchase_id: int, amount: float) -> None:
    conn.execute("UPDATE purchases SET supplier_invoice_amount=? WHERE id=?", (m.money(amount), purchase_id))
    conn.commit()


# ---------------------------------------------------------------------------
# Payment settlements (card / bank / LankaQR)
# ---------------------------------------------------------------------------

def till_takings(conn, method: str, start: str, end: str) -> float:
    """What the tills recorded for a payment method between two dates (inclusive)."""
    r = conn.execute(
        """SELECT COALESCE((SUM(ip.amount_cents)/100.0),0) FROM invoice_payments ip JOIN invoices i ON i.id=ip.invoice_id
           WHERE ip.method=? AND i.voided=0 AND date(i.datetime) BETWEEN ? AND ?""", (method, start, end)).fetchone()
    return m.money(r[0] or 0)


def record_settlement(conn, *, method: str, period_from: str, period_to: str, amount_received: float,
                      fees: float = 0.0, reference: str = "", staff_id: int | None = None, note: str = "") -> int:
    if method in ("cash", "credit", "points", "voucher"):
        raise ValueError("Settlements are for card, bank transfer and LankaQR payments.")
    if period_to < period_from:
        raise ValueError("The end date is before the start date.")
    cur = conn.execute(
        """INSERT INTO payment_settlements (method, period_from, period_to, amount_received, fees, reference, at,
           staff_id, note) VALUES (?,?,?,?,?,?,?,?,?)""",
        (method, period_from, period_to, m.money(amount_received), m.money(fees or 0), reference or None, _now(),
         staff_id, note or None))
    conn.commit()
    return cur.lastrowid


def settlement_check(conn, tolerance: float = 1.0) -> list[dict]:
    out = []
    for s in conn.execute("SELECT * FROM payment_settlements ORDER BY period_from DESC"):
        takings = till_takings(conn, s["method"], s["period_from"], s["period_to"])
        diff = m.money(float(s["amount_received"]) + float(s["fees"] or 0) - takings)
        out.append({**dict(s), "till_takings": takings, "difference": diff,
                    "status": "matches" if abs(diff) <= tolerance else
                              ("less paid in than taken - follow up with the bank" if diff < 0 else "more paid in than taken")})
    return out


def unsettled_days(conn, method: str, since_days: int = 30) -> list[str]:
    """Days with takings by this method not covered by any settlement."""
    start = (date.today() - timedelta(days=since_days)).isoformat()
    days = [r[0] for r in conn.execute(
        """SELECT DISTINCT date(i.datetime) FROM invoice_payments ip JOIN invoices i ON i.id=ip.invoice_id
           WHERE ip.method=? AND i.voided=0 AND date(i.datetime) >= ? AND date(i.datetime) < date('now','localtime')
           ORDER BY 1""", (method, start))]
    cov = conn.execute("SELECT period_from, period_to FROM payment_settlements WHERE method=?", (method,)).fetchall()
    return [d for d in days if not any(c[0] <= d <= c[1] for c in cov)]


# ---------------------------------------------------------------------------
# Period closing
# ---------------------------------------------------------------------------

class PeriodClosed(ValueError):
    pass


def close_period(conn, period_from: str, period_to: str, *, staff_id: int | None = None, note: str = "") -> int:
    from . import permissions
    if staff_id is not None and not permissions.can(conn, staff_id, "finance.close"):
        raise PermissionError("Only the Owner can close accounting periods.")
    if period_to < period_from:
        raise ValueError("The end date is before the start date.")
    if period_to >= date.today().isoformat():
        raise ValueError("Only finished days can be closed (the period must end before today).")
    cur = conn.execute("INSERT INTO financial_periods (period_from, period_to, closed_at, closed_by, note) "
                       "VALUES (?,?,?,?,?)", (period_from, period_to, _now(), staff_id, note or None))
    conn.execute(
        """INSERT INTO audit_log (at, actor_staff_id, actor_name, actor_role, action, details)
           SELECT ?, s.id, s.name, s.role, 'finance.period_closed', ? FROM staff s WHERE s.id=?""",
        (_now(), f"{period_from} to {period_to}", staff_id))
    conn.commit()
    return cur.lastrowid


def reopen_period(conn, period_id: int, *, staff_id: int | None = None, reason: str) -> None:
    if not (reason or "").strip():
        raise ValueError("Give a reason for reopening a closed period.")
    r = conn.execute("SELECT * FROM financial_periods WHERE id=? AND reopened_at IS NULL", (period_id,)).fetchone()
    if r is None:
        raise ValueError("Period not found or already reopened.")
    conn.execute("UPDATE financial_periods SET reopened_at=?, reopened_by=?, reopen_reason=? WHERE id=?",
                 (_now(), staff_id, reason.strip(), period_id))
    conn.execute(
        """INSERT INTO audit_log (at, actor_staff_id, actor_name, actor_role, action, details)
           SELECT ?, s.id, s.name, s.role, 'finance.period_reopened', ? FROM staff s WHERE s.id=?""",
        (_now(), f"{r['period_from']} to {r['period_to']}: {reason.strip()}", staff_id))
    conn.commit()


def is_closed(conn, day: str) -> bool:
    try:
        return conn.execute("SELECT 1 FROM financial_periods WHERE reopened_at IS NULL AND ? BETWEEN period_from AND period_to",
                            (day[:10],)).fetchone() is not None
    except Exception:   # table missing on a very old copy
        return False


def assert_open(conn, day: str, what: str = "This") -> None:
    if is_closed(conn, day):
        raise PeriodClosed(f"{what} is dated {day[:10]}, which is in a closed period. Ask the Owner to reopen it.")


def list_periods(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM financial_periods ORDER BY period_from DESC")]


# ---------------------------------------------------------------------------
# Cash discrepancies
# ---------------------------------------------------------------------------

def cash_alert_threshold(conn) -> float:
    return float(_setting(conn, "cash_alert_threshold", 500))


def cash_discrepancies(conn, days: int = 30, threshold: float | None = None) -> list[dict]:
    """Closed drawer sessions and shift hand-overs whose count differed from
    the expected cash by more than the threshold (default LKR 500)."""
    th = cash_alert_threshold(conn) if threshold is None else threshold
    since = (date.today() - timedelta(days=days)).isoformat()
    out = []
    for r in conn.execute(
            """SELECT cs.id, cs.closed_at at, s.name staff, cs.expected_cash, cs.counted_cash, cs.variance
               FROM cash_sessions cs LEFT JOIN staff s ON s.id=cs.staff_id
               WHERE cs.closed_at IS NOT NULL AND cs.closed_at >= ? AND ABS(COALESCE(cs.variance,0)) > ?""", (since, th)):
        out.append({"kind": "drawer close", **dict(r)})
    try:
        cols = {c[1] for c in conn.execute("PRAGMA table_info(cashier_shifts)")}
        if {"variance", "ended_at"} <= cols:
            for r in conn.execute(
                    """SELECT sh.id, sh.ended_at at, s.name staff, sh.expected_cash, sh.counted_cash, sh.variance
                       FROM cashier_shifts sh LEFT JOIN staff s ON s.id=sh.staff_id
                       WHERE sh.ended_at >= ? AND ABS(COALESCE(sh.variance,0)) > ?""", (since, th)):
                out.append({"kind": "shift hand-over", **dict(r)})
    except Exception:
        pass
    out.sort(key=lambda r: r["at"] or "", reverse=True)
    # repeated shortages by the same person are the real warning sign
    counts: dict[str, int] = {}
    for r in out:
        if (r["variance"] or 0) < 0:
            counts[r["staff"]] = counts.get(r["staff"], 0) + 1
    for r in out:
        r["repeat_shortages"] = counts.get(r["staff"], 0)
    return out


# ---------------------------------------------------------------------------
# SSCL estimate
# ---------------------------------------------------------------------------

SSCL_DEFAULTS = {"sscl_enabled": "0", "sscl_rate": "2.5", "sscl_liable_share": "50",
                 "sscl_quarter_threshold": "9000000"}


def sscl_settings(conn) -> dict:
    return {k: _setting(conn, k, v) for k, v in SSCL_DEFAULTS.items()}


def save_sscl_settings(conn, **values) -> None:
    for k, v in values.items():
        if k not in SSCL_DEFAULTS:
            raise ValueError(f"Unknown SSCL setting {k}")
        _set(conn, k, v)
    conn.commit()


def sscl_estimate(conn, year: int, quarter: int) -> dict:
    """Quarter turnover (net of voids, before VAT where prices include VAT is
    not separated here) x liable share x rate. Shown for the accountant to
    confirm; rates, shares and thresholds change by law."""
    if quarter not in (1, 2, 3, 4):
        raise ValueError("Quarter must be 1 to 4.")
    start = date(year, 3 * quarter - 2, 1)
    end = date(year + (quarter == 4), (3 * quarter) % 12 + 1, 1)
    cfg = sscl_settings(conn)
    turnover = float(conn.execute(
        "SELECT COALESCE(SUM(net_total - COALESCE(tax_total,0)),0) FROM invoices WHERE voided=0 AND datetime >= ? AND datetime < ?",
        (start.isoformat(), end.isoformat())).fetchone()[0])
    returns = 0.0
    try:
        returns = float(conn.execute("SELECT COALESCE((SUM(refund_amount_cents)/100.0),0) FROM returns WHERE returned_at >= ? AND returned_at < ?",
                                     (start.isoformat(), end.isoformat())).fetchone()[0])
    except Exception:
        pass
    turnover = m.money(turnover - returns)
    liable = m.money(turnover * float(cfg["sscl_liable_share"]) / 100)
    levy = m.money(liable * float(cfg["sscl_rate"]) / 100)
    threshold = float(cfg["sscl_quarter_threshold"])
    return {"quarter": f"{year} Q{quarter}", "from": start.isoformat(), "to": (end - timedelta(days=1)).isoformat(),
            "turnover": turnover, "liable_share_pct": float(cfg["sscl_liable_share"]), "liable_turnover": liable,
            "rate_pct": float(cfg["sscl_rate"]), "estimated_levy": levy, "threshold": threshold,
            "over_threshold": turnover > threshold, "enabled": cfg["sscl_enabled"] == "1",
            "note": "Estimate only - confirm the rate, the liable share and any exempt items with your accountant / the IRD."}
