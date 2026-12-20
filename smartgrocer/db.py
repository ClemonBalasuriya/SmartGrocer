"""
SmartGrocer - database layer.

A single SQLite file is the whole "backend". Schema covers:
 - products: the item master (barcode/PLU code, prices at 4 tiers, flags used
   by the analytics modules: is_perishable, is_staple, child_target).
 - stock_batches: each goods-received batch, so expiry dates and FIFO stock
   deduction are tracked at the batch level (not just a single stock number).
 - staff / invoices / invoice_items: the POS/checkout side.
 - layout_assignments: last computed planogram. The layout-optimisation
   feature that wrote to this table was removed 22 Oct 2026 (Objective 4
   was descoped from the research and the feature dropped from the app);
   the table is kept, unused, in case any already-computed rows matter
   for historical data - nothing in the app writes to it any more.

Every other module in this package only talks to the database through the
helpers here (get_conn / init_db) plus plain SQL - there is no ORM, which
keeps the code easy to read and defend in a viva.
"""

from __future__ import annotations

import sys
import sqlite3
import uuid
from pathlib import Path

import os

if getattr(sys, "frozen", False):
    # Installed with the Windows installer (PyInstaller build): the program
    # folder (C:\Program Files\SmartGrocer) is read-only for normal users and
    # replaced on every update, so the shop's data lives in the user's own
    # application-data folder instead: %LOCALAPPDATA%\SmartGrocer\data and
    # ...\exports. SMARTGROCER_HOME overrides it (e.g. a second drive).
    PROJECT_ROOT = Path(os.environ.get("SMARTGROCER_HOME")
                        or Path(os.environ.get("LOCALAPPDATA", Path.home())) / "SmartGrocer")
else:
    PROJECT_ROOT = Path(os.environ["SMARTGROCER_HOME"]) if os.environ.get("SMARTGROCER_HOME") \
        else Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "smartgrocer.db"
OUTPUT_DIR = PROJECT_ROOT / "exports"  # CSV exports, planogram images, DB backups land here


def ensure_output_dir() -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    return OUTPUT_DIR

SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    code            TEXT UNIQUE NOT NULL,      -- barcode / PLU code
    name_en         TEXT NOT NULL,
    name_si         TEXT,                      -- Sinhala name, for receipts/UI
    category        TEXT NOT NULL,
    unit            TEXT NOT NULL DEFAULT 'pcs',
    cost_price      REAL NOT NULL,
    cash_price      REAL NOT NULL,
    credit_price    REAL NOT NULL,
    wholesale_price REAL NOT NULL,
    pack_size       INTEGER NOT NULL DEFAULT 1,
    reorder_level   INTEGER NOT NULL DEFAULT 10,
    is_perishable   INTEGER NOT NULL DEFAULT 0, -- 1/0
    is_staple       INTEGER NOT NULL DEFAULT 0, -- 1/0, product editor + demand modelling
    child_target    INTEGER NOT NULL DEFAULT 0, -- 1/0, product editor + demand modelling
    active          INTEGER NOT NULL DEFAULT 1,
    price_verified  INTEGER NOT NULL DEFAULT 1  -- 0 = price is a placeholder from a bulk
                                                 -- import (import_products.py), not a real
                                                 -- checked price yet - see Inventory screen
);

CREATE TABLE IF NOT EXISTS stock_batches (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id      INTEGER NOT NULL REFERENCES products(id),
    batch_no        TEXT,
    qty_received    REAL NOT NULL,
    qty_remaining   REAL NOT NULL,
    received_date   TEXT NOT NULL,              -- ISO date
    expiry_date     TEXT,                        -- ISO date, NULL = non-perishable
    cost_price      REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS staff (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    name    TEXT NOT NULL,
    role    TEXT NOT NULL DEFAULT 'cashier',    -- 'owner' | 'admin' | 'cashier'
    pin     TEXT NOT NULL DEFAULT '0000',
    active  INTEGER NOT NULL DEFAULT 1,         -- 0 = deactivated (kept for invoice history, hidden from login)
    email   TEXT,                               -- optional - lets notifications.py email THIS person directly
                                                 -- (e.g. "your PIN was changed"), not just the shop Owner
    phone   TEXT                                -- optional - same idea for SMS/WhatsApp, needs Twilio configured
);

-- Every sensitive staff/account action (added, PIN reset, activated,
-- deactivated) gets a row here - who did it, to whom, and when - so the
-- Owner can see the full history rather than trusting word of mouth about
-- who changed what. See audit.py.
CREATE TABLE IF NOT EXISTS audit_log (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    at              TEXT NOT NULL,
    actor_staff_id  INTEGER REFERENCES staff(id),
    actor_name      TEXT NOT NULL,              -- snapshot, so the log still reads correctly if the actor is later renamed/deactivated
    actor_role      TEXT NOT NULL,
    action          TEXT NOT NULL,               -- e.g. 'staff.add', 'staff.pin_reset', 'staff.activate', 'staff.deactivate'
    target_staff_id INTEGER REFERENCES staff(id),
    target_name     TEXT,
    details         TEXT
);
CREATE INDEX IF NOT EXISTS idx_auditlog_at ON audit_log(at);

-- Every login attempt at this shop, successful or not (staff.verify_pin).
CREATE TABLE IF NOT EXISTS login_events (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    staff_id  INTEGER REFERENCES staff(id),
    at        TEXT NOT NULL,
    success   INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_loginevents_staff ON login_events(staff_id, at);

-- Stock ledger (Phase 4): one row per change to a batch's quantity,
-- written by triggers (see ledger.py). Never updated or deleted.
CREATE TABLE IF NOT EXISTS stock_movements (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id  INTEGER NOT NULL REFERENCES products(id),
    batch_id    INTEGER,
    qty_change  REAL NOT NULL,
    reason      TEXT NOT NULL,
    ref         TEXT,
    at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_movements_product ON stock_movements(product_id, at);
CREATE INDEX IF NOT EXISTS idx_movements_batch ON stock_movements(batch_id);
CREATE INDEX IF NOT EXISTS idx_movements_at ON stock_movements(at);

-- A void is its own record (who, when, why) - the original invoice keeps
-- every figure it had; only its `voided` flag marks it reversed.
CREATE TABLE IF NOT EXISTS invoice_voids (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id  INTEGER NOT NULL UNIQUE REFERENCES invoices(id),
    uuid        TEXT NOT NULL UNIQUE,
    voided_at   TEXT NOT NULL,
    staff_id    INTEGER REFERENCES staff(id),
    reason      TEXT
);

-- One credit note per customer return (pos.return_items); its lines are
-- the `returns` rows carrying its id.
CREATE TABLE IF NOT EXISTS credit_notes (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    note_no      TEXT UNIQUE NOT NULL,
    uuid         TEXT UNIQUE NOT NULL,
    invoice_id   INTEGER NOT NULL REFERENCES invoices(id),
    issued_at    TEXT NOT NULL,
    staff_id     INTEGER REFERENCES staff(id),
    amount       REAL NOT NULL,
    reason       TEXT
);
CREATE INDEX IF NOT EXISTS idx_creditnotes_invoice ON credit_notes(invoice_id);

-- Extra barcodes for a product (Phase 8) - its main code stays in products.code.
CREATE TABLE IF NOT EXISTS product_barcodes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id  INTEGER NOT NULL REFERENCES products(id),
    barcode     TEXT UNIQUE NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_productbarcodes_product ON product_barcodes(product_id);

-- Which numbered schema upgrades this database has had (see _migrate).
CREATE TABLE IF NOT EXISTS schema_version (
    version     INTEGER PRIMARY KEY,
    applied_at  TEXT NOT NULL,
    note        TEXT
);

CREATE TABLE IF NOT EXISTS invoices (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_no     TEXT UNIQUE NOT NULL,
    datetime       TEXT NOT NULL,               -- ISO datetime
    staff_id       INTEGER REFERENCES staff(id),
    customer_name  TEXT DEFAULT 'Walk-in',
    price_tier     TEXT NOT NULL DEFAULT 'cash', -- cash|credit|wholesale
    payment_type   TEXT NOT NULL DEFAULT 'cash',
    subtotal       REAL NOT NULL,
    discount       REAL NOT NULL DEFAULT 0,
    net_total      REAL NOT NULL,
    cash_paid      REAL NOT NULL DEFAULT 0,
    balance        REAL NOT NULL DEFAULT 0,
    voided         INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS invoice_items (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id   INTEGER NOT NULL REFERENCES invoices(id),
    product_id   INTEGER NOT NULL REFERENCES products(id),
    batch_id     INTEGER REFERENCES stock_batches(id),
    qty          REAL NOT NULL,
    unit_price   REAL NOT NULL,
    discount     REAL NOT NULL DEFAULT 0,
    line_total   REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS waste_events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id   INTEGER NOT NULL REFERENCES products(id),
    batch_id     INTEGER NOT NULL REFERENCES stock_batches(id),
    qty_wasted   REAL NOT NULL,
    value_lost   REAL NOT NULL,       -- at cost price
    waste_date   TEXT NOT NULL,       -- ISO date the batch expired unsold
    reason       TEXT NOT NULL DEFAULT 'expired_unsold'
);

-- One row per date the shop logged an observed weather category.
-- weather_sl.py and the SARIMAX-with-weather forecast variant it fed
-- (Objective 6a) were removed 22 Oct 2026 (descoped from the research and
-- dropped from the app) - this table is kept, unused, for any already-
-- logged historical rows; nothing in the app writes to it any more.
CREATE TABLE IF NOT EXISTS weather_log (
    log_date   TEXT PRIMARY KEY,               -- ISO date
    category   TEXT NOT NULL,                  -- 'rain' | 'dry' | 'hot'
    source     TEXT NOT NULL DEFAULT 'manual',  -- 'manual' | 'climatology'
    logged_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS layout_assignments (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id   INTEGER NOT NULL REFERENCES products(id),
    zone         TEXT NOT NULL,
    height_tier  TEXT NOT NULL,
    computed_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS customers (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,
    phone           TEXT,                      -- also this customer's loyalty ID - see customers.py;
                                                -- kept unique among real (non-"Walk-in") customers
                                                -- when set, enforced in customers.add_customer
    address         TEXT,
    credit_limit    REAL NOT NULL DEFAULT 0,   -- 0 = no credit sales allowed
    credit_balance  REAL NOT NULL DEFAULT 0,   -- currently owed by this customer
    active          INTEGER NOT NULL DEFAULT 1
);

-- Manual, staff-created promotional offers ("some items only for loyalty
-- members, some for everyone") - separate from promotions.py, which only
-- ever *suggests* expiry/waste discounts and never applies anything to a
-- sale on its own. See offers.py.
CREATE TABLE IF NOT EXISTS offers (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    product_id    INTEGER REFERENCES products(id),  -- one of product_id/category is set, not both
    category      TEXT,
    discount_pct  REAL NOT NULL,               -- 0-100
    scope         TEXT NOT NULL DEFAULT 'all',  -- 'all' | 'loyalty'
    start_date    TEXT,                         -- ISO date, NULL = no start bound
    end_date      TEXT,                         -- ISO date, NULL = no end bound
    active        INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_offers_product ON offers(product_id);
CREATE INDEX IF NOT EXISTS idx_offers_category ON offers(category);

CREATE TABLE IF NOT EXISTS suppliers (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    name     TEXT NOT NULL,
    phone    TEXT,
    address  TEXT,
    active   INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS credit_settlements (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id   INTEGER NOT NULL REFERENCES customers(id),
    amount        REAL NOT NULL,
    method        TEXT NOT NULL DEFAULT 'cash',
    settled_at    TEXT NOT NULL,
    note          TEXT
);

CREATE TABLE IF NOT EXISTS invoice_payments (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id   INTEGER NOT NULL REFERENCES invoices(id),
    method       TEXT NOT NULL,          -- cash | card | cheque | credit
    amount       REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS held_invoices (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    held_at      TEXT NOT NULL,
    staff_id     INTEGER REFERENCES staff(id),
    customer_id  INTEGER REFERENCES customers(id),
    price_tier   TEXT NOT NULL DEFAULT 'cash',
    cart_json    TEXT NOT NULL,
    note         TEXT
);

CREATE TABLE IF NOT EXISTS cash_sessions (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    staff_id       INTEGER REFERENCES staff(id),
    opened_at      TEXT NOT NULL,
    opening_float  REAL NOT NULL DEFAULT 0,
    closed_at      TEXT,
    counted_cash   REAL,
    expected_cash  REAL,
    variance       REAL,
    note           TEXT
);

CREATE TABLE IF NOT EXISTS returns (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id     INTEGER NOT NULL REFERENCES invoices(id),
    product_id     INTEGER NOT NULL REFERENCES products(id),
    batch_id       INTEGER REFERENCES stock_batches(id),
    qty            REAL NOT NULL,
    refund_amount  REAL NOT NULL,
    returned_at    TEXT NOT NULL,
    reason         TEXT
);

-- One single row (id is always 1) holding shop-wide settings that aren't
-- tied to any one customer/product/etc. Currently just the default credit
-- limit a Cashier-registered customer starts with (see customers.py's
-- get_default_credit_limit/set_default_credit_limit and the Customers
-- screen's "Default Credit Limit" button, Admin/Owner-only) - a plain
-- table (rather than till_config.py's per-PC JSON file) because this is
-- shop data everyone shares, not one till's own connection settings.
CREATE TABLE IF NOT EXISTS shop_settings (
    id                    INTEGER PRIMARY KEY CHECK (id = 1),
    default_credit_limit  REAL NOT NULL DEFAULT 0,
    loyalty_enabled       INTEGER NOT NULL DEFAULT 0,
    loyalty_points_per_lkr REAL NOT NULL DEFAULT 0,
    loyalty_min_purchase  REAL NOT NULL DEFAULT 0,
    loyalty_points_per_redemption REAL NOT NULL DEFAULT 0,
    loyalty_redemption_value_lkr REAL NOT NULL DEFAULT 0,
    loyalty_max_redeem_lkr REAL NOT NULL DEFAULT 0,
    loyalty_points_expiry_days INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS loyalty_ledger (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id     INTEGER NOT NULL REFERENCES customers(id),
    invoice_id      INTEGER REFERENCES invoices(id),
    txn_uuid        TEXT,
    entry_type      TEXT NOT NULL,
    points          INTEGER NOT NULL,
    expires_at      TEXT,
    reason          TEXT,
    created_at      TEXT NOT NULL,
    reversed_by_id  INTEGER REFERENCES loyalty_ledger(id)
);
CREATE INDEX IF NOT EXISTS idx_loyalty_ledger_customer ON loyalty_ledger(customer_id, created_at);
CREATE INDEX IF NOT EXISTS idx_loyalty_ledger_invoice ON loyalty_ledger(invoice_id);
CREATE INDEX IF NOT EXISTS idx_loyalty_ledger_uuid ON loyalty_ledger(txn_uuid);

CREATE TABLE IF NOT EXISTS vouchers (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id     INTEGER REFERENCES customers(id),
    code            TEXT UNIQUE NOT NULL,
    original_amount REAL NOT NULL,
    balance         REAL NOT NULL,
    issued_reason   TEXT,
    invoice_id      INTEGER REFERENCES invoices(id),
    expires_at      TEXT,
    active          INTEGER NOT NULL DEFAULT 1,
    created_at      TEXT NOT NULL,
    voided_at       TEXT,
    void_reason     TEXT
);
CREATE INDEX IF NOT EXISTS idx_vouchers_customer ON vouchers(customer_id, active);
CREATE INDEX IF NOT EXISTS idx_vouchers_code ON vouchers(code);

CREATE TABLE IF NOT EXISTS voucher_transactions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    voucher_id      INTEGER NOT NULL REFERENCES vouchers(id),
    invoice_id      INTEGER REFERENCES invoices(id),
    txn_uuid        TEXT,
    amount          REAL NOT NULL,
    entry_type      TEXT NOT NULL,
    reason          TEXT,
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_voucher_transactions_voucher ON voucher_transactions(voucher_id, created_at);

-- Payments made to a supplier - either a general settlement against that
-- supplier's running payable_balance (batch_id NULL, mirrors
-- credit_settlements for customers), or a cheque logged right at the
-- moment stock was received (batch_id set) purely as an informational
-- reminder of the cheque's date/amount so funds are ready in the bank -
-- that kind never affects payable_balance, since the batch itself is
-- already marked 'paid'. See suppliers.py's pay_supplier,
-- record_purchase_payment, mark_cheque_cleared, list_pending_cheques.
CREATE TABLE IF NOT EXISTS supplier_payments (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    supplier_id    INTEGER NOT NULL REFERENCES suppliers(id),
    batch_id       INTEGER REFERENCES stock_batches(id),
    amount         REAL NOT NULL,
    method         TEXT NOT NULL DEFAULT 'cash',    -- cash | cheque | bank_transfer
    cheque_number  TEXT,
    cheque_date    TEXT,                             -- ISO date - when the cheque is dated/due
    status         TEXT NOT NULL DEFAULT 'cleared',  -- 'pending' | 'cleared' - only meaningful for cheques
    paid_at        TEXT NOT NULL,
    note           TEXT
);
CREATE INDEX IF NOT EXISTS idx_supplierpayments_supplier ON supplier_payments(supplier_id);
CREATE INDEX IF NOT EXISTS idx_supplierpayments_cheque_date ON supplier_payments(cheque_date);

-- Stock physically sent back to a supplier (damaged/wrong delivery/etc) -
-- see suppliers.py's return_to_supplier.
CREATE TABLE IF NOT EXISTS supplier_returns (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    supplier_id    INTEGER NOT NULL REFERENCES suppliers(id),
    product_id     INTEGER NOT NULL REFERENCES products(id),
    batch_id       INTEGER REFERENCES stock_batches(id),
    qty            REAL NOT NULL,
    credit_amount  REAL NOT NULL DEFAULT 0,
    returned_at    TEXT NOT NULL,
    reason         TEXT
);
CREATE INDEX IF NOT EXISTS idx_supplierreturns_supplier ON supplier_returns(supplier_id);

-- Physical stock count sessions, scoped to one category at a time (see
-- stock_take.py) - the shrinkage/variance report the sample POS system
-- calls "Stock Take"/"Stock Verification". applied=1 once finish_session
-- has written the counted numbers back to stock_batches; 0 means the
-- count was kept as a report only, stock untouched.
CREATE TABLE IF NOT EXISTS stock_takes (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    staff_id      INTEGER REFERENCES staff(id),
    category      TEXT NOT NULL,
    started_at    TEXT NOT NULL,
    finished_at   TEXT,
    applied       INTEGER NOT NULL DEFAULT 0,
    note          TEXT
);

CREATE TABLE IF NOT EXISTS stock_take_lines (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    stock_take_id   INTEGER NOT NULL REFERENCES stock_takes(id),
    product_id      INTEGER NOT NULL REFERENCES products(id),
    system_qty      REAL NOT NULL,
    counted_qty     REAL NOT NULL,
    variance        REAL NOT NULL,          -- counted - system
    unit_cost       REAL NOT NULL,
    value_variance  REAL NOT NULL           -- variance * unit_cost, at cost price
);
CREATE INDEX IF NOT EXISTS idx_stocktakelines_take ON stock_take_lines(stock_take_id);
CREATE INDEX IF NOT EXISTS idx_stocktakelines_product ON stock_take_lines(product_id);

CREATE INDEX IF NOT EXISTS idx_invitems_product ON invoice_items(product_id);
CREATE INDEX IF NOT EXISTS idx_invitems_invoice ON invoice_items(invoice_id);
CREATE INDEX IF NOT EXISTS idx_invoices_datetime ON invoices(datetime);
CREATE INDEX IF NOT EXISTS idx_invoices_staff ON invoices(staff_id);
CREATE INDEX IF NOT EXISTS idx_batches_product ON stock_batches(product_id);
CREATE INDEX IF NOT EXISTS idx_batches_expiry ON stock_batches(expiry_date);
CREATE INDEX IF NOT EXISTS idx_returns_invoice ON returns(invoice_id);
CREATE INDEX IF NOT EXISTS idx_returns_date ON returns(returned_at);
CREATE INDEX IF NOT EXISTS idx_invpayments_invoice ON invoice_payments(invoice_id);
CREATE INDEX IF NOT EXISTS idx_creditsettlements_customer ON credit_settlements(customer_id);
CREATE INDEX IF NOT EXISTS idx_creditsettlements_date ON credit_settlements(settled_at);
"""


def get_conn(db_path: Path | str = DEFAULT_DB_PATH, *, check_same_thread: bool = True) -> sqlite3.Connection:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=check_same_thread)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # WAL lets one connection write while others keep reading committed data
    # without blocking, instead of the whole file being locked for the
    # duration of a transaction - needed now that more than one connection
    # to this same file is normal: background report/forecast threads and
    # the phone-scanner thread already each open their own connection, and
    # a multi-till setup (netserver.py) gives each connected cashier till
    # its own connection too. busy_timeout makes SQLite wait and retry for a
    # few seconds if two connections do collide on a write, instead of
    # failing immediately with "database is locked" - collisions should be
    # rare given how short each POS transaction is, but a shop shouldn't see
    # a cryptic error over an overlap of a few milliseconds.
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 8000")
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """Add columns introduced after a database may already have been created,
    so an existing shop's database (with real transaction history) upgrades
    in place instead of needing to be deleted and rebuilt."""
    inv_cols = {r["name"] for r in conn.execute("PRAGMA table_info(invoices)")}
    if "customer_id" not in inv_cols:
        conn.execute("ALTER TABLE invoices ADD COLUMN customer_id INTEGER REFERENCES customers(id)")
    batch_cols = {r["name"] for r in conn.execute("PRAGMA table_info(stock_batches)")}
    if "supplier_id" not in batch_cols:
        conn.execute("ALTER TABLE stock_batches ADD COLUMN supplier_id INTEGER REFERENCES suppliers(id)")
    staff_cols = {r["name"] for r in conn.execute("PRAGMA table_info(staff)")}
    if "active" not in staff_cols:
        conn.execute("ALTER TABLE staff ADD COLUMN active INTEGER NOT NULL DEFAULT 1")
    if "email" not in staff_cols:
        conn.execute("ALTER TABLE staff ADD COLUMN email TEXT")
    if "phone" not in staff_cols:
        conn.execute("ALTER TABLE staff ADD COLUMN phone TEXT")
    if "failed_attempts" not in staff_cols:
        conn.execute("ALTER TABLE staff ADD COLUMN failed_attempts INTEGER NOT NULL DEFAULT 0")
    if "locked_until" not in staff_cols:
        conn.execute("ALTER TABLE staff ADD COLUMN locked_until TEXT")
    if "must_change_pin" not in staff_cols:
        conn.execute("ALTER TABLE staff ADD COLUMN must_change_pin INTEGER NOT NULL DEFAULT 0")
    supplier_cols = {r["name"] for r in conn.execute("PRAGMA table_info(suppliers)")}
    if "payable_balance" not in supplier_cols:
        conn.execute("ALTER TABLE suppliers ADD COLUMN payable_balance REAL NOT NULL DEFAULT 0")
    if "payment_status" not in batch_cols:
        # 'paid' by default - matches how every restock behaved before this
        # feature existed (cash in hand, nothing owed) - only a GRN
        # explicitly marked 'cheque' or 'not paid yet' (see
        # pos.receive_stock) sets anything else.
        conn.execute("ALTER TABLE stock_batches ADD COLUMN payment_status TEXT NOT NULL DEFAULT 'paid'")
    if "uuid" not in inv_cols:
        # core-hardening (Dec 2026): a globally unique id per sale, generated
        # by whichever till rang it up. Posting the same uuid twice is
        # ignored (pos.create_invoice), which is what makes replaying an
        # offline till's sales safe. Existing rows get one back-filled.
        conn.execute("ALTER TABLE invoices ADD COLUMN uuid TEXT")
        rows = conn.execute("SELECT id FROM invoices WHERE uuid IS NULL").fetchall()
        conn.executemany("UPDATE invoices SET uuid=? WHERE id=?", [(uuid.uuid4().hex, r["id"]) for r in rows])
    if "origin_ref" not in inv_cols:
        # The invoice number an offline Cashier Till printed on the customer's
        # receipt, when the Main Till had to give the sale a different number.
        conn.execute("ALTER TABLE invoices ADD COLUMN origin_ref TEXT")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_invoices_uuid ON invoices(uuid)")
    # Phase 4 - stock ledger. Label columns on stock_batches, triggers that
    # write stock_movements, and a one-time opening balance per batch so the
    # ledger explains today's stock from the moment it is switched on.
    batch_cols = {r["name"] for r in conn.execute("PRAGMA table_info(stock_batches)")}
    for col in ("change_reason", "change_ref", "change_token"):
        if col not in batch_cols:
            conn.execute(f"ALTER TABLE stock_batches ADD COLUMN {col} TEXT")
    ret_cols = {r["name"] for r in conn.execute("PRAGMA table_info(returns)")}
    if "credit_note_id" not in ret_cols:
        conn.execute("ALTER TABLE returns ADD COLUMN credit_note_id INTEGER REFERENCES credit_notes(id)")
    from . import ledger  # local import: ledger has no db dependency, this keeps db.py importable first
    ledger_was_empty = conn.execute("SELECT 1 FROM stock_movements LIMIT 1").fetchone() is None
    if ledger_was_empty:
        conn.execute(
            """INSERT INTO stock_movements (product_id, batch_id, qty_change, reason, ref, at)
               SELECT product_id, id, ROUND(qty_remaining, 3), 'opening', batch_no,
                      strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime')
               FROM stock_batches WHERE qty_remaining <> 0"""
        )
    conn.executescript(ledger.TRIGGERS_SQL)
    # Phase 8 - expenses and purchase documents keep their own schema.
    from . import expenses, purchases
    expenses.ensure_schema(conn)
    purchases.ensure_schema(conn)
    from . import schema_shared
    schema_shared.apply(conn)  # analytics cache + RAMIS queue tables (3.1: no import of those layers)
    # Phase 12 groundwork - one business, one branch today; every sale also
    # records which till (terminal) rang it up. Ready for multi-branch later.
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS businesses (id INTEGER PRIMARY KEY, name TEXT NOT NULL, created_at TEXT);
        CREATE TABLE IF NOT EXISTS branches (id INTEGER PRIMARY KEY, business_id INTEGER NOT NULL REFERENCES businesses(id),
                                             name TEXT NOT NULL, address TEXT, created_at TEXT);
        INSERT OR IGNORE INTO businesses (id, name, created_at) VALUES (1, 'My shop', datetime('now','localtime'));
        INSERT OR IGNORE INTO branches (id, business_id, name, created_at) VALUES (1, 1, 'Main branch', datetime('now','localtime'));
    """)
    inv_cols = {r["name"] for r in conn.execute("PRAGMA table_info(invoices)")}
    if "branch_id" not in inv_cols:
        # No REFERENCES here: SQLite can't add a foreign-key column with a
        # default to a table that already has rows (every real shop's).
        conn.execute("ALTER TABLE invoices ADD COLUMN branch_id INTEGER NOT NULL DEFAULT 1")
    if "terminal" not in inv_cols:
        conn.execute("ALTER TABLE invoices ADD COLUMN terminal TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_invoices_customer ON invoices(customer_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_batches_supplier ON stock_batches(supplier_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_invitems_batch ON invoice_items(batch_id)")
    # Phase 9 - VAT (off by default) and the RAMIS submission queue.
    from . import tax
    tax.ensure_schema(conn)
    settings_cols = {r["name"] for r in conn.execute("PRAGMA table_info(shop_settings)")}
    settings_columns = {
        "loyalty_enabled": "INTEGER NOT NULL DEFAULT 0",
        "loyalty_points_per_lkr": "REAL NOT NULL DEFAULT 0",
        "loyalty_min_purchase": "REAL NOT NULL DEFAULT 0",
        "loyalty_points_per_redemption": "REAL NOT NULL DEFAULT 0",
        "loyalty_redemption_value_lkr": "REAL NOT NULL DEFAULT 0",
        "loyalty_max_redeem_lkr": "REAL NOT NULL DEFAULT 0",
        "loyalty_points_expiry_days": "INTEGER NOT NULL DEFAULT 0",
    }
    for column, declaration in settings_columns.items():
        if column not in settings_cols:
            conn.execute(f"ALTER TABLE shop_settings ADD COLUMN {column} {declaration}")

    product_cols = {r["name"] for r in conn.execute("PRAGMA table_info(products)")}
    if "price_verified" not in product_cols:
        # Existing rows (hand-entered by an Admin, or from a prior version
        # of this database) default to 1 - it's only a bulk CSV import
        # (import_products.py) that knowingly sets 0 for a placeholder
        # price, so there's nothing to doubt about rows that predate it.
        conn.execute("ALTER TABLE products ADD COLUMN price_verified INTEGER NOT NULL DEFAULT 1")
    conn.commit()
    # SmartGrocer 3.0 additions (loyalty tiers, promotions, purchasing, roles...).
    from . import schema_v3
    schema_v3.apply(conn)
    from . import cents   # 3.6: integer-cents twin of every money column, kept exact by triggers
    cents.apply(conn)


SCHEMA_VERSION = 7  # 1 = before Dec 2026; 2 = core-hardening; 3 = 3.0; 4 = 3.2; 5 = 3.3; 6 = 3.4; 7 = 3.6 cents
_SCHEMA_NOTES = {
    2: "core-hardening: uuid, login lockout, hashed PINs",
    3: "3.0: loyalty/vouchers as tenders, cash movements, shifts, roles, promotions, purchase orders",
    4: "3.2: expiry sources and shelf life, offer experiments, customer erasure log",
    5: "3.3: price printed on each batch's packs, shelf-check signals from the till",
    6: "3.4: locations, reservations, consignment, settlements, closed periods, feedback, voucher approvals, task monitor",
    7: "3.6: integer-cents twin column for every money column (kept exact by triggers); totals use cents",
}


def _record_schema_version(conn: sqlite3.Connection, version: int, note: str) -> None:
    from datetime import datetime
    conn.execute(
        "INSERT OR IGNORE INTO schema_version (version, applied_at, note) VALUES (?,?,?)",
        (version, datetime.now().isoformat(timespec="seconds"), note),
    )
    conn.commit()


def schema_version(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT MAX(version) v FROM schema_version").fetchone()
    return row["v"] or 1


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    is_fresh_install = conn.execute("SELECT COUNT(*) c FROM staff").fetchone()["c"] == 0
    _migrate(conn)
    if is_fresh_install:
        # Admin first, so it keeps id=1 (a few places, tests included, take
        # that as "the default account" before anyone has logged in) -
        # Owner is seeded separately below, after this, so it doesn't
        # shift that.
        conn.execute(
            "INSERT INTO staff (name, role, pin) VALUES (?,?,?)", ("Admin", "admin", "1234")
        )
        conn.execute(
            "INSERT INTO staff (name, role, pin) VALUES (?,?,?)", ("Cashier", "cashier", "0000")
        )
    # Exactly one Owner account must always exist (staff.py refuses to ever
    # create a second one, or to deactivate this one) - add the default
    # one, PIN 1234, the first time this runs against a database that
    # doesn't have one yet, fresh install or an existing shop's database
    # upgrading in place. Only ever adds one if none exists at all, so an
    # Owner someone already created (with whatever PIN they chose) is
    # never touched or duplicated.
    if conn.execute("SELECT 1 FROM staff WHERE role='owner' LIMIT 1").fetchone() is None:
        conn.execute("INSERT INTO staff (name, role, pin) VALUES (?,?,?)", ("Owner", "owner", "1234"))
        conn.commit()
    if conn.execute("SELECT COUNT(*) c FROM customers").fetchone()["c"] == 0:
        conn.execute(
            "INSERT INTO customers (name, phone, credit_limit) VALUES (?,?,?)",
            ("Walk-in", "", 0),
        )
    if conn.execute("SELECT COUNT(*) c FROM shop_settings").fetchone()["c"] == 0:
        conn.execute("INSERT INTO shop_settings (id, default_credit_limit) VALUES (1, 0)")
    conn.commit()
    # Hash any PIN still stored as plain text (the seeded defaults above, or
    # an older database) and flag weak ones for a change at next login.
    from . import staff as staff_module  # local import: staff never imports db
    staff_module.hash_plaintext_pins(conn)
    for version, note in _SCHEMA_NOTES.items():
        _record_schema_version(conn, version, note)


def reset_db(db_path: Path | str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Delete and recreate the database file. Used by the synthetic data generator."""
    db_path = Path(db_path)
    if db_path.exists():
        db_path.unlink()
    conn = get_conn(db_path)
    init_db(conn)
    return conn
