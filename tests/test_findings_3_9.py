"""3.9: the research findings are built into the software and stay that way."""

from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

from smartgrocer import forecasting, pos, promotions_engine as pe, report_catalog
from smartgrocer.intelligence import findings
from tests.test_core_hardening import _empty_db, _product

TODAY = date.today()


def test_code_matches_every_published_finding():
    checks = findings.verify()
    assert checks and all(c["ok"] for c in checks), [c for c in checks if not c["ok"]]
    assert {c["finding"] for c in checks} >= {"F1", "F1b", "F1c", "F2", "F3", "F4", "F5"}
    text = findings.as_text(checks)
    assert "0.4151" in text and "p = 0.3721" in text and f"{len(checks)}/{len(checks)}" in text


def test_intermittent_detection_and_candidates():
    idx = pd.date_range("2026-01-01", periods=90, freq="D")
    lumpy = pd.Series(np.where(np.arange(90) % 3 == 0, 4.0, 0.0), index=idx)
    steady = pd.Series(np.full(90, 5.0), index=idx)
    assert forecasting.is_intermittent(lumpy) and not forecasting.is_intermittent(steady)
    scores = forecasting.rolling_origin_cv(lumpy, None, registry={**forecasting.MODEL_REGISTRY,
                                                                  **forecasting.INTERMITTENT_MODEL_REGISTRY})
    assert "SBA" in scores and "Croston" in scores
    assert "SBA" not in forecasting.rolling_origin_cv(lumpy, None)   # thesis default unchanged


def test_markdown_offer_ends_on_expiry_and_refuses_expired():
    conn, _ = _empty_db()
    pid = _product(conn, "M1", "Milk", 200, 10)
    end = (TODAY + timedelta(days=3)).isoformat()
    rid = findings.markdown_offer(conn, {"product_id": pid, "name": "Milk", "suggested_discount_pct": 20.0,
                                         "expiry_date": end})
    r = conn.execute("SELECT kind, ends_at, config_json FROM promotion_rules WHERE id=?", (rid,)).fetchone()
    assert r["kind"] == "percent" and r["ends_at"] == end and '"percent": 20.0' in r["config_json"]
    for bad in ({"suggested_discount_pct": 0, "expiry_date": end},
                {"suggested_discount_pct": 10, "expiry_date": (TODAY - timedelta(days=1)).isoformat()}):
        try:
            findings.markdown_offer(conn, {"product_id": pid, "name": "Milk", **bad})
            raise AssertionError("should refuse")
        except ValueError:
            pass


def test_bundle_offer_applies_at_till_and_never_below_cost():
    conn, _ = _empty_db()
    a = _product(conn, "B1", "Bread", 150, 50, cost=100)
    b = _product(conn, "B2", "Butter", 350, 50, cost=280)
    try:
        findings.bundle_offer(conn, [a, b], 300, "too cheap")
        raise AssertionError("below cost must be refused")
    except ValueError:
        pass
    rid = findings.bundle_offer(conn, [a, b], 450, "Bread + Butter")
    rule = conn.execute("SELECT * FROM promotion_rules WHERE id=?", (rid,)).fetchone()
    assert rule["kind"] == "bundle_price" and rule["active"] == 1
    applied = pe.evaluate(conn, [pe.Line(a, 1, 150.0), pe.Line(b, 1, 350.0)])
    assert [(x.rule_id, x.discount) for x in applied] == [(rid, 50.0)]


def test_clearance_plan_bundles_slow_mover_and_skips_empty_shelf():
    conn, _ = _empty_db()
    fast = _product(conn, "F1", "Rice", 300, 100000)
    others = [_product(conn, f"O{i}", f"Other {i}", 100, 100000) for i in range(6)]
    slow = _product(conn, "S1", "Jam", 400, 150)
    empty = _product(conn, "S2", "Pickle", 400, 0)
    for d in range(1, 120):
        at = (datetime.combine(TODAY - timedelta(days=d), datetime.min.time()) + timedelta(hours=10)
              ).isoformat(timespec="seconds")
        lines = [pos.CartLine(fast, 2)] + [pos.CartLine(o, 1 + (d + i) % 2) for i, o in enumerate(others)]
        if d > 30 or d % 10 == 0:       # the slow mover used to sell daily, now only now and then
            lines.append(pos.CartLine(slow, 1))
        pos.create_invoice(conn, 1, lines, sold_at=at)
    plan = findings.clearance_plan(conn)
    assert any(r["product_id"] == slow for r in plan)
    assert all(r["on_hand"] > 0 for r in plan)
    assert all(r["product_id"] != empty for r in plan)
    for r in plan:
        assert r["action"] in ("bundle", "markdown", "hold") and r["why"]
        if r["action"] == "bundle":
            assert r["partner_id"] and r["bundle_price"] <= r["normal_price"]
        if r["action"] == "hold":
            assert "not profit" in r["why"]


def test_reports_in_catalogue():
    conn, _ = _empty_db()
    title, cols, rows = report_catalog.run(conn, "research_findings", *report_catalog.default_range())
    assert len(rows) == len(findings.FINDINGS) and all(r["ok"] == "yes" for r in rows)
    title, cols, rows = report_catalog.run(conn, "clearance_plan", *report_catalog.default_range())
    assert isinstance(rows, list)
