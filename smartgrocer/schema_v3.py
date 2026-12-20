"""SmartGrocer 3.0 schema additions (Dec 2026 feature build, phases 1-9).

Called once from db._migrate on every start. Every step is additive and
idempotent: CREATE TABLE IF NOT EXISTS, and ALTER TABLE ... ADD COLUMN only
when the column is missing. Nothing is dropped, renamed or rewritten, so an
existing shop database upgrades in place and its data is left as it was.

Rules kept from 2.0: no REFERENCES on an added column that has a non-NULL
default (SQLite refuses it on tables with rows), and no executescript()
outside start-up.
"""

from __future__ import annotations

import sqlite3

TABLES = """
-- Phase 1: cash in/out of the drawer (float top-up, petty cash, bank drop)
CREATE TABLE IF NOT EXISTS cash_movements (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    uuid         TEXT UNIQUE,
    session_id   INTEGER REFERENCES cash_sessions(id),
    kind         TEXT NOT NULL CHECK (kind IN ('in','out')),
    amount       REAL NOT NULL CHECK (amount > 0),
    reason       TEXT NOT NULL,
    staff_id     INTEGER REFERENCES staff(id),
    approved_by  INTEGER REFERENCES staff(id),
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cash_movements_session ON cash_movements(session_id, created_at);

-- Phase 1: cashier hand-over inside one drawer session
CREATE TABLE IF NOT EXISTS cashier_shifts (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id     INTEGER NOT NULL REFERENCES cash_sessions(id),
    staff_id       INTEGER NOT NULL REFERENCES staff(id),
    terminal       TEXT,
    started_at     TEXT NOT NULL,
    ended_at       TEXT,
    expected_cash  REAL,
    counted_cash   REAL,
    variance       REAL,
    note           TEXT
);
CREATE INDEX IF NOT EXISTS idx_cashier_shifts_session ON cashier_shifts(session_id, started_at);

-- Phase 2: editable role permissions (seeded from permissions.DEFAULT_ROLE_PERMISSIONS)
CREATE TABLE IF NOT EXISTS role_permissions (
    role        TEXT NOT NULL,
    permission  TEXT NOT NULL,
    allowed     INTEGER NOT NULL DEFAULT 1,
    updated_at  TEXT,
    updated_by  INTEGER REFERENCES staff(id),
    PRIMARY KEY (role, permission)
);
CREATE TABLE IF NOT EXISTS permission_changes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    role        TEXT NOT NULL,
    permission  TEXT NOT NULL,
    allowed     INTEGER NOT NULL,
    changed_by  INTEGER REFERENCES staff(id),
    changed_at  TEXT NOT NULL
);

-- Phase 3: promotion rules engine (separate from the research offers table)
CREATE TABLE IF NOT EXISTS promotion_rules (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,
    kind            TEXT NOT NULL,     -- bogo | buy_x_get_y | bundle_price | percent | fixed_off | happy_hour
    config_json     TEXT NOT NULL,     -- products/categories, quantities, prices (see promotions_engine.py)
    starts_at       TEXT,
    ends_at         TEXT,
    days_of_week    TEXT,              -- e.g. "0,1,2,3,4" (Mon=0), NULL = every day
    time_from       TEXT,              -- "HH:MM" for happy hour, NULL = all day
    time_to         TEXT,
    priority        INTEGER NOT NULL DEFAULT 100,   -- lower runs first
    stackable       INTEGER NOT NULL DEFAULT 0,     -- 1 = may combine with other promotions on the same item
    customer_only   INTEGER NOT NULL DEFAULT 0,     -- 1 = named (loyalty) customers only
    min_tier        TEXT,                           -- silver | gold | platinum
    max_uses_total  INTEGER,
    max_uses_per_customer INTEGER,
    active          INTEGER NOT NULL DEFAULT 1,
    created_at      TEXT NOT NULL,
    created_by      INTEGER REFERENCES staff(id)
);
CREATE TABLE IF NOT EXISTS promotion_usage (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id       INTEGER NOT NULL REFERENCES promotion_rules(id),
    invoice_id    INTEGER REFERENCES invoices(id),
    customer_id   INTEGER REFERENCES customers(id),
    discount      REAL NOT NULL,
    used_at       TEXT NOT NULL,
    reversed      INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_promotion_usage_rule ON promotion_usage(rule_id, customer_id);
CREATE TABLE IF NOT EXISTS loyalty_tiers (
    name             TEXT PRIMARY KEY,   -- silver | gold | platinum
    min_spend_12m    REAL NOT NULL,
    points_multiplier REAL NOT NULL DEFAULT 1,
    birthday_points  INTEGER NOT NULL DEFAULT 0,
    sort_order       INTEGER NOT NULL
);

-- Phase 4: products
CREATE TABLE IF NOT EXISTS brands (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    name   TEXT UNIQUE NOT NULL COLLATE NOCASE
);
CREATE TABLE IF NOT EXISTS product_categories (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL COLLATE NOCASE,
    parent_id  INTEGER REFERENCES product_categories(id),
    UNIQUE (name, parent_id)
);
CREATE TABLE IF NOT EXISTS price_history (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id   INTEGER NOT NULL REFERENCES products(id),
    field        TEXT NOT NULL,
    old_value    REAL,
    new_value    REAL,
    changed_at   TEXT NOT NULL,
    reason       TEXT
);
CREATE INDEX IF NOT EXISTS idx_price_history_product ON price_history(product_id, changed_at);
CREATE TABLE IF NOT EXISTS product_units (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id   INTEGER NOT NULL REFERENCES products(id),
    unit_name    TEXT NOT NULL,          -- e.g. "case", "pack of 6"
    factor       REAL NOT NULL CHECK (factor > 0),   -- base units in one of these
    barcode      TEXT,
    UNIQUE (product_id, unit_name)
);
CREATE TABLE IF NOT EXISTS stock_adjustment_requests (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id    INTEGER NOT NULL REFERENCES products(id),
    batch_id      INTEGER REFERENCES stock_batches(id),
    qty_change    REAL NOT NULL,
    reason        TEXT NOT NULL,
    value         REAL NOT NULL DEFAULT 0,
    requested_by  INTEGER REFERENCES staff(id),
    requested_at  TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'pending',   -- pending | approved | rejected
    decided_by    INTEGER REFERENCES staff(id),
    decided_at    TEXT
);

-- Phase 5: purchasing
CREATE TABLE IF NOT EXISTS purchase_orders (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    po_no          TEXT UNIQUE NOT NULL,
    supplier_id    INTEGER NOT NULL REFERENCES suppliers(id),
    status         TEXT NOT NULL DEFAULT 'draft',   -- draft | approved | partial | received | cancelled
    created_at     TEXT NOT NULL,
    created_by     INTEGER REFERENCES staff(id),
    approved_by    INTEGER REFERENCES staff(id),
    approved_at    TEXT,
    expected_date  TEXT,
    note           TEXT
);
CREATE TABLE IF NOT EXISTS purchase_order_items (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    po_id         INTEGER NOT NULL REFERENCES purchase_orders(id),
    product_id    INTEGER NOT NULL REFERENCES products(id),
    qty_ordered   REAL NOT NULL CHECK (qty_ordered > 0),
    unit_cost     REAL NOT NULL DEFAULT 0,
    qty_received  REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_po_items_po ON purchase_order_items(po_id);

-- Phase 6: customers
CREATE TABLE IF NOT EXISTS customer_prices (
    customer_id  INTEGER NOT NULL REFERENCES customers(id),
    product_id   INTEGER NOT NULL REFERENCES products(id),
    price        REAL NOT NULL CHECK (price >= 0),
    updated_at   TEXT NOT NULL,
    PRIMARY KEY (customer_id, product_id)
);

-- 3.2: starting guesses for shelf life by word in a product's category/name (expiry.py)
CREATE TABLE IF NOT EXISTS shelf_life_defaults (
    keyword     TEXT PRIMARY KEY,
    days        INTEGER NOT NULL CHECK (days > 0),
    sort_order  INTEGER NOT NULL DEFAULT 0
);

-- 3.2: personal-offer experiments with a control group (intelligence/experiments.py)
CREATE TABLE IF NOT EXISTS offer_experiments (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    name           TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    starts_at      TEXT NOT NULL,
    ends_at        TEXT NOT NULL,
    control_share  REAL NOT NULL,
    seed           INTEGER NOT NULL,
    created_by     INTEGER REFERENCES staff(id),
    note           TEXT
);
CREATE TABLE IF NOT EXISTS offer_assignments (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    experiment_id  INTEGER NOT NULL REFERENCES offer_experiments(id),
    customer_id    INTEGER NOT NULL REFERENCES customers(id),
    grp            TEXT NOT NULL CHECK (grp IN ('offer','control')),
    product_id     INTEGER NOT NULL REFERENCES products(id),
    segment        TEXT,
    percent        REAL,
    rule_id        INTEGER REFERENCES promotion_rules(id),
    UNIQUE (experiment_id, customer_id)
);
CREATE INDEX IF NOT EXISTS idx_offer_assign_exp ON offer_assignments(experiment_id, grp);

-- 3.2: record of customer data erased on request (PDPA) - no personal data kept here
CREATE TABLE IF NOT EXISTS customer_erasures (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id  INTEGER NOT NULL,
    erased_at    TEXT NOT NULL,
    staff_id     INTEGER REFERENCES staff(id),
    reason       TEXT
);

-- 3.3: the till sold a pack the records didn't expect (customer picked an
-- older pack from the back, or an old printed price) -> shelf check (shelf.py)
CREATE TABLE IF NOT EXISTS shelf_signals (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id   INTEGER NOT NULL REFERENCES products(id),
    at           TEXT NOT NULL,
    kind         TEXT NOT NULL,
    detail       TEXT,
    invoice_id   INTEGER REFERENCES invoices(id),
    resolved_at  TEXT,
    resolved_by  INTEGER REFERENCES staff(id)
);
CREATE INDEX IF NOT EXISTS idx_shelf_signals_open ON shelf_signals(product_id, resolved_at);

-- 3.4: stock in other places (store room, warehouse); the shop floor holds the rest (stock_ext.py)
CREATE TABLE IF NOT EXISTS stock_locations (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    name    TEXT NOT NULL UNIQUE,
    kind    TEXT NOT NULL DEFAULT 'store',
    active  INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS stock_location_qty (
    product_id   INTEGER NOT NULL REFERENCES products(id),
    location_id  INTEGER NOT NULL REFERENCES stock_locations(id),
    qty          REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (product_id, location_id)
);
CREATE TABLE IF NOT EXISTS stock_transfers (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    at                TEXT NOT NULL,
    product_id        INTEGER NOT NULL REFERENCES products(id),
    from_location_id  INTEGER REFERENCES stock_locations(id),
    to_location_id    INTEGER REFERENCES stock_locations(id),
    qty               REAL NOT NULL,
    staff_id          INTEGER REFERENCES staff(id),
    note              TEXT
);
-- 3.4: customer orders that reserve stock
CREATE TABLE IF NOT EXISTS customer_orders (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id  INTEGER REFERENCES customers(id),
    created_at   TEXT NOT NULL,
    due_date     TEXT,
    status       TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','fulfilled','cancelled')),
    note         TEXT,
    staff_id     INTEGER REFERENCES staff(id),
    closed_at    TEXT,
    invoice_id   INTEGER REFERENCES invoices(id)
);
CREATE TABLE IF NOT EXISTS customer_order_items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id    INTEGER NOT NULL REFERENCES customer_orders(id),
    product_id  INTEGER NOT NULL REFERENCES products(id),
    qty         REAL NOT NULL
);
-- 3.4: paying suppliers for consignment stock that has been sold
CREATE TABLE IF NOT EXISTS consignment_settlements (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    supplier_id  INTEGER NOT NULL REFERENCES suppliers(id),
    amount       REAL NOT NULL,
    method       TEXT NOT NULL,
    at           TEXT NOT NULL,
    staff_id     INTEGER REFERENCES staff(id),
    note         TEXT
);
-- 3.4: money actually paid in by the bank / card company / LankaQR provider (finance.py)
CREATE TABLE IF NOT EXISTS payment_settlements (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    method           TEXT NOT NULL,
    period_from      TEXT NOT NULL,
    period_to        TEXT NOT NULL,
    amount_received  REAL NOT NULL,
    fees             REAL NOT NULL DEFAULT 0,
    reference        TEXT,
    at               TEXT NOT NULL,
    staff_id         INTEGER REFERENCES staff(id),
    note             TEXT
);
-- 3.4: closed accounting periods - nothing dated inside them can change
CREATE TABLE IF NOT EXISTS financial_periods (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    period_from    TEXT NOT NULL,
    period_to      TEXT NOT NULL,
    closed_at      TEXT NOT NULL,
    closed_by      INTEGER REFERENCES staff(id),
    note           TEXT,
    reopened_at    TEXT,
    reopened_by    INTEGER REFERENCES staff(id),
    reopen_reason  TEXT
);
-- 3.4: customer feedback (crm.py)
CREATE TABLE IF NOT EXISTS customer_feedback (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id  INTEGER REFERENCES customers(id),
    invoice_id   INTEGER REFERENCES invoices(id),
    rating       INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
    topic        TEXT,
    comment      TEXT,
    at           TEXT NOT NULL,
    staff_id     INTEGER REFERENCES staff(id)
);
-- 3.4: voucher balance changes wait for the Owner's approval
CREATE TABLE IF NOT EXISTS voucher_adjustments (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    voucher_id    INTEGER NOT NULL REFERENCES vouchers(id),
    amount_change REAL NOT NULL,
    reason        TEXT NOT NULL,
    requested_by  INTEGER REFERENCES staff(id),
    requested_at  TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected')),
    decided_by    INTEGER REFERENCES staff(id),
    decided_at    TEXT
);
-- 3.4: background jobs and backup restore checks (reliability.py)
CREATE TABLE IF NOT EXISTS task_runs (
    name        TEXT PRIMARY KEY,
    last_start  TEXT,
    last_end    TEXT,
    last_ok     INTEGER,
    last_error  TEXT,
    runs        INTEGER NOT NULL DEFAULT 0,
    failures    INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS backup_checks (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    at           TEXT NOT NULL,
    backup_file  TEXT NOT NULL,
    ok           INTEGER NOT NULL,
    detail       TEXT
);

-- Phase 9: hardware / deployment settings, one row per key
CREATE TABLE IF NOT EXISTS app_settings (
    key    TEXT PRIMARY KEY,
    value  TEXT
);
"""

# (table, column, declaration) - added only when missing.
COLUMNS = [
    # Phase 1
    ("invoices", "bill_discount", "REAL NOT NULL DEFAULT 0"),
    ("invoices", "discount_reason", "TEXT"),
    ("invoice_items", "list_price", "REAL"),            # price before a manual override, NULL if none
    ("invoice_items", "override_reason", "TEXT"),
    ("invoice_items", "promotion_id", "INTEGER"),       # Phase 3
    ("invoice_payments", "reference", "TEXT"),
    ("products", "min_price", "REAL NOT NULL DEFAULT 0"),
    ("credit_notes", "cash_refund", "REAL"),            # money out of the drawer for this return
    ("credit_notes", "credit_reduced", "REAL"),
    ("credit_notes", "redeemed_back", "REAL"),
    ("shop_settings", "block_below_cost", "INTEGER NOT NULL DEFAULT 0"),
    ("shop_settings", "cash_out_approval_over", "REAL NOT NULL DEFAULT 0"),
    # Phase 3
    ("customers", "birthday", "TEXT"),                 # "MM-DD" or "YYYY-MM-DD"
    ("customers", "tier", "TEXT"),
    # Phase 4
    ("products", "brand_id", "INTEGER"),
    ("products", "category_id", "INTEGER"),
    ("products", "max_stock", "REAL NOT NULL DEFAULT 0"),
    ("products", "image_path", "TEXT"),
    ("stock_batches", "mfg_date", "TEXT"),
    ("shop_settings", "adjustment_approval_over", "REAL NOT NULL DEFAULT 0"),
    # Phase 5
    ("purchases", "po_id", "INTEGER"),
    ("shop_settings", "purchase_approval_over", "REAL NOT NULL DEFAULT 0"),
    # 3.2: expiry handling
    ("products", "shelf_life_days", "INTEGER"),
    ("stock_batches", "expiry_source", "TEXT"),
    ("stock_batches", "lot_no", "TEXT"),
    ("waste_events", "found_by", "TEXT"),
    # 3.3: price printed on the packs of a batch (MRP) - the till never charges more
    ("stock_batches", "marked_price", "REAL"),
    # 3.4
    ("purchases", "supplier_invoice_amount", "REAL"),
    ("customers", "referred_by", "INTEGER"),
    ("customers", "whatsapp_consent", "INTEGER NOT NULL DEFAULT 0"),
    ("vouchers", "batch_ref", "TEXT"),
    ("vouchers", "company", "TEXT"),       # 'staff' (write-off) or 'expiry_check' (3.2)
    # Phase 6
    ("customers", "category", "TEXT"),
    ("customers", "member_code", "TEXT"),
    ("customers", "marketing_consent", "INTEGER NOT NULL DEFAULT 0"),
    ("customers", "consent_at", "TEXT"),
    ("customers", "email", "TEXT"),
]

INDEXES = [
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_customers_member_code ON customers(member_code) WHERE member_code IS NOT NULL",
]

DEFAULT_TIERS = [
    # name, 12-month spend (LKR), points multiplier, birthday points, order
    ("silver", 25000, 1.0, 50, 1),
    ("gold", 100000, 1.25, 100, 2),
    ("platinum", 300000, 1.5, 200, 3),
]


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def apply(conn: sqlite3.Connection) -> None:
    conn.executescript(TABLES)
    for table, column, decl in COLUMNS:
        if _table_exists(conn, table) and column not in _columns(conn, table):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
    for sql in INDEXES:
        conn.execute(sql)
    for f in ("cost_price", "cash_price", "credit_price", "wholesale_price"):
        conn.execute(
            f"""CREATE TRIGGER IF NOT EXISTS trg_price_history_{f} AFTER UPDATE OF {f} ON products
                WHEN OLD.{f} IS NOT NEW.{f}
                BEGIN
                    INSERT INTO price_history (product_id, field, old_value, new_value, changed_at)
                    VALUES (NEW.id, '{f}', OLD.{f}, NEW.{f}, strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime'));
                END""")
    if _table_exists(conn, "purchases"):
        _unique_supplier_invoice(conn)
    if conn.execute("SELECT COUNT(*) FROM loyalty_tiers").fetchone()[0] == 0:
        conn.executemany(
            "INSERT INTO loyalty_tiers (name, min_spend_12m, points_multiplier, birthday_points, sort_order) "
            "VALUES (?,?,?,?,?)", DEFAULT_TIERS)
    from . import expiry, permissions
    permissions.seed_role_permissions(conn)
    expiry.seed_defaults(conn)
    conn.commit()


def _unique_supplier_invoice(conn: sqlite3.Connection) -> None:
    """Block the same supplier invoice number being entered twice for one
    supplier (Phase 5). Existing duplicates, if any, are left alone and the
    index is skipped - the purchasing code still checks before saving."""
    cols = _columns(conn, "purchases")
    if not {"supplier_id", "supplier_invoice_no"} <= cols:
        return
    dup = conn.execute(
        """SELECT 1 FROM purchases WHERE supplier_invoice_no IS NOT NULL AND TRIM(supplier_invoice_no) <> ''
           GROUP BY supplier_id, UPPER(TRIM(supplier_invoice_no)) HAVING COUNT(*) > 1 LIMIT 1"""
    ).fetchone()
    if dup is None:
        conn.execute(
            """CREATE UNIQUE INDEX IF NOT EXISTS idx_purchase_supplier_invoice
               ON purchases(supplier_id, supplier_invoice_no)
               WHERE supplier_invoice_no IS NOT NULL AND TRIM(supplier_invoice_no) <> ''"""
        )
