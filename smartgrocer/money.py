"""
SmartGrocer - one place for money and quantity rounding.

Since 3.6 every money column also has an exact INTEGER cents twin
(net_total -> net_total_cents, kept in step by triggers - see cents.py) and
totals are added up in cents. The decimal columns remain for now (stage 2
of the migration removes them). What this module guarantees is that
every amount the app WRITES is first rounded with decimal arithmetic, not
binary floating point, so totals add up exactly to the cent, and that stock
comparisons tolerate the tiny representation error a REAL column carries.

Rules (the same everywhere, so reports and receipts always agree):
- Money: 2 decimal places, ROUND_HALF_UP (Sri Lankan rupee cents).
- Quantity: 3 decimal places (grams / millilitres for weighed or poured goods).
- A line is rounded once; an invoice total is the sum of its rounded lines.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

_CENT = Decimal("0.01")
_MILLI = Decimal("0.001")

# Half of the smallest quantity step: two quantities closer than this are
# treated as equal when checking stock, so 0.3 kg stock can always cover
# three 0.1 kg sales even though 0.3 - 0.1 - 0.1 is 0.0999... in floating point.
QTY_EPSILON = 0.0005


def _dec(value) -> Decimal:
    # str() first so 0.1 becomes Decimal("0.1"), not 0.1000000000000000055...
    return Decimal(str(value if value is not None else 0))


def money(value) -> float:
    """Round an amount to cents (half-up) and return it as a float for storage."""
    return float(_dec(value).quantize(_CENT, rounding=ROUND_HALF_UP))


def qty(value) -> float:
    """Round a quantity to 3 decimal places (half-up)."""
    return float(_dec(value).quantize(_MILLI, rounding=ROUND_HALF_UP))


def mul(a, b) -> float:
    """a x b rounded to cents, computed in decimal (e.g. unit price x quantity)."""
    return money(_dec(a) * _dec(b))


def total(values) -> float:
    """Exact decimal sum of amounts, rounded to cents."""
    return money(sum((_dec(v) for v in values), Decimal("0")))


def qty_enough(available, requested) -> bool:
    """True if `available` stock covers `requested`, ignoring float noise."""
    return float(available) + QTY_EPSILON >= float(requested)


def split(amount, weights) -> list[float]:
    """Split `amount` across `weights` proportionally, in cents, so the parts
    add back up to exactly `amount` (the last part absorbs the rounding)."""
    weights = [_dec(w) for w in weights]
    whole = sum(weights, Decimal("0"))
    amount_d = _dec(amount)
    if not weights:
        return []
    if whole == 0:
        parts = [Decimal("0")] * (len(weights) - 1)
    else:
        parts = [(amount_d * w / whole).quantize(_CENT, rounding=ROUND_HALF_UP) for w in weights[:-1]]
    parts.append(amount_d - sum(parts, Decimal("0")))
    return [float(p.quantize(_CENT, rounding=ROUND_HALF_UP)) for p in parts]
