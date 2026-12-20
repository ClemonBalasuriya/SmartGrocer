"""Card terminals (3.7) - core layer.

What "plug it in" can and can't do:

- A bank card terminal (the machine the customer taps or inserts the card
  into) is provided by the shop's bank and talks only the bank's own
  protocol ("ECR integration"). Plugging it into the till PC by USB or a
  serial cable makes the PC SEE a device (a COM port), but the till can only
  send it an amount once the bank gives the integration specification and
  approves it. SmartGrocer does not guess that protocol.
- Until then the terminal is used STANDALONE - the way most Sri Lankan shops
  work today: the cashier types the amount on the terminal, the customer
  pays, and the cashier enters the approval code (and optionally the last
  4 card digits) from the terminal's slip into the till. 3.7 can make that
  approval code compulsory, so every card sale can be matched to the bank's
  settlement (finance.settlement_check).

detect_devices() lists what is plugged in (serial / USB-serial ports) so
staff can see the terminal is connected, ready for an integration driver.
A driver is a class with .sale(amount_cents, reference) -> dict, registered
in DRIVERS once a bank's specification is available.
"""

from __future__ import annotations

import re

MODES = {
    "standalone": "Standalone terminal - type the amount on the terminal, enter its approval code here",
    "integrated": "Integrated with the till (needs the bank's ECR specification and a driver)",
}
DRIVERS: dict[str, type] = {}   # bank name -> driver class (none until a bank's spec is provided)

_APPROVAL = re.compile(r"^[A-Z0-9]{4,8}(\s*/\s*\d{4})?$")


def _setting(conn, key, default):
    r = conn.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
    return r[0] if r and r[0] not in (None, "") else default


def settings(conn) -> dict:
    return {"mode": _setting(conn, "card_terminal_mode", "standalone"),
            "require_approval": _setting(conn, "card_require_approval", "0") == "1",
            "driver": _setting(conn, "card_terminal_driver", "")}


def save_settings(conn, *, mode: str, require_approval: bool, driver: str = "") -> None:
    if mode not in MODES:
        raise ValueError("Unknown mode.")
    if mode == "integrated" and driver not in DRIVERS:
        raise ValueError("No integrated driver is installed yet - the bank's ECR specification is needed first. "
                         "Use standalone mode.")
    for k, v in (("card_terminal_mode", mode), ("card_require_approval", "1" if require_approval else "0"),
                 ("card_terminal_driver", driver)):
        conn.execute("INSERT INTO app_settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (k, v))
    conn.commit()


def check_reference(conn, method: str, reference: str) -> str | None:
    """None if fine, else the message to show. Card payments need the
    terminal's approval code when the shop has switched that on."""
    if method != "card" or not settings(conn)["require_approval"]:
        return None
    ref = (reference or "").strip().upper()
    if not _APPROVAL.match(ref):
        return ("Enter the approval code from the card terminal slip (4-8 letters/numbers), "
                "optionally followed by / and the last 4 card digits, e.g. 123456/4417.")
    return None


def detect_devices() -> list[dict]:
    """Serial / USB-serial devices plugged into this PC (needs pyserial)."""
    try:
        from serial.tools import list_ports  # type: ignore[import-not-found]
    except Exception:  # noqa: BLE001
        return [{"port": "-", "description": "Install pyserial to list plugged-in terminals", "hwid": ""}]
    return [{"port": p.device, "description": p.description or "", "hwid": p.hwid or ""} for p in list_ports.comports()]
