"""PayHere (Sri Lankan payment gateway) - Checkout and Recurring API.

Implemented exactly as PayHere's own developer documentation describes
(support.payhere.lk -> API & Mobile SDK -> Checkout API / Recurring API):

- The shop's browser POSTs a form to /pay/checkout (www.payhere.lk live,
  sandbox.payhere.lk for testing). `hash` = UPPER(MD5(merchant_id + order_id
  + amount(2 decimals, no thousands separator) + currency + UPPER(MD5(merchant_secret)))),
  made on the server only.
- Recurring: add `recurrence` ("1 Month") and `duration` ("Forever").
- PayHere calls notify_url (must be public HTTPS). Verify md5sig =
  UPPER(MD5(merchant_id + order_id + payhere_amount + payhere_currency +
  status_code + UPPER(MD5(merchant_secret)))) and only accept status_code 2.

Merchant ID and secret come from environment variables (never in code). The
secret is per domain - register the cloud server's domain in the PayHere
account (Integrations -> Add Domain/App) first.
"""

from __future__ import annotations

import hashlib
import hmac
import os

LIVE_URL = "https://www.payhere.lk/pay/checkout"
SANDBOX_URL = "https://sandbox.payhere.lk/pay/checkout"


def config() -> dict:
    return {"merchant_id": os.environ.get("PAYHERE_MERCHANT_ID", ""),
            "merchant_secret": os.environ.get("PAYHERE_MERCHANT_SECRET", ""),
            "sandbox": os.environ.get("PAYHERE_SANDBOX", "1") == "1"}


def enabled() -> bool:
    c = config()
    return bool(c["merchant_id"] and c["merchant_secret"])


def _md5u(s: str) -> str:
    return hashlib.md5(s.encode()).hexdigest().upper()


def amount_str(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def checkout_hash(merchant_id: str, order_id: str, amount: str, currency: str, merchant_secret: str) -> str:
    return _md5u(merchant_id + order_id + amount + currency + _md5u(merchant_secret))


def notify_sig(merchant_id: str, order_id: str, payhere_amount: str, payhere_currency: str, status_code: str,
               merchant_secret: str) -> str:
    return _md5u(merchant_id + order_id + payhere_amount + payhere_currency + status_code + _md5u(merchant_secret))


def verify_notify(form: dict, merchant_secret: str | None = None, merchant_id: str | None = None) -> bool:
    cfg = config()
    secret = merchant_secret if merchant_secret is not None else cfg["merchant_secret"]
    mid = merchant_id if merchant_id is not None else cfg["merchant_id"]
    if not secret or form.get("merchant_id") != mid:
        return False
    expected = notify_sig(form.get("merchant_id", ""), form.get("order_id", ""), form.get("payhere_amount", ""),
                          form.get("payhere_currency", ""), str(form.get("status_code", "")), secret)
    return hmac.compare_digest(expected, str(form.get("md5sig", "")).upper())


def form_fields(*, order_id: str, items: str, amount_cents: int, first_name: str, last_name: str, email: str,
                phone: str, address: str, city: str, return_url: str, cancel_url: str, notify_url: str,
                recurring: bool = False, custom_1: str = "", currency: str = "LKR") -> dict:
    cfg = config()
    amount = amount_str(amount_cents)
    fields = {"merchant_id": cfg["merchant_id"], "return_url": return_url, "cancel_url": cancel_url,
              "notify_url": notify_url, "first_name": first_name, "last_name": last_name, "email": email,
              "phone": phone, "address": address, "city": city, "country": "Sri Lanka", "order_id": order_id,
              "items": items, "currency": currency, "amount": amount, "custom_1": custom_1,
              "hash": checkout_hash(cfg["merchant_id"], order_id, amount, currency, cfg["merchant_secret"])}
    if recurring:
        fields.update({"recurrence": "1 Month", "duration": "Forever"})
    return fields


def action_url() -> str:
    return SANDBOX_URL if config()["sandbox"] else LIVE_URL
