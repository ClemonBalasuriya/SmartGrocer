"""Anonymised research export (3.2) - management layer.

Makes a copy of the shop database for analysis (thesis follow-up work,
supervisor, future students) with personal details removed, plus CSV files
and a data dictionary. The live database is only READ (SQLite backup API);
all changes are made to the copy.

Removed or replaced in the copy:
  customers  - name -> "Customer <id>"; phone, address, email, TIN, member
               code, birthday, consent date removed (id kept so purchases
               of the same customer can still be linked)
  invoices   - customer name -> "Customer <id>" / "Walk-in"; customer TIN removed
  staff      - name -> "Staff <id>"; PIN hashes, email, phone removed
  suppliers  - name -> "Supplier <id>"; phone and address removed
  shop       - business name/address/TIN/VAT number removed
  deleted    - login_events, audit_log, permission_changes, ramis_submissions,
               held_invoices, app_settings, customer_erasures
Kept: products, prices, stock batches with expiry and expiry_source, stock
ledger, sales, waste, promotions, experiments, loyalty points (by customer id).
"""

from __future__ import annotations

import csv
import sqlite3
from datetime import date
from pathlib import Path

from . import waste

CSV_TABLES = ("products", "stock_batches", "shelf_signals", "stock_movements", "invoices", "invoice_items", "waste_events",
              "returns", "promotion_rules", "promotion_usage", "offer_experiments", "offer_assignments",
              "loyalty_ledger", "purchases", "purchase_items")

_DROP = ("login_events", "audit_log", "permission_changes", "ramis_submissions", "held_invoices", "app_settings",
         "customer_erasures")

DATA_DICTIONARY = """\
SmartGrocer research export - {day}
=====================================

Anonymised copy of a shop database. Personal details are removed (see
research_export.py). Customer, staff and supplier ids are kept so records
can be linked, but they cannot be traced to people from this export.

Main files
----------
smartgrocer_research.db  full anonymised SQLite copy
invoices.csv / invoice_items.csv   every sale line (voided=1 -> cancelled)
stock_batches.csv        every delivery batch: received_date, expiry_date,
                         expiry_source, mfg_date, lot_no, qty_received,
                         qty_remaining, cost_price, supplier_id
stock_movements.csv      stock ledger: every change with a reason
                         (sale, void, return, receive, supplier_return,
                         count, adjust, waste)
waste_events.csv         write-offs: reason (expired, damaged, spoiled,
                         theft, other) and found_by ('staff' = noticed by
                         staff; 'expiry_check' = removed from the automatic
                         expired-stock list)
batch_outcomes.csv       one row per batch with a known expiry: label
                         sold_out / wasted / ok / open; wasted = more than
                         10% of the received quantity written off or left
                         unsold at expiry (the thesis definition)
offer_experiments.csv / offer_assignments.csv  control-group offer tests:
                         grp = 'offer' or 'control', the seed used, product

expiry_source - where a batch's expiry date came from
------------------------------------------------------
qr                 read from a GS1 QR / DataMatrix code on the item  (exact)
entered            typed by staff from the pack                      (exact)
mfg+shelf_life     manufacture date typed + product shelf life        (exact-ish)
period             period chosen at receiving (e.g. 6 months)        (estimate)
product_shelf_life received date + the product's shelf life          (estimate)
default            received date + a starting guess for the kind     (estimate)
(empty)            received before version 3.2 - typed by staff      (exact)

For expiry-based analysis (Objective 2) use exact sources only, or report
results separately for exact and estimated dates.
"""


def _anonymise(dst: sqlite3.Connection) -> None:
    def cols(t):
        return {r[1] for r in dst.execute(f"PRAGMA table_info({t})")}

    def has(t):
        return dst.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone() is not None

    if has("customers"):
        c = cols("customers")
        sets = ["name = 'Customer ' || id"] + [f"{k}=NULL" for k in
                ("phone", "address", "email", "tin", "member_code", "birthday", "consent_at") if k in c]
        dst.execute(f"UPDATE customers SET {', '.join(sets)}")
    if has("invoices"):
        c = cols("invoices")
        dst.execute("UPDATE invoices SET customer_name = CASE WHEN customer_id IS NULL THEN 'Walk-in' "
                    "ELSE 'Customer ' || customer_id END")
        if "customer_tin" in c:
            dst.execute("UPDATE invoices SET customer_tin=NULL")
    if has("staff"):
        c = cols("staff")
        sets = ["name = 'Staff ' || id"] + [f"{k}=NULL" for k in ("pin", "email", "phone") if k in c]
        try:
            dst.execute(f"UPDATE staff SET {', '.join(sets)}")
        except sqlite3.IntegrityError:   # pin NOT NULL on older schemas
            dst.execute("UPDATE staff SET name = 'Staff ' || id, pin='x'" +
                        "".join(f", {k}=NULL" for k in ("email", "phone") if k in c))
    if has("suppliers"):
        c = cols("suppliers")
        dst.execute("UPDATE suppliers SET name = 'Supplier ' || id" +
                    "".join(f", {k}=NULL" for k in ("phone", "address") if k in c))
    if has("shop_settings"):
        c = cols("shop_settings")
        sets = [f"{k}=NULL" for k in ("business_name", "business_address", "business_tin", "vat_reg_no") if k in c]
        if sets:
            dst.execute(f"UPDATE shop_settings SET {', '.join(sets)}")
    if has("branches"):
        dst.execute("UPDATE branches SET address=NULL")
    if has("expenses"):
        dst.execute("UPDATE expenses SET description=NULL")
    for t in _DROP:
        if has(t):
            dst.execute(f"DELETE FROM {t}")
    dst.commit()


def export(conn: sqlite3.Connection, out_dir: str | Path) -> Path:
    """Write the export into out_dir/research_export_<date>/ and return that folder."""
    folder = Path(out_dir) / f"research_export_{date.today().isoformat()}"
    folder.mkdir(parents=True, exist_ok=True)
    db_path = folder / "smartgrocer_research.db"
    if db_path.exists():
        db_path.unlink()
    dst = sqlite3.connect(db_path)
    try:
        conn.backup(dst)
        dst.row_factory = sqlite3.Row
        _anonymise(dst)
        for t in CSV_TABLES:
            try:
                cur = dst.execute(f"SELECT * FROM {t}")
            except sqlite3.Error:
                continue
            with open(folder / f"{t}.csv", "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow([d[0] for d in cur.description])
                w.writerows(cur)
        outcomes = waste.batch_outcomes(dst)
        if outcomes:
            with open(folder / "batch_outcomes.csv", "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=list(outcomes[0]))
                w.writeheader()
                w.writerows(outcomes)
        dst.execute("VACUUM")
    finally:
        dst.close()
    (folder / "README.txt").write_text(DATA_DICTIONARY.format(day=date.today().isoformat()), encoding="utf-8")
    return folder
