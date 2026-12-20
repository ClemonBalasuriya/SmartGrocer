"""3.8: every thesis objective is re-evaluated automatically on live data."""

import json
from datetime import date, datetime, timedelta

from smartgrocer import field_test, pos
from smartgrocer.intelligence import research_monitor
from tests.test_core_hardening import _empty_db, _product

TODAY = date.today()


def _at(days_ago):
    return (datetime.combine(TODAY - timedelta(days=days_ago), datetime.min.time()) + timedelta(hours=11)
            ).isoformat(timespec="seconds")


def test_full_run_reports_every_objective_and_what_is_missing():
    conn, _ = _empty_db()
    pids = [_product(conn, f"P{i}", f"Item {i}", 100 + i, 100000) for i in range(6)]
    for d in range(1, 100):
        lines = [pos.CartLine(pid, 1 + (d + i) % 3 + (2 if (d % 7) in (5, 6) else 0)) for i, pid in enumerate(pids)]
        pos.create_invoice(conn, 1, lines, sold_at=_at(d))
    res = research_monitor.run(conn)
    objs = {o["objective"].split(" ")[0]: o for o in res["objectives"]}
    assert set(objs) == {"1", "2", "3", "4", "6b"}
    assert objs["1"]["status"] == "result" and "beat Seasonal Naive" in objs["1"]["summary"]
    assert objs["2"]["status"] == "collecting data" and objs["2"]["needs"]
    assert objs["4"]["status"] == "collecting data"
    assert objs["6b"]["status"] == "pending"
    assert res["data"]["bills"] == 99
    assert research_monitor.latest(conn)["computed_at"] == res["computed_at"]
    assert research_monitor.due(conn) is False
    assert "Objective 1" in research_monitor.as_text(res)


def test_field_test_result_is_kept_for_objective_6b():
    conn, _ = _empty_db()
    research_monitor.save_field_test(conn, {"offline_sales": 12, "synced": 12, "duplicates": 0, "missing": 0,
                                            "wait_seconds": {"median": 40.0, "max": 300.0}, "passed": True})
    o = research_monitor.objective6b(conn)
    assert o["status"] == "result" and "PASSED" in o["summary"]


def test_research_report_in_catalogue():
    from smartgrocer import report_catalog
    conn, _ = _empty_db()
    title, cols, rows = report_catalog.run(conn, "research", *report_catalog.default_range())
    assert len(rows) == 5 and {c[0] for c in cols} == {"objective", "status", "result", "needed"}
