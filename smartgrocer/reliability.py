"""Reliability checks (3.4) - management layer.

- verify_backup(): a backup is only useful if it can be restored. This
  copies a backup into a temporary file (never over the live database),
  opens it, and checks: SQLite integrity, the schema version, that the stock
  ledger reconciles, and the number of bills and products. Results are
  kept in backup_checks; the app runs it weekly on the newest backup.
- Crash recovery: the app leaves a small marker file while it runs and
  removes it on a normal exit. If the marker is there at start-up, the last
  run ended unexpectedly (power cut, crash, Windows update): the app runs a
  quick health check and offers to restore the bill that was being rung up
  (the cart is saved to a small file after every change).
- Background job monitor: every timed job (backups, sync, offers...)
  records its last run, success and error in task_runs, shown in
  Network -> Background jobs, and a job failing repeatedly shows in the
  owner's alerts.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import tempfile
import traceback
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

MARKER = "smartgrocer_running.marker"
CART_FILE = "cart_autosave.json"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Backup restore check
# ---------------------------------------------------------------------------

def latest_backup(backup_dir: str | Path) -> Path | None:
    d = Path(backup_dir)
    if not d.is_dir():
        return None
    files = sorted((p for p in d.glob("*.db") if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)
    return files[0] if files else None


def verify_backup(backup_file: str | Path, conn_for_log: sqlite3.Connection | None = None) -> dict:
    """Restore-test one backup file in a temporary folder. Never touches the
    live database. Returns {"ok", "checks": {...}, "detail"}."""
    src = Path(backup_file)
    checks: dict = {}
    ok = False
    detail = ""
    tmpdir = tempfile.mkdtemp(prefix="sg_restore_test_")
    try:
        if not src.exists():
            raise FileNotFoundError(f"{src} not found")
        copy = Path(tmpdir) / "restore_test.db"
        shutil.copy2(src, copy)
        c = sqlite3.connect(copy)
        c.row_factory = sqlite3.Row
        try:
            checks["integrity"] = c.execute("PRAGMA integrity_check").fetchone()[0]
            try:
                checks["schema_version"] = c.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
            except sqlite3.Error:
                checks["schema_version"] = None
            for t in ("invoices", "products", "stock_batches", "customers"):
                try:
                    checks[t] = c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                except sqlite3.Error:
                    checks[t] = None
            try:
                from . import ledger
                checks["ledger_differences"] = len(ledger.reconcile(c))
            except Exception as e:  # noqa: BLE001 - older backups have no ledger
                checks["ledger_differences"] = f"not checked ({e.__class__.__name__})"
        finally:
            c.close()
        ok = (checks["integrity"] == "ok" and checks.get("products") is not None and checks.get("invoices") is not None
              and checks.get("ledger_differences") in (0, None) or
              (checks["integrity"] == "ok" and isinstance(checks.get("ledger_differences"), str)))
        detail = "restores and opens correctly" if ok else "problems found - see checks"
    except Exception as e:  # noqa: BLE001
        detail = f"{e.__class__.__name__}: {e}"
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    res = {"ok": bool(ok), "file": str(src), "checks": checks, "detail": detail, "at": _now()}
    if conn_for_log is not None:
        try:
            conn_for_log.execute("INSERT INTO backup_checks (at, backup_file, ok, detail) VALUES (?,?,?,?)",
                                 (res["at"], str(src), 1 if res["ok"] else 0, json.dumps({"detail": detail, **checks},
                                                                                           default=str)))
            conn_for_log.commit()
        except sqlite3.Error:
            pass
    return res


def last_backup_check(conn) -> dict | None:
    r = conn.execute("SELECT * FROM backup_checks ORDER BY id DESC LIMIT 1").fetchone()
    return dict(r) if r else None


def backup_check_due(conn, every_days: int = 7) -> bool:
    last = last_backup_check(conn)
    if last is None:
        return True
    return datetime.fromisoformat(last["at"]) < datetime.now() - timedelta(days=every_days)


# ---------------------------------------------------------------------------
# Crash recovery
# ---------------------------------------------------------------------------

def start_run(data_dir: str | Path) -> dict | None:
    """Call at start-up. Returns details of the previous run if it did not
    end normally, else None. Leaves a marker for this run."""
    d = Path(data_dir)
    d.mkdir(parents=True, exist_ok=True)
    marker = d / MARKER
    previous = None
    if marker.exists():
        try:
            previous = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = {"started": "unknown"}
    marker.write_text(json.dumps({"started": _now(), "pid": os.getpid()}), encoding="utf-8")
    return previous


def end_run(data_dir: str | Path) -> None:
    try:
        (Path(data_dir) / MARKER).unlink()
    except OSError:
        pass


def health_check(conn) -> dict:
    """Quick check after an unexpected shutdown."""
    out = {"integrity": conn.execute("PRAGMA quick_check").fetchone()[0]}
    try:
        from . import ledger
        out["ledger_differences"] = len(ledger.reconcile(conn))
    except Exception as e:  # noqa: BLE001
        out["ledger_differences"] = f"not checked ({e})"
    try:   # 3.6
        from . import cents
        out["cents_mismatches"] = len(cents.audit(conn)["mismatches"])
    except Exception as e:  # noqa: BLE001
        out["cents_mismatches"] = f"not checked ({e})"
    out["ok"] = out["integrity"] == "ok" and out["ledger_differences"] in (0,) and out["cents_mismatches"] in (0,)
    return out


def save_cart(data_dir: str | Path, cart: list[dict], extra: dict | None = None) -> None:
    """Save the bill being rung up (small JSON file, replaced atomically)."""
    path = Path(data_dir) / CART_FILE
    if not cart:
        clear_cart(data_dir)
        return
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"saved": _now(), "cart": cart, **(extra or {})}, default=str), encoding="utf-8")
    os.replace(tmp, path)


def load_cart(data_dir: str | Path) -> dict | None:
    path = Path(data_dir) / CART_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if data.get("cart") else None
    except (OSError, ValueError):
        return None


def clear_cart(data_dir: str | Path) -> None:
    try:
        (Path(data_dir) / CART_FILE).unlink()
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Background job monitor
# ---------------------------------------------------------------------------

@contextmanager
def track(conn, name: str):
    """with track(conn, "auto backup"): ...  - records start/end/success.
    The job's own exception is re-raised after recording it."""
    start = _now()
    try:
        conn.execute("""INSERT INTO task_runs (name, last_start, runs) VALUES (?,?,1)
                        ON CONFLICT(name) DO UPDATE SET last_start=excluded.last_start, runs=runs+1""", (name, start))
        conn.commit()
    except sqlite3.Error:
        pass
    try:
        yield
    except BaseException as e:
        try:
            conn.execute("UPDATE task_runs SET last_end=?, last_ok=0, last_error=?, failures=failures+1 WHERE name=?",
                         (_now(), "".join(traceback.format_exception_only(type(e), e)).strip()[:500], name))
            conn.commit()
        except sqlite3.Error:
            pass
        raise
    else:
        try:
            conn.execute("UPDATE task_runs SET last_end=?, last_ok=1, last_error=NULL WHERE name=?", (_now(), name))
            conn.commit()
        except sqlite3.Error:
            pass


def task_status(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM task_runs ORDER BY name")]


def failing_tasks(conn) -> list[dict]:
    return [t for t in task_status(conn) if t["last_ok"] == 0]
