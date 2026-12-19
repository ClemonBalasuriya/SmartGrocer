"""Printed vouchers (3.0): text slip plus a QR code holding the voucher code,
so the till can scan it instead of typing it.

The QR uses the standard ESC/POS "GS ( k" commands (model 2) supported by
common 80 mm thermal printers (Epson TM-T20/T82 class, XPrinter and most
clones). A printer without QR support simply prints the code as text, which
is always on the slip as well.
"""

from __future__ import annotations

from . import printing
from .receipts import RECEIPT_WIDTH


def voucher_text(v, shop_name: str = "SmartGrocer") -> str:
    w = RECEIPT_WIDTH
    lines = [shop_name.center(w), "GIFT VOUCHER".center(w), "=" * w,
             f"LKR {v['balance']:,.2f}".center(w), "", f"Code   : {v['code']}"]
    if v["expires_at"]:
        lines.append(f"Expires: {v['expires_at'][:10]}")
    lines += [f"Issued : {v['created_at'][:10]}", "-" * w,
              "Can be used in part; the rest stays".center(w), "on the voucher. Not exchangeable for cash.".center(w),
              "=" * w]
    return "\n".join(lines)


def qr_bytes(data: str, size: int = 6) -> bytes:
    payload = data.encode("ascii", "ignore")
    n = len(payload) + 3
    pl, ph = n % 256, n // 256
    return (b"\x1b\x61\x01"                                   # centre
            + b"\x1d\x28\x6b\x04\x00\x31\x41\x32\x00"        # model 2
            + b"\x1d\x28\x6b\x03\x00\x31\x43" + bytes([max(1, min(16, size))])   # module size
            + b"\x1d\x28\x6b\x03\x00\x31\x45\x31"            # error correction M
            + b"\x1d\x28\x6b" + bytes([pl, ph]) + b"\x31\x50\x30" + payload       # store data
            + b"\x1d\x28\x6b\x03\x00\x31\x51\x30"            # print
            + b"\x1b\x61\x00\n")                              # back to left


def voucher_bytes(v, shop_name: str = "SmartGrocer") -> bytes:
    body = printing.receipt_bytes(voucher_text(v, shop_name), cut=False)
    return body + qr_bytes(v["code"]) + printing.receipt_bytes("\n", cut=True)


def print_voucher(v, shop_name: str = "SmartGrocer") -> None:
    printing.send(voucher_bytes(v, shop_name), printing.load_config())
