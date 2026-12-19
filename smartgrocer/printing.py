"""
SmartGrocer - thermal receipt printers and the cash drawer (Phase 8, Dec 2026).

Most POS receipt printers (Epson TM, Xprinter, Rongta, Sewoo, ...) speak
ESC/POS. This module turns a receipt's text into ESC/POS bytes - bold
shop name, the receipt, paper cut - and can also send the "kick" pulse that
opens a cash drawer plugged into the printer's RJ11 port.

Where the bytes go is set once per till (exports/printer_config.json, set
from the Network screen's "Receipt Printer" button):
- "windows": a printer installed in Windows, by its name (needs pywin32,
  `pip install pywin32`; sent RAW so Windows doesn't reformat it)
- "network": a LAN/Wi-Fi printer by IP address, raw port 9100
- "file":    write the bytes to a file (testing)
- "none":    keep the old behaviour - open the text receipt to print it

Printing never stops a sale: if the printer is off or out of paper, the
sale is already saved and the cashier sees a message and can reprint.
"""

from __future__ import annotations

import json
import socket
from pathlib import Path

from . import db

ESC, GS = b"\x1b", b"\x1d"
INIT = ESC + b"@"
BOLD_ON, BOLD_OFF = ESC + b"E\x01", ESC + b"E\x00"
CENTER, LEFT = ESC + b"a\x01", ESC + b"a\x00"
DOUBLE_ON, DOUBLE_OFF = GS + b"!\x11", GS + b"!\x00"
FEED_AND_CUT = ESC + b"d\x04" + GS + b"V\x42\x00"
DRAWER_KICK = ESC + b"p\x00\x19\xfa"  # pin 2, 50 ms on, 500 ms off

DEFAULT_CONFIG = {"mode": "none", "printer_name": "", "host": "", "port": 9100, "width": 40,
                  "open_drawer_on_cash": True, "file_path": ""}


def _config_path() -> Path:
    return db.ensure_output_dir() / "printer_config.json"


def load_config() -> dict:
    path = _config_path()
    if not path.exists():
        return dict(DEFAULT_CONFIG)
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return dict(DEFAULT_CONFIG)
    return {**DEFAULT_CONFIG, **data}


def save_config(config: dict) -> None:
    merged = {**DEFAULT_CONFIG, **config}
    if merged["mode"] not in ("none", "windows", "network", "file"):
        raise ValueError("Printer mode must be none, windows, network or file.")
    if merged["mode"] == "network" and not merged["host"]:
        raise ValueError("Enter the printer's IP address.")
    if merged["mode"] == "windows" and not merged["printer_name"]:
        raise ValueError("Enter the printer's name exactly as Windows shows it.")
    _config_path().write_text(json.dumps(merged, indent=2))


def receipt_bytes(text: str, *, cut: bool = True, open_drawer: bool = False) -> bytes:
    """ESC/POS bytes for a receipt. The first line (shop name) is printed
    large and bold and centred; the rest as plain text. Characters a
    printer's built-in code page can't show (e.g. Sinhala) become '?'."""
    lines = text.split("\n")
    out = bytearray(INIT)
    if open_drawer:
        out += DRAWER_KICK
    if lines:
        out += CENTER + BOLD_ON + DOUBLE_ON + lines[0].strip().encode("cp437", "replace") + b"\n"
        out += DOUBLE_OFF + BOLD_OFF + LEFT
    for line in lines[1:]:
        bold = "NET TOTAL" in line or "DUPLICATE" in line or "VOIDED" in line
        if bold:
            out += BOLD_ON
        out += line.encode("cp437", "replace") + b"\n"
        if bold:
            out += BOLD_OFF
    if cut:
        out += FEED_AND_CUT
    return bytes(out)


def send(data: bytes, config: dict | None = None) -> None:
    """Send raw bytes to the configured printer. Raises OSError/RuntimeError with a plain message on failure."""
    config = config or load_config()
    mode = config["mode"]
    if mode == "network":
        with socket.create_connection((config["host"], int(config.get("port") or 9100)), timeout=5) as s:
            s.sendall(data)
    elif mode == "windows":
        try:
            import win32print  # type: ignore[import-not-found]
        except ImportError as e:
            raise RuntimeError("Printing to a Windows printer needs pywin32: run  pip install pywin32") from e
        handle = win32print.OpenPrinter(config["printer_name"])
        try:
            win32print.StartDocPrinter(handle, 1, ("SmartGrocer receipt", None, "RAW"))
            try:
                win32print.StartPagePrinter(handle)
                win32print.WritePrinter(handle, data)
                win32print.EndPagePrinter(handle)
            finally:
                win32print.EndDocPrinter(handle)
        finally:
            win32print.ClosePrinter(handle)
    elif mode == "file":
        Path(config["file_path"] or (db.ensure_output_dir() / "last_receipt.bin")).write_bytes(data)
    else:
        raise RuntimeError("No receipt printer is set up on this till.")


def is_configured(config: dict | None = None) -> bool:
    return (config or load_config())["mode"] != "none"


def print_invoice(conn, invoice_id: int, *, duplicate: bool = False, open_drawer: bool | None = None) -> None:
    """Print a sale's receipt on the thermal printer (and open the drawer
    for a cash sale, if set up). Raises on printer problems - callers show
    the message; the sale itself is already saved."""
    from . import receipts
    config = load_config()
    text = receipts.build_receipt_text(conn, invoice_id, duplicate=duplicate)
    if open_drawer is None:
        inv = conn.execute("SELECT payment_type FROM invoices WHERE id=?", (invoice_id,)).fetchone()
        open_drawer = bool(config.get("open_drawer_on_cash")) and not duplicate and inv is not None \
            and inv["payment_type"] in ("cash", "mixed")
    send(receipt_bytes(text, open_drawer=open_drawer), config)


def print_text(text: str, *, open_drawer: bool = False) -> None:
    """Print any plain-text slip (X/Z report, voucher, shift hand-over)."""
    config = load_config()
    send(receipt_bytes(text, open_drawer=open_drawer), config)


def open_drawer(config: dict | None = None) -> None:
    send(INIT + DRAWER_KICK, config)
