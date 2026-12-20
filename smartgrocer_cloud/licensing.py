"""Signed licence tokens (Ed25519).

The server signs {shop, plan, valid_until, max_branches}; tills verify the
signature with the server's PUBLIC key (fetched once when the till is
paired), so a licence can be checked offline and can't be edited by hand.
The private key stays on the server (a file on the Docker volume, created on
first start).
"""

from __future__ import annotations

import base64
import json
import os
from datetime import date, datetime, timedelta, timezone

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def load_or_create_key(path: str) -> Ed25519PrivateKey:
    if os.path.exists(path):
        with open(path, "rb") as f:
            return serialization.load_pem_private_key(f.read(), password=None)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption())
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(pem)
    return key


def public_pem(key: Ed25519PrivateKey) -> str:
    return key.public_key().public_bytes(serialization.Encoding.PEM,
                                         serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def sign(key: Ed25519PrivateKey, payload: dict) -> str:
    body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return _b64(body) + "." + _b64(key.sign(body))


def verify(public_key_pem: str, token: str) -> dict:
    """Return the payload if the signature is genuine, else raise ValueError."""
    try:
        body_b64, sig_b64 = token.split(".")
        body = _unb64(body_b64)
        pub = serialization.load_pem_public_key(public_key_pem.encode())
        if not isinstance(pub, Ed25519PublicKey):
            raise ValueError("wrong key type")
        pub.verify(_unb64(sig_b64), body)
        return json.loads(body)
    except Exception as e:  # noqa: BLE001 - any failure means "not a valid licence"
        raise ValueError(f"Licence is not genuine: {e.__class__.__name__}") from None


def extend(valid_until: str | None, months: int, today: date | None = None) -> str:
    """New end date: from the later of today and the current end date."""
    today = today or datetime.now(timezone.utc).date()
    start = max(today, date.fromisoformat(valid_until)) if valid_until else today
    y, m = start.year, start.month + months
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    day = min(start.day, [31, 29 if y % 4 == 0 and (y % 100 or y % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31,
                          30, 31][m - 1])
    return date(y, m, day).isoformat()


GRACE_DAYS = 14


def status(payload: dict | None, today: date | None = None) -> dict:
    """What a till should do. The till NEVER stops selling because of the
    licence; after the grace period, cloud features pause and reminders show."""
    today = today or date.today()
    if not payload:
        return {"state": "none", "message": "No SmartGrocer licence on this till yet."}
    end = date.fromisoformat(payload["valid_until"])
    if today <= end:
        left = (end - today).days
        return {"state": "active", "days_left": left,
                "message": f"Licence ({payload.get('plan')}) valid until {end}." +
                           (f" Renew soon - {left} day(s) left." if left <= 14 else "")}
    over = (today - end).days
    if over <= GRACE_DAYS:
        return {"state": "grace", "days_over": over,
                "message": f"Licence ended {end}. {GRACE_DAYS - over} day(s) of grace left - please renew."}
    return {"state": "expired", "days_over": over,
            "message": f"Licence ended {end}. Selling still works; branch sync and the owner app are paused "
                       "until it is renewed."}
