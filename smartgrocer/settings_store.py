"""SmartGrocer 3.0 - shop-wide settings kept in the database (app_settings),
so every till shows the same shop name, receipt footer and so on.

Secrets never go here (keyring holds those - see notifications.py).
"""

from __future__ import annotations

import sqlite3

DEFAULTS = {
    "shop_name": "SmartGrocer",
    "shop_tagline": "by Balasuriya Group",
    "shop_address": "",
    "shop_phone": "",
    "receipt_footer": "Thank you for shopping with us!",
    "setup_done": "0",
    "backup_copy_dir": "",            # a USB stick or synced folder; a finished backup file is copied there
    "update_url": "",                 # optional; see updates.py
    "customer_display": "0",
}


def get(conn, key: str, default: str | None = None) -> str:
    try:
        row = conn.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
    except sqlite3.OperationalError:
        row = None
    if row is not None and row[0] is not None:
        return row[0]
    return DEFAULTS.get(key, "") if default is None else default


def set_many(conn, values: dict[str, str]) -> None:
    for key, value in values.items():
        conn.execute("INSERT INTO app_settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (key, "" if value is None else str(value)))
    conn.commit()


def set(conn, key: str, value: str) -> None:  # noqa: A001 - mirrors get()
    set_many(conn, {key: value})


def shop(conn) -> dict:
    return {k: get(conn, k) for k in ("shop_name", "shop_tagline", "shop_address", "shop_phone", "receipt_footer")}


def needs_setup(conn) -> bool:
    """True on a brand-new shop: setup not finished and no sales yet."""
    if get(conn, "setup_done") == "1":
        return False
    try:
        return conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0] == 0
    except sqlite3.OperationalError:
        return False


def complete_setup(conn, *, shop_name: str, tagline: str = "", address: str = "", phone: str = "",
                   footer: str = "", owner_pin: str | None = None, loyalty_on: bool = False) -> None:
    """The first-run wizard's save. Changes the Owner's PIN if one is given
    (the seeded default 1234 must not stay)."""
    if not (shop_name or "").strip():
        raise ValueError("Enter the shop's name.")
    from . import loyalty, staff
    if owner_pin:
        owner = conn.execute("SELECT id FROM staff WHERE role='owner' LIMIT 1").fetchone()
        if owner is None:
            raise ValueError("No Owner account found.")
        staff.update_pin(conn, owner[0], owner_pin)
    set_many(conn, {"shop_name": shop_name.strip(), "shop_tagline": tagline.strip(), "shop_address": address.strip(),
                    "shop_phone": phone.strip(), "receipt_footer": footer.strip() or DEFAULTS["receipt_footer"],
                    "setup_done": "1"})
    if loyalty_on:
        s = loyalty.SUGGESTED
        loyalty.update_settings(conn, enabled=True, points_per_lkr=s["points_per_lkr"], min_purchase=s["min_purchase"],
                                points_per_redemption=s["points_per_redemption"],
                                redemption_value_lkr=s["redemption_value_lkr"], max_redeem_lkr=s["max_redeem_lkr"],
                                points_expiry_days=s["points_expiry_days"])
