"""
The owner dashboard web app (Phases 5-7, Dec 2026).

Built on Starlette - the web framework FastAPI itself runs on - with
Jinja2 page templates and server-drawn SVG charts, so it needs no
JavaScript library and no internet: it works on the shop's own Wi-Fi.

Safety rules:
- Read-only: every page opens the database with SQLite's mode=ro, so the
  dashboard cannot change sales, stock or prices even if it had a bug.
  (The only writes are login bookkeeping and the analytics cache, done on
  separate connections.)
- Login with the same PIN as the till, Owner or Admin only; the same
  lockout applies (5 wrong PINs = 5 minutes). Cashiers can't log in.
- Admin sees Today, Stock and Products; the Owner sees everything.
- Sessions expire after 30 minutes without use; forms carry a CSRF token.
"""

from __future__ import annotations

import csv
import io
import secrets
import sqlite3
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from starlette.routing import Mount, Route

from .. import cash_drawer, db as db_module, reports, staff as staff_module
from . import analytics, charts, extra, kpis

TEMPLATES = Environment(loader=FileSystemLoader(str(Path(__file__).parent / "templates")),
                        autoescape=select_autoescape(["html"]))

PAGES = [("today", "Today"), ("sales", "Sales"), ("stock", "Stock"), ("products", "Products"),
         ("purchasing", "Purchasing"), ("loyalty", "Loyalty"), ("promotions", "Promotions"),
         ("insights", "Insights"), ("accounts", "Accounts"), ("finance", "Finance"), ("reports", "Reports"),
         ("staff", "Staff")]
PAGE_ICONS = {"today": "◎", "sales": "₨", "stock": "▦", "products": "◈", "purchasing": "⇩", "loyalty": "★",
              "promotions": "%", "insights": "✦", "accounts": "☰", "finance": "Σ", "reports": "⎙", "staff": "☺"}
# 2.0 rules (kept when no permission table can be read): Admin sees today/stock/products.
PAGE_ROLES = {"today": {"owner", "admin"}, "stock": {"owner", "admin"}, "products": {"owner", "admin"}}
# 3.0: which permission opens each page (Owner -> Role Permissions can change who has it).
PAGE_PERMISSION = {"today": "reports.view", "sales": "dashboard.finance", "stock": "stock.adjust",
                   "products": "reports.view", "purchasing": "purchase.order", "loyalty": "customer.loyalty",
                   "promotions": "promotion.manage", "insights": "dashboard.finance", "accounts": "dashboard.finance",
                   "finance": "dashboard.finance", "reports": "reports.export", "staff": "settings.permissions"}
IDLE_MINUTES = 30


def page_allowed(page: str, role: str, conn=None) -> bool:
    if role == "owner":
        return True
    if conn is not None:
        try:
            from .. import permissions
            return permissions.role_allows(conn, role, PAGE_PERMISSION.get(page, "settings.permissions"))
        except Exception:
            pass
    return role in PAGE_ROLES.get(page, {"owner"})


class Dashboard:
    def __init__(self, db_path: Path | str, backup_dir: Path | str | None = None):
        self.db_path = Path(db_path)
        self.backup_dir = Path(backup_dir) if backup_dir else db_module.ensure_output_dir() / "backups"
        self.refreshing = threading.Event()

    # ---- connections -------------------------------------------------- #
    def ro(self) -> sqlite3.Connection:
        conn = sqlite3.connect(f"file:{self.db_path.as_posix()}?mode=ro", uri=True, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def rw(self) -> sqlite3.Connection:
        return db_module.get_conn(self.db_path, check_same_thread=False)

    # ---- helpers ------------------------------------------------------ #
    @staticmethod
    def dates(request: Request) -> tuple[str, str, str]:
        """(start, end_exclusive, end_inclusive) from ?start&end or ?range=..."""
        today = date.today()
        q = request.query_params
        preset = q.get("range")
        if preset == "today":
            s, e = today, today
        elif preset == "7d":
            s, e = today - timedelta(days=6), today
        elif preset == "month":
            s, e = today.replace(day=1), today
        elif preset == "lastmonth":
            e = today.replace(day=1) - timedelta(days=1)
            s = e.replace(day=1)
        else:
            try:
                s = date.fromisoformat(q.get("start")) if q.get("start") else today - timedelta(days=29)
                e = date.fromisoformat(q.get("end")) if q.get("end") else today
            except ValueError:
                s, e = today - timedelta(days=29), today
        if e < s:
            s, e = e, s
        return s.isoformat(), (e + timedelta(days=1)).isoformat(), e.isoformat()

    def render(self, request: Request, name: str, **ctx) -> HTMLResponse:
        user = request.session.get("user")
        nav, alert_list = [], []
        if user:
            conn = self.ro()
            try:
                nav = [(k, label) for k, label in PAGES if page_allowed(k, user["role"], conn)]
                alert_list = extra.alerts(conn)
            finally:
                conn.close()
        html = TEMPLATES.get_template(name).render(
            user=user, nav=nav, icons=PAGE_ICONS, alerts=alert_list, now=datetime.now().strftime("%d %b %Y %H:%M"),
            csrf=self.csrf(request), **ctx)
        return HTMLResponse(html, headers={"Cache-Control": "no-store"})

    @staticmethod
    def csrf(request: Request) -> str:
        token = request.session.get("csrf")
        if not token:
            token = secrets.token_urlsafe(16)
            request.session["csrf"] = token
        return token

    def backup_label(self) -> str:
        t = reports.last_backup_time(self.backup_dir) if self.backup_dir.exists() else None
        if t is None:
            return "never"
        hours = (datetime.now() - t).total_seconds() / 3600
        return "today" if hours < 24 else f"{int(hours // 24)} day(s) ago"

    @staticmethod
    def pct_change(now: float, before: float) -> str:
        if not before:
            return "no sales to compare"
        ch = 100 * (now - before) / before
        return f"{'+' if ch >= 0 else ''}{ch:.0f}% vs previous"


def _guard(page: str):
    """Decorator: login required, role must allow the page, idle timeout."""
    def wrap(fn):
        async def handler(request: Request):
            user = request.session.get("user")
            if not user:
                return RedirectResponse("/login", status_code=303)
            last = request.session.get("seen")
            if last and datetime.now() - datetime.fromisoformat(last) > timedelta(minutes=IDLE_MINUTES):
                request.session.clear()
                return RedirectResponse("/login?expired=1", status_code=303)
            request.session["seen"] = datetime.now().isoformat(timespec="seconds")
            dash = request.app.state.dashboard
            conn = dash.ro()
            try:
                allowed = page_allowed(page, user["role"], conn)
            finally:
                conn.close()
            if not allowed:
                return HTMLResponse("<p>Only the Owner can see this page. <a href='/'>Back</a></p>", status_code=403)
            request.state.page = page
            return await fn(request)
        return handler
    return wrap


def _optional_api(db_path):
    """The REST API (smartgrocer.api) needs FastAPI. Without it the
    dashboard still runs - only /api/* is missing."""
    try:
        from ..api.main import create_app as create_api_app
    except ImportError:
        import logging
        logging.getLogger("smartgrocer").info("FastAPI not installed - dashboard runs without /api")
        return None
    return create_api_app(db_path)


def create_app(db_path: Path | str, *, secret_key: str | None = None, https: bool = True,
               backup_dir: Path | str | None = None) -> Starlette:
    d = Dashboard(db_path, backup_dir)

    # ------------------------------------------------------------- auth --
    async def login(request: Request):
        conn = d.ro()
        try:
            # Anyone whose role opens at least one dashboard page (Owner and Admin by default;
            # Manager, Accountant and Stock Manager too in 3.0).
            staff_rows = [r for r in conn.execute(
                "SELECT id, name, role FROM staff WHERE active=1 AND role <> 'cashier' ORDER BY "
                "CASE role WHEN 'owner' THEN 0 WHEN 'admin' THEN 1 ELSE 2 END, name").fetchall()
                if any(page_allowed(k, r["role"], conn) for k, _ in PAGES)]
        finally:
            conn.close()
        error = "Your session ended after 30 minutes without use. Please log in again." \
            if request.query_params.get("expired") else None
        if request.method == "POST":
            form = await request.form()
            if form.get("csrf") != request.session.get("csrf"):
                error = "The page was out of date - please try again."
            else:
                try:
                    staff_id = int(form.get("staff_id", "0"))
                except ValueError:
                    staff_id = 0
                person = next((s for s in staff_rows if s["id"] == staff_id), None)
                rw = d.rw()
                try:
                    minutes = staff_module.lockout_minutes_left(rw, staff_id) if person else 0
                    if person is None:
                        error = "Choose your name."
                    elif minutes:
                        error = f"Too many wrong PINs. Try again in {minutes} minute(s)."
                    elif staff_module.verify_pin(rw, staff_id, str(form.get("pin", "")).strip()):
                        request.session.clear()
                        request.session["user"] = {"id": person["id"], "name": person["name"], "role": person["role"]}
                        request.session["seen"] = datetime.now().isoformat(timespec="seconds")
                        return RedirectResponse("/", status_code=303)
                    else:
                        error = "Wrong PIN."
                finally:
                    rw.close()
        return d.render(request, "login.html", title="Log in", staff=staff_rows, error=error)

    async def logout(request: Request):
        request.session.clear()
        return RedirectResponse("/login", status_code=303)

    async def health(request: Request):
        return PlainTextResponse("ok")

    # ------------------------------------------------------------ pages --
    @_guard("today")
    async def today(request: Request):
        conn = d.ro()
        try:
            day = date.today()
            t0, t1 = day.isoformat(), (day + timedelta(days=1)).isoformat()
            s = kpis.sales_summary(conn, t0, t1)
            lw = day - timedelta(days=7)
            lastweek = kpis.sales_summary(conn, lw.isoformat(), (lw + timedelta(days=1)).isoformat())
            session = cash_drawer.get_open_session(conn)
            drawer = cash_drawer.expected_cash(conn, session) if session else None
            hourly = kpis.hourly_sales(conn, t0)
            insights = analytics.read(conn, "insights")["payload"][:4]
            return d.render(
                request, "today.html", title="Today", page="today", day=day.strftime("%A %d %B %Y"), s=s,
                lastweek=lastweek, change=d.pct_change(s["net_sales"], lastweek["net_sales"]), drawer=drawer,
                low=len(kpis.low_stock(conn, 10000)), expiring=len(kpis.expiring(conn, 7)),
                ledger_bad=kpis.ledger_check(conn), ledger_ok=kpis.ledger_check(conn) == 0, backup=d.backup_label(),
                hourly=charts.column_chart([f"{h['hour']}" for h in hourly], [h["sales"] for h in hourly],
                                           title="Sales by hour today (LKR)"),
                top=kpis.top_products(conn, t0, t1, 8), methods=kpis.payment_methods(conn, t0, t1),
                insights=insights,
            )
        finally:
            conn.close()

    @_guard("sales")
    async def sales(request: Request):
        start, end, end_incl = d.dates(request)
        conn = d.ro()
        try:
            s = kpis.sales_summary(conn, start, end)
            span = (date.fromisoformat(end) - date.fromisoformat(start)).days
            ps, pe = (date.fromisoformat(start) - timedelta(days=span)).isoformat(), start
            prev = kpis.sales_summary(conn, ps, pe)
            series = kpis.daily_series(conn, start, end)
            cat_rows = kpis.category_breakdown(conn, start, end)
            methods = kpis.payment_methods(conn, start, end)
            return d.render(
                request, "sales.html", title="Sales", page="sales", start=start, end_incl=end_incl, s=s, prev=prev,
                change=d.pct_change(s["net_sales"], prev["net_sales"]), cat_rows=cat_rows,
                trend=charts.line_chart([r["day"][5:] for r in series],
                                        {"Sales": [r["sales"] for r in series], "Gross profit": [r["profit"] for r in series]},
                                        title="Daily sales and gross profit (LKR)"),
                cats=charts.bar_chart(sorted(((r["category"], r["profit"]) for r in cat_rows), key=lambda kv: -kv[1]),
                                     title="Gross profit by category (LKR)"),
                methods=charts.bar_chart([(r["method"], r["amount"]) for r in methods], title="Payment methods (LKR)"),
            )
        finally:
            conn.close()

    @_guard("stock")
    async def stock(request: Request):
        conn = d.ro()
        try:
            exp = kpis.expiring(conn, 14)
            dead = kpis.dead_stock(conn, 60)
            month_start = date.today().replace(day=1).isoformat()
            return d.render(
                request, "stock.html", title="Stock", page="stock", value=kpis.stock_value(conn),
                low=kpis.low_stock(conn, 200), expiring=exp, expiring_value=sum(r["value_at_cost"] for r in exp),
                dead=dead, dead_value=sum(r["value_at_cost"] or 0 for r in dead),
                waste=kpis.waste_summary(conn, month_start, (date.today() + timedelta(days=1)).isoformat()),
                takes=kpis.stock_take_variance(conn),
            )
        finally:
            conn.close()

    @_guard("products")
    async def products(request: Request):
        start, end, end_incl = d.dates(request)
        conn = d.ro()
        try:
            top = kpis.top_products(conn, start, end, 25)
            by_profit = kpis.top_products(conn, start, end, 10, by="profit")
            return d.render(
                request, "products.html", title="Products", page="products", start=start, end_incl=end_incl, top=top,
                pareto=kpis.pareto_share(conn, start, end),
                by_profit_chart=charts.bar_chart([(r["name"], r["profit"]) for r in by_profit], title="Most profit (LKR)"),
                by_sales_chart=charts.bar_chart([(r["name"], r["sales"]) for r in top[:10]], title="Most sales (LKR)"),
            )
        finally:
            conn.close()

    @_guard("insights")
    async def insights(request: Request):
        conn = d.ro()
        try:
            data = {k: analytics.read(conn, k) for k in analytics.KINDS}
        finally:
            conn.close()
        forecast_charts = []
        for f in data["forecasts"]["payload"][:6]:
            hist, fc = f["history"], f["forecast"]
            labels = [h["day"][5:] for h in hist] + [x["day"][5:] for x in fc]
            n_hist = len(hist)
            band = None
            if fc and fc[0].get("lower") is not None:
                band = ([hist[-1]["qty"]] + [x["lower"] for x in fc], [hist[-1]["qty"]] + [x["upper"] for x in fc])
            forecast_charts.append(charts.line_chart(
                labels,
                {"Sold": [h["qty"] for h in hist] + [None] * len(fc),
                 "Forecast": [None] * (n_hist - 1) + [hist[-1]["qty"]] + [x["qty"] for x in fc]},
                title=f"{f['name']} ({f['model']})", band=band, band_from=n_hist - 1, height=200))
        bundles = [{**b, "pair": " + ".join(b.get("items") or b.get("antecedent", []) + b.get("consequent", []))}
                   for b in data["bundles"]["payload"]]
        computed = min((v["computed_at"] for v in data.values() if v["computed_at"]), default=None)
        return d.render(
            request, "insights.html", title="Insights", page="insights", computed=computed,
            running=d.refreshing.is_set(), notes=data["insights"]["payload"],
            purchase=data["purchase_list"]["payload"], forecast_charts=forecast_charts, bundles=bundles,
            bundle_cols=[("pair", "Bundle", ""), ("lift", "Lift", "num"), ("bundle_price_lkr", "Bundle price", "money"),
                         ("discount_pct", "Discount %", "num"), ("realized_profit_lkr", "Profit earned so far", "money")],
            promotions=data["promotions"]["payload"],
            promo_cols=[("name", "Item", ""), ("expiry_date", "Expires", ""), ("qty_remaining", "Qty", "num"),
                        ("suggested_discount_pct", "Suggested discount %", "num"), ("suggested_price", "New price", "money")],
            slow=data["slow_movers"]["payload"],
            slow_cols=[("name", "Item", ""), ("category", "Category", ""), ("recent_velocity", "Sold/day now", "num"),
                       ("baseline_velocity", "Usual sold/day", "num")],
            errors={k: v["error"] for k, v in data.items() if v["error"]},
        )

    @_guard("insights")
    async def refresh_insights(request: Request):
        form = await request.form()
        if form.get("csrf") != request.session.get("csrf"):
            return RedirectResponse("/insights", status_code=303)
        if not d.refreshing.is_set():
            d.refreshing.set()

            def work():
                try:
                    analytics.refresh_if_stale(d.db_path, max_age_hours=0)
                except Exception:  # never die silently: the till's error log shows why
                    import logging
                    logging.getLogger("smartgrocer").exception("Insights refresh failed")
                finally:
                    d.refreshing.clear()
            threading.Thread(target=work, daemon=True).start()
        return RedirectResponse("/insights", status_code=303)

    @_guard("accounts")
    async def accounts(request: Request):
        conn = d.ro()
        try:
            credit = kpis.credit_ageing(conn)
            payables = kpis.supplier_payables(conn)
            cheques = kpis.pending_cheques(conn)
            buckets = {"0-30 days": 0.0, "31-60 days": 0.0, "Over 60 days": 0.0}
            for r in credit:
                buckets[r["bucket"]] += r["balance"]
            return d.render(
                request, "accounts.html", title="Accounts", page="accounts", credit=credit, payables=payables,
                cheques=cheques, owed_to_us=sum(r["balance"] for r in credit), old_credit=buckets["Over 60 days"],
                owed_by_us=sum(r["owed"] for r in payables), cheque_total=sum(r["amount"] for r in cheques),
                ageing_chart=charts.bar_chart(list(buckets.items()), title="Customer credit by age (LKR)"),
            )
        finally:
            conn.close()

    @_guard("finance")
    async def finance(request: Request):
        start, end, end_incl = d.dates(request)
        conn = d.ro()
        try:
            p = kpis.profit_and_loss(conn, start, end)
            months = kpis.monthly_pnl(conn, 6)
            tax_rows = []
            try:
                from .. import tax
                if tax.is_vat_registered(conn):
                    tax_rows = tax.tax_summary(conn, start, end)
            except Exception:
                tax_rows = []
            return d.render(
                request, "finance.html", title="Finance", page="finance", start=start, end_incl=end_incl, p=p,
                months=months, sessions=kpis.cash_sessions(conn), tax=tax_rows,
                pnl_chart=charts.line_chart([r["month"] for r in months],
                                            {"Gross profit": [r["gross_profit"] for r in months],
                                             "Net result": [r["net"] for r in months]},
                                            title="Last 6 months (LKR)"),
            )
        finally:
            conn.close()

    @_guard("staff")
    async def staff_page(request: Request):
        start, end, end_incl = d.dates(request)
        conn = d.ro()
        try:
            since = (date.today() - timedelta(days=7)).isoformat()
            failed = conn.execute("SELECT COUNT(*) FROM login_events WHERE success=0 AND at>=?", (since,)).fetchone()[0] \
                if kpis._has_table(conn, "login_events") else 0
            size = d.db_path.stat().st_size
            return d.render(
                request, "staff.html", title="Staff", page="staff", start=start, end_incl=end_incl,
                perf=kpis.cashier_performance(conn, start, end), activity=kpis.activity(conn, 40),
                ledger_bad=kpis.ledger_check(conn), backup=d.backup_label(), db_size=f"{size / 1e6:.1f} MB",
                schema=db_module.schema_version(conn) if kpis._has_table(conn, "schema_version") else 1,
                failed_logins=failed,
            )
        finally:
            conn.close()

    @_guard("loyalty")
    async def loyalty_view(request: Request):
        start, end, end_incl = d.dates(request)
        conn = d.ro()
        try:
            return d.render(request, "loyalty.html", title="Loyalty", page="loyalty", start=start,
                            end_incl=end_incl, L=extra.loyalty_page(conn, start, end))
        finally:
            conn.close()

    @_guard("promotions")
    async def promotions_view(request: Request):
        start, end, end_incl = d.dates(request)
        conn = d.ro()
        try:
            from .. import promotions_engine
            perf = promotions_engine.performance(conn, start, end)
            rules = [dict(r) for r in promotions_engine.list_rules(conn)]
            return d.render(request, "promotions.html", title="Promotions", page="promotions", start=start,
                            end_incl=end_incl, perf=perf, rules=rules,
                            chart=charts.bar_chart([(r["name"], r["discount"]) for r in perf if r["discount"]],
                                                   title="Discount given (LKR)"))
        finally:
            conn.close()

    @_guard("purchasing")
    async def purchasing_view(request: Request):
        conn = d.ro()
        try:
            return d.render(request, "purchasing.html", title="Purchasing", page="purchasing",
                            P=extra.purchasing_page(conn))
        finally:
            conn.close()

    @_guard("reports")
    async def reports_view(request: Request):
        start, end, end_incl = d.dates(request)
        from .. import report_catalog
        user = request.session["user"]
        conn = d.ro()
        try:
            from .. import permissions
            items = [(k, label) for k, (label, _fn, perm) in report_catalog.CATALOG.items()
                     if user["role"] == "owner" or permissions.role_allows(conn, user["role"], perm)]
        finally:
            conn.close()
        return d.render(request, "reports.html", title="Reports", page="reports", start=start, end_incl=end_incl,
                        items=items)

    async def report_file(request: Request):
        key, fmt = request.path_params["key"], request.path_params["fmt"]
        from .. import exports, report_catalog
        if key not in report_catalog.CATALOG or fmt not in exports.FORMATS:
            return PlainTextResponse("Unknown report", status_code=404)

        @_guard("reports")
        async def inner(req: Request):
            user = req.session["user"]
            start, end, end_incl = d.dates(req)
            conn = d.ro()
            try:
                from .. import permissions
                perm = report_catalog.CATALOG[key][2]
                if user["role"] != "owner" and not permissions.role_allows(conn, user["role"], perm):
                    return PlainTextResponse("Not allowed", status_code=403)
                rep = report_catalog.run(conn, key, start, end)
                from .. import settings_store
                shop_name = settings_store.get(conn, "shop_name")
            finally:
                conn.close()
            data, media = exports.export(rep, fmt, period=f"{start} to {end_incl}", shop_name=shop_name)
            return Response(data, media_type=media, headers={
                "Content-Disposition": f'attachment; filename="{key}_{start}_{end_incl}.{fmt}"',
                "Cache-Control": "no-store"})
        return await inner(request)

    # ----------------------------------------------------------- export --
    EXPORTS = {
        "daily_sales": ("sales", lambda c, s, e: kpis.daily_series(c, s, e)),
        "top_products": ("products", lambda c, s, e: kpis.top_products(c, s, e, 500)),
        "low_stock": ("stock", lambda c, s, e: kpis.low_stock(c, 5000)),
        "dead_stock": ("stock", lambda c, s, e: kpis.dead_stock(c)),
        "expiring": ("stock", lambda c, s, e: kpis.expiring(c, 30)),
        "credit": ("accounts", lambda c, s, e: kpis.credit_ageing(c)),
        "payables": ("accounts", lambda c, s, e: kpis.supplier_payables(c)),
        "pnl": ("finance", lambda c, s, e: kpis.monthly_pnl(c, 12)),
    }

    async def export(request: Request):
        name = request.path_params["name"]
        if name not in EXPORTS:
            return PlainTextResponse("Unknown report", status_code=404)
        page, fn = EXPORTS[name]

        @_guard(page)
        async def inner(req: Request):
            start, end, _ = d.dates(req)
            conn = d.ro()
            try:
                rows = fn(conn, start, end)
            finally:
                conn.close()
            buf = io.StringIO()
            if rows:
                writer = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
                writer.writeheader()
                writer.writerows(rows)
            return Response(buf.getvalue(), media_type="text/csv", headers={
                "Content-Disposition": f'attachment; filename="{name}_{date.today().isoformat()}.csv"'})
        return await inner(request)

    routes = [
        Route("/login", login, methods=["GET", "POST"]), Route("/logout", logout), Route("/health", health),
        Route("/", today), Route("/sales", sales), Route("/stock", stock), Route("/products", products),
        Route("/insights", insights), Route("/insights/refresh", refresh_insights, methods=["POST"]),
        Route("/accounts", accounts), Route("/finance", finance), Route("/staff", staff_page),
        Route("/export/{name}.csv", export),
        Route("/loyalty", loyalty_view), Route("/promotions", promotions_view), Route("/purchasing", purchasing_view),
        Route("/reports", reports_view), Route("/reports/{key}.{fmt}", report_file),
    ]
    api_app = _optional_api(db_path)
    if api_app is not None:
        routes.append(Mount("/", app=api_app))
    middleware = [Middleware(SessionMiddleware, secret_key=secret_key or secrets.token_hex(32),
                             session_cookie="sg_dash", https_only=https, same_site="strict",
                             max_age=12 * 3600)]
    app = Starlette(routes=routes, middleware=middleware)
    app.state.dashboard = d
    return app
