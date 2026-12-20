"""Cloud database (SQLite file on the server's volume)."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sqlite3
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS shops (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    contact       TEXT,
    created_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS owners (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id       INTEGER NOT NULL REFERENCES shops(id),
    email         TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS branches (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id       INTEGER NOT NULL REFERENCES shops(id),
    code          TEXT NOT NULL,
    name          TEXT NOT NULL,
    device_key_hash TEXT,
    last_seen     TEXT,
    app_version   TEXT,
    UNIQUE (shop_id, code)
);
CREATE TABLE IF NOT EXISTS sales_days (
    branch_id     INTEGER NOT NULL REFERENCES branches(id),
    day           TEXT NOT NULL,
    bills         INTEGER NOT NULL,
    net_cents     INTEGER NOT NULL,
    by_method     TEXT,
    updated_at    TEXT NOT NULL,
    PRIMARY KEY (branch_id, day)
);
CREATE TABLE IF NOT EXISTS product_days (
    branch_id     INTEGER NOT NULL REFERENCES branches(id),
    day           TEXT NOT NULL,
    code          TEXT NOT NULL,
    name          TEXT,
    units         REAL NOT NULL,
    net_cents     INTEGER NOT NULL,
    PRIMARY KEY (branch_id, day, code)
);
CREATE TABLE IF NOT EXISTS stock_levels (
    branch_id     INTEGER NOT NULL REFERENCES branches(id),
    code          TEXT NOT NULL,
    name          TEXT,
    qty           REAL NOT NULL,
    reorder_level REAL,
    updated_at    TEXT NOT NULL,
    PRIMARY KEY (branch_id, code)
);
CREATE TABLE IF NOT EXISTS alerts (
    branch_id     INTEGER NOT NULL REFERENCES branches(id),
    level         TEXT NOT NULL,
    text          TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS transfers (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id       INTEGER NOT NULL REFERENCES shops(id),
    from_branch   INTEGER NOT NULL REFERENCES branches(id),
    to_branch     INTEGER NOT NULL REFERENCES branches(id),
    code          TEXT NOT NULL,
    name          TEXT,
    qty           REAL NOT NULL,
    status        TEXT NOT NULL DEFAULT 'requested' CHECK (status IN ('requested','shipped','received','cancelled')),
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    note          TEXT
);
CREATE TABLE IF NOT EXISTS plans (
    code          TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    months        INTEGER NOT NULL,
    price_cents   INTEGER NOT NULL,
    max_branches  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS licences (
    shop_id       INTEGER PRIMARY KEY REFERENCES shops(id),
    plan          TEXT NOT NULL REFERENCES plans(code),
    valid_until   TEXT NOT NULL,
    max_branches  INTEGER NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS payments (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id       INTEGER NOT NULL REFERENCES shops(id),
    source        TEXT NOT NULL CHECK (source IN ('bank_transfer','payhere','other')),
    reference     TEXT NOT NULL,
    order_id      TEXT,
    amount_cents  INTEGER NOT NULL,
    plan          TEXT,
    status        TEXT NOT NULL,
    raw           TEXT,
    at            TEXT NOT NULL,
    UNIQUE (source, reference)
);
CREATE TABLE IF NOT EXISTS audit (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    at            TEXT NOT NULL,
    who           TEXT NOT NULL,
    action        TEXT NOT NULL,
    detail        TEXT
);
"""

DEFAULT_PLANS = [
    # code, name, months, price (cents) - edit in the admin page; these are placeholders
    ("monthly", "Monthly", 1, 0, 3),
    ("yearly", "Yearly", 12, 0, 3),
]


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path: str) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    c = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA foreign_keys=ON")
    c.executescript(SCHEMA)
    if c.execute("SELECT COUNT(*) FROM plans").fetchone()[0] == 0:
        c.executemany("INSERT INTO plans (code, name, months, price_cents, max_branches) VALUES (?,?,?,?,?)",
                      DEFAULT_PLANS)
    return c


def log(c, who: str, action: str, detail: str = "") -> None:
    c.execute("INSERT INTO audit (at, who, action, detail) VALUES (?,?,?,?)", (now(), who, action, detail[:500]))


# --- passwords and device keys (stdlib only) -------------------------------

def hash_password(password: str) -> str:
    if len(password or "") < 8:
        raise ValueError("Passwords must be at least 8 characters.")
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return "scrypt$" + salt.hex() + "$" + h.hex()


def check_password(password: str, stored: str) -> bool:
    try:
        _alg, salt, h = stored.split("$")
        got = hashlib.scrypt((password or "").encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(got.hex(), h)
    except (ValueError, AttributeError):
        return False


def new_device_key() -> str:
    return "sgk_" + secrets.token_urlsafe(32)


def key_hash(key: str) -> str:
    return hashlib.sha256((key or "").encode()).hexdigest()
