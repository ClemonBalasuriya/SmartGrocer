"""Phase 3: promotion rules engine, loyalty tiers, birthday rewards."""

from datetime import datetime

import pytest

from smartgrocer import customers, loyalty, pos
from smartgrocer import promotions_engine as pe
from tests.test_core_hardening import _empty_db, _product


def _shop():
    conn, _ = _empty_db()
    soap = _product(conn, "S1", "Soap", 100, 50)
    rice = _product(conn, "R1", "Rice", 250, 50)
    tea = _product(conn, "T1", "Tea", 400, 50)
    return conn, soap, rice, tea


def _sell(conn, lines, **kw):
    return pos.create_invoice(conn, 1, [pos.CartLine(pid, q) for pid, q in lines], apply_promotions=True, **kw)


def test_bogo_gives_every_second_unit_free():
    conn, soap, *_ = _shop()
    pe.save_rule(conn, name="Soap BOGO", kind="bogo", config={"products": [soap]})
    inv = _sell(conn, [(soap, 5)])                  # 5 units -> 2 free
    assert inv.net_total == 300.0
    item = conn.execute("SELECT promotion_id FROM invoice_items WHERE invoice_id=?", (inv.invoice_id,)).fetchone()
    assert item[0] is not None


def test_buy_x_get_y_on_another_product_at_half_price():
    conn, soap, rice, tea = _shop()
    pe.save_rule(conn, name="Rice x2 -> Tea 50%", kind="buy_x_get_y",
                 config={"products": [rice], "buy_qty": 2, "get_qty": 1, "get_products": [tea], "get_percent": 50})
    inv = _sell(conn, [(rice, 2), (tea, 1)])
    assert inv.net_total == 500 + 200


def test_bundle_price():
    conn, soap, rice, tea = _shop()
    pe.save_rule(conn, name="Breakfast pack", kind="bundle_price",
                 config={"items": [{"product": rice, "qty": 1}, {"product": tea, "qty": 1}], "price": 550})
    assert _sell(conn, [(rice, 2), (tea, 1)]).net_total == 550 + 250


def test_happy_hour_only_inside_its_hours():
    conn, soap, *_ = _shop()
    pe.save_rule(conn, name="Evening soap", kind="happy_hour", config={"products": [soap], "percent": 20},
                 time_from="18:00", time_to="20:00")
    lines = lambda: [pe.Line(soap, 1, 100.0)]  # noqa: E731
    assert pe.evaluate(conn, ln := lines(), at=datetime(2026, 12, 19, 18, 30)) and ln[0].extra == 20.0
    assert not pe.evaluate(conn, lines(), at=datetime(2026, 12, 19, 12, 0))


def test_stacking_rules():
    conn, soap, *_ = _shop()
    pe.save_rule(conn, name="10% soap", kind="percent", config={"products": [soap], "percent": 10}, priority=1)
    pe.save_rule(conn, name="Extra 5 off", kind="fixed_off", config={"products": [soap], "amount_each": 5},
                 priority=2)
    ln = [pe.Line(soap, 1, 100.0)]
    pe.evaluate(conn, ln)
    assert ln[0].extra == 10.0                       # second rule not stackable -> skipped
    pe.save_rule(conn, name="Stackable 5 off", kind="fixed_off", config={"products": [soap], "amount_each": 5},
                 priority=3, stackable=True)
    ln = [pe.Line(soap, 1, 100.0)]
    pe.evaluate(conn, ln)
    assert ln[0].extra == 10.0                       # first rule locked the line
    ln = [pe.Line(soap, 1, 100.0, discount=10.0)]    # line already had an offer discount
    applied = pe.evaluate(conn, ln)
    assert [a.name for a in applied] == ["Stackable 5 off"] and ln[0].extra == 5.0


def test_usage_limits_and_void_frees_a_use():
    conn, soap, *_ = _shop()
    cid = customers.add_customer(conn, "A", "0771", "x", 0)
    pe.save_rule(conn, name="Once each", kind="percent", config={"products": [soap], "percent": 50},
                 max_uses_per_customer=1)
    first = _sell(conn, [(soap, 1)], customer_id=cid)
    assert first.net_total == 50.0
    assert _sell(conn, [(soap, 1)], customer_id=cid).net_total == 100.0
    assert _sell(conn, [(soap, 1)]).net_total == 100.0          # walk-ins can't use a per-customer rule
    pos.void_invoice(conn, first.invoice_id)
    assert _sell(conn, [(soap, 1)], customer_id=cid).net_total == 50.0


def test_invalid_rules_are_refused():
    conn, soap, *_ = _shop()
    with pytest.raises(ValueError):
        pe.save_rule(conn, name="x", kind="percent", config={"products": [soap], "percent": 150})
    with pytest.raises(ValueError):
        pe.save_rule(conn, name="x", kind="happy_hour", config={"products": [soap], "percent": 10})
    with pytest.raises(ValueError):
        pe.save_rule(conn, name="x", kind="bogo", config={})


def test_promotions_off_unless_the_till_asks():
    conn, soap, *_ = _shop()
    pe.save_rule(conn, name="Soap BOGO", kind="bogo", config={"products": [soap]})
    assert pos.create_invoice(conn, 1, [pos.CartLine(soap, 2)]).net_total == 200.0


def test_tiers_from_spending_change_points_and_gate_promotions():
    conn, soap, rice, tea = _shop()
    loyalty.update_settings(conn, enabled=True, points_per_lkr=0.01, min_purchase=0, points_per_redemption=100,
                            redemption_value_lkr=50, max_redeem_lkr=0, points_expiry_days=0)
    loyalty.save_tier(conn, "gold", min_spend_12m=1000, points_multiplier=2, birthday_points=100)
    loyalty.save_tier(conn, "silver", min_spend_12m=500, points_multiplier=1, birthday_points=50)
    cid = customers.add_customer(conn, "B", "0772", "x", 0)
    pe.save_rule(conn, name="Gold tea", kind="percent", config={"products": [tea], "percent": 25}, min_tier="gold")
    assert _sell(conn, [(tea, 1)], customer_id=cid).net_total == 400.0       # not gold yet
    pos.create_invoice(conn, 1, [pos.CartLine(rice, 4)], customer_id=cid)    # spend now 1400
    loyalty.refresh_tiers(conn)
    assert loyalty.customer_tier(conn, cid) == "gold"
    inv = _sell(conn, [(tea, 1)], customer_id=cid)
    assert inv.net_total == 300.0 and inv.points_earned == 6                # 300 * 0.01 * 2


def test_birthday_points_once_a_year():
    conn, *_ = _shop()
    loyalty.update_settings(conn, enabled=True, points_per_lkr=0.01, min_purchase=0, points_per_redemption=100,
                            redemption_value_lkr=50, max_redeem_lkr=0, points_expiry_days=0)
    cid = customers.add_customer(conn, "C", "0773", "x", 0)
    conn.execute("UPDATE customers SET birthday='1999-12-19' WHERE id=?", (cid,))
    conn.commit()
    assert loyalty.birthday_rewards(conn, "2026-12-19") == 1
    assert loyalty.birthday_rewards(conn, "2026-12-19") == 0
    assert loyalty.balance(conn, cid) == 50
    assert loyalty.birthday_rewards(conn, "2026-12-20") == 0


def test_promotion_performance_report():
    conn, soap, *_ = _shop()
    rid = pe.save_rule(conn, name="Soap BOGO", kind="bogo", config={"products": [soap]})
    _sell(conn, [(soap, 2)])
    perf = {r["id"]: r for r in pe.performance(conn, "2000-01-01", "2100-01-01")}
    assert perf[rid]["sales"] == 1 and perf[rid]["discount"] == 100.0
