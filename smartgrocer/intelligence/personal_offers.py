"""Automatic personalised promotions (3.1).

For each customer, picks ONE offer from their own buying and their segment,
and saves it as a normal promotion rule that only that customer can use
(promotion_rules with config {"customers": [id]}, named customers only,
one use, a short validity). The till applies it by itself when the customer
is chosen, the receipt reminds them of it, and the Promotion results report
shows whether it worked. The research bundle results (association rules)
are read, never changed.

Who gets what (defaults in OFFER_POLICY, editable):
  At risk     - "come back" offer: % off their most-bought item
  High value  - thank-you offer: % off an item often bought WITH their
                favourite (from the research bundles), else their favourite
  Regular     - % off an item bought with their favourite (cross-sell)
  New         - % off their first item again, to bring them back
  Occasional / Inactive / No purchases - nothing automatic
Customers who already hold a live personal offer are skipped.

Off until switched on (app_settings personal_offers_auto = 1); then the till
makes new offers at most once every 7 days.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta

from . import segments as seg_mod

OFFER_POLICY = {
    "At risk": {"percent": 10, "kind": "favourite", "label": "We miss you"},
    "High value": {"percent": 5, "kind": "cross_sell", "label": "Thank you"},
    "Regular": {"percent": 5, "kind": "cross_sell", "label": "Try this"},
    "New": {"percent": 5, "kind": "favourite", "label": "Welcome back"},
}
DAYS_VALID = 14
PREFIX = "Personal: "


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _bundle_partner(conn, product_id: int) -> int | None:
    """Most likely companion product: first from the research bundle results
    (analytics cache), else from plain 'bought on the same bill' counts."""
    try:
        row = conn.execute("SELECT payload_json FROM analytics_cache WHERE kind='bundles'").fetchone()
        if row and row[0]:
            data = json.loads(row[0])
            items = data if isinstance(data, list) else data.get("rules", []) if isinstance(data, dict) else []
            name = conn.execute("SELECT name_en FROM products WHERE id=?", (product_id,)).fetchone()
            for r in items:
                if not isinstance(r, dict):
                    continue
                ant, cons = r.get("antecedent") or r.get("a") or r.get("item_a"), r.get("consequent") or r.get("b") or r.get("item_b")
                for x, y in ((ant, cons), (cons, ant)):
                    if name and x in (name[0], product_id, str(product_id)) and y:
                        pid = conn.execute("SELECT id FROM products WHERE (name_en=? OR id=?) AND active=1",
                                           (y, y)).fetchone()
                        if pid and pid[0] != product_id:
                            return pid[0]
    except (ValueError, TypeError):
        pass
    since = (datetime.now() - timedelta(days=180)).isoformat(timespec="seconds")
    row = conn.execute(
        """SELECT b.product_id, COUNT(*) n FROM invoice_items a JOIN invoice_items b
               ON b.invoice_id = a.invoice_id AND b.product_id <> a.product_id
           JOIN invoices i ON i.id = a.invoice_id JOIN products p ON p.id = b.product_id
           WHERE a.product_id=? AND i.voided=0 AND i.datetime >= ? AND p.active=1
           GROUP BY b.product_id ORDER BY n DESC LIMIT 1""", (product_id, since)).fetchone()
    return row[0] if row and row[1] >= 2 else None


def live_offers(conn, customer_id: int | None = None) -> list:
    """Live personal offers - for one customer, or everyone's."""
    from .. import promotions_engine
    if customer_id is not None:
        return promotions_engine.personal_rules_for(conn, customer_id)
    rows = conn.execute("SELECT * FROM promotion_rules WHERE active=1 AND name LIKE ? AND (ends_at IS NULL OR ends_at >= ?)",
                        (PREFIX + "%", date.today().isoformat())).fetchall()
    return [r for r in rows if not r["max_uses_total"] or promotions_engine._uses(conn, r["id"]) < r["max_uses_total"]]


def propose(conn, *, policy: dict | None = None, as_of: str | None = None) -> list[dict]:
    """What would be offered, to whom and why. Writes nothing."""
    policy = policy or OFFER_POLICY
    held = set()
    for r in live_offers(conn):
        held.update(json.loads(r["config_json"]).get("customers") or [])
    out = []
    for c in seg_mod.segment_customers(conn, as_of):
        rule = policy.get(c["segment"])
        if not rule or c["customer_id"] in held:
            continue
        fav = seg_mod.favourite_products(conn, c["customer_id"], limit=1)
        if not fav:
            continue
        target = fav[0]["product_id"]
        reason = f"buys {fav[0]['name']} most"
        if rule["kind"] == "cross_sell":
            partner = _bundle_partner(conn, target)
            if partner:
                reason = f"often bought with {fav[0]['name']}"
                target = partner
        p = conn.execute("SELECT name_en FROM products WHERE id=?", (target,)).fetchone()
        out.append({"customer_id": c["customer_id"], "customer": c["name"], "segment": c["segment"],
                    "product_id": target, "product": p[0], "percent": rule["percent"], "label": rule["label"],
                    "reason": reason})
    return out


def create_offers(conn, proposals: list[dict], *, days_valid: int = DAYS_VALID, created_by: int | None = None) -> int:
    """Save proposals as one-use, customer-only promotion rules."""
    from .. import promotions_engine
    start = date.today()
    n = 0
    for p in proposals:
        promotions_engine.save_rule(
            conn, name=f"{PREFIX}{p['label']} - {p['customer']} - {p['product']}"[:120], kind="percent",
            config={"products": [p["product_id"]], "percent": p["percent"], "customers": [p["customer_id"]],
                    "segment": p["segment"], "reason": p["reason"]},
            starts_at=start.isoformat(), ends_at=(start + timedelta(days=days_valid)).isoformat(),
            priority=50, stackable=False, customer_only=True, max_uses_total=1, max_uses_per_customer=1,
            created_by=created_by)
        n += 1
    return n


def auto_generate_if_due(conn, every_days: int = 7) -> int:
    """Called by the till's background check. Does nothing unless the Owner
    switched personal offers on (app_settings personal_offers_auto = 1)."""
    from .. import settings_store
    if settings_store.get(conn, "personal_offers_auto", "0") != "1":
        return 0
    last = settings_store.get(conn, "personal_offers_last", "")
    if last and (date.today() - date.fromisoformat(last[:10])).days < every_days:
        return 0
    n = create_offers(conn, propose(conn))
    settings_store.set(conn, "personal_offers_last", _now())
    return n


