"""Till screens: PromotionsScreen, ForecastingScreen, BundlesScreen
(split out of screens.py in 3.5 - behaviour unchanged)."""

from __future__ import annotations

from __future__ import annotations
import sqlite3
from pathlib import Path
import threading
import tkinter as tk
from datetime import date
from tkinter import filedialog, messagebox, simpledialog, ttk
import customtkinter as ctk
from ... import association, forecasting, loyalty as loyalty_module, offers as offers_module, pos, promotions, reports
from ... import cash_drawer as cash_drawer_module
from ... import catalog_ext, customers_ext, purchase_orders, settings_store
from ... import expiry as expiry_module
from ... import waste as waste_module
from ... import shelf as shelf_module
from ... import customers as customers_module
from ... import receipts as receipts_module
from ... import suppliers as suppliers_module
from ... import staff as staff_module
from ... import stock_take as stock_take_module
from ... import mobile_scan
from ... import netclient
from ... import netserver
from ... import offline_sync
from ... import rag_insights
from ... import audit
from ... import notifications
from ... import db as db_module
from ... import import_products
from .. import theme
from ..theme import tree_clear, tree_insert
from ... import expenses as expenses_module
from ... import inventory as inventory_module
from ... import permissions as permissions_module
from ... import printing as printing_module
from ... import purchases as purchases_module
from ... import tax as tax_module
from .common import *  # noqa: F401,F403

# --------------------------------------------------------------------------- #
# Promotions & Expiry
# --------------------------------------------------------------------------- #

class PromotionsScreen(BaseScreen):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("🏷️ Promotions & Expiry Urgency", subtitle="Rank expiring stock batches and launch promotional markdowns to prevent waste")

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12)
        styled_button(top, "Refresh", self.refresh, kind="secondary").pack(side="left")
        # 3.9 research finding F2: launch the margin-positive markdown as a real offer
        styled_button(top, "Create markdown offer", self.create_markdown).pack(side="left", padx=(8, 0))
        legend = ctk.CTkFrame(top, fg_color="transparent")
        legend.pack(side="left", padx=20)
        for label, color in [("Overdue", theme.ALERT_COLORS["overdue"]),
                              ("≤ 3 days", theme.ALERT_COLORS["critical_3day"]),
                              ("≤ 7 days", theme.ALERT_COLORS["warning_7day"])]:
            swatch = ctk.CTkFrame(legend, width=14, height=14, fg_color=color, corner_radius=3)
            swatch.pack(side="left", padx=(10, 4))
            swatch.pack_propagate(False)
            ctk.CTkLabel(legend, text=label, font=ctk.CTkFont(size=11), text_color=theme.TEXT_MUTED).pack(side="left")

        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12, pady=10)
        columns = ["Product", "Qty", "Expiry", "Days Left", "Alert", "Urgency",
                   "Discount %", "Suggested Price", "Est. Clearance"]
        widths = {"Product": 220, "Qty": 60, "Expiry": 90, "Days Left": 80, "Alert": 100,
                  "Urgency": 80, "Discount %": 90, "Suggested Price": 110, "Est. Clearance": 110}
        self.tree = make_treeview(tree_frame, columns, widths)
        self.tree.master_frame.pack(fill="both", expand=True)

    def on_show(self):
        self.refresh()

    def refresh(self):
        rows = promotions.compute_promotions(self.conn)
        tree_clear(self.tree)
        self._rows = {}
        for r in rows:
            self._rows[str(r["batch_id"])] = r
            tree_insert(self.tree, (
                r["name"], f"{r['qty_remaining']:.0f}", r["expiry_date"], r["days_to_expiry"],
                r["alert_tier"] or "-", r["urgency"], f"{r['suggested_discount_pct']}%",
                f"{r['suggested_price']:.2f}", r["projected_clearance_date"] or "-",
            ), tag=r["alert_tier"], iid=str(r["batch_id"]))

    def create_markdown(self):
        from ...intelligence import findings
        if not permissions_module.can(self.conn, self.app.current_staff_id, "promotion.manage"):
            messagebox.showwarning("Markdown", "You don't have permission to create promotions.")
            return
        sel = self.tree.selection()
        row = getattr(self, "_rows", {}).get(sel[0]) if sel else None
        if row is None:
            messagebox.showinfo("Markdown", "Select a batch first.")
            return
        if not messagebox.askyesno("Create markdown offer",
                                   f"{row['name']}: {row['suggested_discount_pct']}% off until {row['expiry_date']}?"):
            return
        try:
            rid = findings.markdown_offer(self.conn, row, created_by=self.app.current_staff_id)
        except ValueError as e:
            messagebox.showerror("Markdown", str(e))
            return
        messagebox.showinfo("Markdown", f"Offer #{rid} is live at the till. Change or stop it under Offers.")


# --------------------------------------------------------------------------- #
# Forecasting
# --------------------------------------------------------------------------- #

class ForecastingScreen(BaseScreen):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("📈 Demand Forecasting & Planning", subtitle="AI-powered sales prediction, model selection, and automated purchase list generation")

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12)
        ctk.CTkLabel(top, text="Product:", text_color=theme.TEXT_DARK).pack(side="left")
        products = self.conn.execute("SELECT id, name_en FROM products WHERE active=1 ORDER BY name_en").fetchall()
        self._products = products
        names = [p["name_en"] for p in products]
        self.product_var = tk.StringVar(value=names[0] if names else "")
        SearchableDropdown(top, values=names, variable=self.product_var, width=280, label="Product").pack(
            side="left", padx=8)
        self.run_forecast_btn = styled_button(top, "Run Forecast", self.run_forecast)
        self.run_forecast_btn.pack(side="left", padx=8)
        self.purchase_list_btn = styled_button(top, "Generate Purchase List (all products)", self.run_purchase_list,
                                                kind="secondary")
        self.purchase_list_btn.pack(side="left", padx=20)

        self.status_label = ctk.CTkLabel(self, text="", text_color=theme.TEXT_MUTED)
        self.status_label.pack(anchor="w", padx=12, pady=(6, 0))

        self.chart_frame = ctk.CTkFrame(self, fg_color="transparent", height=280)
        self.chart_frame.pack(fill="x", padx=12, pady=10)

        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12)
        self.tree = make_treeview(tree_frame, ["Model / Date", "Value"], {"Model / Date": 260, "Value": 140})
        self.tree.master_frame.pack(fill="both", expand=True)

    def run_forecast(self):
        idx = [p["name_en"] for p in self._products].index(self.product_var.get())
        product = self._products[idx]
        self.status_label.configure(text="Running rolling-origin cross-validation... (this can take a few seconds)")
        self.run_forecast_btn.configure(state="disabled")

        def work():
            conn = db_module.get_conn(self.app.db_path)
            try:
                return forecasting.select_best_model(conn, product["id"])
            finally:
                conn.close()

        run_in_background(self, work, self._on_forecast_done, self._on_forecast_error)

    def _on_forecast_error(self, err):
        self.run_forecast_btn.configure(state="normal")
        messagebox.showerror("Forecast failed", str(err))

    def _on_forecast_done(self, result):
        self.run_forecast_btn.configure(state="normal")
        tree_clear(self.tree)
        if not result["model_scores"] and result["forecast"] is None:
            self.status_label.configure(text="Not enough sales history for this product yet (need 30+ days).")
            return

        for name, score in sorted(result["model_scores"].items(), key=lambda kv: kv[1]):
            marker = "  <- selected" if name == result["best_model"] else ""
            tree_insert(self.tree, (f"nRMSE: {name}{marker}", f"{score:.3f}"))
        if result.get("future_dates") is not None:
            for d, v in zip(result["future_dates"], result["forecast"]):
                tree_insert(self.tree, (d.date().isoformat(), f"{v:.1f}"))

        self.status_label.configure(
            text=f"Best model: {result['best_model']}  |  anomalies excluded from training: {len(result['anomalies'])}"
        )
        self._draw_chart(result)

    def _draw_chart(self, result):
        for w in self.chart_frame.winfo_children():
            w.destroy()
        try:
            from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
            from matplotlib.figure import Figure
        except ImportError:
            return
        fig = Figure(figsize=(9, 3), dpi=100)
        ax = fig.add_subplot(111)
        series = result["series"].tail(60)
        ax.plot(series.index, series.values, label="Actual (last 60 days)", color="#1a73e8")
        if result.get("future_dates") is not None:
            ax.plot(result["future_dates"], result["forecast"], label=f"Forecast ({result['best_model']})",
                    color="#e06666", linestyle="--", marker="o")
        ax.legend(fontsize=8)
        ax.tick_params(labelsize=7)
        fig.autofmt_xdate()
        canvas = FigureCanvasTkAgg(fig, master=self.chart_frame)
        canvas.draw()
        canvas.get_tk_widget().pack(fill="both", expand=True)

    def run_purchase_list(self):
        self.status_label.configure(
            text="Generating purchase list across all products - this runs a forecast per product "
                 "and can take a while; the rest of the app stays usable meanwhile."
        )
        self.purchase_list_btn.configure(state="disabled")

        def work():
            conn = db_module.get_conn(self.app.db_path)
            try:
                return forecasting.generate_purchase_list(conn)
            finally:
                conn.close()

        run_in_background(self, work, self._on_purchase_list_done, self._on_purchase_list_error)

    def _on_purchase_list_error(self, err):
        self.purchase_list_btn.configure(state="normal")
        messagebox.showerror("Purchase list failed", str(err))

    def _on_purchase_list_done(self, rows):
        self.purchase_list_btn.configure(state="normal")
        tree_clear(self.tree)
        self.tree.configure(columns=["Product", "On Hand", "Forecast Demand", "Suggested Reorder", "Model"])
        for col in ["Product", "On Hand", "Forecast Demand", "Suggested Reorder", "Model"]:
            self.tree.heading(col, text=col)
        for r in rows:
            tree_insert(self.tree, (r["name"], r["on_hand"], r["forecast_demand_next_period"],
                                     r["suggested_reorder_qty"], r["best_model"]))
        path = reports.export_csv(rows, db_module.ensure_output_dir() / "purchase_list.csv")
        self.status_label.configure(text=f"{len(rows)} products need reordering. Exported to {path}")


# --------------------------------------------------------------------------- #
# Bundles
# --------------------------------------------------------------------------- #

class BundlesScreen(BaseScreen):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("🛍️ Bundle Recommendations", subtitle="Real pairings, ranked by the profit they already earn - not just how often they're bought together")

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12)
        self.compute_btn = styled_button(top, "Compute Bundles", self.compute)
        self.compute_btn.pack(side="left")
        # 3.9 research findings F3/F4: launch a bundle, and the slow-mover clearance plan
        styled_button(top, "Create bundle offer", self.create_bundle, kind="secondary").pack(side="left", padx=(8, 0))
        styled_button(top, "Slow movers", self.open_clearance, kind="secondary").pack(side="left", padx=(8, 0))
        self.status_label = ctk.CTkLabel(
            top, text="min support 2%, min confidence 30%, min lift 1.1 — ranked by real profit potential",
            text_color=theme.TEXT_MUTED)
        self.status_label.pack(side="left", padx=16)

        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12, pady=10)
        # Lift/confidence stay visible (they're why a pairing is trusted as
        # real, not noise) but the list itself is ranked - and the columns
        # most worth a glance - by real profit: Co-Purchases x margin per
        # bundle is literally how Est. Profit is computed (association.py's
        # bundle_profit_potential), so a cashier/owner can see the "why" of
        # the ranking, not just trust a sorted list.
        columns = ["Bundle", "Co-Purchases", "Confidence", "Lift", "Bundle Price", "Savings", "Est. Profit"]
        widths = {"Bundle": 270, "Co-Purchases": 95, "Confidence": 90, "Lift": 65,
                  "Bundle Price": 95, "Savings": 85, "Est. Profit": 110}
        self.tree = make_treeview(tree_frame, columns, widths)
        self.tree.master_frame.pack(fill="both", expand=True)

    def compute(self):
        self.compute_btn.configure(state="disabled")
        self.status_label.configure(text="Mining association rules over your sales history...")

        def work():
            conn = db_module.get_conn(self.app.db_path)
            try:
                return association.get_bundle_recommendations(conn)
            finally:
                conn.close()

        def on_done(rows):
            self.compute_btn.configure(state="normal")
            tree_clear(self.tree)
            self._rows = {}
            for i, r in enumerate(rows):
                self._rows[str(i)] = r
                bundle_name = " + ".join(r["antecedent"] + r["consequent"])
                tree_insert(self.tree, (bundle_name, r["co_occurrences"], r["confidence"], r["lift"],
                                         f"{r['bundle_price_lkr']:.2f}", f"{r['savings_lkr']:.2f}",
                                         f"{r['realized_profit_lkr']:,.2f}"), iid=str(i))
            self.status_label.configure(
                text=f"{len(rows)} bundle recommendations, ranked by real profit potential (highest first)")

        def on_error(err):
            self.compute_btn.configure(state="normal")
            messagebox.showerror("Bundle computation failed", str(err))

        run_in_background(self, work, on_done, on_error)

    def create_bundle(self):
        from ...intelligence import findings
        if not permissions_module.can(self.conn, self.app.current_staff_id, "promotion.manage"):
            messagebox.showwarning("Bundle", "You don't have permission to create promotions.")
            return
        sel = self.tree.selection()
        r = getattr(self, "_rows", {}).get(sel[0]) if sel else None
        if r is None:
            messagebox.showinfo("Bundle", "Compute bundles and select one first.")
            return
        codes = r.get("item_codes") or []
        ids = [row[0] for row in (self.conn.execute("SELECT id FROM products WHERE code=?", (c,)).fetchone()
                                  for c in codes) if row]
        name = " + ".join(r["antecedent"] + r["consequent"])
        if not messagebox.askyesno("Create bundle offer",
                                   f"{name} for {r['bundle_price_lkr']:.2f} (normally {r['sum_price_lkr']:.2f}) "
                                   f"for 14 days?"):
            return
        try:
            rid = findings.bundle_offer(self.conn, ids, r["bundle_price_lkr"], name,
                                        created_by=self.app.current_staff_id)
        except ValueError as e:
            messagebox.showerror("Bundle", str(e))
            return
        messagebox.showinfo("Bundle", f"Offer #{rid} is live at the till. Change or stop it under Offers.")

    def open_clearance(self):
        from .. import screens_ext
        screens_ext.open_clearance_plan(self)

