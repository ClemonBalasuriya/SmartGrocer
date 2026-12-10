"""
RAMIS submission queue. Every VAT sale, credit note and debit note gets one
row here; `process` sends them oldest first through a RamisAdapter.

Statuses: not_required (shop not VAT-registered or RAMIS off), pending,
submitted (accepted, with RAMIS's reference), failed (network - retried
later, with back-off), rejected (RAMIS refused it - needs a person; the
error is kept), review. Sending the same document twice is harmless: the
document's uuid travels with it.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

from .. import tax as tax_module
from .adapter import RamisAdapter

SCHEMA = """
CREATE TABLE IF NOT EXISTS ramis_submissions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_type      TEXT NOT NULL,          -- invoice | credit_note | debit_note
    doc_id        INTEGER NOT NULL,
    doc_uuid      TEXT NOT NULL UNIQUE,
    status        TEXT NOT NULL DEFAULT 'pending',
    attempts      INTEGER NOT NULL DEFAULT 0,
    next_try_at   TEXT,
    last_error    TEXT,
    reference     TEXT,
    queued_at     TEXT NOT NULL,
    submitted_at  TEXT,
    payload_json  TEXT
);
CREATE INDEX IF NOT EXISTS idx_ramis_status ON ramis_submissions(status, next_try_at);
"""

MAX_BACKOFF_MINUTES = 240


def ensure_schema(conn) -> None:
    conn.executescript(SCHEMA)


def enabled(conn) -> bool:
    st = tax_module.settings(conn)
    return bool(st.get("vat_registered")) and bool(st.get("ramis_enabled"))


def build_document(conn, invoice_id: int) -> dict:
    """A neutral description of a VAT invoice - NOT the IRD format. A real
    adapter maps these fields to the official payload."""
    inv = conn.execute("SELECT * FROM invoices WHERE id=?", (invoice_id,)).fetchone()
    st = tax_module.settings(conn)
    lines = conn.execute(
        """SELECT p.code, p.name_en, ii.qty, ii.unit_price, ii.discount, ii.line_total, ii.tax_rate, ii.tax_amount
           FROM invoice_items ii JOIN products p ON p.id=ii.product_id WHERE ii.invoice_id=?""", (invoice_id,)
    ).fetchall()
    return {
        "document_type": "invoice", "document_uuid": inv["uuid"], "number": inv["invoice_no"],
        "issued_at": inv["datetime"],
        "supplier": {"name": st.get("business_name"), "tin": st.get("business_tin"), "vat_no": st.get("vat_reg_no"),
                     "address": st.get("business_address")},
        "purchaser": {"name": inv["customer_name"], "tin": inv["customer_tin"]},
        "prices_include_vat": bool(inv["prices_include_vat"]),
        "lines": [dict(l) for l in lines],
        "totals": {"net_total": inv["net_total"], "tax_total": inv["tax_total"], "discount": inv["discount"]},
    }


def build_note_document(conn, doc_type: str, note_id: int) -> dict:
    """Credit note (customer return) or debit note (extra charge) on a VAT invoice."""
    st = tax_module.settings(conn)
    if doc_type == "credit_note":
        n = conn.execute("SELECT * FROM credit_notes WHERE id=?", (note_id,)).fetchone()
        amount, uuid_, number, issued = n["amount"], n["uuid"], n["note_no"], n["issued_at"]
        inv = conn.execute("SELECT * FROM invoices WHERE id=?", (n["invoice_id"],)).fetchone()
        tax = round(amount * (inv["tax_total"] / inv["net_total"]), 2) if inv["net_total"] else 0.0
    else:
        n = conn.execute("SELECT * FROM debit_notes WHERE id=?", (note_id,)).fetchone()
        amount, uuid_, number, issued, tax = n["amount"], n["note_no"], n["note_no"], n["issued_at"], n["tax_amount"]
        inv = conn.execute("SELECT * FROM invoices WHERE id=?", (n["invoice_id"],)).fetchone()
    return {
        "document_type": doc_type, "document_uuid": uuid_, "number": number, "issued_at": issued,
        "original_invoice": {"number": inv["invoice_no"], "uuid": inv["uuid"]},
        "supplier": {"name": st.get("business_name"), "tin": st.get("business_tin"), "vat_no": st.get("vat_reg_no")},
        "purchaser": {"name": inv["customer_name"], "tin": inv["customer_tin"]},
        "totals": {"amount": amount, "tax_total": tax}, "reason": n["reason"],
    }


def enqueue_new_documents(conn) -> int:
    """Queue every VAT invoice, credit note and debit note not queued yet. Returns how many were added."""
    if not enabled(conn):
        return 0
    found = [("invoice", r["id"], r["uuid"]) for r in conn.execute(
        """SELECT i.id, i.uuid FROM invoices i WHERE i.voided=0 AND i.tax_total > 0
           AND NOT EXISTS (SELECT 1 FROM ramis_submissions r WHERE r.doc_uuid = i.uuid)""")]
    found += [("credit_note", r["id"], r["uuid"]) for r in conn.execute(
        """SELECT c.id, c.uuid FROM credit_notes c JOIN invoices i ON i.id=c.invoice_id WHERE i.tax_total > 0
           AND NOT EXISTS (SELECT 1 FROM ramis_submissions r WHERE r.doc_uuid = c.uuid)""")]
    found += [("debit_note", r["id"], r["note_no"]) for r in conn.execute(
        """SELECT d.id, d.note_no FROM debit_notes d JOIN invoices i ON i.id=d.invoice_id WHERE i.tax_total > 0
           AND NOT EXISTS (SELECT 1 FROM ramis_submissions r WHERE r.doc_uuid = d.note_no)""")]
    now = datetime.now().isoformat(timespec="seconds")
    conn.executemany(
        "INSERT INTO ramis_submissions (doc_type, doc_id, doc_uuid, status, queued_at) VALUES (?,?,?,'pending',?)",
        [(t, i, u, now) for t, i, u in found],
    )
    conn.commit()
    return len(found)


def process(conn, adapter: RamisAdapter, limit: int = 50, now: datetime | None = None) -> dict:
    """Send due submissions. Returns counts by outcome."""
    now = now or datetime.now()
    rows = conn.execute(
        """SELECT * FROM ramis_submissions WHERE status IN ('pending','failed')
           AND (next_try_at IS NULL OR next_try_at <= ?) ORDER BY id LIMIT ?""",
        (now.isoformat(timespec="seconds"), limit),
    ).fetchall()
    counts = {"submitted": 0, "failed": 0, "rejected": 0}
    for r in rows:
        doc = build_document(conn, r["doc_id"]) if r["doc_type"] == "invoice" \
            else build_note_document(conn, r["doc_type"], r["doc_id"])
        result = adapter.submit(doc)
        attempts = r["attempts"] + 1
        if result.accepted:
            conn.execute(
                """UPDATE ramis_submissions SET status='submitted', attempts=?, reference=?, submitted_at=?,
                   last_error=NULL, payload_json=? WHERE id=?""",
                (attempts, result.reference, now.isoformat(timespec="seconds"), json.dumps(doc, default=str), r["id"]),
            )
            counts["submitted"] += 1
        elif result.retryable:
            wait = min(MAX_BACKOFF_MINUTES, 2 ** min(attempts, 8))
            conn.execute(
                "UPDATE ramis_submissions SET status='failed', attempts=?, last_error=?, next_try_at=? WHERE id=?",
                (attempts, f"{result.error_code}: {result.message}",
                 (now + timedelta(minutes=wait)).isoformat(timespec="seconds"), r["id"]),
            )
            counts["failed"] += 1
        else:
            conn.execute(
                "UPDATE ramis_submissions SET status='rejected', attempts=?, last_error=? WHERE id=?",
                (attempts, f"{result.error_code}: {result.message}", r["id"]),
            )
            counts["rejected"] += 1
        conn.commit()
    return counts


def status_counts(conn) -> dict:
    return {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, COUNT(*) n FROM ramis_submissions GROUP BY status")}
