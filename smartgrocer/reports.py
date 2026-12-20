"""
SmartGrocer - reports, dashboard KPIs, and the extra value-add features
that round the system out into something a shop owner would actually use
day to day (low-stock alerts, cashier reconciliation, CSV export, backup).
"""

from __future__ import annotations

import csv
import shutil
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path


def dashboard_kpis(conn: sqlite3.Connection, as_of: date | None = None) -> dict:
    # NOTE ON PERFORMANCE: every comparison below is against the raw
    # `datetime`/`expiry_date` columns (e.g. `datetime >= ? AND datetime < ?`)
    # rather than wrapping the column in date(...). SQLite can only use
    # idx_invoices_datetime / idx_batches_expiry when the column is compared
    # directly - wrapping it in a function forces a full table scan on every
    # dashboard load, which is the main reason the app felt sluggish once
    # there were months of transaction history. Boundaries are computed once
    # in Python instead.
    as_of = as_of or date.today()
    today = as_of.isoformat()
    tomorrow = (as_of + timedelta(days=1)).isoformat()
    seven_days_out = (as_of + timedelta(days=7)).isoformat()
    thirty_days_ago = (as_of - timedelta(days=30)).isoformat()

    today_sales = conn.execute(
        "SELECT COALESCE((SUM(net_total_cents)/100.0),0) v, COUNT(*) n FROM invoices "
        "WHERE datetime >= ? AND datetime < ? AND voided=0",
        (today, tomorrow),
    ).fetchone()

    margin_row = conn.execute(
        """SELECT COALESCE((SUM(ii.line_total_cents)/100.0),0) rev,
                  COALESCE(SUM(ii.qty * COALESCE(b.cost_price, p.cost_price)),0) cost
           FROM invoice_items ii JOIN invoices i ON i.id = ii.invoice_id
           JOIN products p ON p.id = ii.product_id
           LEFT JOIN stock_batches b ON b.id = ii.batch_id
           WHERE i.datetime >= ? AND i.datetime < ? AND i.voided=0""",
        (today, tomorrow),
    ).fetchone()
    gross_margin_pct = (
        round(100 * (margin_row["rev"] - margin_row["cost"]) / margin_row["rev"], 1)
        if margin_row["rev"] else 0.0
    )

    low_stock = conn.execute(
        """SELECT COUNT(*) c FROM (
             SELECT p.id, p.reorder_level, COALESCE(SUM(b.qty_remaining),0) stock
             FROM products p LEFT JOIN stock_batches b ON b.product_id = p.id
             WHERE p.active=1 GROUP BY p.id HAVING stock < p.reorder_level)"""
    ).fetchone()["c"]

    expiring_7d = conn.execute(
        """SELECT COUNT(*) c FROM stock_batches
           WHERE qty_remaining>0 AND expiry_date IS NOT NULL AND expiry_date <= ? AND COALESCE(expiry_source,'') <> 'default'""",
        (seven_days_out,),
    ).fetchone()["c"]

    top_seller = conn.execute(
        """SELECT p.name_en, SUM(ii.qty) q FROM invoice_items ii
           JOIN invoices i ON i.id = ii.invoice_id JOIN products p ON p.id = ii.product_id
           WHERE i.voided=0 AND i.datetime >= ?
           GROUP BY p.id ORDER BY q DESC LIMIT 1""",
        (thirty_days_ago,),
    ).fetchone()

    total_waste_value = conn.execute("SELECT COALESCE((SUM(value_lost_cents)/100.0),0) v FROM waste_events").fetchone()["v"]

    return {
        "date": today,
        "today_sales_total": round(today_sales["v"], 2),
        "today_invoice_count": today_sales["n"],
        "today_gross_margin_pct": gross_margin_pct,
        "low_stock_count": low_stock,
        "expiring_within_7_days": expiring_7d,
        "top_seller_30d": top_seller["name_en"] if top_seller else None,
        "historical_waste_value_lkr": round(total_waste_value, 2),
    }


def daily_sales_summary(conn: sqlite3.Connection, day: date) -> list[sqlite3.Row]:
    start, end = day.isoformat(), (day + timedelta(days=1)).isoformat()
    return conn.execute(
        """SELECT p.name_en, SUM(ii.qty) qty, (SUM(ii.line_total_cents)/100.0) revenue
           FROM invoice_items ii JOIN invoices i ON i.id=ii.invoice_id JOIN products p ON p.id=ii.product_id
           WHERE i.datetime >= ? AND i.datetime < ? AND i.voided=0 GROUP BY p.id ORDER BY revenue DESC""",
        (start, end),
    ).fetchall()


def best_sellers(conn: sqlite3.Connection, days: int = 30, top_n: int = 15) -> list[sqlite3.Row]:
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    return conn.execute(
        """SELECT p.id AS product_id, p.name_en, p.category, SUM(ii.qty) qty, (SUM(ii.line_total_cents)/100.0) revenue
           FROM invoice_items ii JOIN invoices i ON i.id=ii.invoice_id JOIN products p ON p.id=ii.product_id
           WHERE i.voided=0 AND i.datetime >= ?
           GROUP BY p.id ORDER BY revenue DESC LIMIT ?""",
        (cutoff, top_n),
    ).fetchall()


def customer_top_items(conn: sqlite3.Connection, customer_id: int, top_n: int = 12) -> list[sqlite3.Row]:
    """A loyalty customer's own most-bought products, all-time (by
    quantity, not revenue - "what do they usually buy", not "what did
    they spend the most on"). Used by the POS screen's Quick Items panel
    once that customer is identified at checkout, in place of the
    shop-wide best_sellers list above."""
    return conn.execute(
        """SELECT p.id AS product_id, p.name_en, p.category, SUM(ii.qty) qty, (SUM(ii.line_total_cents)/100.0) revenue
           FROM invoice_items ii JOIN invoices i ON i.id=ii.invoice_id JOIN products p ON p.id=ii.product_id
           WHERE i.voided=0 AND i.customer_id=?
           GROUP BY p.id ORDER BY qty DESC LIMIT ?""",
        (customer_id, top_n),
    ).fetchall()


def stock_summary(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """SELECT p.id, p.code, p.name_en, p.category, p.reorder_level,
                  COALESCE(SUM(b.qty_remaining),0) on_hand
           FROM products p LEFT JOIN stock_batches b ON b.product_id = p.id
           WHERE p.active=1 GROUP BY p.id ORDER BY p.category, p.name_en"""
    ).fetchall()
    return [dict(r) | {"below_reorder": r["on_hand"] < r["reorder_level"]} for r in rows]


def low_stock_alert(conn: sqlite3.Connection) -> list[dict]:
    return [r for r in stock_summary(conn) if r["below_reorder"]]


def cashier_daily_statement(conn: sqlite3.Connection, staff_id: int, day: date) -> dict:
    start, end = day.isoformat(), (day + timedelta(days=1)).isoformat()
    rows = conn.execute(
        """SELECT payment_type, COUNT(*) n, COALESCE((SUM(net_total_cents)/100.0),0) total
           FROM invoices WHERE staff_id=? AND datetime >= ? AND datetime < ? AND voided=0
           GROUP BY payment_type""",
        (staff_id, start, end),
    ).fetchall()
    staff = conn.execute("SELECT name FROM staff WHERE id=?", (staff_id,)).fetchone()
    breakdown = {r["payment_type"]: {"count": r["n"], "total": r["total"]} for r in rows}
    return {
        "staff_name": staff["name"] if staff else "Unknown",
        "date": day.isoformat(),
        "by_payment_type": breakdown,
        "grand_total": round(sum(v["total"] for v in breakdown.values()), 2),
        "invoice_count": sum(v["count"] for v in breakdown.values()),
    }


def credit_outstanding_summary(conn: sqlite3.Connection) -> list[dict]:
    """One row per customer who currently owes money - the 'Credit Customer
    Statement' / 'Avl. Credit Limit' style report from the sample POS system,
    at a glance rather than per-customer."""
    rows = conn.execute(
        """SELECT name, phone, credit_limit, credit_balance,
                  ROUND(credit_limit - credit_balance, 2) AS available_credit
           FROM customers WHERE active=1 AND credit_balance > 0
           ORDER BY credit_balance DESC"""
    ).fetchall()
    return [dict(r) for r in rows]


def returns_summary(conn: sqlite3.Connection, days: int = 30) -> list[dict]:
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    rows = conn.execute(
        """SELECT p.name_en, p.category, COUNT(*) events, SUM(r.qty) qty, (SUM(r.refund_amount_cents)/100.0) refunded
           FROM returns r JOIN products p ON p.id = r.product_id
           WHERE r.returned_at >= ?
           GROUP BY p.id ORDER BY refunded DESC""",
        (cutoff,),
    ).fetchall()
    return [dict(r) for r in rows]


def waste_summary(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """SELECT p.name_en, p.category, COUNT(*) events, SUM(w.qty_wasted) qty,
                  (SUM(w.value_lost_cents)/100.0) value_lost
           FROM waste_events w JOIN products p ON p.id = w.product_id
           GROUP BY p.id ORDER BY value_lost DESC"""
    ).fetchall()
    return [dict(r) for r in rows]


def export_csv(rows: list[dict], out_path: str | Path) -> str:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        out_path.write_text("")
        return str(out_path)
    with open(out_path, "w", newline="", encoding="utf-8-sig") as f:  # utf-8-sig so Excel shows Sinhala correctly
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    return str(out_path)


def _verify_sqlite_file(path: str | Path) -> None:
    """Raise ValueError unless `path` is a readable, uncorrupted SmartGrocer database."""
    try:
        check = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
        try:
            result = check.execute("PRAGMA integrity_check").fetchone()[0]
            has_invoices = check.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='invoices'"
            ).fetchone()
        finally:
            check.close()
    except sqlite3.DatabaseError as e:
        raise ValueError(f"{Path(path).name} is not a readable database ({e}).") from e
    if result != "ok":
        raise ValueError(f"{Path(path).name} failed its integrity check: {result}")
    if not has_invoices:
        raise ValueError(f"{Path(path).name} is not a SmartGrocer database.")


def backup_database(db_path: str | Path, backup_dir: str | Path, prefix: str = "smartgrocer_backup") -> str:
    """Make a consistent copy of the live database and check it.

    Uses SQLite's online backup API rather than copying the file: with WAL
    mode the most recent sales can still be sitting in the separate -wal
    file, so a plain file copy can silently miss them. The backup API reads
    through SQLite itself and includes everything committed so far, even
    while tills keep selling. The finished copy is integrity-checked; a bad
    copy is deleted and an error raised, so a "successful" backup is always
    one that can actually be restored."""
    db_path = Path(db_path)
    backup_dir = Path(backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = backup_dir / f"{prefix}_{stamp}.db"
    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(dest))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    try:
        _verify_sqlite_file(dest)
    except ValueError:
        dest.unlink(missing_ok=True)
        raise
    return str(dest)


AUTO_BACKUP_PREFIX = "auto_backup"


def auto_backup_if_due(db_path: str | Path, backup_dir: str | Path, *, every_hours: int = 24,
                       keep: int = 30) -> str | None:
    """Daily automatic backup (gui/app.py calls this at start-up and every
    few hours). Does nothing if the newest automatic backup is younger than
    `every_hours`; keeps only the newest `keep` automatic backups so the
    folder doesn't grow forever. Manual backups are never deleted.
    Returns the new backup's path, or None if none was due."""
    backup_dir = Path(backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    existing = sorted(backup_dir.glob(f"{AUTO_BACKUP_PREFIX}_*.db"))
    if existing:
        age_hours = (datetime.now().timestamp() - existing[-1].stat().st_mtime) / 3600
        if age_hours < every_hours:
            return None
    path = backup_database(db_path, backup_dir, prefix=AUTO_BACKUP_PREFIX)
    for old in sorted(backup_dir.glob(f"{AUTO_BACKUP_PREFIX}_*.db"))[:-keep]:
        try:
            old.unlink()
        except OSError:
            pass
    copy_backup_offsite(db_path, path)
    return path


def copy_backup_offsite(db_path: str | Path, backup_file: str | Path, keep: int = 14) -> str | None:
    """3.0: copy a FINISHED backup file to the folder the Owner chose
    (app_settings.backup_copy_dir - a USB stick or a synced cloud folder).
    Only the finished copy goes there; the live database never runs from
    that folder. Returns the copy's path, or None when no folder is set or
    it isn't reachable (the local backup is still there)."""
    import shutil
    try:
        c = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)
        try:
            row = c.execute("SELECT value FROM app_settings WHERE key='backup_copy_dir'").fetchone()
        finally:
            c.close()
    except sqlite3.Error:
        return None
    folder = Path(row[0]) if row and row[0] else None
    if folder is None or not folder.exists():
        return None
    try:
        target = folder / Path(backup_file).name
        shutil.copy2(backup_file, target)
        for old in sorted(folder.glob(f"{AUTO_BACKUP_PREFIX}_*.db"))[:-keep]:
            old.unlink(missing_ok=True)
        return str(target)
    except OSError:
        return None


def last_backup_time(backup_dir: str | Path) -> datetime | None:
    files = list(Path(backup_dir).glob("*.db")) if Path(backup_dir).exists() else []
    if not files:
        return None
    return datetime.fromtimestamp(max(f.stat().st_mtime for f in files))


def restore_database(backup_file: str | Path, db_path: str | Path) -> str:
    """Replace the database's contents with a backup's - safely.

    1. The backup is integrity-checked first; a damaged backup is refused.
    2. The current database is backed up first (pre_restore_...), so a
       restore can itself be undone.
    3. The contents are written through SQLite's backup API, not by
       overwriting the file, so the -wal file and any open connection stay
       consistent. Close the app on every other till before restoring.
    Returns the path of the safety copy of the database that was replaced."""
    backup_file = Path(backup_file)
    db_path = Path(db_path)
    _verify_sqlite_file(backup_file)
    safety = backup_database(db_path, db_path.parent / "pre_restore", prefix="pre_restore") if db_path.exists() else ""
    src = sqlite3.connect(str(backup_file))
    dst = sqlite3.connect(str(db_path))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    _verify_sqlite_file(db_path)
    return safety


# --------------------------------------------------------------------------- #
# Encrypted backups (Phase 10, Dec 2026) - for copies that leave the shop
# (USB drive, Google Drive, OneDrive). AES (Fernet: AES-128-CBC + HMAC) with a
# key made from the Owner's passphrase (PBKDF2-SHA256, 390,000 rounds, random
# salt). Without the passphrase the file is useless - and so is a lost
# passphrase: write it down and keep it safe.
# --------------------------------------------------------------------------- #

_ENC_MAGIC = b"SGBAK1"
_ENC_ROUNDS = 390_000


def _fernet(passphrase: str, salt: bytes):
    import base64

    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    if len(passphrase or "") < 8:
        raise ValueError("Use a passphrase of at least 8 characters.")
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=_ENC_ROUNDS)
    return Fernet(base64.urlsafe_b64encode(kdf.derive(passphrase.encode("utf-8"))))


def encrypted_backup(db_path: str | Path, dest_dir: str | Path, passphrase: str) -> str:
    """Make a checked backup and save it encrypted as <name>.sgbak in dest_dir."""
    import os
    import tempfile

    salt = os.urandom(16)
    f = _fernet(passphrase, salt)
    with tempfile.TemporaryDirectory() as tmp:
        plain = Path(backup_database(db_path, tmp))
        token = f.encrypt(plain.read_bytes())
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    out = dest_dir / (plain.stem + ".sgbak")
    out.write_bytes(_ENC_MAGIC + salt + token)
    return str(out)


def decrypt_backup(sgbak_file: str | Path, passphrase: str, dest_db: str | Path) -> str:
    """Turn a .sgbak back into a .db file (checked). Raises ValueError on a wrong passphrase."""
    from cryptography.fernet import InvalidToken

    data = Path(sgbak_file).read_bytes()
    if not data.startswith(_ENC_MAGIC):
        raise ValueError("That isn't a SmartGrocer encrypted backup.")
    salt, token = data[len(_ENC_MAGIC):len(_ENC_MAGIC) + 16], data[len(_ENC_MAGIC) + 16:]
    try:
        plain = _fernet(passphrase, salt).decrypt(token)
    except InvalidToken as e:
        raise ValueError("Wrong passphrase, or the file is damaged.") from e
    Path(dest_db).write_bytes(plain)
    _verify_sqlite_file(dest_db)
    return str(dest_db)
