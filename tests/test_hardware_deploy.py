"""Phase 9: shop settings and first run, labels, update check, backup copy."""

import sqlite3
from pathlib import Path

import pytest

from smartgrocer import labels, receipts, reports, settings_store, staff, updates
from tests.test_core_hardening import _empty_db, _product


def test_first_run_setup_sets_shop_details_owner_pin_and_loyalty():
    conn, _ = _empty_db()
    assert settings_store.needs_setup(conn)
    settings_store.complete_setup(conn, shop_name="Ruhuna Mini Mart", address="Matara", phone="041 222 3333",
                                  footer="Come again!", owner_pin="7391", loyalty_on=True)
    assert not settings_store.needs_setup(conn)
    owner = conn.execute("SELECT id FROM staff WHERE role='owner'").fetchone()[0]
    assert staff.verify_pin(conn, owner, "7391")
    from smartgrocer import loyalty, pos
    assert loyalty.settings(conn)["loyalty_enabled"] == 1
    pid = _product(conn, "X1", "Tea", 100, 5)
    inv = pos.create_invoice(conn, 1, [pos.CartLine(pid, 1)])
    text = receipts.build_receipt_text(conn, inv.invoice_id)
    assert text.splitlines()[0].strip() == "Ruhuna Mini Mart" and "Matara" in text and "Come again!" in text
    with pytest.raises(ValueError):
        settings_store.complete_setup(conn, shop_name=" ")


def test_existing_shop_with_sales_is_not_asked_to_set_up():
    conn, _ = _empty_db()
    from smartgrocer import pos
    pid = _product(conn, "X1", "Tea", 100, 5)
    pos.create_invoice(conn, 1, [pos.CartLine(pid, 1)])
    assert not settings_store.needs_setup(conn)


def test_labels_pdf_for_sheet_and_roll():
    conn, _ = _empty_db()
    a = _product(conn, "4796001234565", "Milk Powder 400g", 1150, 5)   # valid EAN-13
    b = _product(conn, "R001", "Red Rice", 240, 5)
    items = labels.items_for_products(conn, [a, b], copies=13)
    pdf = labels.make_labels_pdf(items, layout="a4_24")
    assert pdf.startswith(b"%PDF") and pdf.count(b"/Type /Page\n") + pdf.count(b"/Type /Page ") >= 1
    assert labels.make_labels_pdf(items[:1], layout="roll_50x30").startswith(b"%PDF")
    with pytest.raises(ValueError):
        labels.make_labels_pdf([], layout="a4_24")
    conn.execute("UPDATE products SET cash_price=1200 WHERE id=?", (a,))
    conn.commit()
    assert labels.recently_repriced(conn) == [a]


def test_update_version_compare_and_manifest():
    assert updates.is_newer("3.0.1", "3.0.0") and not updates.is_newer("2.9.9", "3.0.0")
    assert updates.parse_version("v3.1") == (3, 1, 0)
    assert updates.parse_manifest("# comment\n3.0.2 https://x/setup.exe\n") == ("3.0.2", "https://x/setup.exe")
    with pytest.raises(ValueError, match="No update address"):
        updates.check("")


def test_daily_backup_is_also_copied_to_the_chosen_folder(tmp_path):
    conn, path = _empty_db()
    copy_dir = tmp_path / "usb"
    copy_dir.mkdir()
    settings_store.set(conn, "backup_copy_dir", str(copy_dir))
    conn.close()
    made = reports.auto_backup_if_due(path, tmp_path / "backups")
    copies = list(copy_dir.glob("*.db"))
    assert made and len(copies) == 1
    check = sqlite3.connect(copies[0])
    assert check.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_backup_copy_folder_missing_does_not_break_the_backup(tmp_path):
    conn, path = _empty_db()
    settings_store.set(conn, "backup_copy_dir", str(tmp_path / "unplugged_usb"))
    conn.close()
    assert reports.auto_backup_if_due(path, tmp_path / "backups")
    assert Path(tmp_path / "backups").exists()
