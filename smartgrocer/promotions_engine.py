"""SmartGrocer 3.0 - promotion rules engine.

Separate from the research modules: `offers.py` (percentage offers used in
the thesis) and `promotions.py` / `clearance.py` (research suggestions) are
not changed. Offer discounts the till already applied stay on their lines;
this engine adds rule-based promotions on top, following the stacking rules
below.

Rule kinds (promotion_rules.kind) and their config_json:

- "percent"      {"products": [ids], "categories": ["Rice"], "percent": 10}
- "fixed_off"    {"products": [...], "categories": [...], "amount_each": 20}
- "happy_hour"   same as "percent"; time_from/time_to say when it runs
- "bogo"         {"products": [...], "categories": [...]}   buy one, get one free
- "buy_x_get_y"  {"products": [...], "categories": [...], "buy_qty": 2, "get_qty": 1,
                  "get_products": [...] (optional, default = same items), "get_percent": 100}
- "bundle_price" {"items": [{"product": id, "qty": 1}, ...], "price": 500}

Stacking (simple to explain to staff):
- Rules run in priority order (lower number first).
- A non-stackable rule only applies to a line that has no discount yet, and
  once applied that line takes no more promotions.
- A stackable rule may apply on top of other discounts, but never to a
  line already locked by a non-stackable rule.
- A line's total discount is never more than the line itself.

Limits: total uses, uses per customer, named customers only, minimum
loyalty tier, date range, days of the week and time of day.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime

from . import money as m

KINDS = ("percent", "fixed_off", "happy_hour", "bogo", "buy_x_get_y", "bundle_price")
KIND_LABELS = {"percent": "% off", "fixed_off": "LKR off each", "happy_hour": "Happy hour % off",
               "bogo": "Buy 1 get 1 free", "buy_x_get_y": "Buy X get Y", "bundle_price": "Bundle price"}
TIER_ORDER = {None: 0, "": 0, "silver": 1, "gold": 2, "platinum": 3}


@dataclass
class Line:
    product_id: int
    qty: float
    unit_price: float
    category: str | None = None
    discount: float = 0.0          # already on the line (offers, manual)
    extra: float = 0.0             # added by this engine
    locked: bool = False
    rule_ids: list = field(default_factory=list)

    @property
    def gross(self) -> float:
        return m.mul(self.unit_price, self.qty)

    @property
    def room(self) -> float:
        return m.money(self.gross - self.discount - self.extra)


@dataclass
class Applied:
    rule_id: int
    name: str
    discount: float


def _now() -> datetime:
    return datetime.now()


def list_rules(conn, active_only: bool = False) -> list:
    sql = "SELECT * FROM promotion_rules"
    if active_only:
        sql += " WHERE active=1"
    return conn.execute(sql + " ORDER BY priority, id").fetchall()


def save_rule(conn, *, name: str, kind: str, config: dict, starts_at=None, ends_at=None, days_of_week=None,
              time_from=None, time_to=None, priority: int = 100, stackable: bool = False,
              customer_only: bool = False, min_tier: str | None = None, max_uses_total: int | None = None,
              max_uses_per_customer: int | None = None, active: bool = True, created_by: int | None = None,
              rule_id: int | None = None) -> int:
    """Create (or, with rule_id, update) a rule after checking it makes sense."""
    if kind not in KINDS:
        raise ValueError(f"Unknown promotion type: {kind}")
    if not (name or "").strip():
        raise ValueError("Give the promotion a name.")
    _validate_config(kind, config)
    if kind == "happy_hour" and not (time_from and time_to):
        raise ValueError("A happy hour needs a start and end time.")
    if min_tier not in (None, "", "silver", "gold", "platinum"):
        raise ValueError("Tier must be silver, gold or platinum.")
    if (max_uses_per_customer or min_tier) and not customer_only:
        customer_only = True   # can't count or check tiers for a walk-in
    vals = (name.strip(), kind, json.dumps(config), starts_at or None, ends_at or None, days_of_week or None,
            time_from or None, time_to or None, int(priority), 1 if stackable else 0, 1 if customer_only else 0,
            min_tier or None, max_uses_total, max_uses_per_customer, 1 if active else 0)
    if rule_id:
        conn.execute(
            """UPDATE promotion_rules SET name=?, kind=?, config_json=?, starts_at=?, ends_at=?, days_of_week=?,
               time_from=?, time_to=?, priority=?, stackable=?, customer_only=?, min_tier=?, max_uses_total=?,
               max_uses_per_customer=?, active=? WHERE id=?""", (*vals, rule_id))
    else:
        cur = conn.execute(
            """INSERT INTO promotion_rules (name, kind, config_json, starts_at, ends_at, days_of_week, time_from,
               time_to, priority, stackable, customer_only, min_tier, max_uses_total, max_uses_per_customer,
               active, created_at, created_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (*vals, _now().isoformat(timespec="seconds"), created_by))
        rule_id = cur.lastrowid
    conn.commit()
    return rule_id


def set_active(conn, rule_id: int, active: bool) -> None:
    conn.execute("UPDATE promotion_rules SET active=? WHERE id=?", (1 if active else 0, rule_id))
    conn.commit()


def _validate_config(kind: str, c: dict) -> None:
    if kind == "bundle_price":
        items = c.get("items") or []
        if len(items) < 1 or any(int(i.get("qty", 1)) < 1 for i in items):
            raise ValueError("A bundle needs at least one item with a quantity.")
        if float(c.get("price", 0)) <= 0:
            raise ValueError("Give the bundle price.")
        return
    if not (c.get("products") or c.get("categories")):
        raise ValueError("Choose the products or categories this promotion covers.")
    if kind in ("percent", "happy_hour") and not (0 < float(c.get("percent", 0)) <= 100):
        raise ValueError("The percentage must be between 0 and 100.")
    if kind == "fixed_off" and float(c.get("amount_each", 0)) <= 0:
        raise ValueError("Give the amount off each item.")
    if kind == "buy_x_get_y":
        if int(c.get("buy_qty", 0)) < 1 or int(c.get("get_qty", 0)) < 1:
            raise ValueError("Buy and get quantities must be at least 1.")
        if not (0 < float(c.get("get_percent", 100)) <= 100):
            raise ValueError("The 'get' discount must be between 0 and 100 %.")


def _covers(c: dict, line: Line, key_p="products", key_c="categories") -> bool:
    return line.product_id in (c.get(key_p) or []) or (line.category and line.category in (c.get(key_c) or []))


def _is_live(rule, at: datetime) -> bool:
    if not rule["active"]:
        return False
    iso = at.isoformat(timespec="seconds")
    if rule["starts_at"] and iso < rule["starts_at"]:
        return False
    if rule["ends_at"] and iso > (rule["ends_at"] if len(rule["ends_at"]) > 10 else rule["ends_at"] + "T23:59:59"):
        return False
    if rule["days_of_week"]:
        if str(at.weekday()) not in {d.strip() for d in rule["days_of_week"].split(",")}:
            return False
    hm = at.strftime("%H:%M")
    if rule["time_from"] and rule["time_to"]:
        if rule["time_from"] <= rule["time_to"]:
            if not (rule["time_from"] <= hm < rule["time_to"]):
                return False
        elif not (hm >= rule["time_from"] or hm < rule["time_to"]):  # crosses midnight
            return False
    return True


def _uses(conn, rule_id: int, customer_id: int | None = None) -> int:
    sql = "SELECT COUNT(DISTINCT invoice_id) FROM promotion_usage WHERE rule_id=? AND reversed=0"
    params: list = [rule_id]
    if customer_id is not None:
        sql += " AND customer_id=?"
        params.append(customer_id)
    return conn.execute(sql, params).fetchone()[0]


def _eligible(conn, rule, customer_id, tier) -> bool:
    if rule["customer_only"] and customer_id is None:
        return False
    only_for = json.loads(rule["config_json"]).get("customers")
    if only_for and customer_id not in only_for:       # personal offer for someone else (3.1)
        return False
    if rule["min_tier"] and TIER_ORDER.get(tier, 0) < TIER_ORDER.get(rule["min_tier"], 0):
        return False
    if rule["max_uses_total"] is not None and _uses(conn, rule["id"]) >= rule["max_uses_total"]:
        return False
    if rule["max_uses_per_customer"] is not None and customer_id is not None \
            and _uses(conn, rule["id"], customer_id) >= rule["max_uses_per_customer"]:
        return False
    return True


def _can_take(line: Line, stackable: bool) -> bool:
    if line.locked:
        return False
    if not stackable and (line.discount > 0 or line.extra > 0):
        return False
    return line.room > 0


def _give(line: Line, amount: float, rule, stackable: bool) -> float:
    amount = m.money(min(max(amount, 0.0), line.room))
    if amount <= 0:
        return 0.0
    line.extra = m.money(line.extra + amount)
    line.rule_ids.append(rule["id"])
    if not stackable:
        line.locked = True
    return amount


def _apply_rule(rule, lines: list[Line]) -> float:
    c = json.loads(rule["config_json"])
    kind = rule["kind"]
    stack = bool(rule["stackable"])
    total = 0.0
    if kind in ("percent", "happy_hour"):
        for ln in lines:
            if _covers(c, ln) and _can_take(ln, stack):
                total += _give(ln, m.money(ln.room * float(c["percent"]) / 100.0), rule, stack)
    elif kind == "fixed_off":
        for ln in lines:
            if _covers(c, ln) and _can_take(ln, stack):
                total += _give(ln, m.mul(float(c["amount_each"]), int(ln.qty)), rule, stack)
    elif kind in ("bogo", "buy_x_get_y"):
        buy = 1 if kind == "bogo" else int(c["buy_qty"])
        get = 1 if kind == "bogo" else int(c["get_qty"])
        pct = 100.0 if kind == "bogo" else float(c.get("get_percent", 100))
        buy_lines = [ln for ln in lines if _covers(c, ln) and _can_take(ln, stack)]
        if c.get("get_products"):
            get_lines = [ln for ln in lines if ln.product_id in c["get_products"] and _can_take(ln, stack)]
            units_bought = sum(int(ln.qty) for ln in buy_lines if ln not in get_lines)
            free_units = (units_bought // buy) * get
        else:
            get_lines = buy_lines
            units = sum(int(ln.qty) for ln in buy_lines)
            free_units = (units // (buy + get)) * get
        # the cheapest qualifying units are the free ones
        for ln in sorted(get_lines, key=lambda x: x.unit_price):
            if free_units <= 0:
                break
            n = min(free_units, int(ln.qty))
            got = _give(ln, m.money(m.mul(ln.unit_price, n) * pct / 100.0), rule, stack)
            if got:
                total += got
                free_units -= n
    elif kind == "bundle_price":
        need = {int(i["product"]): int(i.get("qty", 1)) for i in c["items"]}
        by_pid = {}
        for ln in lines:
            if ln.product_id in need and _can_take(ln, stack):
                by_pid.setdefault(ln.product_id, []).append(ln)
        if set(by_pid) != set(need):
            return 0.0
        sets = min(int(sum(x.qty for x in by_pid[p]) // q) for p, q in need.items())
        if sets <= 0:
            return 0.0
        normal = sum(m.mul(by_pid[p][0].unit_price, q) for p, q in need.items())
        saving = m.money((normal - float(c["price"])) * sets)
        if saving <= 0:
            return 0.0
        weights = [m.mul(by_pid[p][0].unit_price, q * sets) for p, q in need.items()]
        shares = m.split(saving, weights)
        for (p, _q), share in zip(need.items(), shares):
            total += _give(by_pid[p][0], share, rule, stack)
    return m.money(total)


def evaluate(conn, lines: list[Line], *, customer_id: int | None = None, tier: str | None = None,
             at: datetime | None = None) -> list[Applied]:
    """Work out promotions for a cart. Mutates `lines` (extra, rule_ids)
    and returns what was applied. Read-only on the database."""
    at = at or _now()
    try:
        rules = list_rules(conn, active_only=True)
    except sqlite3.OperationalError:
        return []
    applied = []
    for rule in rules:
        if not _is_live(rule, at) or not _eligible(conn, rule, customer_id, tier):
            continue
        got = _apply_rule(rule, lines)
        if got > 0:
            applied.append(Applied(rule["id"], rule["name"], got))
    return applied


PERSONAL_PREFIX = "Personal: "


def personal_rules_for(conn, customer_id: int) -> list:
    """Live personal offers (3.1, made by intelligence/personal_offers.py)
    that this customer can still use - for the receipt and the till."""
    from datetime import date as _date
    out = []
    try:
        rows = conn.execute(
            "SELECT * FROM promotion_rules WHERE active=1 AND name LIKE ? AND (ends_at IS NULL OR ends_at >= ?) "
            "ORDER BY id DESC", (PERSONAL_PREFIX + "%", _date.today().isoformat())).fetchall()
    except sqlite3.OperationalError:
        return []
    for r in rows:
        cfg = json.loads(r["config_json"])
        if customer_id in (cfg.get("customers") or []) and (
                not r["max_uses_total"] or _uses(conn, r["id"]) < r["max_uses_total"]):
            out.append(r)
    return out


def record_usage(conn, invoice_id: int, customer_id: int | None, applied: list[Applied]) -> None:
    """Called inside the sale's transaction (no commit)."""
    now = _now().isoformat(timespec="seconds")
    conn.executemany(
        "INSERT INTO promotion_usage (rule_id, invoice_id, customer_id, discount, used_at) VALUES (?,?,?,?,?)",
        [(a.rule_id, invoice_id, customer_id, a.discount, now) for a in applied])


def reverse_usage(conn, invoice_id: int) -> None:
    """A voided sale no longer counts towards usage limits (no commit)."""
    try:
        conn.execute("UPDATE promotion_usage SET reversed=1 WHERE invoice_id=?", (invoice_id,))
    except sqlite3.OperationalError:
        pass


def performance(conn, start: str, end: str) -> list[dict]:
    """Per-promotion results for the report and dashboard."""
    rows = conn.execute(
        """SELECT r.id, r.name, r.kind, COUNT(DISTINCT u.invoice_id) sales, COALESCE(SUM(u.discount),0) discount,
                  COALESCE((SELECT SUM(i.net_total) FROM invoices i WHERE i.voided=0 AND i.id IN
                      (SELECT invoice_id FROM promotion_usage u2 WHERE u2.rule_id=r.id AND u2.reversed=0
                       AND u2.used_at >= ? AND u2.used_at < ?)),0) revenue
           FROM promotion_rules r LEFT JOIN promotion_usage u ON u.rule_id=r.id AND u.reversed=0
                AND u.used_at >= ? AND u.used_at < ?
           GROUP BY r.id ORDER BY discount DESC""", (start, end, start, end)).fetchall()
    return [dict(r) | {"kind_label": KIND_LABELS.get(r["kind"], r["kind"])} for r in rows]
