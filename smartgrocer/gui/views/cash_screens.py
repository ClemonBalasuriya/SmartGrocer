"""Till screens: ExpensesScreen, open_cash_movement_dialog, open_shift_handover_dialog, open_x_report, open_z_report_picker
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

class ExpensesScreen(BaseScreen):
    """Shop expenses: rent, bills, wages, transport... Entered here, they
    lower the day's expected drawer cash (if paid from the drawer) and feed
    the profit-and-loss figures on the owner dashboard."""

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("💸 Expenses", subtitle="Money the shop pays out that isn't stock - needed for the true profit")
        form = ctk.CTkFrame(self, fg_color="transparent")
        form.pack(fill="x", padx=12, pady=(0, 6))
        self.cat_var = tk.StringVar()
        self.amount_var = tk.StringVar()
        self.desc_var = tk.StringVar()
        self.paid_var = tk.StringVar(value="Paid from till drawer")
        self.date_var = tk.StringVar(value=date.today().isoformat())
        self.cat_menu = ctk.CTkOptionMenu(form, values=["(loading)"], variable=self.cat_var, width=170)
        self.cat_menu.pack(side="left")
        ctk.CTkEntry(form, textvariable=self.amount_var, width=100, placeholder_text="Amount LKR").pack(side="left", padx=6)
        ctk.CTkEntry(form, textvariable=self.desc_var, width=200, placeholder_text="What for?").pack(side="left")
        ctk.CTkOptionMenu(form, values=list(self._PAID), variable=self.paid_var, width=170).pack(side="left", padx=6)
        ctk.CTkEntry(form, textvariable=self.date_var, width=100).pack(side="left")
        styled_button(form, "Add Expense", self.add, kind="primary").pack(side="left", padx=6)
        styled_button(form, "Cancel Selected", self.void_selected, kind="danger").pack(side="left")
        from .. import screens_ext   # 3.4: settlements, closing periods, cash alerts, SSCL
        styled_button(form, "Money Checks", lambda: screens_ext.open_money_checks(self),
                      kind="secondary").pack(side="left", padx=6)
        self.summary = ctk.CTkLabel(self, text="", text_color=theme.TEXT_DARK, font=ctk.CTkFont(size=12, weight="bold"))
        self.summary.pack(anchor="w", padx=12)
        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12, pady=8)
        self.tree = make_treeview(tree_frame, ["Date", "Category", "Amount", "Paid From", "Description", "By"],
                                  {"Date": 90, "Category": 150, "Amount": 100, "Paid From": 110,
                                   "Description": 240, "By": 100})
        self.tree.master_frame.pack(fill="both", expand=True)

    _PAID = {"Paid from till drawer": "cash_drawer", "Paid from bank": "bank", "Paid by owner": "owner"}

    def on_show(self):
        cats = [c["name"] for c in expenses_module.list_categories(self.conn)] or ["Other"]
        self.cat_menu.configure(values=cats)
        if self.cat_var.get() not in cats:
            self.cat_var.set(cats[0])
        self.refresh()

    def refresh(self):
        tree_clear(self.tree)
        start = date.today().replace(day=1).isoformat()
        from datetime import timedelta
        end = (date.today().replace(day=28) + timedelta(days=10)).replace(day=1).isoformat()
        rows = expenses_module.list_expenses(self.conn, start, end)
        labels = {v: k.replace("Paid ", "").capitalize() for k, v in self._PAID.items()}
        for r in rows:
            tree_insert(self.tree, (r["expense_date"], r["category"], f"{r['amount']:,.2f}",
                                    labels.get(r["paid_from"], r["paid_from"]), r["description"] or "",
                                    r["staff_name"] or ""), iid=str(r["id"]))
        self.summary.configure(text=f"This month: LKR {expenses_module.total(self.conn, start, end):,.2f}")

    def add(self):
        staff_id = self.app.current_staff_id
        if not self.app.logged_in:
            messagebox.showwarning("Not logged in", "Log in first.")
            return
        if not permissions_module.can(self.conn, staff_id, "expense.add") and not ask_manager_approval(
                self, self.conn, "expense.add", for_staff_id=staff_id, details=self.desc_var.get()):
            return
        try:
            expenses_module.add_expense(self.conn, category=self.cat_var.get(), amount=float(self.amount_var.get()),
                                        description=self.desc_var.get(), paid_from=self._PAID[self.paid_var.get()],
                                        staff_id=staff_id, expense_date=self.date_var.get().strip())
        except ValueError as e:
            messagebox.showerror("Can't save expense", str(e))
            return
        self.amount_var.set("")
        self.desc_var.set("")
        self.refresh()

    def void_selected(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showwarning("Select an expense", "Select an expense in the list first.")
            return
        if not permissions_module.can(self.conn, self.app.current_staff_id, "expense.void"):
            messagebox.showwarning("Admin required", "Only an Admin or the Owner can cancel an expense.")
            return
        reason = ctk.CTkInputDialog(text="Why is this expense being cancelled?", title="Cancel expense").get_input()
        if not reason:
            return
        try:
            expenses_module.void_expense(self.conn, int(sel[0]), staff_id=self.app.current_staff_id, reason=reason)
        except ValueError as e:
            messagebox.showerror("Can't cancel", str(e))
            return
        self.refresh()


def open_cash_movement_dialog(parent) -> None:
    staff_id = _logged_in_staff(parent)
    if staff_id is None:
        return
    conn = parent.conn
    if cash_drawer_module.get_open_session(conn) is None:
        messagebox.showwarning("Day not open", "Open the day (cash drawer) first.", parent=parent)
        return
    dialog = ctk.CTkToplevel(parent)
    dialog.title("Cash In / Out")
    fit_dialog(dialog, 380, 330)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    kind_var = tk.StringVar(value="out")
    ctk.CTkSegmentedButton(dialog, values=["in", "out"], variable=kind_var).pack(pady=(16, 8))
    ctk.CTkLabel(dialog, text="Amount (LKR)", text_color=theme.TEXT_DARK).pack()
    amount_var = tk.StringVar()
    ctk.CTkEntry(dialog, textvariable=amount_var, width=260).pack(pady=(2, 8))
    ctk.CTkLabel(dialog, text="Reason", text_color=theme.TEXT_DARK).pack()
    reason_var = tk.StringVar()
    ctk.CTkEntry(dialog, textvariable=reason_var, width=260,
                 placeholder_text="float top-up / bank deposit / bought milk").pack(pady=(2, 8))

    def submit():
        try:
            amount = float(amount_var.get())
        except ValueError:
            messagebox.showerror("Invalid amount", "Enter a number.", parent=dialog)
            return
        approved_by = None
        if not permissions_module.can(conn, staff_id, "drawer.cash_move"):
            if not ask_manager_approval(dialog, conn, "drawer.cash_move", for_staff_id=staff_id,
                                        details=f"cash {kind_var.get()} LKR {amount:,.2f}"):
                return
            approved_by = -1  # approved by PIN; the approval itself is in the activity log
        try:
            try:
                cash_drawer_module.add_cash_movement(conn, kind=kind_var.get(), amount=amount,
                                                     reason=reason_var.get(), staff_id=staff_id,
                                                     approved_by=None if approved_by == -1 else approved_by)
            except cash_drawer_module.ApprovalNeeded as e:
                if approved_by is None and not ask_manager_approval(
                        dialog, conn, "drawer.cash_move", for_staff_id=staff_id, details=str(e)):
                    return
                cash_drawer_module.add_cash_movement(conn, kind=kind_var.get(), amount=amount,
                                                     reason=reason_var.get(), staff_id=staff_id,
                                                     approved_by=staff_id)
        except ValueError as e:
            messagebox.showerror("Not saved", str(e), parent=dialog)
            return
        if kind_var.get() == "out" and printing_module.is_configured():
            try:
                printing_module.open_drawer()
            except Exception:
                pass
        messagebox.showinfo("Saved", f"Cash {kind_var.get()} of LKR {amount:,.2f} recorded.", parent=dialog)
        dialog.destroy()

    styled_button(dialog, "Save", submit, kind="success").pack(pady=10)


def open_shift_handover_dialog(parent) -> None:
    staff_id = _logged_in_staff(parent)
    if staff_id is None:
        return
    conn = parent.conn
    session = cash_drawer_module.get_open_session(conn)
    if session is None:
        messagebox.showwarning("Day not open", "Open the day (cash drawer) first.", parent=parent)
        return
    shift = cash_drawer_module.current_shift(conn, session["id"])
    if shift is None:
        if messagebox.askyesno("Start shift", "No shift is running. Start your shift now?", parent=parent):
            cash_drawer_module.start_shift(conn, staff_id)
        return
    staff_rows = conn.execute("SELECT id, name FROM staff WHERE active=1 ORDER BY name").fetchall()
    names = ["(nobody - drawer stays with day)"] + [r["name"] for r in staff_rows]
    dialog = ctk.CTkToplevel(parent)
    dialog.title("Hand Over Shift")
    fit_dialog(dialog, 400, 340)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    ctk.CTkLabel(dialog, text=f"Shift of {shift['staff_name']} since {shift['started_at'][11:16]}",
                 text_color=theme.TEXT_DARK, font=ctk.CTkFont(size=13, weight="bold")).pack(pady=(16, 8))
    ctk.CTkLabel(dialog, text="Cash counted in the drawer now (LKR)", text_color=theme.TEXT_DARK).pack()
    counted_var = tk.StringVar()
    ctk.CTkEntry(dialog, textvariable=counted_var, width=260).pack(pady=(2, 8))
    ctk.CTkLabel(dialog, text="Next cashier", text_color=theme.TEXT_DARK).pack()
    next_var = tk.StringVar(value=names[0])
    ctk.CTkOptionMenu(dialog, values=names, variable=next_var, width=260).pack(pady=(2, 8))

    def submit():
        try:
            counted = float(counted_var.get())
        except ValueError:
            messagebox.showerror("Invalid amount", "Enter a number.", parent=dialog)
            return
        nxt = next((r["id"] for r in staff_rows if r["name"] == next_var.get()), None)
        res = cash_drawer_module.hand_over(conn, counted_cash=counted, next_staff_id=nxt)
        msg = (f"Expected: LKR {res['expected_cash']:,.2f}\nCounted:  LKR {res['counted_cash']:,.2f}\n"
               f"Over/short: LKR {res['variance']:,.2f}")
        (messagebox.showwarning if abs(res["variance"]) > 0.01 else messagebox.showinfo)(
            "Shift handed over", msg, parent=dialog)
        dialog.destroy()

    styled_button(dialog, "Hand Over", submit, kind="success").pack(pady=10)


def open_x_report(parent) -> None:
    staff_id = _logged_in_staff(parent)
    if staff_id is None:
        return
    if not permissions_module.can(parent.conn, staff_id, "reports.x"):
        messagebox.showwarning("Not allowed", "Your role can't print X reports.", parent=parent)
        return
    try:
        rep = cash_drawer_module.session_report(parent.conn)
    except ValueError as e:
        messagebox.showwarning("No open day", str(e), parent=parent)
        return
    show_text_report(parent, "X Report", cash_drawer_module.report_text(rep))


def open_z_report_picker(parent) -> None:
    rows = [r for r in cash_drawer_module.session_history(parent.conn, 60) if r["closed_at"]]
    if not rows:
        messagebox.showinfo("No closed days", "No day has been closed yet.", parent=parent)
        return
    labels = [f"{r['closed_at'][:16]}  (#{r['id']})" for r in rows]
    dialog = ctk.CTkToplevel(parent)
    dialog.title("Z Reports")
    fit_dialog(dialog, 360, 200)
    dialog.configure(fg_color=theme.BG_LIGHT)
    var = tk.StringVar(value=labels[0])
    ctk.CTkOptionMenu(dialog, values=labels, variable=var, width=300).pack(pady=20)

    def show():
        sid = rows[labels.index(var.get())]["id"]
        dialog.destroy()
        show_text_report(parent, "Z Report", cash_drawer_module.report_text(
            cash_drawer_module.session_report(parent.conn, sid)))

    styled_button(dialog, "Show", show, kind="primary").pack()

