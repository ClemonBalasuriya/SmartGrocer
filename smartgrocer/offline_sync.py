"""
SmartGrocer - offline-first Cashier Till (Objective 6: "offline-first POS as
local queue + sync-on-reconnect", not a full multi-device conflict-resolution
system - see the PPRS plan for the scoping decision).

The problem this solves: today (see app.py before this module existed), a
Cashier Till that loses its network connection to the Main Till either
refuses to work, or - the fallback that was in place - silently opens a
throwaway local database with a warning that nothing rung up on it will
ever be merged back. Neither is acceptable for a real shop: Group K's
offline-first-POS literature (Nugraha/Somantri/Rofiqi; Dalupang) treats
"can this till keep selling through a network blip, and reconcile
automatically afterwards" as the whole point.

OfflineConnection is a drop-in replacement for netclient.RemoteConnection -
same .execute()/.executemany()/.commit()/.rollback()/.close()/.ping()
interface, so nothing in pos.py, staff.py, reports.py or any GUI screen
needs to know or care which one it's holding (exactly the design principle
netserver.py/netclient.py already established). It adds one thing on top:
when the Main Till can't be reached, instead of raising, it falls back to
a local SQLite "mirror" database (same schema as the shop's real one, via
db.SCHEMA) so the till keeps working, and queues every write it makes into
an outbox table so they can be replayed onto the Main Till once reconnected.

Design, and its deliberate limits:

- The mirror only ever holds a *fresh snapshot* of the "reference" tables
  needed to keep ringing up sales while offline - products, stock_batches,
  staff, customers, offers, suppliers, shop_settings - refreshed in full
  every time this till (re)connects. It does NOT mirror historical
  invoices/reports data; a cashier can still sell (and see stock update
  from their own offline sales) but can't, say, reprint a receipt from
  before the outage until back online. That's a deliberate scope limit,
  not an oversight - see docs/history/README_before_3.9.md.
- Every write made while offline is queued in `_offline_outbox`, grouped by
  the same commit() boundaries the rest of the codebase already uses (e.g.
  pos.create_invoice does several execute()/executemany() calls then ONE
  commit() - that whole group becomes one outbox "batch", replayed as a
  unit so a checkout either lands on the Main Till complete or not at all).
- Sync-on-reconnect replays each batch's statements against the Main Till
  in original order. The one conflict this handles specially: an offline
  invoice's invoice_no (a simple incrementing "INV0000123" counter, not a
  UUID) can collide with one another till or the Main Till itself minted
  for a *different* sale during the same outage - this re-mints a fresh
  invoice_no from the Main Till's current sequence and retries that one
  statement once. Any other conflict (e.g. a duplicate barcode someone
  else already registered) stops the sync where it is and leaves the rest
  of the queue intact for the next attempt, rather than guessing - a full
  automatic conflict-resolution policy for every possible case is the
  "future work", not this.

UPDATE (core-hardening, Dec 2026): offline SALES are no longer queued as
raw SQL statements. Replaying statements carried this till's own row ids
and absolute stock values onto the Main Till, which attached offline items
to the wrong invoice and erased other tills' stock deductions. A sale is
now queued as one command (with its txn_uuid) and replayed through
pos.create_invoice on the Main Till. Other changes (customers, stock,
holds, settings) are refused while offline with a clear message; only
activity-log rows are still queued as SQL, since those are self-contained.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Optional

from . import db as db_module
from . import netclient

# The tables offline reads/writes need to make sense of "can I sell this,
# to this customer, at this price, and is there stock" - NOT the full
# transactional history (invoices/invoice_items/audit_log/etc.), which
# would make every refresh slow on a shop with a year of real data and
# isn't needed for the till to keep functioning through an outage.
_REFERENCE_TABLES = ["products", "staff", "customers", "offers", "suppliers", "shop_settings", "stock_batches",
                     "tax_rates", "product_barcodes", "loyalty_ledger",
                     "promotion_rules", "loyalty_tiers", "customer_prices", "role_permissions"]

# Outbox rows. kind='sale' rows carry a whole sale as a JSON command and are
# replayed through pos.create_invoice on the Main Till (core-hardening, Dec
# 2026). kind='sql' rows are single, self-contained statements that are safe
# to replay as-is (today: activity-log entries only). Any kind='sql' row left
# over from the older statement-replay version is NOT replayed - it is put in
# 'review', because replaying those is exactly what used to attach items to
# the wrong invoice and overwrite other tills' stock.
#
# status: pending -> processing -> synced, or failed (network; retried
# automatically) or review (a business problem a person must look at).
_OUTBOX_SCHEMA = """
CREATE TABLE IF NOT EXISTS _offline_outbox (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id     INTEGER NOT NULL,
    seq          INTEGER NOT NULL,
    sql          TEXT NOT NULL,
    params_json  TEXT NOT NULL,
    many         INTEGER NOT NULL DEFAULT 0,
    queued_at    TEXT NOT NULL
);
"""

_OUTBOX_COLUMNS = {
    "kind": "TEXT NOT NULL DEFAULT 'sql'",
    "payload_json": "TEXT",
    "txn_uuid": "TEXT",
    "status": "TEXT NOT NULL DEFAULT 'pending'",
    "attempts": "INTEGER NOT NULL DEFAULT 0",
    "last_error": "TEXT",
    "synced_at": "TEXT",
    "main_ref": "TEXT",
}

# Statements a till may make while offline outside a command (each is one
# self-contained row with no other row depending on its new id).
_SAFE_OFFLINE_SQL_PREFIXES = ("INSERT INTO AUDIT_LOG",)

_OPEN_STATUSES = ("pending", "processing", "failed")


class OfflineWriteBlocked(ValueError):
    """Raised for a change that can't be made safely while this Cashier Till
    can't reach the Main Till. A ValueError so the existing error dialogs
    show its plain-language message."""

    def __init__(self):
        super().__init__(
            "This till is offline, so this change can't be saved right now. "
            "Sales still work. Reconnect to the Main Till (Network screen, Sync Now) and try again."
        )


class OfflineConnection:
    """Talks to the Main Till like netclient.RemoteConnection when it can
    reach it, and transparently falls back to a local mirror + outbox when
    it can't - see module docstring. Constructed the same way as
    RemoteConnection, but never raises: if the Main Till isn't reachable
    yet at construction time, it just starts in offline mode."""

    row_factory = None  # present so any code that merely checks this attribute doesn't fail (matches RemoteConnection)

    def __init__(self, host: str, port: int, pairing_code: str, mirror_path: Path | str):
        self._host = host
        self._port = port
        self._pairing_code = pairing_code
        self._mirror_path = Path(mirror_path)
        self._mirror_conn = db_module.get_conn(mirror_path, check_same_thread=False)
        db_module.init_db(self._mirror_conn)
        self._mirror_conn.executescript(_OUTBOX_SCHEMA)
        self._upgrade_outbox()
        self._remote: Optional[netclient.RemoteConnection] = None
        self._online = False
        self._batch_id = 0
        self._seq_in_batch = 0
        self._command: Optional[tuple[str, dict]] = None  # set inside command_scope while offline
        self._sync_lock = threading.Lock()
        self.try_reconnect()  # also drains any outbox left over from a previous session, if reachable now

    # ------------------------------------------------------------------ #
    # The sqlite3.Connection-shaped interface
    # ------------------------------------------------------------------ #

    def execute(self, sql: str, params: Iterable[Any] = ()) -> Any:
        params = tuple(params)
        is_write = _is_write(sql)
        if self._online:
            try:
                cur = self._remote.execute(sql, params)
            except netclient.RemoteError:
                self._enter_offline()
                raise
            if is_write:
                self._mirror_best_effort(lambda: self._mirror_conn.execute(sql, params))
            return cur
        if is_write:
            self._check_offline_write(sql)
        cur = self._mirror_conn.execute(sql, params)
        if is_write and self._command is None:
            self._queue(sql, params, many=False)
        return cur

    def executemany(self, sql: str, seq_of_params: Iterable[Iterable[Any]]) -> Any:
        seq_of_params = [tuple(p) for p in seq_of_params]
        if self._online:
            try:
                cur = self._remote.executemany(sql, seq_of_params)
            except netclient.RemoteError:
                self._enter_offline()
                raise
            self._mirror_best_effort(lambda: self._mirror_conn.executemany(sql, seq_of_params))
            return cur
        self._check_offline_write(sql)
        cur = self._mirror_conn.executemany(sql, seq_of_params)
        if self._command is None:
            self._queue(sql, seq_of_params, many=True)
        return cur

    def commit(self) -> None:
        if self._online:
            self._remote.commit()
            self._mirror_best_effort(self._mirror_conn.commit)
            return
        if self._command is not None:
            kind, payload = self._command
            payload = dict(payload)
            row = self._mirror_conn.execute(
                "SELECT invoice_no FROM invoices WHERE uuid=?", (payload.get("txn_uuid"),)
            ).fetchone()
            payload["local_invoice_no"] = row["invoice_no"] if row else None
            self._mirror_conn.execute(
                """INSERT INTO _offline_outbox (batch_id, seq, sql, params_json, many, queued_at,
                   kind, payload_json, txn_uuid, status) VALUES (?,?,?,?,?,?,?,?,?,'pending')""",
                (self._batch_id, 0, "", "[]", 0, _now(), kind, json.dumps(payload), payload.get("txn_uuid")),
            )
            self._command = None
        self._mirror_conn.commit()
        self._batch_id += 1
        self._seq_in_batch = 0

    def rollback(self) -> None:
        self._command = None
        if self._online:
            self._remote.rollback()
            self._mirror_best_effort(self._mirror_conn.rollback)
        else:
            self._mirror_conn.rollback()  # also undoes this batch's not-yet-committed outbox rows
            self._seq_in_batch = 0

    @contextmanager
    def command_scope(self, kind: str, payload: dict):
        """Used by pos.create_invoice. While ONLINE this does nothing - the
        sale goes straight to the Main Till as usual. While OFFLINE the
        sale's statements run on the local mirror (so stock and receipts
        are right on this till) but are NOT queued as SQL; instead the
        whole sale is queued once, as a command, when it commits."""
        if self._online:
            yield None
            return
        self._command = (kind, payload)
        try:
            yield payload
        finally:
            self._command = None

    def close(self) -> None:
        if self._remote is not None:
            try:
                self._remote.close()
            except Exception:
                pass
        self._mirror_conn.close()

    def ping(self) -> bool:
        """Cheap, non-blocking status check for the UI (Network/POS screens) -
        reports what this connection currently believes, rather than making
        a network call on every screen refresh. See try_reconnect() /
        attempt_sync() for the call that actually re-tests reachability."""
        return self._online

    # ------------------------------------------------------------------ #
    # Status for the UI
    # ------------------------------------------------------------------ #

    @property
    def is_online(self) -> bool:
        return self._online

    @property
    def pending_count(self) -> int:
        """Number of queued offline TRANSACTIONS still to send (pending,
        in progress, or failed and waiting to retry) - not raw rows."""
        placeholders = ",".join("?" * len(_OPEN_STATUSES))
        row = self._mirror_conn.execute(
            f"SELECT COUNT(DISTINCT batch_id) c FROM _offline_outbox WHERE status IN ({placeholders})",
            _OPEN_STATUSES,
        ).fetchone()
        return row["c"]

    @property
    def review_count(self) -> int:
        """Queued transactions that need a person to look at them (see sync_log)."""
        row = self._mirror_conn.execute(
            "SELECT COUNT(DISTINCT batch_id) c FROM _offline_outbox WHERE status='review'"
        ).fetchone()
        return row["c"]

    def sync_log(self, limit: int = 100) -> list[dict]:
        """Recent outbox entries, newest first, for a Sync status screen."""
        rows = self._mirror_conn.execute(
            """SELECT id, kind, txn_uuid, status, attempts, last_error, queued_at, synced_at, main_ref, payload_json
               FROM _offline_outbox ORDER BY id DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        out = []
        for r in rows:
            payload = json.loads(r["payload_json"]) if r["payload_json"] else {}
            out.append({
                "id": r["id"], "kind": r["kind"], "status": r["status"], "attempts": r["attempts"],
                "last_error": r["last_error"], "queued_at": r["queued_at"], "synced_at": r["synced_at"],
                "local_invoice_no": payload.get("local_invoice_no"), "main_invoice_no": r["main_ref"],
            })
        return out

    def retry_review(self, outbox_id: int) -> None:
        """Put one 'review' entry back in the queue (after the problem has
        been fixed on the Main Till, e.g. a deactivated product re-enabled)."""
        self._mirror_conn.execute(
            "UPDATE _offline_outbox SET status='pending', last_error=NULL WHERE id=? AND status='review'",
            (outbox_id,),
        )
        self._mirror_conn.commit()

    def try_reconnect(self) -> dict:
        """Attempt to (re)reach the Main Till. If reachable and there's a
        queued outbox (from this call or a previous offline stretch,
        including one from before an app restart - the mirror file
        persists), replay it before declaring this till fully back online.
        Safe to call repeatedly (e.g. from a periodic background timer or
        a "Sync Now" button) - a no-op once already online with an empty
        outbox. Returns {"synced": int, "failed": int, "review": int, "still_offline": bool}."""
        with self._sync_lock:
            if self._online and self.pending_count == 0:
                return {"synced": 0, "failed": 0, "review": self.review_count, "still_offline": False}
            try:
                remote = netclient.RemoteConnection(self._host, self._port, self._pairing_code)
            except netclient.RemoteError:
                return {"synced": 0, "failed": self.pending_count, "review": self.review_count, "still_offline": True}
            # The sync runs on its OWN Main Till session and its OWN mirror
            # connection. This is usually called from a background thread
            # while the cashier keeps selling (offline) on the shared
            # connections; separate connections mean a half-finished sale on
            # the till can never be committed, or rolled back, by the sync.
            sync_mirror = db_module.get_conn(self._mirror_path, check_same_thread=False)
            try:
                result = self._drain_outbox_then_refresh(remote, sync_mirror)
            finally:
                sync_mirror.close()
            if result["still_offline"]:
                try:
                    remote.close()
                except Exception:
                    pass
                return result
            # Only now does this till start talking to the Main Till directly.
            old_remote, self._remote = self._remote, remote
            self._online = True
            if old_remote is not None:
                try:
                    old_remote.close()
                except Exception:
                    pass
            result["failed"] = self.pending_count  # a sale rung up during the sync is sent next time
            return result

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #

    def _upgrade_outbox(self) -> None:
        cols = {r["name"] for r in self._mirror_conn.execute("PRAGMA table_info(_offline_outbox)")}
        for name, decl in _OUTBOX_COLUMNS.items():
            if name not in cols:
                self._mirror_conn.execute(f"ALTER TABLE _offline_outbox ADD COLUMN {name} {decl}")
        # Crash recovery: anything left 'processing' was interrupted mid-send.
        # Sending it again is safe because sales are idempotent by txn_uuid.
        self._mirror_conn.execute("UPDATE _offline_outbox SET status='pending' WHERE status='processing'")
        # Legacy statement-replay rows are never replayed (see _OUTBOX_SCHEMA note).
        self._mirror_conn.execute(
            """UPDATE _offline_outbox SET status='review',
                      last_error='Queued by an older version that replayed raw SQL; check this sale on the Main Till by hand.'
               WHERE kind='sql' AND status IN ('pending','failed')
                 AND UPPER(TRIM(sql)) NOT LIKE 'INSERT INTO AUDIT_LOG%'"""
        )
        self._mirror_conn.commit()

    def _check_offline_write(self, sql: str) -> None:
        if self._command is not None:
            return  # part of a sale command - queued as one unit at commit
        if sql.strip().upper().startswith(_SAFE_OFFLINE_SQL_PREFIXES):
            return
        raise OfflineWriteBlocked()

    def _enter_offline(self) -> None:
        self._online = False
        row = self._mirror_conn.execute("SELECT COALESCE(MAX(batch_id), 0) m FROM _offline_outbox").fetchone()
        self._batch_id = row["m"] + 1
        self._seq_in_batch = 0

    def _mirror_best_effort(self, fn) -> None:
        """Keep the local mirror warm while online, so it's ready the
        instant the network drops - never lets a mirror-side hiccup affect
        the real (remote) operation, since refresh_reference_tables()
        corrects any drift on the next successful reconnect anyway."""
        try:
            fn()
        except Exception:
            pass

    def _queue(self, sql: str, params, many: bool) -> None:
        self._mirror_conn.execute(
            """INSERT INTO _offline_outbox (batch_id, seq, sql, params_json, many, queued_at, kind, status)
               VALUES (?,?,?,?,?,?,'sql','pending')""",
            (self._batch_id, self._seq_in_batch, sql, json.dumps(params), 1 if many else 0, _now()),
        )
        self._seq_in_batch += 1

    def _set_status(self, mconn, ids: list[int], status: str, error: str | None = None,
                    main_ref: str | None = None) -> None:
        placeholders = ",".join("?" * len(ids))
        mconn.execute(
            f"""UPDATE _offline_outbox SET status=?, last_error=?, attempts=attempts+?,
                       synced_at=CASE WHEN ?='synced' THEN ? ELSE synced_at END,
                       main_ref=COALESCE(?, main_ref)
                WHERE id IN ({placeholders})""",
            (status, error, 1 if status in ("synced", "failed", "review") else 0, status, _now(), main_ref, *ids),
        )
        mconn.commit()

    def _replay_sale(self, remote, payload: dict) -> str:
        from . import pos  # local import: pos -> netclient, and pos must not import this module
        result = pos.create_invoice(
            remote,
            staff_id=payload["staff_id"],
            cart=[pos.cart_line_from_dict(c) for c in payload["cart"]],
            bill_discount=payload.get("bill_discount") or 0.0,
            discount_reason=payload.get("discount_reason") or "",
            price_approved=True,           # rules were checked (or approved) at the till
            apply_promotions=bool(payload.get("apply_promotions")),
            price_tier=payload["price_tier"],
            payment_type=payload["payment_type"],
            customer_name=payload.get("customer_name") or "Walk-in",
            customer_id=payload.get("customer_id"),
            cash_paid=payload.get("cash_paid"),
            payments=[tuple(p) for p in payload["payments"]] if payload.get("payments") else None,
            allow_backorder=True,          # the goods already left the shop; never refuse a past sale
            enforce_credit_limit=False,    # ...and the credit was already granted at the till
            txn_uuid=payload["txn_uuid"],  # same uuid = the Main Till ignores a repeat
            sold_at=payload.get("sold_at"),
            invoice_no_hint=payload.get("local_invoice_no"),
            terminal=payload.get("terminal"),
            loyalty_points_redeem=payload.get("loyalty_points_redeem") or 0,
            voucher_code=payload.get("voucher_code"),
            voucher_amount=payload.get("voucher_amount"),
        )
        return result.invoice_no

    def _drain_outbox_then_refresh(self, remote, mconn) -> dict:
        """Send the outbox oldest first, one transaction at a time.

        - A network error stops the sync: that entry and everything after it
          stay queued ('failed' = will retry) and the till stays offline.
        - A business error (e.g. a product deleted on the Main Till) puts just
          that entry in 'review' and carries on with the next one, so one bad
          sale never blocks the rest.
        - Sales are posted through pos.create_invoice on the Main Till, keyed
          by their txn_uuid: stock is reduced relatively, items attach to the
          right invoice, and a sale sent twice is only recorded once."""
        rows = mconn.execute(
            """SELECT id, batch_id, kind, sql, params_json, many, payload_json FROM _offline_outbox
               WHERE status IN ('pending','failed') ORDER BY batch_id, seq"""
        ).fetchall()
        batch_order: list[int] = []
        batches: dict[int, list] = {}
        for r in rows:
            if r["batch_id"] not in batches:
                batches[r["batch_id"]] = []
                batch_order.append(r["batch_id"])
            batches[r["batch_id"]].append(r)

        synced = review = 0
        stopped = False
        for batch_id in batch_order:
            batch = batches[batch_id]
            ids = [r["id"] for r in batch]
            self._set_status(mconn, ids, "processing")
            try:
                main_ref = None
                for row in batch:
                    if row["kind"] == "sale":
                        main_ref = self._replay_sale(remote, json.loads(row["payload_json"]))
                    else:
                        params = json.loads(row["params_json"])
                        if row["many"]:
                            remote.executemany(row["sql"], params)
                        else:
                            remote.execute(row["sql"], params)
                        remote.commit()
            except netclient.RemoteError as e:
                try:
                    remote.rollback()
                except netclient.RemoteError:
                    pass
                self._set_status(mconn, ids, "failed", str(e))
                stopped = True
                break
            except Exception as e:  # a business problem with this one entry
                try:
                    remote.rollback()
                except netclient.RemoteError:
                    pass
                self._set_status(mconn, ids, "review", f"{type(e).__name__}: {e}")
                review += 1
                continue
            self._set_status(mconn, ids, "synced", None, main_ref)
            synced += 1

        if not stopped:
            try:
                self.refresh_reference_tables(remote, mconn)
            except netclient.RemoteError:
                stopped = True
        if not stopped:
            return {"synced": synced, "failed": 0, "review": self.review_count, "still_offline": False}
        # Sync stalled partway (Main Till dropped again) - stay offline with whatever's left queued.
        return {"synced": synced, "failed": self.pending_count, "review": self.review_count, "still_offline": True}

    def refresh_reference_tables(self, remote=None, mconn=None) -> None:
        """Pull a fresh full copy of the reference tables (see
        _REFERENCE_TABLES) from the Main Till into the local mirror. Called
        automatically right after (re)connecting with an empty outbox -
        never call this with a non-empty outbox, since it wipes local
        table contents the outbox's own not-yet-synced rows might still
        depend on for reads."""
        remote = remote or self._remote
        mconn = mconn or self._mirror_conn
        if remote is None:
            return
        # Refreshing every table's full contents in one pass necessarily
        # deletes a parent row (e.g. a product) an instant before
        # re-inserting it, while a child row (e.g. a stock batch) elsewhere
        # in this same refresh still references its old id - harmless once
        # the whole refresh finishes, but a violation to STRICT, statement-
        # by-statement foreign-key checking. Disabled for just this bulk
        # resync (SQLite requires no open transaction to toggle it, and
        # nothing here leaves one open across calls) and restored after.
        mconn.execute("PRAGMA foreign_keys = OFF")
        try:
            for table in _REFERENCE_TABLES:
                rows = remote.execute(f"SELECT * FROM {table}").fetchall()
                mconn.execute(f"DELETE FROM {table}")
                if rows:
                    # only columns this till's copy has (a newer Main Till may have extra ones, e.g. 3.6 cents)
                    mine = {r[1] for r in mconn.execute(f"PRAGMA table_info({table})")}
                    cols = [c for c in rows[0].keys() if c in mine]
                    mconn.executemany(
                        f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                        [[r[c] for c in cols] for r in rows],
                    )
            # Seed just the single latest real invoice (not the whole history -
            # see module docstring) so SQLite's own autoincrement sequence, and
            # pos._next_invoice_no's "highest id" query, both continue from the
            # right place if this till goes offline again.
            latest = remote.execute("SELECT * FROM invoices ORDER BY id DESC LIMIT 1").fetchone()
            mconn.execute("DELETE FROM invoices")
            if latest is not None:
                mine = {r[1] for r in mconn.execute("PRAGMA table_info(invoices)")}
                cols = [c for c in latest.keys() if c in mine]
                mconn.execute(
                    f"INSERT INTO invoices ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                    [latest[c] for c in cols],
                )
            # The Main Till keeps the real stock ledger; the mirror's own
            # triggers just logged this refresh's delete/re-insert, which
            # means nothing - clear it so the mirror file doesn't grow.
            mconn.execute("DELETE FROM stock_movements")
            mconn.commit()
        finally:
            mconn.execute("PRAGMA foreign_keys = ON")


def _is_write(sql: str) -> bool:
    stripped = sql.strip().upper()
    return not (stripped.startswith("SELECT") or stripped.startswith("PRAGMA"))


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def mirror_db_path(db_path: Path | str) -> Path:
    """Where this till's offline mirror lives - alongside its own would-be
    local database, so it's covered by the same backup/.gitignore rules."""
    return Path(db_path).parent / "offline_mirror.db"
