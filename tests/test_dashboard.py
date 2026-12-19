"""
End-to-end tests for the owner dashboard: a real server on a free port,
driven over HTTP with a cookie jar, exactly like a phone's browser.
"""
import http.cookiejar
import re
import socket
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from smartgrocer import customers, data_generator, db, expenses, pos, staff
from smartgrocer.dashboard import analytics, kpis
from smartgrocer.dashboard.server import DashboardServer


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def shop():
    path = Path(tempfile.mkdtemp()) / "dash.db"
    conn = db.reset_db(path)
    ids = data_generator.insert_products(conn)
    data_generator.generate_history(conn, ids, days=120, avg_invoices_per_day=25)
    staff.update_pin(conn, 3, "8642")                     # the seeded Owner (id 3) gets a real PIN
    staff.add_staff(conn, "Ruwan", "admin", "5317")
    staff.add_staff(conn, "Kasun", "cashier", "2468")
    cid = customers.add_customer(conn, name="Sunil", phone="0712223334", credit_limit=5000)
    pid = conn.execute("SELECT product_id FROM stock_batches WHERE qty_remaining>3 LIMIT 1").fetchone()[0]
    pos.create_invoice(conn, 1, [pos.CartLine(product_id=pid, qty=1)], payment_type="credit", customer_id=cid)
    expenses.add_expense(conn, category="Rent", amount=25000, paid_from="bank")
    # Only the fast results here; the slow forecasting ones are exercised once,
    # in test_analytics_refresh_computes_every_kind_without_errors.
    analytics.refresh(conn, kinds=[k for k in analytics.KINDS if k not in analytics.SLOW_KINDS])
    server = DashboardServer(path, port=_free_port(), https=False)
    url = server.start()
    for _ in range(50):
        try:
            urllib.request.urlopen(url.replace(url.split("/")[2].split(":")[0], "127.0.0.1") + "health", timeout=1)
            break
        except OSError:
            time.sleep(0.1)
    base = f"http://127.0.0.1:{server.port}"
    yield {"base": base, "conn": conn, "path": path}
    server.stop()


class Browser:
    def __init__(self, base):
        self.base = base
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def get(self, path):
        try:
            r = self.opener.open(self.base + path, timeout=30)
            return r.status, r.read().decode("utf-8", "replace"), r.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace"), e.headers

    def post(self, path, data):
        body = urllib.parse.urlencode(data).encode()
        try:
            r = self.opener.open(self.base + path, data=body, timeout=30)
            return r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")

    def login(self, staff_id, pin):
        _, html, _ = self.get("/login")
        csrf = re.search(r'name="csrf" value="([^"]+)"', html).group(1)
        return self.post("/login", {"csrf": csrf, "staff_id": staff_id, "pin": pin})


def _id(conn, name):
    return conn.execute("SELECT id FROM staff WHERE name=?", (name,)).fetchone()[0]


def test_pages_need_login(shop):
    b = Browser(shop["base"])
    status, html, _ = b.get("/finance")
    assert status == 200 and "Log in with your till PIN" in html  # redirected to the login page


def test_cashiers_are_not_offered_and_cannot_log_in(shop):
    b = Browser(shop["base"])
    _, html, _ = b.get("/login")
    assert "Kasun" not in html
    status, html = b.login(_id(shop["conn"], "Kasun"), "2468")
    assert "Choose your name" in html


def test_wrong_pin_is_refused(shop):
    b = Browser(shop["base"])
    status, html = b.login(_id(shop["conn"], "Ruwan"), "0000")
    assert "Wrong PIN" in html


def test_owner_sees_every_page_with_real_figures(shop):
    b = Browser(shop["base"])
    status, html = b.login(3, "8642")
    assert status == 200 and "Today" in html
    for page, expect in [("/", "Net sales"), ("/sales?range=30d", "Gross profit"), ("/stock", "Stock value"),
                         ("/products", "Best sellers"), ("/insights", "What to order this week"),
                         ("/accounts", "Sunil"), ("/finance", "Net operating result"), ("/staff", "Cashier performance")]:
        status, html, _ = b.get(page)
        assert status == 200, page
        assert expect in html, page
        assert "Traceback" not in html
    status, html, _ = b.get("/finance?range=month")
    assert "Rent" in html  # the expense entered above


def test_dashboard_numbers_match_the_kpi_module(shop):
    b = Browser(shop["base"])
    b.login(3, "8642")
    start = (date.today() - timedelta(days=29)).isoformat()
    end = (date.today() + timedelta(days=1)).isoformat()
    expected = kpis.sales_summary(shop["conn"], start, end)
    _, html, _ = b.get(f"/sales?start={start}&end={date.today().isoformat()}")
    assert f"{expected['net_sales']:,.2f}" in html
    assert f"{expected['gross_profit']:,.2f}" in html


def test_admin_cannot_open_owner_pages(shop):
    b = Browser(shop["base"])
    b.login(_id(shop["conn"], "Ruwan"), "5317")
    assert b.get("/stock")[0] == 200
    status, html, _ = b.get("/finance")
    assert status == 403
    assert "Finance" not in re.search(r"<nav>.*?</nav>", b.get("/")[1], re.S).group(0)  # sidebar menu (3.0)


def test_csv_export(shop):
    b = Browser(shop["base"])
    b.login(3, "8642")
    status, body, headers = b.get("/export/daily_sales.csv?range=7d")
    assert status == 200 and "text/csv" in headers["Content-Type"]
    assert body.splitlines()[0] == "day,sales,profit" and len(body.splitlines()) == 8


def test_dashboard_never_writes_sales_data(shop):
    before = shop["conn"].execute("SELECT COUNT(*), SUM(net_total) FROM invoices").fetchone()[:]
    b = Browser(shop["base"])
    b.login(3, "8642")
    for page in ("/", "/sales", "/stock", "/products", "/insights", "/accounts", "/finance", "/staff"):
        b.get(page)
    assert shop["conn"].execute("SELECT COUNT(*), SUM(net_total) FROM invoices").fetchone()[:] == before


def test_refresh_insights_runs_in_the_background(shop):
    b = Browser(shop["base"])
    b.login(3, "8642")
    _, html, _ = b.get("/insights")
    csrf = re.search(r'name="csrf" value="([^"]+)"', html).group(1)
    fast = [k for k in analytics.KINDS if k not in analytics.SLOW_KINDS]
    before = {k: analytics.read(shop["conn"], k)["computed_at"] for k in fast}
    time.sleep(1.1)  # computed_at has one-second resolution
    status, html = b.post("/insights/refresh", {"csrf": csrf})
    assert status == 200
    # The fast results must be recomputed within seconds. The slow ones (one
    # forecasting model per product) can take minutes when statsmodels is
    # installed, so they are not waited for here; test_analytics_* cover them.
    deadline = time.time() + 60
    while time.time() < deadline:
        if all(analytics.read(shop["conn"], k)["computed_at"] != before[k] for k in fast):
            break
        time.sleep(0.25)
    assert all(analytics.read(shop["conn"], k)["computed_at"] != before[k] for k in fast)
    for k in fast:
        assert analytics.read(shop["conn"], k)["error"] is None, k


def test_analytics_refresh_computes_every_kind_without_errors(shop):
    result = analytics.refresh(shop["conn"], kinds=analytics.KINDS)
    errors = {k: v for k, v in result.items() if isinstance(v, str)}
    assert errors == {}
    for k in analytics.KINDS:
        cached = analytics.read(shop["conn"], k)
        assert cached["computed_at"] and cached["error"] is None, k
    assert analytics.read(shop["conn"], "bundles")["payload"]


# ------------------------------- 3.0 pages ------------------------------------

def test_new_pages_open_for_the_owner(shop):
    b = Browser(shop["base"])
    b.login(3, "8642")
    for page, words in (("/loyalty", "Points owed"), ("/promotions", "Promotions"),
                        ("/purchasing", "Reorder list"), ("/reports", "Profit and loss")):
        status, html, _ = b.get(page)
        assert status == 200 and words in html, page
    assert 'class="bell"' in b.get("/")[1]


def test_report_downloads_in_three_formats(shop):
    b = Browser(shop["base"])
    b.login(3, "8642")
    status, body, headers = b.get("/reports/pnl.csv?range=month")
    assert status == 200 and "GROSS PROFIT" in body
    for fmt, magic in (("xlsx", "PK"), ("pdf", "%PDF")):
        status, body, headers = b.get(f"/reports/sales_by_day.{fmt}?range=7d")
        assert status == 200 and body.startswith(magic), fmt
    assert b.get("/reports/nope.csv")[0] == 404


def test_admin_cannot_download_finance_reports(shop):
    b = Browser(shop["base"])
    b.login(_id(shop["conn"], "Ruwan"), "5317")
    assert b.get("/reports/pnl.xlsx")[0] == 403
    assert b.get("/reports/sales_by_day.csv")[0] == 200


def test_a_manager_can_log_in_and_sees_only_their_pages(shop):
    staff.add_staff(shop["conn"], "Malini", "manager", "7391")
    b = Browser(shop["base"])
    b.login(_id(shop["conn"], "Malini"), "7391")
    assert b.get("/purchasing")[0] == 200
    assert b.get("/promotions")[0] == 200
    assert b.get("/finance")[0] == 403


def test_cashier_cannot_log_in_to_the_dashboard(shop):
    status, html, _ = Browser(shop["base"]).get("/login")
    assert "Kasun" not in html
