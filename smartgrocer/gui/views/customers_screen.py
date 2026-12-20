"""Till screens: open_customer_registration_dialog, CustomersScreen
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
# Customers (credit accounts)
# --------------------------------------------------------------------------- #

def open_customer_registration_dialog(
    parent, conn, *, prefill_phone: str = "", allow_credit_limit: bool = True
) -> sqlite3.Row | None:
    """Shared 'Add Customer' flow: the Customers screen's own "Add
    Customer" button, and the POS screen's on-the-spot registration when a
    phone number typed at checkout doesn't match anyone yet. Phone is
    required - it's this customer's loyalty ID (see customers.py), what
    they'll be identified by at every future checkout, so a customer with
    no phone on file could never be found again. Blocks until the dialog
    closes (a short modal form - fine to use Tkinter's own wait_window
    here) and returns the newly created customer row, or None if
    cancelled.

    allow_credit_limit controls whether the person registering this
    customer gets to choose their credit limit at all - callers pass their
    own _is_admin() here. A Cashier registering someone (at the till, or
    from this screen) always gets the shop's own default credit limit
    (customers_module.get_default_credit_limit) with no way to type a
    different number - letting any cashier hand out an arbitrary credit
    limit on the spot was the actual gap being closed, not just a UI
    nicety. Admin/Owner still sees the normal editable field, pre-filled
    with that same default as a starting point they're free to change."""
    result: dict = {"row": None}
    default_limit = customers_module.get_default_credit_limit(conn)
    dialog = ctk.CTkToplevel(parent)
    dialog.title("Register Loyalty Customer")
    fit_dialog(dialog, 380, 360)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()

    body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
    body.pack(fill="both", expand=True)

    ctk.CTkLabel(
        body, text="Registering makes them a loyalty member - found at future checkouts by the "
                    "phone number below, and eligible for loyalty-only offers.",
        text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11), wraplength=320, justify="left",
    ).pack(padx=16, pady=(12, 0))

    fields = {}
    for label, key, default in [("Name:", "name", ""), ("Phone:", "phone", prefill_phone),
                                 ("Address:", "address", "")]:
        ctk.CTkLabel(body, text=label).pack(anchor="w", padx=16, pady=(12, 0))
        v = tk.StringVar(value=default)
        ctk.CTkEntry(body, textvariable=v, width=320).pack(padx=16)
        fields[key] = v

    if allow_credit_limit:
        ctk.CTkLabel(body, text="Credit Limit:").pack(anchor="w", padx=16, pady=(12, 0))
        credit_limit_var = tk.StringVar(value=f"{default_limit:g}")
        ctk.CTkEntry(body, textvariable=credit_limit_var, width=320).pack(padx=16)
    else:
        credit_limit_var = None
        ctk.CTkLabel(
            body,
            text=f"Credit limit: LKR {default_limit:,.2f} (the shop's default for a new customer - "
                 "only Admin/Owner can set a different one, either here or later from the "
                 "Customers screen's \"Edit Credit Limit\").",
            text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11), wraplength=320, justify="left",
        ).pack(anchor="w", padx=16, pady=(12, 0))

    def save():
        name = fields["name"].get().strip()
        phone = fields["phone"].get().strip()
        if not name:
            messagebox.showerror("Missing name", "Customer name is required.")
            return
        if not phone:
            messagebox.showerror("Missing phone", "Phone number is required - it's how this customer "
                                                    "gets identified at checkout.")
            return
        if credit_limit_var is not None:
            try:
                limit = float(credit_limit_var.get() or 0)
            except ValueError:
                messagebox.showerror("Invalid credit limit", "Enter a number.")
                return
        else:
            limit = default_limit
        try:
            customer_id = customers_module.add_customer(conn, name, phone, fields["address"].get(), limit)
        except ValueError as e:
            messagebox.showerror("Can't register customer", str(e))
            return
        result["row"] = customers_module.get_customer(conn, customer_id)
        dialog.destroy()

    dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
    dialog.bind("<Return>", lambda e: save())
    styled_button(dialog, "Save", save, kind="primary", width=140).pack(pady=18)

    parent.wait_window(dialog)
    return result["row"]


class CustomersScreen(BaseScreen):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("👥 Customers & Credit Accounts", subtitle="Manage loyalty profiles, outstanding credit ledgers, and credit limits")

        self.hint = ctk.CTkLabel(
            self, text="", text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11),
            wraplength=760, justify="left",
        )
        self.hint.pack(anchor="w", padx=12, pady=(0, 6))

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12)
        styled_button(top, "Refresh", self.refresh, kind="secondary").pack(side="left")
        styled_button(top, "Add Customer", self.open_add_dialog, kind="primary").pack(side="left", padx=8)
        styled_button(top, "Settle Credit", self.open_settle_dialog, kind="success").pack(side="left", padx=8)
        styled_button(top, "View Statement", self.open_statement_dialog, kind="secondary").pack(side="left", padx=8)
        # Both Admin/Owner-only - see refresh() below, which disables these
        # for a Cashier rather than hiding them, same as InventoryScreen
        # does for its own admin-only buttons.
        self.edit_limit_btn = styled_button(
            top, "Edit Credit Limit", self.open_edit_credit_limit_dialog, kind="secondary")
        self.edit_limit_btn.pack(side="left", padx=8)
        self.default_limit_btn = styled_button(
            top, "Default Credit Limit", self.open_default_credit_limit_dialog, kind="secondary")
        self.default_limit_btn.pack(side="left", padx=8)
        self.loyalty_settings_btn = styled_button(
            top, "Loyalty Settings", self.open_loyalty_settings_dialog, kind="secondary")
        self.loyalty_settings_btn.pack(side="left", padx=8)
        self.issue_voucher_btn = styled_button(
            top, "Issue Voucher", self.open_issue_voucher_dialog, kind="secondary")
        self.issue_voucher_btn.pack(side="left", padx=8)
        self.void_voucher_btn = styled_button(
            top, "Void Voucher", self.open_void_voucher_dialog, kind="secondary")
        self.void_voucher_btn.pack(side="left", padx=8)

        row2 = ctk.CTkFrame(self, fg_color="transparent")
        row2.pack(fill="x", padx=12, pady=(6, 0))
        styled_button(row2, "Edit Details (birthday, category, consent)", self.open_details_dialog,
                      kind="secondary").pack(side="left")
        styled_button(row2, "Special Prices", self.open_special_prices_dialog, kind="secondary").pack(side="left", padx=8)
        styled_button(row2, "Member Card", self.print_member_card, kind="secondary").pack(side="left")
        styled_button(row2, "Customer Summary", self.show_summary, kind="secondary").pack(side="left", padx=8)
        # 3.2: personal data requests (Personal Data Protection Act No. 9 of 2022)
        row3 = ctk.CTkFrame(self, fg_color="transparent")
        row3.pack(fill="x", padx=12, pady=(6, 0))
        styled_button(row3, "Export Customer's Data", self.export_customer_data, kind="secondary").pack(side="left")
        styled_button(row3, "Erase Customer's Details", self.erase_customer, kind="danger").pack(side="left", padx=8)
        styled_button(row3, "Privacy Notice", self.show_privacy_notice, kind="secondary").pack(side="left")
        from .. import screens_ext   # 3.4
        for label, fn in (("Referral / WhatsApp", screens_ext.open_customer_extras),
                          ("Feedback", screens_ext.open_feedback_dialog)):
            styled_button(row3, label, lambda f=fn: f(self), kind="secondary").pack(side="left", padx=(8, 0))

        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12, pady=10)
        self.tree = make_treeview(
            tree_frame, ["Name", "Phone", "Segment", "Tier", "Points", "Credit Limit", "Balance Owed",
                         "Available Credit"],
            {"Name": 200, "Phone": 120, "Segment": 100, "Tier": 80, "Points": 80, "Credit Limit": 100,
             "Balance Owed": 100, "Available Credit": 120},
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
        (SCREEN_PRIVILEGE["customers"] in permissions.py - the Owner can change who has it)."""
        return self.app.logged_in and permissions_module.can(
            self.conn, self.app.current_staff_id, permissions_module.SCREEN_PRIVILEGE["customers"])

    def refresh(self):
        is_admin = self._is_admin()
        self.hint.configure(
            text="Anyone can register a new loyalty customer (they get the shop's default credit "
                 "limit below), settle a payment, or view a statement. Changing a customer's own "
                 "credit limit, or the shop's default for new customers, is Admin/Owner-only "
                 "- log in from the sidebar first."
            if not is_admin else
            "As Admin/Owner, you can also set a different credit limit for a customer while "
            "registering them, change an existing customer's limit, or change the shop's default."
        )
        self.edit_limit_btn.configure(state="normal" if is_admin else "disabled")
        self.default_limit_btn.configure(state="normal" if is_admin else "disabled")
        self.loyalty_settings_btn.configure(state="normal" if is_admin else "disabled")
        self.issue_voucher_btn.configure(state="normal" if is_admin else "disabled")
        self.void_voucher_btn.configure(state="normal" if is_admin else "disabled")
        tree_clear(self.tree)
        try:  # 3.1 customer segments (intelligence layer); the list still shows without them
            from ...intelligence import segments as segments_module
            seg_map = {r["customer_id"]: r["segment"] for r in segments_module.segment_customers(self.conn)}
        except Exception:
            seg_map = {}
        for c in customers_module.list_customers(self.conn):
            available = round(c["credit_limit"] - c["credit_balance"], 2)
            tag = "overdue" if c["credit_limit"] > 0 and c["credit_balance"] >= c["credit_limit"] else None
            tree_insert(
                self.tree,
                (c["name"], c["phone"] or "", seg_map.get(c["id"], ""),
                 (c["tier"] or "").capitalize() if "tier" in c.keys() else "",
                 f"{loyalty_module.balance(self.conn, c['id']):,}", f"{c['credit_limit']:,.2f}",
                 f"{c['credit_balance']:,.2f}", f"{available:,.2f}"),
                tag=tag, iid=str(c["id"]),
            )

    def _need_customer(self):
        cid = self._selected_customer_id()
        if cid is None:
            messagebox.showwarning("No customer selected", "Select a customer in the list first.", parent=self)
        return cid

    def open_details_dialog(self):
        cid = self._need_customer()
        if cid is None:
            return
        c = self.conn.execute("SELECT * FROM customers WHERE id=?", (cid,)).fetchone()
        dialog = ctk.CTkToplevel(self)
        dialog.title(f"Details - {c['name']}")
        fit_dialog(dialog, 400, 400)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()
        ctk.CTkLabel(dialog, text="Category", text_color=theme.TEXT_DARK).pack(pady=(14, 0))
        cat_var = tk.StringVar(value=c["category"] or "Retail")
        ctk.CTkOptionMenu(dialog, values=list(customers_ext.CATEGORIES), variable=cat_var, width=260).pack()
        ctk.CTkLabel(dialog, text="Birthday (YYYY-MM-DD or MM-DD)", text_color=theme.TEXT_DARK).pack(pady=(10, 0))
        bday_var = tk.StringVar(value=c["birthday"] or "")
        ctk.CTkEntry(dialog, textvariable=bday_var, width=260).pack()
        ctk.CTkLabel(dialog, text="Email", text_color=theme.TEXT_DARK).pack(pady=(10, 0))
        email_var = tk.StringVar(value=c["email"] or "")
        ctk.CTkEntry(dialog, textvariable=email_var, width=260).pack()
        consent_var = tk.IntVar(value=c["marketing_consent"] or 0)
        ctk.CTkCheckBox(dialog, text="Agrees to receive offers by SMS / email", variable=consent_var).pack(pady=12)

        def save():
            try:
                customers_ext.update_details(self.conn, cid, category=cat_var.get(), birthday=bday_var.get(),
                                             email=email_var.get(), marketing_consent=bool(consent_var.get()))
            except ValueError as e:
                messagebox.showerror("Not saved", str(e), parent=dialog)
                return
            dialog.destroy()
            self.refresh()

        styled_button(dialog, "Save", save, kind="success").pack(pady=6)

    def open_special_prices_dialog(self):
        cid = self._need_customer()
        if cid is None:
            return
        if not self._is_admin():
            messagebox.showwarning("Permission required", "Special prices need Admin / Manager access.", parent=self)
            return
        c = self.conn.execute("SELECT name FROM customers WHERE id=?", (cid,)).fetchone()
        dialog = ctk.CTkToplevel(self)
        dialog.title(f"Special prices - {c['name']}")
        fit_dialog(dialog, 520, 520)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()
        tree = make_treeview(dialog, ["Code", "Item", "Normal", "Special"],
                             {"Code": 90, "Item": 200, "Normal": 80, "Special": 80}, rows=12)
        tree.master_frame.pack(fill="both", expand=True, padx=10, pady=10)

        def load():
            tree_clear(tree)
            for r in customers_ext.special_prices(self.conn, cid):
                tree.insert("", "end", iid=str(r["product_id"]), values=(
                    r["code"], r["name_en"], f"{r['cash_price']:,.2f}", f"{r['price']:,.2f}"))

        row = ctk.CTkFrame(dialog, fg_color="transparent")
        row.pack(pady=6)
        code_var, price_var = tk.StringVar(), tk.StringVar()
        ctk.CTkEntry(row, textvariable=code_var, width=120, placeholder_text="item code").pack(side="left")
        ctk.CTkEntry(row, textvariable=price_var, width=90, placeholder_text="price").pack(side="left", padx=6)

        def add():
            p = pos.get_product_by_code(self.conn, code_var.get().strip())
            try:
                if p is None:
                    raise ValueError("No product with that code.")
                customers_ext.set_special_price(self.conn, cid, p["id"], float(price_var.get()))
            except ValueError as e:
                messagebox.showerror("Not saved", str(e), parent=dialog)
                return
            code_var.set("")
            price_var.set("")
            load()

        def remove():
            sel = tree.selection()
            if sel:
                customers_ext.set_special_price(self.conn, cid, int(sel[0]), None)
                load()

        styled_button(row, "Add / Change", add, kind="primary").pack(side="left")
        styled_button(row, "Remove Selected", remove, kind="danger").pack(side="left", padx=6)
        load()

    def export_customer_data(self):
        cid = self._need_customer()
        if cid is None:
            return
        if not permissions_module.can(self.conn, self.app.current_staff_id, "customer.erase"):
            messagebox.showwarning("Owner required", "Only the Owner (or a role given this right) can export "
                                   "a customer's personal data.", parent=self)
            return
        import json
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".json", title="Save customer data",
                                            initialfile=f"customer_{cid}_data.json", filetypes=[("JSON", "*.json")])
        if not path:
            return
        data = customers_ext.export_customer_data(self.conn, cid)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False, default=str)
        audit.record(self.conn, actor_staff_id=self.app.current_staff_id, action="customer.export",
                     details=f"customer #{cid} data exported")
        messagebox.showinfo("Saved", f"Saved to {path}.\nGive it to the customer only after checking who they are.",
                            parent=self)

    def erase_customer(self):
        cid = self._need_customer()
        if cid is None:
            return
        c = self.conn.execute("SELECT name FROM customers WHERE id=?", (cid,)).fetchone()
        if not messagebox.askyesno(
                "Erase customer's details",
                f"Erase the personal details of {c['name']}?\n\nName, phone, address, email, birthday, member "
                "number and special prices are removed for good. Past bills stay (for tax records) but no longer "
                "show who bought. Loyalty points are lost.\n\nThis cannot be undone.", icon="warning", parent=self):
            return
        reason = simpledialog.askstring("Reason", "Reason (e.g. 'customer asked on 20 Dec'):", parent=self) or ""
        try:
            customers_ext.erase_customer(self.conn, cid, staff_id=self.app.current_staff_id, reason=reason)
        except (ValueError, PermissionError) as e:
            messagebox.showerror("Not erased", str(e), parent=self)
            return
        messagebox.showinfo("Done", "The customer's personal details were erased.", parent=self)
        self.refresh()

    def show_privacy_notice(self):
        show_text_report(self, "Privacy notice (print for the counter)", customers_ext.privacy_notice(self.conn))

    def print_member_card(self):
        cid = self._need_customer()
        if cid is None:
            return
        text = customers_ext.member_card_text(self.conn, cid)
        code = customers_ext.ensure_member_code(self.conn, cid)
        if printing_module.is_configured():
            try:
                from ... import vouchers_print
                printing_module.send(printing_module.receipt_bytes(text, cut=False) + vouchers_print.qr_bytes(code)
                                     + printing_module.receipt_bytes("\n", cut=True), printing_module.load_config())
                return
            except Exception as e:
                messagebox.showwarning("Not printed", str(e), parent=self)
        show_text_report(self, "Member card", text)

    def show_summary(self):
        cid = self._need_customer()
        if cid is None:
            return
        c = self.conn.execute("SELECT * FROM customers WHERE id=?", (cid,)).fetchone()
        sm = customers_ext.customer_summary(self.conn, cid)
        lines = [c["name"], "-" * 40, f"Visits          : {sm['visits']}",
                 f"Lifetime spend  : LKR {sm['lifetime_spend']:,.2f}", f"Last 12 months  : LKR {sm['spend_12m']:,.2f}",
                 f"Last visit      : {(sm['last_visit'] or '-')[:16]}", f"Tier            : {(sm['tier'] or '-').capitalize()}",
                 f"Points          : {sm['points']:,}", f"Member code     : {c['member_code'] or '(none yet)'}",
                 f"Offers by SMS   : {'yes' if c['marketing_consent'] else 'no'}"]
        show_text_report(self, "Customer summary", "\n".join(lines))

    def _selected_customer_id(self):
        sel = self.tree.selection()
        return int(sel[0]) if sel else None

    def open_loyalty_settings_dialog(self):
        if not self._is_admin():
            messagebox.showwarning("Permission required", "Loyalty settings require Admin or Owner access.")
            return
        cfg = loyalty_module.settings(self.conn)
        dialog = ctk.CTkToplevel(self)
        dialog.title("Loyalty Settings")
        fit_dialog(dialog, 440, 520)
        dialog.grab_set()

        body = ctk.CTkFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=20, pady=16)
        enabled_var = tk.BooleanVar(value=bool(cfg["loyalty_enabled"]))
        ctk.CTkCheckBox(body, text="Enable loyalty points", variable=enabled_var).pack(anchor="w", pady=(0, 10))

        fields = {}
        for key, label, value in (
            ("points_per_lkr", "Points earned per LKR:", cfg["loyalty_points_per_lkr"]),
            ("min_purchase", "Minimum purchase (LKR):", cfg["loyalty_min_purchase"]),
            ("points_per_redemption", "Points required per redemption:", cfg["loyalty_points_per_redemption"]),
            ("redemption_value", "LKR value per redemption:", cfg["loyalty_redemption_value_lkr"]),
            ("max_redeem", "Maximum redemption per invoice (LKR):", cfg["loyalty_max_redeem_lkr"]),
            ("expiry_days", "Points expiry days (0 = never):", cfg["loyalty_points_expiry_days"]),
        ):
            ctk.CTkLabel(body, text=label).pack(anchor="w", pady=(6, 2))
            var = tk.StringVar(value=str(value))
            ctk.CTkEntry(body, textvariable=var).pack(fill="x")
            fields[key] = var

        def save():
            try:
                loyalty_module.update_settings(
                    self.conn,
                    enabled=enabled_var.get(),
                    points_per_lkr=float(fields["points_per_lkr"].get()),
                    min_purchase=float(fields["min_purchase"].get()),
                    points_per_redemption=float(fields["points_per_redemption"].get()),
                    redemption_value_lkr=float(fields["redemption_value"].get()),
                    max_redeem_lkr=float(fields["max_redeem"].get()),
                    points_expiry_days=int(fields["expiry_days"].get()),
                )
            except (ValueError, TypeError) as e:
                messagebox.showerror("Invalid loyalty settings", str(e), parent=dialog)
                return
            dialog.destroy()
            messagebox.showinfo("Loyalty settings saved", "The loyalty rules have been updated.")

        styled_button(body, "Save", save, kind="primary").pack(pady=(16, 0))

    def open_issue_voucher_dialog(self):
        if not self._is_admin():
            messagebox.showwarning("Permission required", "Voucher actions require Admin or Owner access.")
            return
        customer_id = self._selected_customer_id()
        if customer_id is None:
            messagebox.showwarning("Select customer", "Select a customer before issuing a voucher.")
            return
        customer = customers_module.get_customer(self.conn, customer_id)
        dialog = ctk.CTkToplevel(self)
        dialog.title("Issue Voucher")
        fit_dialog(dialog, 400, 300)
        dialog.grab_set()
        body = ctk.CTkFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=20, pady=16)
        ctk.CTkLabel(body, text=f"Customer: {customer['name']}" if customer else "Customer").pack(anchor="w")

        amount_var = tk.StringVar()
        reason_var = tk.StringVar(value="Owner-approved voucher")
        expiry_var = tk.StringVar()
        ctk.CTkLabel(body, text="Amount (LKR):").pack(anchor="w", pady=(12, 2))
        ctk.CTkEntry(body, textvariable=amount_var).pack(fill="x")
        ctk.CTkLabel(body, text="Reason:").pack(anchor="w", pady=(8, 2))
        ctk.CTkEntry(body, textvariable=reason_var).pack(fill="x")
        ctk.CTkLabel(body, text="Expiry date (YYYY-MM-DD, optional):").pack(anchor="w", pady=(8, 2))
        ctk.CTkEntry(body, textvariable=expiry_var).pack(fill="x")

        def issue():
            try:
                expires_at = expiry_var.get().strip() or None
                voucher = loyalty_module.issue_voucher(
                    self.conn,
                    customer_id=customer_id,
                    amount=float(amount_var.get()),
                    reason=reason_var.get().strip(),
                    expires_at=(expires_at + "T23:59:59" if expires_at else None),
                )
            except (ValueError, TypeError) as e:
                messagebox.showerror("Cannot issue voucher", str(e), parent=dialog)
                return
            dialog.destroy()
            messagebox.showinfo("Voucher issued", f"Code: {voucher['code']}\nBalance: LKR {voucher['balance']:,.2f}")

        styled_button(body, "Issue", issue, kind="primary").pack(pady=(16, 0))

    def open_void_voucher_dialog(self):
        if not self._is_admin():
            messagebox.showwarning("Permission required", "Voucher actions require Admin or Owner access.")
            return
        dialog = ctk.CTkToplevel(self)
        dialog.title("Void Voucher")
        fit_dialog(dialog, 400, 220)
        dialog.grab_set()
        body = ctk.CTkFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=20, pady=16)
        code_var = tk.StringVar()
        reason_var = tk.StringVar()
        ctk.CTkLabel(body, text="Voucher code:").pack(anchor="w")
        ctk.CTkEntry(body, textvariable=code_var).pack(fill="x")
        ctk.CTkLabel(body, text="Void reason:").pack(anchor="w", pady=(8, 2))
        ctk.CTkEntry(body, textvariable=reason_var).pack(fill="x")

        def void_now():
            try:
                voucher = self.conn.execute("SELECT id FROM vouchers WHERE code=?", (code_var.get().strip().upper(),)).fetchone()
                if voucher is None:
                    raise ValueError("Voucher not found.")
                loyalty_module.void_voucher(self.conn, voucher["id"], reason_var.get())
            except (ValueError, sqlite3.Error) as e:
                messagebox.showerror("Cannot void voucher", str(e), parent=dialog)
                return
            dialog.destroy()
            messagebox.showinfo("Voucher voided", "The voucher is now inactive.")

        styled_button(body, "Void", void_now, kind="danger").pack(pady=(16, 0))

    def open_add_dialog(self):
        # A Cashier gets the shop's default credit limit with no way to
        # change it (allow_credit_limit=False shows it as a read-only
        # line instead of an entry) - only Admin/Owner can pick a
        # different one for a new customer here. See
        # open_customer_registration_dialog's own docstring.
        open_customer_registration_dialog(self, self.conn, allow_credit_limit=self._is_admin())
        self.refresh()

    def open_edit_credit_limit_dialog(self):
        if not self._is_admin():
            messagebox.showwarning(
                "Admin required", "Log in as Admin or Owner (sidebar) to change a customer's credit limit.")
            return
        customer_id = self._selected_customer_id()
        if customer_id is None:
            messagebox.showwarning("Select a customer", "Select a customer in the list first.")
            return
        c = customers_module.get_customer(self.conn, customer_id)
        if c is None:
            return
        if c["name"] == "Walk-in":
            messagebox.showinfo(
                "Not applicable",
                "\"Walk-in\" is the anonymous cash-sale customer, not a real registered one - it "
                "never has a credit limit of its own.",
            )
            return

        dialog = ctk.CTkToplevel(self)
        dialog.title(f"Edit Credit Limit — {c['name']}")
        fit_dialog(dialog, 360, 300)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True)

        ctk.CTkLabel(body, text=f"{c['name']} ({c['phone'] or 'no phone on file'})",
                     font=ctk.CTkFont(size=14, weight="bold"), text_color=theme.NAVY_DARK).pack(pady=(16, 2))
        ctk.CTkLabel(body, text=f"Currently owes LKR {c['credit_balance']:,.2f} of a "
                                 f"LKR {c['credit_limit']:,.2f} limit.",
                     text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11)).pack(pady=(0, 10))

        ctk.CTkLabel(body, text="New credit limit:").pack(anchor="w", padx=20)
        limit_var = tk.StringVar(value=f"{c['credit_limit']:g}")
        ctk.CTkEntry(body, textvariable=limit_var, width=300).pack(padx=20)

        def save():
            try:
                new_limit = float(limit_var.get())
            except ValueError:
                messagebox.showerror("Invalid credit limit", "Enter a number.")
                return
            if new_limit < 0:
                messagebox.showerror("Invalid credit limit", "Credit limit can't be negative.")
                return
            if new_limit < c["credit_balance"] and not messagebox.askyesno(
                "Below current balance",
                f"{c['name']} already owes LKR {c['credit_balance']:,.2f} - more than this new "
                f"limit of LKR {new_limit:,.2f}. They won't be able to buy on credit again until "
                "they pay some of it down. Save anyway?",
            ):
                return
            customers_module.update_customer(
                self.conn, customer_id, c["name"], c["phone"] or "", c["address"] or "", new_limit)
            dialog.destroy()
            self.refresh()

        dialog.bind("<Return>", lambda e: save())
        styled_button(dialog, "Save", save, kind="primary", width=140).pack(pady=18)

    def open_default_credit_limit_dialog(self):
        if not self._is_admin():
            messagebox.showwarning(
                "Admin required", "Log in as Admin or Owner (sidebar) to change the default credit limit.")
            return
        current = customers_module.get_default_credit_limit(self.conn)

        dialog = ctk.CTkToplevel(self)
        dialog.title("Default Credit Limit")
        fit_dialog(dialog, 380, 300)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True)

        ctk.CTkLabel(
            body,
            text="This is the credit limit a brand-new customer starts with when a Cashier "
                 "registers them - at the till or from \"Add Customer\" here. Cashiers can't "
                 "choose a different one themselves; Admin/Owner still can, either for one "
                 "customer while registering them, or afterwards with \"Edit Credit Limit\".",
            text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11), wraplength=320, justify="left",
        ).pack(padx=16, pady=(16, 10))

        ctk.CTkLabel(body, text="Default credit limit for new customers:").pack(anchor="w", padx=20)
        limit_var = tk.StringVar(value=f"{current:g}")
        ctk.CTkEntry(body, textvariable=limit_var, width=300).pack(padx=20)

        def save():
            try:
                new_default = float(limit_var.get())
            except ValueError:
                messagebox.showerror("Invalid credit limit", "Enter a number.")
                return
            try:
                customers_module.set_default_credit_limit(self.conn, new_default)
            except ValueError as e:
                messagebox.showerror("Invalid credit limit", str(e))
                return
            dialog.destroy()

        dialog.bind("<Return>", lambda e: save())
        styled_button(dialog, "Save", save, kind="primary", width=140).pack(pady=18)

    def open_settle_dialog(self):
        customer_id = self._selected_customer_id()
        if customer_id is None:
            messagebox.showwarning("Select a customer", "Select a customer in the list first.")
            return
        c = customers_module.get_customer(self.conn, customer_id)
        if c is None or c["credit_balance"] <= 0:
            messagebox.showinfo("Nothing owed", f"{c['name'] if c else 'This customer'} has no outstanding balance.")
            return

        dialog = ctk.CTkToplevel(self)
        dialog.title("Settle Credit")
        # Was 260 - technically never NEEDED maximizing (fit_dialog's own
        # docstring explains why: the Save-equivalent button already lives
        # outside the scrollable body, so it's always visible) but still
        # felt visibly cramped for what's on it (an amount, a method
        # dropdown, the button) - reported directly. Taller now so it
        # reads as a normal-sized dialog at a glance, not a fix for
        # anything actually broken.
        fit_dialog(dialog, 360, 340)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        # See open_add_dialog above (Add Customer) for why fields live in a
        # scrollable body while the button stays directly on `dialog`.
        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True)

        ctk.CTkLabel(body, text=f"{c['name']} owes LKR {c['credit_balance']:,.2f}",
                     font=ctk.CTkFont(size=14, weight="bold"), text_color=theme.NAVY_DARK).pack(pady=(16, 10))

        ctk.CTkLabel(body, text="Amount received:").pack(anchor="w", padx=20)
        amount_var = tk.StringVar(value=f"{c['credit_balance']:.2f}")
        ctk.CTkEntry(body, textvariable=amount_var, width=300).pack(padx=20)

        ctk.CTkLabel(body, text="Method:").pack(anchor="w", padx=20, pady=(10, 0))
        method_var = tk.StringVar(value="cash")
        ctk.CTkOptionMenu(body, values=["cash", "card", "cheque"], variable=method_var, width=300).pack(padx=20)

        def save():
            try:
                amount = float(amount_var.get())
            except ValueError:
                messagebox.showerror("Invalid amount", "Enter a number.")
                return
            if amount <= 0 or amount > c["credit_balance"] + 0.01:
                messagebox.showerror("Invalid amount", f"Enter an amount up to LKR {c['credit_balance']:,.2f}.")
                return
            customers_module.settle_credit(self.conn, customer_id, amount, method_var.get())
            dialog.destroy()
            self.refresh()

        dialog.bind("<Return>", lambda e: save())
        styled_button(dialog, "Record Payment", save, kind="success", width=160).pack(pady=18)

    def open_statement_dialog(self):
        customer_id = self._selected_customer_id()
        if customer_id is None:
            messagebox.showwarning("Select a customer", "Select a customer in the list first.")
            return
        c = customers_module.get_customer(self.conn, customer_id)
        rows = customers_module.credit_statement(self.conn, customer_id)

        dialog = ctk.CTkToplevel(self)
        dialog.title(f"Credit Statement — {c['name'] if c else ''}")
        fit_dialog(dialog, 560, 420)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        stmt_tree = make_treeview(dialog, ["Date", "Description", "Charge", "Payment", "Balance"],
                                   {"Date": 130, "Description": 160, "Charge": 80, "Payment": 80, "Balance": 90})
        stmt_tree.master_frame.pack(fill="both", expand=True, padx=16, pady=16)
        for r in rows:
            tree_insert(stmt_tree, (r["ts"], r["description"], f"{r['charge']:.2f}" if r["charge"] else "",
                                     f"{r['payment']:.2f}" if r["payment"] else "", f"{r['balance']:.2f}"))
        if not rows:
            ctk.CTkLabel(dialog, text="No credit activity yet.", text_color=theme.TEXT_MUTED).pack(pady=10)

