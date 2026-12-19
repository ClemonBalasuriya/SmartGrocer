"""
Regression tests for the defects found in the December 2026 technical
review (see the "SmartGrocer POS - Technical Analysis & Improvement Plan"
doc, section "Verified critical defects"). Each test reproduces the exact
failure that was demonstrated on a copy of the code, so it can't come back.

Every test uses its own throwaway database - never the live shop file.

    python -m pytest tests/test_core_hardening.py -v
"""
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from smartgrocer import customers, db, loyalty, money, netclient, netserver, offline_sync, pos


# --------------------------------------------------------------------------- #
# Small, fast fixtures (no 200-day synthetic history needed for these)
# --------------------------------------------------------------------------- #

def _empty_db():
    path = Path(tempfile.mkdtemp()) / "core.db"
    conn = db.reset_db(path)
    return conn, path


def _product(conn, code, name, price, qty, cost=None):
    pos.add_product(conn, code=code, name_en=name, category="Test", cost_price=cost if cost is not None else price * 0.8,
                    cash_price=price, initial_qty=qty)
    return conn.execute("SELECT id FROM products WHERE code=?", (code,)).fetchone()["id"]


# --------------------------------------------------------------------------- #
# money.py
# --------------------------------------------------------------------------- #

def test_money_rounds_half_up_to_cents_in_decimal():
    assert money.money(2.675) == 2.68          # float 2.675 is really 2.67499..., decimal sees 2.675
    assert money.money(0.1 + 0.2) == 0.3
    assert money.total([0.1] * 10) == 1.0


def test_money_split_always_adds_back_to_the_amount():
    for amount, weights in [(10, [1, 1, 1]), (99.99, [3, 7]), (0.05, [1, 1, 1, 1]), (100, [0, 0])]:
        parts = money.split(amount, weights)
        assert len(parts) == len(weights)
        assert money.total(parts) == money.money(amount)


# --------------------------------------------------------------------------- #
# Loyalty points and voucher ledger
# --------------------------------------------------------------------------- #


def test_loyalty_earn_redeem_and_return_reversal():
    conn, _ = _empty_db()
    loyalty.update_settings(
        conn,
        enabled=True,
        points_per_lkr=1,
        min_purchase=0,
        points_per_redemption=100,
        redemption_value_lkr=10,
        max_redeem_lkr=10,
        points_expiry_days=0,
    )
    customer_id = customers.add_customer(conn, "Loyal Buyer", "0771234000", "Colombo", 1000)
    pid = _product(conn, "LOYAL1", "Loyal Rice", 250, 10)

    first = pos.create_invoice(conn, 1, [pos.CartLine(product_id=pid, qty=1)], customer_id=customer_id)
    assert loyalty.balance(conn, customer_id) == 250

    second = pos.create_invoice(
        conn,
        1,
        [pos.CartLine(product_id=pid, qty=1)],
        customer_id=customer_id,
        loyalty_points_redeem=100,
    )
    assert second.net_total == 250.0      # the invoice is still the sum of its lines
    assert second.amount_due == 240.0     # 100 points paid LKR 10 of it
    assert loyalty.balance(conn, customer_id) == 390

    pos.return_items(conn, second.invoice_id, [(pid, second.lines[0][1], 1)], reason="Test return")
    assert loyalty.balance(conn, customer_id) == 250


def test_voucher_issue_use_and_void():
    conn, _ = _empty_db()
    customer_id = customers.add_customer(conn, "Voucher Buyer", "0771234002", "Colombo", 1000)
    voucher = loyalty.issue_voucher(
        conn,
        customer_id=customer_id,
        amount=500,
        reason="Owner credit",
    )
    assert voucher["balance"] == 500

    used = loyalty.use_voucher(
        conn,
        code=voucher["code"],
        invoice_id=None,
        txn_uuid="voucher-use-1",
        amount=125,
    )
    assert used == 125
    remaining = conn.execute("SELECT balance, active FROM vouchers WHERE id=?", (voucher["id"] ,)).fetchone()
    assert remaining["balance"] == 375

    with pytest.raises(ValueError):
        loyalty.use_voucher(
            conn,
            code=voucher["code"],
            invoice_id=None,
            txn_uuid="voucher-use-2",
            amount=500,
        )

    loyalty.void_voucher(conn, voucher["id"], "Issued incorrectly")
    voided = conn.execute("SELECT active, void_reason FROM vouchers WHERE id=?", (voucher["id"],)).fetchone()
    assert voided["active"] == 0
    assert voided["void_reason"] == "Issued incorrectly"


def test_loyalty_replay_is_not_earned_twice():
    conn, _ = _empty_db()
    loyalty.update_settings(
        conn,
        enabled=True,
        points_per_lkr=1,
        min_purchase=0,
        points_per_redemption=100,
        redemption_value_lkr=10,
        max_redeem_lkr=10,
        points_expiry_days=0,
    )
    customer_id = customers.add_customer(conn, "Replay Buyer", "0771234001", "Colombo", 1000)
    pid = _product(conn, "LOYAL2", "Replay Rice", 100, 10)

    first = pos.create_invoice(conn, 1, [pos.CartLine(product_id=pid, qty=1)], customer_id=customer_id,
                               txn_uuid="loyalty-replay")
    again = pos.create_invoice(conn, 1, [pos.CartLine(product_id=pid, qty=1)], customer_id=customer_id,
                               txn_uuid="loyalty-replay")
    assert again.invoice_id == first.invoice_id
    assert loyalty.balance(conn, customer_id) == 100


# --------------------------------------------------------------------------- #
# D3 - a refused credit sale must not change stock
# --------------------------------------------------------------------------- #

def test_d3_credit_limit_refusal_leaves_stock_untouched():
    conn, _ = _empty_db()
    pid = _product(conn, "111", "Rice 1kg", 250, 10)
    cid = customers.add_customer(conn, name="Nimal", phone="0771234567", credit_limit=100)
    with pytest.raises(customers.CreditLimitExceededError):
        pos.create_invoice(conn, 1, [pos.CartLine(product_id=pid, qty=4)], payment_type="credit", customer_id=cid)
    # The next, normal sale commits - before the fix this also committed the
    # refused sale's 4-unit stock deduction.
    pos.create_invoice(conn, 1, [pos.CartLine(product_id=pid, qty=1)])
    assert pos.get_stock_on_hand(conn, pid) == 9
    assert conn.execute("SELECT credit_balance FROM customers WHERE id=?", (cid,)).fetchone()[0] == 0


def test_d3_any_error_mid_sale_rolls_everything_back():
    conn, _ = _empty_db()
    pid = _product(conn, "111", "Rice 1kg", 250, 10)
    invoices_before = conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0]
    with pytest.raises(ValueError):
        # discount bigger than the line - refused before any write
        pos.create_invoice(conn, 1, [pos.CartLine(product_id=pid, qty=1, discount=500)])
    pos.create_invoice(conn, 1, [pos.CartLine(product_id=pid, qty=1)])
    assert pos.get_stock_on_hand(conn, pid) == 9
    assert conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0] == invoices_before + 1


# --------------------------------------------------------------------------- #
# D4 - weighed goods: decimal quantities must sell down to exactly zero
# --------------------------------------------------------------------------- #

def test_d4_weighed_item_sells_down_to_zero():
    conn, _ = _empty_db()
    pid = _product(conn, "333", "Onion (kg)", 400, 0.3)
    for _ in range(3):
        pos.create_invoice(conn, 1, [pos.CartLine(product_id=pid, qty=0.1)])
    assert pos.get_stock_on_hand(conn, pid) == 0
    with pytest.raises(pos.InsufficientStockError):
        pos.create_invoice(conn, 1, [pos.CartLine(product_id=pid, qty=0.1)])


# --------------------------------------------------------------------------- #
# D5 - invoice totals always equal the sum of their lines
# --------------------------------------------------------------------------- #

def _assert_invoice_consistent(conn, invoice_id):
    inv = conn.execute("SELECT * FROM invoices WHERE id=?", (invoice_id,)).fetchone()
    lines = conn.execute(
        "SELECT SUM(line_total) lt, SUM(discount) d, SUM(qty*unit_price) g FROM invoice_items WHERE invoice_id=?",
        (invoice_id,),
    ).fetchone()
    assert money.money(lines["lt"]) == inv["net_total"]
    assert money.money(lines["d"]) == inv["discount"]
    assert money.money(inv["subtotal"] - inv["discount"]) == inv["net_total"]


def test_d5_backorder_discount_is_counted_in_the_invoice_total():
    conn, _ = _empty_db()
    pid = _product(conn, "222", "Dhal", 150, 0)
    r = pos.create_invoice(conn, 1, [pos.CartLine(product_id=pid, qty=2, discount=50)], allow_backorder=True)
    assert r.net_total == 250.0 and r.discount == 50.0
    _assert_invoice_consistent(conn, r.invoice_id)


def test_d5_discount_split_across_batch_and_backorder_parts():
    conn, _ = _empty_db()
    pid = _product(conn, "222", "Dhal", 150, 1)  # 1 in stock, 2 more backordered
    r = pos.create_invoice(conn, 1, [pos.CartLine(product_id=pid, qty=3, discount=45)], allow_backorder=True)
    assert r.net_total == 405.0
    _assert_invoice_consistent(conn, r.invoice_id)


# --------------------------------------------------------------------------- #
# Duplicate prevention, relative stock updates, returns
# --------------------------------------------------------------------------- #

def test_same_txn_uuid_is_only_recorded_once():
    conn, _ = _empty_db()
    pid = _product(conn, "111", "Rice 1kg", 250, 10)
    first = pos.create_invoice(conn, 1, [pos.CartLine(product_id=pid, qty=2)], txn_uuid="abc123")
    again = pos.create_invoice(conn, 1, [pos.CartLine(product_id=pid, qty=2)], txn_uuid="abc123")
    assert again.invoice_id == first.invoice_id
    assert conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0] == 1
    assert pos.get_stock_on_hand(conn, pid) == 8


def test_two_connections_selling_concurrently_never_lose_a_sale():
    # Two tills read the same stock level, then both sell. With the old
    # absolute "SET qty_remaining = <value I read>" the second sale erased
    # the first one's deduction.
    conn, path = _empty_db()
    pid = _product(conn, "111", "Rice 1kg", 250, 100)
    other = db.get_conn(path)
    pos.create_invoice(conn, 1, [pos.CartLine(product_id=pid, qty=10)])
    pos.create_invoice(other, 1, [pos.CartLine(product_id=pid, qty=5)])
    assert pos.get_stock_on_hand(conn, pid) == 85


def test_invoice_number_clash_takes_the_next_number_instead_of_failing():
    conn, path = _empty_db()
    pid = _product(conn, "111", "Rice 1kg", 250, 10)
    r1 = pos.create_invoice(conn, 1, [pos.CartLine(product_id=pid, qty=1)], invoice_no_hint="INV0000001")
    r2 = pos.create_invoice(conn, 1, [pos.CartLine(product_id=pid, qty=1)], invoice_no_hint="INV0000001")
    assert r1.invoice_no == "INV0000001"
    assert r2.invoice_no != r1.invoice_no
    assert conn.execute("SELECT origin_ref FROM invoices WHERE id=?", (r2.invoice_id,)).fetchone()[0] == "INV0000001"


def test_return_cannot_exceed_what_was_sold_and_refunds_the_discounted_price():
    conn, _ = _empty_db()
    pid = _product(conn, "111", "Rice 1kg", 250, 10)
    r = pos.create_invoice(conn, 1, [pos.CartLine(product_id=pid, qty=2, discount=50)])
    batch_id = r.lines[0][1]
    refund = pos.return_items(conn, r.invoice_id, [(pid, batch_id, 1)])
    assert refund == 225.0  # (500 - 50) / 2
    with pytest.raises(ValueError):
        pos.return_items(conn, r.invoice_id, [(pid, batch_id, 2)])  # only 1 left to return
    assert pos.get_stock_on_hand(conn, pid) == 9


def test_void_after_partial_return_does_not_restock_twice():
    conn, _ = _empty_db()
    pid = _product(conn, "111", "Rice 1kg", 250, 10)
    r = pos.create_invoice(conn, 1, [pos.CartLine(product_id=pid, qty=4)])
    pos.return_items(conn, r.invoice_id, [(pid, r.lines[0][1], 1)])
    pos.void_invoice(conn, r.invoice_id)
    assert pos.get_stock_on_hand(conn, pid) == 10


# --------------------------------------------------------------------------- #
# D1 / D2 - offline Cashier Till sync
# --------------------------------------------------------------------------- #

def _offline_till(server, mirror_name):
    mirror = Path(tempfile.mkdtemp()) / mirror_name
    return offline_sync.OfflineConnection("127.0.0.1", server.port, server.pairing_code, mirror)


def _go_offline(till, pid):
    """Stop reaching the Main Till; the first call after the drop fails visibly and flips the till offline."""
    try:
        pos.create_invoice(till, 2, [pos.CartLine(product_id=pid, qty=1)])
    except netclient.RemoteError:
        pass
    assert till.is_online is False


def test_d1_d2_offline_sale_syncs_to_the_right_invoice_with_exact_stock():
    main, path = _empty_db()
    rice = _product(main, "111", "Rice 1kg", 250, 100)
    sugar = _product(main, "222", "Sugar 1kg", 350, 100)
    pos.create_invoice(main, 1, [pos.CartLine(product_id=rice, qty=1)])  # an existing sale

    server = netserver.NetDBServer(path)
    server.start(port=18801)
    try:
        till = _offline_till(server, "mirror_d1.db")
        assert till.is_online
        server.stop()
        _go_offline(till, rice)

        offline_sale = pos.create_invoice(till, 2, [pos.CartLine(product_id=rice, qty=3)])
        assert till.pending_count == 1

        # Meanwhile the Main Till keeps selling.
        pos.create_invoice(main, 1, [pos.CartLine(product_id=sugar, qty=5)])
        pos.create_invoice(main, 1, [pos.CartLine(product_id=rice, qty=10)])

        server.start(port=18801)
        outcome = till.try_reconnect()
        assert outcome["still_offline"] is False and outcome["review"] == 0 and outcome["failed"] == 0
        assert till.pending_count == 0

        # D2: every till's sale is reflected - 100 - 1 - 3 - 10
        assert pos.get_stock_on_hand(main, rice) == 86
        assert pos.get_stock_on_hand(main, sugar) == 95

        # D1: the offline sale exists on the Main Till with exactly its own items,
        # and no other invoice picked up its rice.
        rows = main.execute(
            """SELECT i.uuid, i.invoice_no, GROUP_CONCAT(ii.product_id || 'x' || ii.qty) items
               FROM invoices i JOIN invoice_items ii ON ii.invoice_id=i.id GROUP BY i.id ORDER BY i.id"""
        ).fetchall()
        items_by_invoice = [r["items"] for r in rows]
        assert items_by_invoice.count(f"{rice}x3.0") == 1
        assert all(f"{rice}x3.0" not in r["items"] or r["items"] == f"{rice}x3.0" for r in rows)
        synced = main.execute("SELECT * FROM invoices WHERE net_total=750").fetchone()
        assert synced is not None and synced["datetime"] is not None
        log = till.sync_log()
        assert log[0]["status"] == "synced" and log[0]["local_invoice_no"] == offline_sale.invoice_no
    finally:
        server.stop()


def test_offline_replay_is_idempotent_after_a_crash_mid_sync():
    main, path = _empty_db()
    rice = _product(main, "111", "Rice 1kg", 250, 50)
    server = netserver.NetDBServer(path)
    server.start(port=18802)
    try:
        till = _offline_till(server, "mirror_idem.db")
        server.stop()
        _go_offline(till, rice)
        pos.create_invoice(till, 2, [pos.CartLine(product_id=rice, qty=2)])
        server.start(port=18802)
        assert till.try_reconnect()["still_offline"] is False

        # Simulate a crash after the Main Till committed but before the till
        # marked the entry synced: put it back to 'processing' and reopen.
        till._mirror_conn.execute("UPDATE _offline_outbox SET status='processing' WHERE kind='sale'")
        till._mirror_conn.commit()
        till._upgrade_outbox()   # what a restart runs - processing -> pending
        till._online = False
        till.try_reconnect()
        assert main.execute("SELECT COUNT(*) FROM invoices WHERE net_total=500").fetchone()[0] == 1
        assert pos.get_stock_on_hand(main, rice) == 48
    finally:
        server.stop()


def test_offline_till_refuses_unsafe_changes_but_keeps_selling():
    main, path = _empty_db()
    rice = _product(main, "111", "Rice 1kg", 250, 50)
    server = netserver.NetDBServer(path)
    server.start(port=18803)
    try:
        till = _offline_till(server, "mirror_block.db")
        server.stop()
        _go_offline(till, rice)
        with pytest.raises(offline_sync.OfflineWriteBlocked):
            customers.add_customer(till, name="New", phone="0770000000", credit_limit=0)
        till.rollback()
        # selling still works after the refusal
        pos.create_invoice(till, 2, [pos.CartLine(product_id=rice, qty=1)])
        assert till.pending_count == 1
    finally:
        server.stop()


def test_a_bad_offline_sale_goes_to_review_without_blocking_the_rest():
    main, path = _empty_db()
    rice = _product(main, "111", "Rice 1kg", 250, 50)
    dhal = _product(main, "222", "Dhal", 150, 50)
    server = netserver.NetDBServer(path)
    server.start(port=18804)
    try:
        till = _offline_till(server, "mirror_review.db")
        server.stop()
        _go_offline(till, rice)
        pos.create_invoice(till, 2, [pos.CartLine(product_id=dhal, qty=1)])
        pos.create_invoice(till, 2, [pos.CartLine(product_id=rice, qty=1)])
        # While the till was offline someone deleted Dhal's row on the Main Till.
        main.execute("PRAGMA foreign_keys=OFF")
        main.execute("DELETE FROM stock_batches WHERE product_id=?", (dhal,))
        main.execute("DELETE FROM products WHERE id=?", (dhal,))
        main.commit()
        server.start(port=18804)
        outcome = till.try_reconnect()
        assert outcome["review"] == 1 and outcome["still_offline"] is False
        assert pos.get_stock_on_hand(main, rice) == 49  # the good sale still synced
        assert [e["status"] for e in till.sync_log()][:2] == ["synced", "review"]
    finally:
        server.stop()


# --------------------------------------------------------------------------- #
# PINs and login lockout
# --------------------------------------------------------------------------- #

from smartgrocer import reports, staff  # noqa: E402


def test_init_db_hashes_every_plaintext_pin_and_flags_defaults():
    conn, _ = _empty_db()
    conn.execute("UPDATE staff SET pin='4826', must_change_pin=0 WHERE id=2")  # an old plain-text, non-default PIN
    conn.commit()
    db.init_db(conn)  # what every app start runs
    rows = conn.execute("SELECT id, pin, must_change_pin FROM staff").fetchall()
    assert all(r["pin"].startswith("pbkdf2_sha256$") for r in rows)
    flags = {r["id"]: r["must_change_pin"] for r in rows}
    assert flags[1] == 1          # seeded Admin, default PIN 1234
    assert flags[2] == 0          # 4826 is not a default PIN
    assert staff.verify_pin(conn, 2, "4826")


def test_five_wrong_pins_lock_the_account_and_a_new_pin_clears_flags():
    conn, _ = _empty_db()
    for _ in range(staff.LOCK_AFTER_FAILED_ATTEMPTS):
        assert not staff.verify_pin(conn, 1, "9999")
    assert staff.lockout_minutes_left(conn, 1) > 0
    assert not staff.verify_pin(conn, 1, "1234")  # even the right PIN is refused while locked
    conn.execute("UPDATE staff SET locked_until='2000-01-01T00:00:00' WHERE id=1")
    conn.commit()
    assert staff.verify_pin(conn, 1, "1234")
    assert staff.needs_pin_change(conn, 1)
    with pytest.raises(ValueError):
        staff.update_pin(conn, 1, "0000")   # a default PIN can't be chosen
    staff.update_pin(conn, 1, "7391")
    assert not staff.needs_pin_change(conn, 1)
    successes = conn.execute("SELECT COUNT(*) FROM login_events WHERE staff_id=1 AND success=1").fetchone()[0]
    failures = conn.execute("SELECT COUNT(*) FROM login_events WHERE staff_id=1 AND success=0").fetchone()[0]
    assert successes == 1 and failures >= staff.LOCK_AFTER_FAILED_ATTEMPTS


# --------------------------------------------------------------------------- #
# D6 - LAN server
# --------------------------------------------------------------------------- #

def test_d6_pairing_code_guessing_is_blocked():
    _, path = _empty_db()
    server = netserver.NetDBServer(path, pairing_code="123456")
    server.start(port=18805)
    try:
        for guess in range(netserver.MAX_BAD_CODES_PER_ADDRESS):
            with pytest.raises(netclient.RemoteError):
                netclient.RemoteConnection("127.0.0.1", server.port, f"{guess:06d}")
        # Now even the RIGHT code is refused from this address for a while.
        with pytest.raises(netclient.RemoteError, match="Too many wrong pairing codes"):
            netclient.RemoteConnection("127.0.0.1", server.port, "123456")
    finally:
        server.stop()


def test_d6_server_refuses_structure_changing_sql():
    main, path = _empty_db()
    server = netserver.NetDBServer(path)
    server.start(port=18806)
    try:
        remote = netclient.RemoteConnection("127.0.0.1", server.port, server.pairing_code)
        for bad in ("DROP TABLE invoices", "ATTACH DATABASE 'x.db' AS x", "PRAGMA writable_schema=1",
                    "SELECT * FROM sqlite_master", "CREATE TABLE evil (x)"):
            with pytest.raises(netclient.RemoteError):
                remote.execute(bad)
        assert remote.execute("SELECT COUNT(*) c FROM invoices").fetchone()["c"] == 0  # normal queries still work
        assert main.execute("SELECT 1 FROM sqlite_master WHERE name='invoices'").fetchone()
    finally:
        server.stop()


def test_new_pairing_codes_are_six_digits():
    assert len(netserver.new_pairing_code()) == 6


# --------------------------------------------------------------------------- #
# D7 - backups
# --------------------------------------------------------------------------- #

def test_d7_backup_includes_sales_still_in_the_wal_file():
    conn, path = _empty_db()
    pid = _product(conn, "111", "Rice 1kg", 250, 10)
    pos.create_invoice(conn, 1, [pos.CartLine(product_id=pid, qty=1)])
    # conn stays open, so the sale may still be in smartgrocer.db-wal only
    backup = reports.backup_database(path, Path(tempfile.mkdtemp()))
    copy = sqlite3.connect(backup)
    assert copy.execute("SELECT COUNT(*) FROM invoices").fetchone()[0] == 1
    copy.close()


def test_d7_restore_refuses_a_damaged_backup_and_keeps_a_safety_copy():
    conn, path = _empty_db()
    pid = _product(conn, "111", "Rice 1kg", 250, 10)
    good = reports.backup_database(path, Path(tempfile.mkdtemp()))
    pos.create_invoice(conn, 1, [pos.CartLine(product_id=pid, qty=1)])
    bad = Path(tempfile.mkdtemp()) / "bad.db"
    bad.write_bytes(b"this is not a database")
    with pytest.raises(ValueError):
        reports.restore_database(bad, path)
    assert conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0] == 1  # untouched
    conn.close()
    safety = reports.restore_database(good, path)
    restored = db.get_conn(path)
    assert restored.execute("SELECT COUNT(*) FROM invoices").fetchone()[0] == 0
    assert Path(safety).exists()


def test_auto_backup_runs_once_a_day_and_keeps_only_the_newest():
    _, path = _empty_db()
    folder = Path(tempfile.mkdtemp())
    first = reports.auto_backup_if_due(path, folder)
    assert first is not None
    assert reports.auto_backup_if_due(path, folder) is None  # not due again yet
    for i in range(5):
        reports.auto_backup_if_due(path, folder, every_hours=0, keep=3)
        import time; time.sleep(1.05)  # distinct timestamps in the file names
    assert len(list(folder.glob("auto_backup_*.db"))) == 3
