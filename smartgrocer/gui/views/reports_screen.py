"""Till screens: REPORT_OPTIONS, NUMBERED_REPORT_OPTIONS, ReportsScreen, open_export_dialog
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
from .common import _logged_in_staff  # noqa: F401

# --------------------------------------------------------------------------- #
# Reports
# --------------------------------------------------------------------------- #

REPORT_OPTIONS = ["Daily Sales Summary", "Best Sellers (30d)", "Stock Summary", "Low Stock Alert",
                   "Waste Summary", "Cashier Daily Statement", "Credit Outstanding",
                   "Returns Summary (30d)", "Supplier Summary", "Cash Sessions (Day Open/Close)",
                   "Stock Take History"]
# A numbered picker, same idea as the sample POS system's own Report Name
# list (01 .. NN) - still backed by the plain REPORT_OPTIONS names above
# for every actual comparison below; _strip_report_number is the only
# place that ever has to know about the "01  " prefix.
NUMBERED_REPORT_OPTIONS = [f"{i + 1:02d}  {name}" for i, name in enumerate(REPORT_OPTIONS)]


def _strip_report_number(choice: str) -> str:
    return choice.split("  ", 1)[1] if "  " in choice else choice


class ReportsScreen(BaseScreen):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("📑 Business Reports & Analytics", subtitle="Financial statements, sales breakdowns, cashier reconciliations, and data exports")

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12)
        self.report_var = tk.StringVar(value=NUMBERED_REPORT_OPTIONS[0])
        ctk.CTkOptionMenu(top, values=NUMBERED_REPORT_OPTIONS, variable=self.report_var, width=240,
                          command=self._on_report_change).pack(side="left")
        styled_button(top, "Run Report", self.run_report).pack(side="left", padx=8)
        styled_button(top, "Export CSV", self.export, kind="secondary").pack(side="left", padx=8)
        styled_button(top, "Backup Database", self.backup, kind="secondary").pack(side="left", padx=20)
        styled_button(top, "Tax / VAT Settings", lambda: open_tax_settings_dialog(self),
                      kind="secondary").pack(side="left", padx=8)
        styled_button(top, "Encrypted Backup", lambda: open_encrypted_backup_dialog(self),
                      kind="secondary").pack(side="left", padx=8)

        drawer_row = ctk.CTkFrame(self, fg_color="transparent")
        drawer_row.pack(fill="x", padx=12, pady=(6, 0))
        ctk.CTkLabel(drawer_row, text="Cash drawer:", text_color=theme.TEXT_MUTED).pack(side="left", padx=(0, 6))
        styled_button(drawer_row, "Cash In / Out", lambda: open_cash_movement_dialog(self),
                      kind="secondary").pack(side="left", padx=4)
        styled_button(drawer_row, "Hand Over Shift", lambda: open_shift_handover_dialog(self),
                      kind="secondary").pack(side="left", padx=4)
        styled_button(drawer_row, "X Report", lambda: open_x_report(self), kind="secondary").pack(side="left", padx=4)
        styled_button(drawer_row, "Past Z Reports", lambda: open_z_report_picker(self),
                      kind="secondary").pack(side="left", padx=4)
        ctk.CTkLabel(drawer_row, text="   Reports:", text_color=theme.TEXT_MUTED).pack(side="left", padx=(12, 6))
        styled_button(drawer_row, "Export (Excel / PDF / CSV)", lambda: open_export_dialog(self),
                      kind="primary").pack(side="left", padx=4)

        self.cashier_row = ctk.CTkFrame(self, fg_color="transparent")
        ctk.CTkLabel(self.cashier_row, text="Staff:", text_color=theme.TEXT_DARK).pack(side="left", padx=(12, 4))
        staff_names = [r["name"] for r in self.conn.execute("SELECT name FROM staff").fetchall()] or ["Admin"]
        self.cashier_staff_var = tk.StringVar(value=staff_names[0])
        SearchableDropdown(
            self.cashier_row, values=staff_names, variable=self.cashier_staff_var, width=200, label="Staff",
        ).pack(side="left")
        ctk.CTkLabel(self.cashier_row, text="Date (YYYY-MM-DD):", text_color=theme.TEXT_DARK).pack(
            side="left", padx=(16, 4))
        self.cashier_date_var = tk.StringVar(value=date.today().isoformat())
        ctk.CTkEntry(self.cashier_row, textvariable=self.cashier_date_var, width=120).pack(side="left")
        # hidden until "Cashier Daily Statement" is selected - see _on_report_change

        self.date_row = ctk.CTkFrame(self, fg_color="transparent")
        ctk.CTkLabel(self.date_row, text="Date (YYYY-MM-DD):", text_color=theme.TEXT_DARK).pack(
            side="left", padx=(12, 4))
        self.report_date_var = tk.StringVar(value=date.today().isoformat())
        ctk.CTkEntry(self.date_row, textvariable=self.report_date_var, width=120).pack(side="left")
        # hidden until "Daily Sales Summary" is selected - see _on_report_change

        self.summary_label = ctk.CTkLabel(self, text="", text_color=theme.NAVY_DARK,
                                           font=ctk.CTkFont(size=14, weight="bold"))
        self.summary_label.pack(anchor="w", padx=12, pady=(8, 0))

        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12, pady=10)
        self.tree = make_treeview(tree_frame, ["A", "B", "C", "D"], {})
        self.tree.master_frame.pack(fill="both", expand=True)
        self._rows: list[dict] = []
        self._on_report_change(self.report_var.get())

    def _on_report_change(self, choice: str):
        choice = _strip_report_number(choice)
        self.cashier_row.pack_forget()
        self.date_row.pack_forget()
        if choice == "Cashier Daily Statement":
            self.cashier_row.pack(fill="x", pady=(6, 0), before=self.summary_label)
        elif choice == "Daily Sales Summary":
            self.date_row.pack(fill="x", pady=(6, 0), before=self.summary_label)

    def _set_columns(self, columns: list[str]):
        self.tree.configure(columns=columns)
        for c in columns:
            self.tree.heading(c, text=c)
            self.tree.column(c, width=140)

    def run_report(self):
        choice = _strip_report_number(self.report_var.get())
        tree_clear(self.tree)
        self.summary_label.configure(text="")

        if choice == "Daily Sales Summary":
            try:
                day = date.fromisoformat(self.report_date_var.get().strip())
            except ValueError:
                messagebox.showerror("Invalid date", "Use YYYY-MM-DD format.")
                return
            rows = [dict(r) for r in reports.daily_sales_summary(self.conn, day)]
            self._set_columns(["name_en", "qty", "revenue"])
            total = sum(r["revenue"] for r in rows)
            self.summary_label.configure(
                text=f"{day.isoformat()}: {len(rows)} product(s) sold, LKR {total:,.2f} total revenue"
            )
        elif choice == "Best Sellers (30d)":
            rows = [dict(r) for r in reports.best_sellers(self.conn)]
            self._set_columns(["name_en", "category", "qty", "revenue"])
        elif choice == "Stock Summary":
            rows = reports.stock_summary(self.conn)
            self._set_columns(["code", "name_en", "category", "on_hand", "reorder_level"])
        elif choice == "Low Stock Alert":
            rows = reports.low_stock_alert(self.conn)
            self._set_columns(["code", "name_en", "on_hand", "reorder_level"])
        elif choice == "Cashier Daily Statement":
            staff_row = self.conn.execute(
                "SELECT id FROM staff WHERE name=?", (self.cashier_staff_var.get(),)
            ).fetchone()
            try:
                day = date.fromisoformat(self.cashier_date_var.get().strip())
            except ValueError:
                messagebox.showerror("Invalid date", "Use YYYY-MM-DD format.")
                return
            statement = reports.cashier_daily_statement(self.conn, staff_row["id"] if staff_row else 1, day)
            rows = [{"payment_type": k, "count": v["count"], "total": v["total"]}
                    for k, v in statement["by_payment_type"].items()]
            self._set_columns(["payment_type", "count", "total"])
            self.summary_label.configure(
                text=f"{statement['staff_name']} — {statement['date']}: "
                     f"{statement['invoice_count']} invoices, LKR {statement['grand_total']:,.2f} total"
            )
        elif choice == "Credit Outstanding":
            rows = reports.credit_outstanding_summary(self.conn)
            self._set_columns(["name", "phone", "credit_limit", "credit_balance", "available_credit"])
        elif choice == "Returns Summary (30d)":
            rows = reports.returns_summary(self.conn)
            self._set_columns(["name_en", "category", "events", "qty", "refunded"])
        elif choice == "Supplier Summary":
            rows = suppliers_module.supplier_summary(self.conn)
            self._set_columns(["name", "batches_received", "qty_received", "value_received"])
        elif choice == "Cash Sessions (Day Open/Close)":
            rows = [dict(r) for r in cash_drawer_module.session_history(self.conn)]
            self._set_columns(["staff_name", "opened_at", "closed_at", "opening_float",
                                "counted_cash", "expected_cash", "variance"])
        elif choice == "Stock Take History":
            rows = stock_take_module.session_history(self.conn)
            self._set_columns(["category", "staff_name", "started_at", "status",
                                "lines_counted", "lines_with_variance", "total_variance_value",
                                "shortfall_value"])
        else:
            rows = reports.waste_summary(self.conn)
            self._set_columns(["name_en", "category", "events", "qty", "value_lost"])

        columns = self.tree["columns"]
        for r in rows:
            tree_insert(self.tree, [r.get(c, "") for c in columns])
        self._rows = rows

    def export(self):
        if not self._rows:
            messagebox.showwarning("Nothing to export", "Run a report first.")
            return
        path = reports.export_csv(self._rows, db_module.ensure_output_dir() / "report_export.csv")
        messagebox.showinfo("Exported", f"Saved to {path}")

    def backup(self):
        try:
            path = reports.backup_database(self.app.db_path, db_module.ensure_output_dir() / "backups")
        except (OSError, ValueError, sqlite3.Error) as e:
            messagebox.showerror("Backup failed", f"The backup could not be made: {e}")
            return
        messagebox.showinfo("Backup complete", f"Saved and checked:\n{path}\n\n"
                            "Copy the backups folder to a USB drive or cloud folder regularly.")



def open_export_dialog(parent) -> None:
    """Any report from report_catalog, for any dates, as Excel, PDF or CSV."""
    staff_id = _logged_in_staff(parent)
    if staff_id is None:
        return
    from ... import exports, report_catalog
    conn = parent.conn
    items = [(k, label) for k, (label, _fn, perm) in report_catalog.CATALOG.items()
             if permissions_module.can(conn, staff_id, perm)]
    if not items or not permissions_module.can(conn, staff_id, "reports.export"):
        messagebox.showwarning("Not allowed", "Your role can't export reports.", parent=parent)
        return
    dialog = ctk.CTkToplevel(parent)
    dialog.title("Export a report")
    fit_dialog(dialog, 400, 360)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    labels = [lab for _, lab in items]
    rep_var = tk.StringVar(value=labels[0])
    ctk.CTkOptionMenu(dialog, values=labels, variable=rep_var, width=300).pack(pady=(16, 8))
    start_default, end_default = report_catalog.default_range(30)
    from datetime import date as _date, timedelta as _td
    start_var = tk.StringVar(value=start_default)
    end_var = tk.StringVar(value=(_date.fromisoformat(end_default) - _td(days=1)).isoformat())
    for text, var in (("From (YYYY-MM-DD)", start_var), ("To (YYYY-MM-DD)", end_var)):
        ctk.CTkLabel(dialog, text=text, text_color=theme.TEXT_DARK).pack()
        ctk.CTkEntry(dialog, textvariable=var, width=200).pack(pady=(0, 6))
    fmt_var = tk.StringVar(value="xlsx")
    ctk.CTkSegmentedButton(dialog, values=["xlsx", "pdf", "csv"], variable=fmt_var).pack(pady=8)

    def go():
        key = items[labels.index(rep_var.get())][0]
        try:
            start = _date.fromisoformat(start_var.get().strip()).isoformat()
            end_incl = _date.fromisoformat(end_var.get().strip())
        except ValueError:
            messagebox.showerror("Dates", "Use YYYY-MM-DD.", parent=dialog)
            return
        end = (end_incl + _td(days=1)).isoformat()
        fmt = fmt_var.get()
        path = filedialog.asksaveasfilename(parent=dialog, defaultextension=f".{fmt}",
                                            initialfile=f"{key}_{start}_{end_incl.isoformat()}.{fmt}",
                                            filetypes=[(fmt.upper(), f"*.{fmt}")])
        if not path:
            return
        try:
            rep = report_catalog.run(conn, key, start, end)
            data, _media = exports.export(rep, fmt, period=f"{start} to {end_incl.isoformat()}",
                                          shop_name=settings_store.get(conn, "shop_name"))
            Path(path).write_bytes(data)
        except Exception as e:
            messagebox.showerror("Not exported", str(e), parent=dialog)
            return
        messagebox.showinfo("Saved", f"Saved {Path(path).name} ({len(rep[2])} rows).", parent=dialog)
        dialog.destroy()

    styled_button(dialog, "Export", go, kind="success").pack(pady=10)


from .cash_screens import open_cash_movement_dialog, open_shift_handover_dialog, open_x_report, open_z_report_picker  # noqa: E402,F401  (used at run time)

from .network_screen import open_encrypted_backup_dialog, open_tax_settings_dialog  # noqa: E402,F401  (used at run time)
