"""Till screens: SuppliersScreen, PurchaseOrdersScreen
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
# Suppliers
# --------------------------------------------------------------------------- #

class SuppliersScreen(BaseScreen):
    """Supplier master records plus the shop's accounts-payable side - not
    every delivery is paid cash on the spot, so this screen also covers:
    paying down what's owed a supplier, a reminder list of cheques given
    to suppliers that haven't cleared yet (so the bank account has the
    funds ready), a running statement per supplier, and sending stock back
    to one. See suppliers.py's module docstring for the full design - it
    deliberately mirrors CustomersScreen's credit-account handling.

    Paying a supplier or returning stock to one is Admin/Owner-only, same
    as receiving stock is in Inventory's "Add / Scan Item" (these are all
    purchasing-side actions, not day-to-day sales-floor ones) - Cheques
    Due and View Statement are just read-only information, so anyone can
    check them."""

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("🚚 Supplier Management", subtitle="Track supplier accounts, outstanding purchase balances, and post-dated cheques")

        self.hint = ctk.CTkLabel(
            self, text="", text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11),
            wraplength=760, justify="left",
        )
        self.hint.pack(anchor="w", padx=12, pady=(0, 6))

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12)
        styled_button(top, "Refresh", self.refresh, kind="secondary").pack(side="left")
        styled_button(top, "Add Supplier", self.open_add_dialog, kind="primary").pack(side="left", padx=8)
        styled_button(top, "View Statement", self.open_statement_dialog, kind="secondary").pack(side="left", padx=8)
        styled_button(top, "Cheques Due", self.open_cheques_due_dialog, kind="secondary").pack(side="left", padx=8)
        # Both Admin/Owner-only - see refresh() below, which disables these
        # for a Cashier rather than hiding them, same as everywhere else in
        # this app that gates a button this way.
        self.pay_btn = styled_button(top, "Pay Supplier", self.open_pay_dialog, kind="success")
        self.pay_btn.pack(side="left", padx=8)
        self.return_btn = styled_button(top, "Return to Supplier", self.open_return_dialog, kind="danger")
        self.return_btn.pack(side="left", padx=8)

        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12, pady=10)
        self.tree = make_treeview(
            tree_frame, ["Name", "Phone", "Address", "Payable Balance"],
            {"Name": 200, "Phone": 130, "Address": 240, "Payable Balance": 120},
        )
        self.tree.master_frame.pack(fill="both", expand=True)

    def on_show(self):
        self.refresh()

    def _current_role(self) -> str | None:
        if not self.app.logged_in:
            return None
        row = self.conn.execute(
            "SELECT role FROM staff WHERE id=?", (self.app.current_staff_id,)
        ).fetchone()
        return row["role"] if row else None

    def _is_admin(self) -> bool:
        """True when the logged-in person may use this screen's manager buttons
        (SCREEN_PRIVILEGE["suppliers"] in permissions.py - the Owner can change who has it)."""
        return self.app.logged_in and permissions_module.can(
            self.conn, self.app.current_staff_id, permissions_module.SCREEN_PRIVILEGE["suppliers"])

    def refresh(self):
        is_admin = self._is_admin()
        self.hint.configure(
            text="Anyone can register a new supplier, view a statement, or check cheques due. "
                 "Paying a supplier down or returning stock to one is Admin/Owner-only - log in "
                 "from the sidebar first."
            if not is_admin else
            "As Admin/Owner, you can also record a payment against a supplier's balance or send "
            "stock back to one."
        )
        self.pay_btn.configure(state="normal" if is_admin else "disabled")
        self.return_btn.configure(state="normal" if is_admin else "disabled")
        tree_clear(self.tree)
        for s in suppliers_module.list_suppliers(self.conn):
            tree_insert(
                self.tree,
                (s["name"], s["phone"] or "", s["address"] or "", f"{s['payable_balance']:,.2f}"),
                iid=str(s["id"]),
            )

    def _selected_supplier_id(self):
        sel = self.tree.selection()
        return int(sel[0]) if sel else None

    def open_add_dialog(self):
        dialog = ctk.CTkToplevel(self)
        dialog.title("Add Supplier")
        fit_dialog(dialog, 380, 280)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        # Fields go in a scrollable body, packed BEFORE the Save button -
        # guarantees the button its own space regardless of Windows display
        # scaling; see open_login_dialog in app.py for the full reasoning.
        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True)

        fields = {}
        for label, key in [("Name:", "name"), ("Phone:", "phone"), ("Address:", "address")]:
            ctk.CTkLabel(body, text=label).pack(anchor="w", padx=16, pady=(12, 0))
            v = tk.StringVar(value="")
            ctk.CTkEntry(body, textvariable=v, width=320).pack(padx=16)
            fields[key] = v

        def save():
            name = fields["name"].get().strip()
            if not name:
                messagebox.showerror("Missing name", "Supplier name is required.")
                return
            suppliers_module.add_supplier(self.conn, name, fields["phone"].get(), fields["address"].get())
            dialog.destroy()
            self.refresh()

        dialog.bind("<Return>", lambda e: save())
        styled_button(dialog, "Save", save, kind="primary", width=140).pack(pady=18)

    def open_pay_dialog(self):
        if not self._is_admin():
            messagebox.showwarning("Admin required", "Log in as Admin or Owner (sidebar) to pay a supplier.")
            return
        supplier_id = self._selected_supplier_id()
        if supplier_id is None:
            messagebox.showwarning("Select a supplier", "Select a supplier in the list first.")
            return
        s = suppliers_module.get_supplier(self.conn, supplier_id)
        if s is None or s["payable_balance"] <= 0:
            messagebox.showinfo("Nothing owed", f"{s['name'] if s else 'This supplier'} has no outstanding balance.")
            return

        dialog = ctk.CTkToplevel(self)
        dialog.title("Pay Supplier")
        fit_dialog(dialog, 360, 340)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True)

        ctk.CTkLabel(body, text=f"You owe {s['name']} LKR {s['payable_balance']:,.2f}",
                     font=ctk.CTkFont(size=14, weight="bold"), text_color=theme.NAVY_DARK).pack(pady=(16, 10))

        ctk.CTkLabel(body, text="Amount paying:").pack(anchor="w", padx=20)
        amount_var = tk.StringVar(value=f"{s['payable_balance']:.2f}")
        ctk.CTkEntry(body, textvariable=amount_var, width=300).pack(padx=20)

        ctk.CTkLabel(body, text="Method:").pack(anchor="w", padx=20, pady=(10, 0))
        method_var = tk.StringVar(value="cash")
        ctk.CTkOptionMenu(body, values=["cash", "cheque", "bank_transfer"], variable=method_var, width=300).pack(padx=20)

        def save():
            try:
                amount = float(amount_var.get())
            except ValueError:
                messagebox.showerror("Invalid amount", "Enter a number.")
                return
            if amount <= 0 or amount > s["payable_balance"] + 0.01:
                messagebox.showerror("Invalid amount", f"Enter an amount up to LKR {s['payable_balance']:,.2f}.")
                return
            suppliers_module.pay_supplier(self.conn, supplier_id, amount, method_var.get())
            dialog.destroy()
            self.refresh()

        dialog.bind("<Return>", lambda e: save())
        styled_button(dialog, "Record Payment", save, kind="success", width=160).pack(pady=18)

    def open_statement_dialog(self):
        supplier_id = self._selected_supplier_id()
        if supplier_id is None:
            messagebox.showwarning("Select a supplier", "Select a supplier in the list first.")
            return
        s = suppliers_module.get_supplier(self.conn, supplier_id)
        rows = suppliers_module.supplier_statement(self.conn, supplier_id)

        dialog = ctk.CTkToplevel(self)
        dialog.title(f"Supplier Statement — {s['name'] if s else ''}")
        fit_dialog(dialog, 560, 420)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        stmt_tree = make_treeview(dialog, ["Date", "Description", "Charge", "Payment", "Balance"],
                                   {"Date": 130, "Description": 200, "Charge": 80, "Payment": 80, "Balance": 90})
        stmt_tree.master_frame.pack(fill="both", expand=True, padx=16, pady=16)
        for r in rows:
            tree_insert(stmt_tree, (r["ts"], r["description"], f"{r['charge']:.2f}" if r["charge"] else "",
                                     f"{r['payment']:.2f}" if r["payment"] else "", f"{r['balance']:.2f}"))
        if not rows:
            ctk.CTkLabel(dialog, text="No purchase/payment activity yet.", text_color=theme.TEXT_MUTED).pack(pady=10)

    def open_cheques_due_dialog(self):
        rows = suppliers_module.list_pending_cheques(self.conn)

        dialog = ctk.CTkToplevel(self)
        dialog.title("Cheques Due")
        fit_dialog(dialog, 560, 420)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        ctk.CTkLabel(
            dialog, text="Cheques given to suppliers that haven't been marked cleared yet - make "
                         "sure the amount is in the bank account by the date shown.",
            text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11), wraplength=520, justify="left",
        ).pack(anchor="w", padx=16, pady=(16, 8))

        chq_tree = make_treeview(
            dialog, ["Supplier", "Cheque No.", "Due Date", "Amount"],
            {"Supplier": 180, "Cheque No.": 120, "Due Date": 110, "Amount": 100},
        )
        chq_tree.master_frame.pack(fill="both", expand=True, padx=16, pady=(0, 8))
        for r in rows:
            tree_insert(
                chq_tree,
                (r["supplier_name"], r["cheque_number"] or "-", r["cheque_date"] or "-", f"{r['amount']:,.2f}"),
                iid=str(r["id"]),
            )
        if not rows:
            ctk.CTkLabel(dialog, text="No cheques pending - nothing to remind you about.",
                         text_color=theme.TEXT_MUTED).pack(pady=10)
            return

        def mark_cleared():
            sel = chq_tree.selection()
            if not sel:
                messagebox.showwarning("Select a cheque", "Select a cheque in the list first.")
                return
            suppliers_module.mark_cheque_cleared(self.conn, int(sel[0]))
            dialog.destroy()
            self.open_cheques_due_dialog()

        styled_button(dialog, "Mark Selected as Cleared", mark_cleared, kind="secondary").pack(pady=(0, 16))

    def open_return_dialog(self):
        if not self._is_admin():
            messagebox.showwarning("Admin required", "Log in as Admin or Owner (sidebar) to return stock.")
            return
        supplier_id = self._selected_supplier_id()
        if supplier_id is None:
            messagebox.showwarning("Select a supplier", "Select a supplier in the list first.")
            return
        s = suppliers_module.get_supplier(self.conn, supplier_id)
        batches = self.conn.execute(
            """SELECT b.id, b.batch_no, b.qty_remaining, b.cost_price, p.name_en
               FROM stock_batches b JOIN products p ON p.id = b.product_id
               WHERE b.supplier_id=? AND b.qty_remaining > 0 ORDER BY b.received_date DESC""",
            (supplier_id,),
        ).fetchall()
        if not batches:
            messagebox.showinfo(
                "Nothing to return",
                f"No stock still on hand from {s['name'] if s else 'this supplier'} to send back.")
            return
        labels = [f"{b['batch_no']} - {b['name_en']} ({b['qty_remaining']:g} left)" for b in batches]

        dialog = ctk.CTkToplevel(self)
        dialog.title(f"Return to Supplier — {s['name'] if s else ''}")
        fit_dialog(dialog, 420, 420)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True)

        ctk.CTkLabel(body, text="Batch:").pack(anchor="w", padx=16, pady=(16, 0))
        batch_var = tk.StringVar(value=labels[0])
        SearchableDropdown(body, values=labels, variable=batch_var, width=360, label="Batch").pack(padx=16)

        ctk.CTkLabel(body, text="Quantity returning:").pack(anchor="w", padx=16, pady=(12, 0))
        qty_var = tk.StringVar(value="1")
        ctk.CTkEntry(body, textvariable=qty_var, width=360).pack(padx=16)

        ctk.CTkLabel(body, text="Credit amount (blank = qty × cost price):").pack(anchor="w", padx=16, pady=(12, 0))
        credit_var = tk.StringVar()
        ctk.CTkEntry(body, textvariable=credit_var, width=360).pack(padx=16)

        ctk.CTkLabel(body, text="Reason:").pack(anchor="w", padx=16, pady=(12, 0))
        reason_var = tk.StringVar()
        ctk.CTkEntry(body, textvariable=reason_var, width=360).pack(padx=16)

        def save():
            try:
                idx = labels.index(batch_var.get())
                batch = batches[idx]
                qty = float(qty_var.get())
                credit_amount = float(credit_var.get()) if credit_var.get().strip() else None
                suppliers_module.return_to_supplier(
                    self.conn, batch["id"], qty, credit_amount=credit_amount, reason=reason_var.get().strip())
                dialog.destroy()
                self.refresh()
            except ValueError as e:
                messagebox.showerror("Invalid input", str(e))

        dialog.bind("<Return>", lambda e: save())
        styled_button(dialog, "Confirm Return", save, kind="danger", width=160).pack(pady=18)


class PurchaseOrdersScreen(BaseScreen):
    """Order from suppliers, approve, and receive in one or more deliveries."""

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("🧾 Purchase Orders", subtitle="Order → approve → receive (in parts if needed) → stock and payables update")
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12)
        for label, cmd, kind in (("New from Reorder List", self.new_from_reorder, "primary"),
                                 ("New Order", self.new_manual, "secondary"),
                                 ("Approve", self.approve, "secondary"),
                                 ("Receive Delivery", self.receive, "success"),
                                 ("Print / View", self.view, "secondary"),
                                 ("Supplier Prices", self.supplier_prices, "secondary"),
                                 ("Cancel Order", self.cancel, "danger")):
            styled_button(top, label, cmd, kind=kind).pack(side="left", padx=(0, 6))
        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12, pady=10)
        self.tree = make_treeview(tree_frame, ["PO No", "Supplier", "Date", "Total", "Status"],
                                  {"PO No": 110, "Supplier": 220, "Date": 110, "Total": 110, "Status": 100})
        self.tree.master_frame.pack(fill="both", expand=True)

    def on_show(self):
        self.refresh()

    def refresh(self):
        tree_clear(self.tree)
        for po in purchase_orders.list_pos(self.conn):
            self.tree.insert("", "end", iid=str(po["id"]), values=(
                po["po_no"], po["supplier_name"], po["created_at"][:10], f"{po['total']:,.2f}", po["status"]))

    def _staff(self):
        return _logged_in_staff(self)

    def _selected(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showwarning("Nothing selected", "Select an order first.", parent=self)
            return None
        return int(sel[0])

    def _pick_supplier(self):
        rows = self.conn.execute("SELECT id, name FROM suppliers ORDER BY name").fetchall()
        if not rows:
            messagebox.showwarning("No suppliers", "Add a supplier on the Suppliers screen first.", parent=self)
            return None
        name = simpledialog.askstring("Supplier", "Supplier name (as on the Suppliers screen):\n"
                                      + ", ".join(r["name"] for r in rows[:15]), parent=self)
        match = next((r["id"] for r in rows if name and r["name"].lower() == name.strip().lower()), None)
        if name and match is None:
            messagebox.showwarning("Not found", "No supplier with that name.", parent=self)
        return match

    def _run(self, fn):
        try:
            fn()
        except ValueError as e:
            messagebox.showerror("Not done", str(e), parent=self)
        self.refresh()

    def new_from_reorder(self):
        staff_id = self._staff()
        sup = self._pick_supplier() if staff_id else None
        if sup:
            self._run(lambda: purchase_orders.po_from_suggestions(self.conn, sup, staff_id))

    def new_manual(self):
        staff_id = self._staff()
        sup = self._pick_supplier() if staff_id else None
        if not sup:
            return
        raw = simpledialog.askstring("Items", "Items as: code x qty x cost, separated by ';'\n"
                                     "e.g. R001 x 20 x 210; T01 x 10 x 380", parent=self)
        if not raw:
            return

        def make():
            items = []
            for part in [x for x in raw.split(";") if x.strip()]:
                code, qty, cost = [x.strip() for x in part.split("x")]
                p = pos.get_product_by_code(self.conn, code)
                if p is None:
                    raise ValueError(f"No product with code {code}.")
                items.append({"product_id": p["id"], "qty": float(qty), "unit_cost": float(cost)})
            purchase_orders.create_po(self.conn, supplier_id=sup, items=items, created_by=staff_id)
        self._run(make)

    def approve(self):
        staff_id, po = self._staff(), self._selected()
        if staff_id and po:
            self._run(lambda: purchase_orders.approve_po(self.conn, po, staff_id))

    def cancel(self):
        staff_id, po = self._staff(), self._selected()
        if staff_id and po:
            reason = simpledialog.askstring("Cancel", "Reason:", parent=self) or ""
            self._run(lambda: purchase_orders.cancel_po(self.conn, po, staff_id, reason))

    def view(self):
        po = self._selected()
        if po:
            show_text_report(self, "Purchase order", purchase_orders.po_text(self.conn, po))

    def supplier_prices(self):
        from ...intelligence import supplier_prices as sp
        save = sp.savings_opportunities(self.conn)
        lines = ["CHEAPER ELSEWHERE (last bought from a dearer supplier)", "-" * 70]
        lines += [f"{r['name'][:24]:<26}{r['bought_from'][:14]:<16}{r['paid']:>9,.2f} -> {r['cheapest'][:14]:<15}"
                  f"{r['cheapest_cost']:>9,.2f}" for r in save] or ["  Nothing - you buy from the cheapest supplier."]
        lines += ["", "ALL PRICES (last 12 months)", "-" * 70]
        lines += [f"{r['name_en'][:24]:<26}{r['supplier'][:16]:<18}{r['last_cost']:>9,.2f}  {r['cheapest'] and 'cheapest' or '+' + str(r['above_cheapest_pct']) + '%'}"
                  for r in sp.comparison(self.conn)]
        show_text_report(self, "Supplier price comparison", "\n".join(lines))

    def receive(self):
        staff_id, po = self._staff(), self._selected()
        if not (staff_id and po):
            return
        items = [i for i in purchase_orders.po_items(self.conn, po) if i["outstanding"] > 0]
        if not items:
            messagebox.showinfo("Nothing outstanding", "Everything on this order has arrived.", parent=self)
            return
        inv = simpledialog.askstring("Supplier invoice", "Supplier invoice number (blank if none):", parent=self)
        if inv is None:
            return
        lines = []
        for it in items:
            raw = simpledialog.askstring(
                "Received", f"{it['name_en']}: still to come {it['outstanding']:g}.\n"
                "Quantity that arrived, then expiry (YYYY-MM-DD) or how long it keeps\n"
                "e.g. '12, 2027-03-01' or '12, 6 months' (periods: " + ", ".join(expiry_module.PERIODS) + "):",
                initialvalue=f"{it['outstanding']:g}", parent=self)
            if raw is None:
                return
            qty, _, exp = raw.partition(",")
            if qty.strip() and float(qty) > 0:
                exp = exp.strip()
                period = {k.lower(): v for k, v in expiry_module.PERIODS.items()}.get(exp.lower())
                lines.append({"product_id": it["product_id"], "qty": float(qty),
                              "expiry_date": None if period else (exp or None), "expiry_period_days": period})
        pay = "credit" if messagebox.askyesno("Payment", "Not paid yet (on credit)?\nNo = paid in cash now", parent=self) else "cash"
        self._run(lambda: purchase_orders.receive_against_po(self.conn, po, lines, staff_id=staff_id,
                                                             payment_method=pay, supplier_invoice_no=inv))

