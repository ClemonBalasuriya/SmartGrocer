"""Till screens: InventoryScreen, open_write_off_dialog, open_barcodes_dialog, open_shelf_check_dialog, open_shelf_count_dialog, open_expired_stock_dialog, open_shelf_life_defaults_dialog, open_delivery_dialog, open_bulk_price_dialog, open_import_dialog, open_adjustment_requests, open_turnover_report, open_labels_di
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
# Inventory
# --------------------------------------------------------------------------- #

class _AddProductCtx:
    """Bag of widgets/state shared by InventoryScreen.open_add_product_dialog
    and its _addproduct_* helper methods below - not a domain object, just
    named-attribute storage so those helpers don't each have to share a
    dozen+ separate bare local variables via closures. open_add_product_dialog
    builds one of these (assigning straight into it as each widget/var is
    created) instead of one 700+ line method holding all the dialog's
    behavior as nested functions - the widgets are still built once, in
    order, the same as before; only where the behavior *lives* has moved."""


class InventoryScreen(BaseScreen):
    """Product catalog + stock levels. Everyone can view it; adding a new
    item, receiving stock, and editing an item's details all need Admin or
    Owner (a cashier rings up sales, but shouldn't be the one deciding what
    goes in the catalog or how much stock is on hand). Removing an item
    from the catalog is Owner-only and, like staff, never actually deletes
    it - see pos.deactivate_product for why (stock_batches/invoice_items
    reference it) - it's marked inactive and its stock is zeroed instead,
    and the Owner can restore it (same button, it toggles) if it comes back
    into stock later. All of these actions are written to the Activity Log."""

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("📦 Inventory & Stock Control", subtitle="Monitor stock levels, manage batches, and configure pricing tiers")

        self.hint = ctk.CTkLabel(
            self, text="", font=ctk.CTkFont(size=12), text_color=theme.TEXT_MUTED, wraplength=760, justify="left",
        )
        self.hint.pack(anchor="w", padx=12, pady=(0, 8))

        btn_row = ctk.CTkFrame(self, fg_color="transparent")
        btn_row.pack(fill="x", padx=12)
        styled_button(btn_row, "Refresh", self.refresh, kind="secondary").pack(side="left")
        styled_button(btn_row, "Export CSV", self.export, kind="secondary").pack(side="left", padx=8)
        self.import_btn = styled_button(
            btn_row, "Import Item List (CSV)", self.open_import_dialog, kind="secondary",
        )
        self.import_btn.pack(side="left", padx=8)
        # "Add / Scan Item" alone now covers what used to be two separate
        # buttons - it already told a brand-new barcode apart from an
        # existing one automatically; the "Don't have the barcode? Pick
        # from list" link (see open_add_product_dialog) covers the one
        # thing the old standalone "Receive Stock (GRN)" button could do
        # that this couldn't - restocking a product without scanning/typing
        # its code - so that separate button/dialog was retired rather than
        # kept as a second, overlapping way to do the same thing.
        self.add_btn = styled_button(btn_row, "Add / Scan Item", self.open_add_product_dialog, kind="primary")
        self.add_btn.pack(side="left", padx=8)
        self.edit_btn = styled_button(btn_row, "Edit Item", self.open_edit_product_dialog, kind="secondary")
        self.edit_btn.pack(side="left", padx=8)
        self.remove_btn = styled_button(btn_row, "Remove / Restore Item", self.toggle_product_active, kind="danger")
        self.remove_btn.pack(side="left", padx=8)
        self.stock_take_btn = styled_button(
            btn_row, "Stock Take", self.open_stock_take_dialog, kind="secondary",
        )
        self.stock_take_btn.pack(side="left", padx=8)

        btn_row2 = ctk.CTkFrame(self, fg_color="transparent")
        btn_row2.pack(fill="x", padx=12, pady=(6, 0))
        styled_button(btn_row2, "Receive Delivery (GRN)", lambda: open_delivery_dialog(self),
                      kind="primary").pack(side="left")
        styled_button(btn_row2, "Write Off / Correct Stock", self._open_write_off_for_selected,
                      kind="danger").pack(side="left", padx=8)
        styled_button(btn_row2, "Extra Barcodes", self._open_barcodes_for_selected,
                      kind="secondary").pack(side="left", padx=8)
        # 3.2: expired stock still in the shop -> remove from shelf
        styled_button(btn_row2, "Expired Stock", lambda: open_expired_stock_dialog(self),
                      kind="danger").pack(side="left", padx=8)
        styled_button(btn_row2, "Shelf-life Defaults", lambda: open_shelf_life_defaults_dialog(self),
                      kind="secondary").pack(side="left", padx=8)
        # 3.3: customers pick from the back / old and new prices side by side
        styled_button(btn_row2, "Shelf Check", lambda: open_shelf_check_dialog(self),
                      kind="primary").pack(side="left", padx=8)
        # 3.4 (gui/screens_ext.py)
        btn_row3 = ctk.CTkFrame(self, fg_color="transparent")
        btn_row3.pack(fill="x", padx=12, pady=(6, 0))
        from .. import screens_ext
        for label, fn in (("Store Room / Transfers", screens_ext.open_locations_dialog),
                          ("Customer Orders", screens_ext.open_orders_dialog),
                          ("Consignment", screens_ext.open_consignment_dialog)):
            styled_button(btn_row3, label, lambda f=fn: f(self), kind="secondary").pack(side="left", padx=(0, 8))

        btn_row3 = ctk.CTkFrame(self, fg_color="transparent")
        btn_row3.pack(fill="x", padx=12, pady=(6, 0))
        for label, cmd in (("Bulk Price Update", lambda: open_bulk_price_dialog(self)),
                           ("Price History", self._show_price_history),
                           ("Pack Units / Case Barcodes", self._open_units_for_selected),
                           ("Stock Levels & Min Price", self._open_levels_for_selected),
                           ("Brand / Sub-category", self._open_brand_for_selected),
                           ("Import Excel / CSV", lambda: open_import_dialog(self)),
                           ("Adjustment Requests", lambda: open_adjustment_requests(self)),
                           ("Turnover & Ageing", lambda: open_turnover_report(self)),
                           ("Print Labels", lambda: open_labels_dialog(self))):
            styled_button(btn_row3, label, cmd, kind="secondary").pack(side="left", padx=(0, 6))

        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12, pady=10)
        self.tree = make_treeview(
            tree_frame, ["Code", "Name", "Category", "On Hand", "Reorder Level", "Status"],
            {"Code": 90, "Name": 260, "Category": 150, "On Hand": 90, "Reorder Level": 100, "Status": 100},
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
        (SCREEN_PRIVILEGE["inventory"] in permissions.py - the Owner can change who has it)."""
        return self.app.logged_in and permissions_module.can(
            self.conn, self.app.current_staff_id, permissions_module.SCREEN_PRIVILEGE["inventory"])

    def _is_owner(self) -> bool:
        return self._current_role() == "owner"

    def _actor_label(self) -> str:
        row = self.conn.execute(
            "SELECT name, role FROM staff WHERE id=?", (self.app.current_staff_id,)
        ).fetchone()
        return f"{row['role'].capitalize()} {row['name']}" if row else "Someone"

    def refresh(self):
        is_admin = self._is_admin()
        is_owner = self._is_owner()
        self.hint.configure(
            text="Logged in as " + ("Owner" if is_owner else "Admin")
            + " - you can add/receive items and edit their details below; "
            + ("you can also remove or restore an item." if is_owner else "removing/restoring one is Owner-only.")
            if is_admin else
            "Only Admin/Owner can add items, receive stock, or edit an item's details "
            "(Owner-only to remove/restore one) - log in from the sidebar first. Anyone can view stock levels."
        )
        self.add_btn.configure(state="normal" if is_admin else "disabled")
        self.edit_btn.configure(state="normal" if is_admin else "disabled")
        self.remove_btn.configure(state="normal" if is_owner else "disabled")
        self.import_btn.configure(state="normal" if is_admin else "disabled")
        self.stock_take_btn.configure(state="normal" if is_admin else "disabled")

        raw = self.conn.execute(
            """SELECT p.id, p.code, p.name_en, p.category, p.reorder_level, p.active,
                      p.price_verified, COALESCE(SUM(b.qty_remaining),0) on_hand
               FROM products p LEFT JOIN stock_batches b ON b.product_id = p.id
               GROUP BY p.id ORDER BY p.active DESC, p.category, p.name_en"""
        ).fetchall()
        self._rows = []
        tree_clear(self.tree)
        for r in raw:
            if not r["active"]:
                status, tag = "REMOVED", "inactive"
            elif not r["price_verified"]:
                # Set by a bulk item-list import (see import_products.py) when no
                # real sale gave us this item's actual price - flagged ahead of a
                # plain low-stock warning so it gets checked before it's sold.
                status, tag = "CHECK PRICE", "needs_price"
            elif r["on_hand"] < r["reorder_level"]:
                status, tag = "LOW STOCK", "low"
            else:
                status, tag = "OK", None
            self._rows.append(dict(r) | {"status": status})
            tree_insert(self.tree, (r["code"], r["name_en"], r["category"], f"{r['on_hand']:.0f}",
                                     r["reorder_level"], status), tag=tag, iid=str(r["id"]))

    def export(self):
        path = reports.export_csv(self._rows, db_module.ensure_output_dir() / "inventory_stock_summary.csv") \
            if hasattr(self, "_rows") else None
        if path:
            messagebox.showinfo("Exported", f"Saved to {path}")

    def open_import_dialog(self):
        """Bulk-load a real item-list CSV (code, name, category, prices - see
        import_products.py's own docstring for the exact shape) into the
        products table. Meant for the shop's own real item list - built once
        from a real POS export via scripts/build_real_catalog.py and shipped
        at smartgrocer/data/real_catalog.csv, or a newer CSV built the same
        way later. Safe to run more than once: an item already in the
        catalog (matched by its code) gets its details refreshed rather than
        being duplicated, and nothing about stock already received or past
        sales is touched."""
        if not self._is_admin():
            messagebox.showwarning("Admin required", "Log in as Admin or Owner (sidebar) to import items.")
            return
        default_dir = str(import_products.DEFAULT_CSV_PATH.parent)
        path = filedialog.askopenfilename(
            title="Choose an item-list CSV to import",
            initialdir=default_dir,
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
        )
        if not path:
            return
        if not messagebox.askyesno(
            "Import item list",
            "This will add any new item codes in that file to your catalog, and "
            "update the name/category/price of any item you already have (its "
            "stock on hand and sales history are not touched). Continue?",
        ):
            return

        def work():
            # run_in_background() runs this on a background thread - sqlite3
            # connections can't be shared across threads, so this opens its
            # own connection (see run_in_background's docstring) instead of
            # reusing self.conn, which would raise "SQLite objects created
            # in a thread can only be used in that same thread" every time.
            conn = db_module.get_conn(self.app.db_path)
            try:
                return import_products.import_from_csv(conn, path)
            finally:
                conn.close()

        def done(summary: dict):
            self.refresh()
            msg = f"Added {summary['inserted']} new item(s), updated {summary['updated']}."
            if summary["needs_price_review"]:
                msg += (
                    "\n\n" + str(summary["needs_price_review"]) + " item(s) had no real "
                    "price on record, so a placeholder price was used - look for "
                    "'CHECK PRICE' in the list below and fix the price (Edit Item) "
                    "before selling them."
                )
            if summary["skipped"]:
                msg += "\n\n" + str(summary["skipped"]) + " row(s) in the file were skipped (bad data)."
            messagebox.showinfo("Import finished", msg)

        def on_error(exc: Exception):
            messagebox.showerror("Import failed", str(exc))

        run_in_background(self, work, done, on_error)

    def _selected_product_id_or_warn(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showwarning("No item selected", "Select an item in the list first.")
            return None
        return int(sel[0])

    def _show_price_history(self):
        pid = self._selected_product_id_or_warn()
        if pid is None:
            return
        p = self.conn.execute("SELECT name_en FROM products WHERE id=?", (pid,)).fetchone()
        rows = catalog_ext.price_history(self.conn, pid)
        lines = [p["name_en"], "-" * 60] + [
            f"{r['changed_at'][:16]}  {r['field']:<16}{(r['old_value'] or 0):>10,.2f} -> {(r['new_value'] or 0):>10,.2f}"
            f"  {r['reason'] or ''}" for r in rows] or ["No price changes yet."]
        show_text_report(self, "Price history", "\n".join(lines))

    def _open_units_for_selected(self):
        pid = self._selected_product_id_or_warn()
        if pid is None or not self._is_admin():
            return
        units = catalog_ext.list_units(self.conn, pid)
        current = "\n".join(f"  {u['unit_name']}: {u['factor']:g} each, barcode {u['barcode'] or '-'}" for u in units)
        raw = simpledialog.askstring(
            "Pack units", (f"Current packs:\n{current}\n\n" if units else "") +
            "Add a pack as: name, how many items, barcode\n(e.g. case, 12, 4791234567890)", parent=self)
        if not raw:
            return
        try:
            name, factor, *barcode = [x.strip() for x in raw.split(",")]
            catalog_ext.add_unit(self.conn, pid, name, float(factor), barcode[0] if barcode else None)
        except ValueError as e:
            messagebox.showerror("Not saved", str(e) or "Use: name, number, barcode", parent=self)

    def _open_levels_for_selected(self):
        pid = self._selected_product_id_or_warn()
        if pid is None or not self._is_admin():
            return
        p = self.conn.execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()
        raw = simpledialog.askstring(
            "Stock levels", "Reorder level, maximum stock, minimum selling price (comma separated):",
            initialvalue=f"{p['reorder_level']}, {p['max_stock']:g}, {p['min_price']:g}", parent=self)
        if not raw:
            return
        try:
            r, mx, mn = [float(x) for x in raw.split(",")]
            catalog_ext.set_stock_levels(self.conn, pid, reorder_level=int(r), max_stock=mx, min_price=mn)
        except ValueError as e:
            messagebox.showerror("Not saved", str(e) or "Enter three numbers.", parent=self)
            return
        self.refresh()

    def _open_brand_for_selected(self):
        pid = self._selected_product_id_or_warn()
        if pid is None or not self._is_admin():
            return
        raw = simpledialog.askstring("Brand / sub-category", "Brand, sub-category (either may be blank):",
                                     parent=self)
        if raw is None:
            return
        brand, _, sub = raw.partition(",")
        try:
            catalog_ext.set_brand(self.conn, pid, brand.strip() or None)
            catalog_ext.set_subcategory(self.conn, pid, sub.strip() or None)
        except ValueError as e:
            messagebox.showerror("Not saved", str(e), parent=self)

    def _open_write_off_for_selected(self):
        if not self.app.logged_in:
            messagebox.showwarning("Not logged in", "Log in first.")
            return
        product_id = self._selected_product_id_or_warn()
        if product_id is not None:
            open_write_off_dialog(self, product_id)

    def _open_barcodes_for_selected(self):
        if not self._is_admin():
            messagebox.showwarning("Admin required", "Log in as Admin or Owner to change barcodes.")
            return
        product_id = self._selected_product_id_or_warn()
        if product_id is not None:
            open_barcodes_dialog(self, product_id)

    def open_edit_product_dialog(self):
        if not self._is_admin():
            messagebox.showwarning("Admin required", "Log in as Admin or Owner (sidebar) to edit an item.")
            return
        sel = self.tree.selection()
        if not sel:
            messagebox.showwarning("No item selected", "Select an item in the list first.")
            return
        product_id = int(sel[0])
        product = self.conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        if product is None:
            return

        dialog = ctk.CTkToplevel(self)
        dialog.title(f"Edit Item - {product['code']}")
        fit_dialog(dialog, 420, 620)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        scroll = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        scroll.pack(fill="both", expand=True, padx=4, pady=4)

        ctk.CTkLabel(
            scroll, text=f"Barcode/code: {product['code']} (can't be changed here)",
            font=ctk.CTkFont(size=11), text_color=theme.TEXT_MUTED,
        ).pack(anchor="w", padx=12, pady=(12, 6))

        def field(label, value):
            ctk.CTkLabel(scroll, text=label).pack(anchor="w", padx=12, pady=(8, 0))
            var = tk.StringVar(value=str(value))
            ctk.CTkEntry(scroll, textvariable=var, width=360).pack(padx=12)
            return var

        name_var = field("Name:", product["name_en"])
        name_si_var = field("Name (Sinhala, optional):", product["name_si"] or "")
        category_var = field("Category:", product["category"])
        unit_var = field("Unit:", product["unit"])
        cost_var = field("Cost price:", product["cost_price"])
        cash_var = field("Cash price:", product["cash_price"])
        credit_var = field("Credit price:", product["credit_price"])
        wholesale_var = field("Wholesale price:", product["wholesale_price"])
        pack_var = field("Pack size:", product["pack_size"])
        reorder_var = field("Reorder level:", product["reorder_level"])
        shelf_var = field("Shelf life in days (blank = not set; used when a delivery has no expiry date):",
                          product["shelf_life_days"] or "")

        flags_row = ctk.CTkFrame(scroll, fg_color="transparent")
        flags_row.pack(anchor="w", padx=12, pady=(12, 0))
        perishable_var = tk.BooleanVar(value=bool(product["is_perishable"]))
        staple_var = tk.BooleanVar(value=bool(product["is_staple"]))
        child_var = tk.BooleanVar(value=bool(product["child_target"]))
        ctk.CTkCheckBox(flags_row, text="Perishable", variable=perishable_var).pack(side="left")
        ctk.CTkCheckBox(flags_row, text="Staple item", variable=staple_var).pack(side="left", padx=12)
        ctk.CTkCheckBox(flags_row, text="Child-target item", variable=child_var).pack(side="left")

        def save():
            try:
                pos.update_product(
                    self.conn, product_id,
                    name_en=name_var.get(), name_si=name_si_var.get(), category=category_var.get(),
                    unit=unit_var.get(), cost_price=float(cost_var.get()), cash_price=float(cash_var.get()),
                    credit_price=float(credit_var.get()), wholesale_price=float(wholesale_var.get()),
                    pack_size=int(float(pack_var.get())), reorder_level=int(float(reorder_var.get())),
                    is_perishable=perishable_var.get(), is_staple=staple_var.get(), child_target=child_var.get(),
                )
                shelf = shelf_var.get().strip()
                expiry_module.set_shelf_life(self.conn, product_id, int(float(shelf)) if shelf else None)
            except ValueError as e:
                messagebox.showerror("Cannot save", str(e))
                return
            # 3.3: a price rise while old packs (with the old printed price) are still in the shop
            try:
                old_price = float(product["cash_price"])
                new_price = float(self.conn.execute("SELECT cash_price FROM products WHERE id=?",
                                                    (product_id,)).fetchone()[0])
                unmarked = self.conn.execute(
                    "SELECT COALESCE(SUM(qty_remaining),0) FROM stock_batches WHERE product_id=? AND qty_remaining>0 "
                    "AND marked_price IS NULL", (product_id,)).fetchone()[0]
                if new_price > old_price + 0.005 and unmarked > 0 and messagebox.askyesno(
                        "Old packs in the shop", (
                            f"{unmarked:g} unit(s) are already in the shop. Do their packs show the OLD price "
                            f"LKR {old_price:,.2f} printed on them?\n\nYes = keep selling those at LKR {old_price:,.2f} "
                            f"until they are sold (the new price applies to new stock).\nNo = LKR {new_price:,.2f} "
                            "for everything (e.g. loose items with no printed price).")):
                    pos.keep_old_price_for_stock(self.conn, product_id, old_price)
            except Exception:  # noqa: BLE001 - the product itself is already saved
                pass
            audit.record(
                self.conn, actor_staff_id=self.app.current_staff_id, action="product.edit",
                details=f"{product['code']} - {name_var.get().strip()}",
            )
            dialog.destroy()
            self.refresh()

        dialog.bind("<Return>", lambda e: save())
        # On `dialog`, not `scroll` - so Save is always visible without
        # having to scroll all the way down through a long form to reach it.
        styled_button(dialog, "Save", save, kind="primary", width=140).pack(pady=18)

    def toggle_product_active(self):
        if not self._is_owner():
            messagebox.showwarning("Owner required", "Only the Owner can remove or restore an item (sidebar login).")
            return
        sel = self.tree.selection()
        if not sel:
            messagebox.showwarning("No item selected", "Select an item in the list first.")
            return
        product_id = int(sel[0])
        product = self.conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        if product is None:
            return

        if product["active"]:
            if not messagebox.askyesno(
                "Remove item?",
                f"Remove \"{product['name_en']}\" from the catalog? Its stock on hand will be set to 0 - "
                "past sales/GRN history for it is kept, and you can restore it later from here.",
            ):
                return
            pos.deactivate_product(self.conn, product_id)
            audit.record(
                self.conn, actor_staff_id=self.app.current_staff_id, action="product.deactivate",
                details=f"{product['code']} - {product['name_en']}",
            )
        else:
            pos.reactivate_product(self.conn, product_id)
            audit.record(
                self.conn, actor_staff_id=self.app.current_staff_id, action="product.reactivate",
                details=f"{product['code']} - {product['name_en']}",
            )
        self.refresh()

    def _add_supplier_on_the_fly(self, parent_dialog, suppliers_list: list, supplier_names: list,
                                  dropdown, var: tk.StringVar) -> None:
        """A small "New Supplier" popup usable from inside another dialog
        (Receive Stock / Add / Scan Item) - the point is a delivery from a
        supplier that isn't registered yet shouldn't force abandoning
        whatever's already been typed on this item just to go add it on
        the Suppliers screen first. Mutates suppliers_list/supplier_names
        IN PLACE (append, not reassignment) so the caller's own closures
        over those same list objects see the new supplier immediately,
        and refreshes the dropdown + selects the new supplier."""
        popup = ctk.CTkToplevel(parent_dialog)
        popup.title("New Supplier")
        fit_dialog(popup, 340, 280)
        popup.configure(fg_color=theme.BG_LIGHT)
        popup.grab_set()

        ctk.CTkLabel(popup, text="Supplier name:").pack(anchor="w", padx=16, pady=(16, 0))
        name_var = tk.StringVar()
        name_entry = ctk.CTkEntry(popup, textvariable=name_var)
        name_entry.pack(fill="x", padx=16)

        ctk.CTkLabel(popup, text="Phone (optional):").pack(anchor="w", padx=16, pady=(10, 0))
        phone_var = tk.StringVar()
        ctk.CTkEntry(popup, textvariable=phone_var).pack(fill="x", padx=16)

        def save_supplier():
            name = name_var.get().strip()
            if not name:
                messagebox.showerror("Invalid input", "Supplier name cannot be blank.")
                return
            if any(s["name"] == name for s in suppliers_list):
                messagebox.showerror("Invalid input", f"A supplier named '{name}' already exists.")
                return
            new_id = suppliers_module.add_supplier(self.conn, name, phone_var.get())
            suppliers_list.append({"id": new_id, "name": name, "phone": phone_var.get().strip(),
                                    "address": "", "active": 1})
            supplier_names.append(name)
            dropdown.configure(values=supplier_names)
            var.set(name)
            popup.destroy()

        popup.bind("<Return>", lambda e: save_supplier())
        styled_button(popup, "Add Supplier", save_supplier, kind="primary", width=140).pack(pady=18)
        popup.after(150, name_entry.focus_set)

    def open_add_product_dialog(self):
        """One entry point for "put an item into the store" - covers
        everything the old separate "Add / Scan Item" and "Receive Stock
        (GRN)" buttons used to split between them, since both really just
        meant "stock came in, record it":

        - Scan/type a code that's NOT in the catalog yet -> this is a
          brand-new product, so the full details form appears (name,
          category, prices, etc.) to register it for the first time.
        - Scan/type a code that IS already in the catalog -> there's
          nothing to ask except how much came in, so it shows the
          existing product's name/category/current stock and asks for
          the quantity.
        - Don't have a barcode handy at all (e.g. going off a supplier's
          paper invoice, not scanning each item)? "Don't have the
          barcode? Pick from list" opens a searchable list of every
          product already in the catalog and fills the code field for
          you, landing on exactly the same existing-product path above -
          this is what the standalone GRN dialog used to be for.

        Supplier and Payment (Cash/Cheque/Not paid yet) sit above both of
        those paths, not inside either one - a whole bulk-add session is
        normally one delivery from one supplier, paid one way, whether
        the items in it are restocks or brand-new products, so picking
        both once for "the first item" carries forward automatically for
        every item after it (a successful Save keeps them as they were;
        only the explicit Clear button resets them) instead of asking
        again for every single line.

        The barcode field itself can still be filled by typing on the
        keyboard, by a USB/Bluetooth barcode scanner (it just types the
        digits into whichever field has focus, so the field is
        auto-focused for that), or by scanning it with a phone via the
        same phone-scanner feature used at the till - and as it's typed
        or scanned, a live dropdown suggests matching products by code,
        so you can stop partway through and click the right one instead
        of finishing the whole code. Picking a suggestion, or pressing
        Enter after the code (typed or scanned) is complete, both land on
        the same result - see _addproduct_use_code.

        This method's job is just to BUILD the dialog's widgets, in order,
        into a shared `ctx` (_AddProductCtx) - the actual behavior (what
        happens on a scan, a save, a reset, etc.) lives in the
        `_addproduct_*` methods right after this one, each taking `ctx` so
        they can all reach the same widgets/state without needing a
        dozen+ separate parameters."""
        if not self._is_admin():
            messagebox.showwarning("Admin required", "Log in as Admin or Owner (sidebar) to add an item.")
            return
        ctx = _AddProductCtx()
        ctx.dialog = ctk.CTkToplevel(self)
        ctx.dialog.title("Add / Scan Item")
        fit_dialog(ctx.dialog, 440, 820)  # a bit taller - Payment now always shows, not just for a restock
        ctx.dialog.configure(fg_color=theme.BG_LIGHT)
        ctx.dialog.grab_set()

        # Holds the function _open_phone_capture_dialog hands back once the
        # phone is linked in continuous mode (see the "Scan with Phone"
        # button below) - calling it hands the till's phone-scanner
        # connection back to whatever was using it before and closes that
        # small popup if it's still open. Needs calling from HERE too (not
        # just that popup's own Done button) so that closing THIS whole
        # dialog while the phone is still linked can't leave a scan
        # arriving later trying to act on fields that no longer exist.
        ctx.phone_scan_restore = {"fn": None}

        ctx.dialog.protocol("WM_DELETE_WINDOW", lambda: self._addproduct_close_dialog(ctx))

        ctx.body = ctk.CTkScrollableFrame(ctx.dialog, fg_color="transparent")
        ctx.body.pack(fill="both", expand=True)

        ctx.session_count = {"n": 0}
        ctx.session_label = ctk.CTkLabel(
            ctx.body, text="", text_color=theme.SUCCESS_GREEN, font=ctk.CTkFont(size=12, weight="bold"),
        )
        ctx.session_label.pack(anchor="w", padx=16, pady=(10, 0))

        def field(parent, label, initial=""):
            ctk.CTkLabel(parent, text=label).pack(anchor="w", padx=16, pady=(10, 0))
            var = tk.StringVar(value=initial)
            entry = ctk.CTkEntry(parent, textvariable=var)
            entry.pack(fill="x", padx=16)
            return var, entry

        ctk.CTkLabel(ctx.body, text="Barcode / Code:").pack(anchor="w", padx=16, pady=(12, 0))
        code_row = ctk.CTkFrame(ctx.body, fg_color="transparent")
        code_row.pack(fill="x", padx=16)
        ctx.code_var = tk.StringVar()
        ctx.code_entry = ctk.CTkEntry(code_row, textvariable=ctx.code_var)
        ctx.code_entry.pack(side="left", fill="x", expand=True)

        # Live suggestions as this box is typed/scanned into - matches by
        # CODE PREFIX only (not name; see search_products_by_code's own
        # docstring for why a barcode box keeps that distinction), same
        # widget/behavior already proven on the POS screen's own barcode
        # box. A USB/Bluetooth scanner "types" the whole code far faster
        # than this can react to each character, so this is debounced
        # (SuggestionBox handles that) - either way, pressing Enter after
        # a full code (typed or scanned) is untouched by this and still
        # proceeds immediately via check_code below, exactly as before.
        ctx.code_suggestions = SuggestionBox(
            ctx.code_entry, ctx.code_var,
            fetch_fn=lambda q: [(f"{p['code']} — {p['name_en']}", p) for p in pos.search_products_by_code(self.conn, q)],
            on_select=lambda product: self._addproduct_use_code(ctx, product["code"]),
        )

        styled_button(
            code_row, "Scan with Phone", lambda: self._addproduct_start_phone_scan(ctx),
            kind="secondary", width=130,
        ).pack(side="left", padx=(8, 0))

        styled_button(
            ctx.body, "Don't have the barcode? Pick from list",
            lambda: self._addproduct_pick_from_list(ctx), kind="secondary",
        ).pack(anchor="w", padx=16, pady=(4, 0))

        ctx.status_label = ctk.CTkLabel(
            ctx.body, text="Type, scan with a USB/Bluetooth scanner, tap \"Scan with Phone\", or pick "
                           "from the list above - a suggestion list appears as you go, but nothing "
                           "happens until you press Enter or click a suggestion.",
            text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11), wraplength=380, justify="left",
        )
        ctx.status_label.pack(anchor="w", padx=16, pady=(6, 6))

        # Supplier - shared by both paths below, since either one creates a
        # stock batch (an opening batch for a brand-new product, a restock
        # batch for one that already exists) that can record who it came
        # from - what the standalone "Receive Stock (GRN)" dialog used to
        # be a separate button for. Optional either way - "(none)" if
        # you'd rather skip it.
        ctx.suppliers_list = suppliers_module.list_suppliers(self.conn)
        ctx.supplier_names = ["(none)"] + [s["name"] for s in ctx.suppliers_list]
        ctk.CTkLabel(ctx.body, text="Supplier (optional):").pack(anchor="w", padx=16, pady=(0, 0))
        supplier_row = ctk.CTkFrame(ctx.body, fg_color="transparent")
        supplier_row.pack(fill="x", padx=16, pady=(0, 6))
        ctx.supplier_var = tk.StringVar(value=ctx.supplier_names[0])
        supplier_dropdown = SearchableDropdown(
            supplier_row, values=ctx.supplier_names, variable=ctx.supplier_var, width=290, label="Supplier")
        supplier_dropdown.pack(side="left")
        styled_button(
            supplier_row, "+ New", lambda: self._add_supplier_on_the_fly(
                ctx.dialog, ctx.suppliers_list, ctx.supplier_names, supplier_dropdown, ctx.supplier_var),
            kind="secondary", width=80,
        ).pack(side="left", padx=(8, 0))

        # Payment - shared by both paths below, same as Supplier just
        # above, and for the same reason: a whole delivery/session of
        # items usually comes in paid the SAME way (all cash, or one
        # cheque/credit arrangement covering the lot), whether some of
        # those items are restocks of things already in the catalog or
        # brand-new products being registered for the first time. Not
        # every delivery is paid cash on the spot: sometimes it's a
        # cheque (handed over now, but the money only actually leaves the
        # bank once it clears - worth a reminder of the date/amount),
        # sometimes the stock is taken on credit and only settled later,
        # e.g. once it's been sold. What the standalone "Receive Stock
        # (GRN)" dialog's own Payment section used to cover, and now also
        # applies to a brand-new product's opening stock, which used to
        # have no way to record any of this at all.
        ctk.CTkLabel(ctx.body, text="Payment:").pack(anchor="w", padx=16, pady=(6, 0))
        ctx.payment_var = tk.StringVar(value="Cash")
        ctx.cheque_fields = ctk.CTkFrame(ctx.body, fg_color="transparent")
        ctx.cheque_number_var = tk.StringVar()
        ctx.cheque_date_var = tk.StringVar()

        ctk.CTkOptionMenu(
            ctx.body, values=["Cash", "Cheque", "Not paid yet (credit)"],
            variable=ctx.payment_var, command=lambda *_a: self._addproduct_on_payment_changed(ctx),
        ).pack(fill="x", padx=16)
        ctk.CTkLabel(ctx.cheque_fields, text="Cheque number:").pack(anchor="w", pady=(6, 0))
        ctk.CTkEntry(ctx.cheque_fields, textvariable=ctx.cheque_number_var).pack(fill="x")
        ctk.CTkLabel(ctx.cheque_fields, text="Cheque date (YYYY-MM-DD):").pack(anchor="w", pady=(6, 0))
        ctk.CTkEntry(ctx.cheque_fields, textvariable=ctx.cheque_date_var).pack(fill="x")

        # --- Existing-product path: just ask how much stock came in. ---
        ctx.existing_frame = ctk.CTkFrame(ctx.body, fg_color="transparent")
        ctx.existing_info = ctk.CTkLabel(ctx.existing_frame, text="", text_color=theme.NAVY_DARK,
                                          font=ctk.CTkFont(size=13, weight="bold"), wraplength=380, justify="left")
        ctx.existing_info.pack(anchor="w", padx=16, pady=(4, 8))
        ctx.qty_received_var, _ = field(ctx.existing_frame, "Quantity received:", "10")
        ctx.existing_cost_var, _ = field(ctx.existing_frame, "Cost price (per unit, blank = use last cost):")
        ctx.existing_expiry_var, _ = field(ctx.existing_frame, "Expiry date (YYYY-MM-DD) - or scan the QR code:")
        # 3.2: when the pack shows no expiry, a manufacture date or a period
        # can be given instead (expiry.py decides the date and records how).
        ctx.existing_mfg_var, _ = field(ctx.existing_frame, "Manufacture date (YYYY-MM-DD, optional):")
        ctk.CTkLabel(ctx.existing_frame, text="No date on the pack? Keeps for about:").pack(anchor="w", padx=16, pady=(10, 0))
        ctx.existing_period_var = tk.StringVar(value="(no period)")
        ctk.CTkOptionMenu(ctx.existing_frame, values=["(no period)", *expiry_module.PERIODS],
                          variable=ctx.existing_period_var).pack(fill="x", padx=16)
        ctx.existing_lot_var = tk.StringVar()
        # 3.3: the price printed on these packs (MRP) - the till never charges more
        ctx.existing_marked_var, _ = field(ctx.existing_frame, "Price printed on the packs (MRP, optional):")
        ctx.raise_price_var = tk.BooleanVar(value=True)
        ctk.CTkCheckBox(ctx.existing_frame, variable=ctx.raise_price_var,
                        text="If this printed price is HIGHER than the shelf price, make it the new shelf price\n"
                             "(packs already in the shop keep selling at their old price)").pack(anchor="w", padx=16, pady=(6, 0))

        # --- New-product path: the full catalog-entry form. ---
        ctx.new_frame = ctk.CTkFrame(ctx.body, fg_color="transparent")
        ctx.name_en_var, _ = field(ctx.new_frame, "Product name (English):")
        ctx.name_si_var, _ = field(ctx.new_frame, "Product name (Sinhala, optional):")
        ctx.category_var, _ = field(ctx.new_frame, "Category:")
        ctx.unit_var, _ = field(ctx.new_frame, "Unit (e.g. pcs, kg, g, L):", "pcs")
        ctx.cost_var, _ = field(ctx.new_frame, "Cost price (what you pay):")
        ctx.cash_var, _ = field(ctx.new_frame, "Cash selling price:")
        ctx.credit_var, _ = field(ctx.new_frame, "Credit selling price (blank = same as cash):")
        ctx.wholesale_var, _ = field(ctx.new_frame, "Wholesale price (blank = same as cost):")
        ctx.pack_size_var, _ = field(ctx.new_frame, "Pack size (units per pack):", "1")
        ctx.reorder_var, _ = field(ctx.new_frame, "Reorder level (low-stock alert threshold):", "10")
        ctx.initial_qty_var, _ = field(ctx.new_frame, "Opening stock quantity (optional):", "0")
        ctx.expiry_var, _ = field(ctx.new_frame, "Expiry date (YYYY-MM-DD, optional - needed for perishables):")
        ctx.mfg_var, _ = field(ctx.new_frame, "Manufacture date (YYYY-MM-DD, optional):")
        ctx.shelf_life_var, _ = field(ctx.new_frame, "Shelf life in days (optional - e.g. 7 for milk, 365 for rice):")
        ctk.CTkLabel(ctx.new_frame, text="No date on the pack? Keeps for about:").pack(anchor="w", padx=16, pady=(10, 0))
        ctx.period_var = tk.StringVar(value="(no period)")
        ctk.CTkOptionMenu(ctx.new_frame, values=["(no period)", *expiry_module.PERIODS],
                          variable=ctx.period_var).pack(fill="x", padx=16)
        ctx.lot_var = tk.StringVar()
        ctx.marked_var, _ = field(ctx.new_frame, "Price printed on the packs (MRP, optional):")
        flags_row = ctk.CTkFrame(ctx.new_frame, fg_color="transparent")
        flags_row.pack(fill="x", padx=16, pady=(14, 0))
        ctx.perishable_var = tk.BooleanVar(value=False)
        ctx.staple_var = tk.BooleanVar(value=False)
        ctx.child_var = tk.BooleanVar(value=False)
        ctk.CTkCheckBox(flags_row, text="Perishable", variable=ctx.perishable_var).pack(side="left")
        ctk.CTkCheckBox(flags_row, text="Staple item", variable=ctx.staple_var).pack(side="left", padx=12)
        ctk.CTkCheckBox(flags_row, text="Child-target item", variable=ctx.child_var).pack(side="left")

        button_row = ctk.CTkFrame(ctx.dialog, fg_color="transparent")
        button_row.pack(pady=16)
        ctx.save_btn = styled_button(button_row, "Save", lambda: None, kind="primary", width=160)
        ctx.save_btn.pack(side="left")
        styled_button(
            button_row, "Clear", lambda: self._addproduct_reset_form(
                ctx, keep_supplier=False,
                message="Cleared. Type, scan with a USB/Bluetooth scanner, tap \"Scan with Phone\", or "
                        "pick from the list above - a suggestion list appears as you go, but nothing "
                        "happens until you press Enter or click a suggestion.",
            ), kind="secondary", width=90,
        ).pack(side="left", padx=(8, 0))
        styled_button(button_row, "Done", lambda: self._addproduct_close_dialog(ctx), kind="secondary", width=100).pack(
            side="left", padx=(8, 0))

        ctx.state = {"mode": None, "product": None}

        for _required_var in (ctx.name_en_var, ctx.category_var, ctx.cash_var):
            _required_var.trace_add("write", lambda *_a: self._addproduct_update_save_button_state(ctx))

        # Deliberately ONLY <Return> - typing/scanning into this box (with
        # the live suggestion dropdown previewing matches as it goes) never
        # proceeds to the existing/new-product view on its own; nothing
        # happens until you explicitly commit, either by pressing Enter
        # after a typed/scanned code or by clicking a suggestion (that
        # calls check_code itself, via _addproduct_use_code, since picking
        # one off the list is just as deliberate a choice as pressing
        # Enter). This used to also run on <FocusOut> (clicking/tabbing
        # away from the box), which meant just glancing at another field
        # mid-typing - or the suggestion popup itself briefly taking focus
        # - could flip the whole dialog over to "new product" for a
        # still-incomplete code. Removed for exactly that reason - nothing
        # here reacts until you say it's ready.
        ctx.code_entry.bind("<Return>", lambda event: self._addproduct_check_code(ctx))
        ctx.save_btn.configure(state="disabled")
        ctx.dialog.after(150, ctx.code_entry.focus_set)
        ctx.dialog.after(150, lambda: self._addproduct_refresh_scroll_region(ctx))

    def _addproduct_close_dialog(self, ctx) -> None:
        if ctx.phone_scan_restore["fn"] is not None:
            ctx.phone_scan_restore["fn"]()
        ctx.dialog.destroy()

    def _addproduct_update_session_label(self, ctx) -> None:
        if ctx.session_count["n"] == 0:
            ctx.session_label.configure(text="")
        elif ctx.session_count["n"] == 1:
            ctx.session_label.configure(text="1 item added so far - keep scanning/typing to add more.")
        else:
            ctx.session_label.configure(
                text=f"{ctx.session_count['n']} items added so far - keep scanning/typing to add more."
            )

    def _addproduct_use_code(self, ctx, code: str) -> None:
        """Common landing point for every way this dialog can learn a
        product's code other than typing the whole thing by hand -
        a phone scan, a live suggestion picked while typing/scanning,
        or "Pick from list". Just sets the code and re-checks it, same
        as pressing Enter after typing would - except guarded the same
        way a scan already was: a code for a NEW (not-yet-in-the-
        catalog) product shows a full details form the cashier is
        meant to fill in and Save, and swapping code_var out from
        under that mid-fill would hide new_frame and make the
        in-progress item look like it just vanished - no error, no
        chance to fix a mistake. An "existing product" match has
        nothing typed to lose (just a quantity that resets on save
        anyway) so those keep going straight through."""
        if ctx.state["mode"] == "new":
            ctx.status_label.configure(
                text="Still filling in the previous (new) item - click Save or Clear before "
                     "using another code.",
                text_color=theme.DANGER_RED,
            )
            return
        # This is an external, non-typing change to code_var (the user
        # already finished choosing, they didn't just type this) -
        # without suppressing it, setting it back to the real code
        # would look exactly like a fresh keystroke to the suggestion
        # box below and pop it open again a moment later, showing the
        # same single match right after it was already picked. See
        # SuggestionBox.suppress_next_change's own docstring.
        ctx.code_suggestions.suppress_next_change()
        ctx.code_var.set(code)
        self._addproduct_check_code(ctx)

    def _addproduct_start_phone_scan(self, ctx) -> None:
        def on_scanned(scanned):
            self._addproduct_use_code(ctx, scanned)

        # continuous=True: this keeps the phone linked and this
        # dialog's own barcode field being filled in for every scan
        # that follows, not just the first - that's what lets one
        # phone-scanner session add a whole delivery's worth of items
        # in a row (each one checked, filled in, and saved via the
        # normal Save button, same as typing the code by hand would)
        # instead of needing "Scan with Phone" tapped again per item.
        #
        # THIS dialog holds a modal grab (see ctx.dialog.grab_set() in
        # open_add_product_dialog), and Tk's grab is application-wide,
        # not per-window - so with it still held, the little phone-link
        # popup we're about to open would be completely unclickable
        # behind it. Release it here so BOTH windows are usable while
        # the phone is linked (click the popup to see the QR again,
        # click back here to fill in a quantity/details and hit Save) -
        # exactly what "one link, add every item" needs. on_closed grabs
        # it back the moment the popup goes away (its own Done button,
        # its X, or this dialog's own _addproduct_close_dialog calling
        # phone_scan_restore["fn"] first) so this dialog goes back to
        # blocking the rest of the app once the phone step is done, same
        # as before.
        ctx.dialog.grab_release()

        def _regrab():
            if ctx.dialog.winfo_exists():
                try:
                    ctx.dialog.grab_set()
                except Exception:
                    pass

        ctx.phone_scan_restore["fn"] = self._open_phone_capture_dialog(
            on_scanned, continuous=True,
            title="Scan Items to Add",
            instruction="Scan each item's barcode, one after another",
            on_closed=_regrab,
        )

    def _addproduct_pick_from_list(self, ctx) -> None:
        """For restocking without a barcode in hand at all - e.g.
        working off a supplier's paper invoice by product name rather
        than scanning each item. Picking one here just fills in its
        code and runs it through check_code(), landing on exactly the
        same existing-product path as if that code had been scanned -
        this is what the standalone "Receive Stock (GRN)" dialog used
        to be the only way to do."""
        if ctx.state["mode"] == "new":
            ctx.status_label.configure(
                text="Still filling in the previous (new) item - click Save or Clear before "
                     "picking another one.",
                text_color=theme.DANGER_RED,
            )
            return
        catalog = self.conn.execute(
            "SELECT id, code, name_en FROM products WHERE active=1 ORDER BY name_en"
        ).fetchall()
        if not catalog:
            messagebox.showinfo("No products yet", "The catalog is empty - nothing to pick from yet.")
            return
        labels = [f"{p['code']} - {p['name_en']}" for p in catalog]

        popup = ctk.CTkToplevel(ctx.dialog)
        popup.title("Pick a Product")
        fit_dialog(popup, 380, 220)
        popup.configure(fg_color=theme.BG_LIGHT)
        popup.grab_set()

        ctk.CTkLabel(popup, text="Product:").pack(anchor="w", padx=16, pady=(16, 0))
        pick_var = tk.StringVar(value=labels[0])
        SearchableDropdown(popup, values=labels, variable=pick_var, width=340, label="Product").pack(padx=16)

        def choose():
            idx = labels.index(pick_var.get())
            chosen_code = catalog[idx]["code"]
            popup.destroy()
            self._addproduct_use_code(ctx, chosen_code)

        popup.bind("<Return>", lambda e: choose())
        styled_button(popup, "Use This Product", choose, kind="primary", width=160).pack(pady=18)

    def _addproduct_resolve_supplier_id(self, ctx) -> int | None:
        if ctx.supplier_var.get() == "(none)":
            return None
        match = next((s for s in ctx.suppliers_list if s["name"] == ctx.supplier_var.get()), None)
        return match["id"] if match else None

    def _addproduct_on_payment_changed(self, ctx) -> None:
        if ctx.payment_var.get() == "Cheque":
            ctx.cheque_fields.pack(fill="x", padx=16, pady=(4, 6))
        else:
            ctx.cheque_fields.pack_forget()
        # Same stale-scroll-canvas glitch check_code() guards against
        # below (see _addproduct_refresh_scroll_region) - showing/hiding
        # the cheque fields changes ctx.body's content height too.
        self._addproduct_refresh_scroll_region(ctx)

    def _addproduct_new_ready(self, ctx) -> bool:
        """Whether the new-product form currently has everything
        pos.add_product actually requires - a name, a category, and a
        cash price above zero. Backs the "Save New Product" button's
        enabled state below, so a blank/incomplete form can't be
        clicked at all - it used to be clickable the whole time, only
        failing afterwards with an error message from pos.add_product
        once Save was actually pressed."""
        if not ctx.name_en_var.get().strip():
            return False
        if not ctx.category_var.get().strip():
            return False
        try:
            return float(ctx.cash_var.get() or 0) > 0
        except ValueError:
            return False

    def _addproduct_update_save_button_state(self, ctx) -> None:
        """Re-checked live as the required new-product fields are
        typed into, so Save unlocks the moment the form is actually
        complete rather than needing another action to notice."""
        if ctx.state["mode"] == "new":
            ctx.save_btn.configure(state="normal" if self._addproduct_new_ready(ctx) else "disabled")

    def _addproduct_reset_form(self, ctx, keep_supplier: bool = True, message: str | None = None) -> None:
        """Blank every field back to its default, ready for the next
        item, without closing the dialog. keep_supplier=True (used
        right after a successful save) leaves the Supplier dropdown -
        and now Payment (method, cheque number/date) too - exactly as
        they were: bulk-adding is usually one delivery, one supplier,
        paid one way, whether that next item is a restock of
        something already in the catalog or a brand-new product, so
        the user shouldn't have to re-pick "Cash" (or re-enter the
        same cheque details) for every single line of the same
        delivery. The explicit Clear button passes keep_supplier=False
        for a genuine start-over instead, which does reset both.
        `message`, when given, replaces the status line (used by
        Clear); left out, the status line is untouched (used right
        after a save, so the green "added!" confirmation isn't
        immediately overwritten by this same reset)."""
        if not keep_supplier:
            ctx.supplier_var.set(ctx.supplier_names[0])
            ctx.payment_var.set("Cash")
            ctx.cheque_number_var.set("")
            ctx.cheque_date_var.set("")
            ctx.cheque_fields.pack_forget()
        ctx.code_var.set("")
        ctx.qty_received_var.set("10")
        ctx.existing_cost_var.set("")
        ctx.existing_expiry_var.set("")
        ctx.existing_mfg_var.set("")
        ctx.existing_period_var.set("(no period)")
        ctx.existing_lot_var.set("")
        ctx.existing_marked_var.set("")
        ctx.marked_var.set("")
        ctx.mfg_var.set("")
        ctx.shelf_life_var.set("")
        ctx.period_var.set("(no period)")
        ctx.lot_var.set("")
        ctx.state.pop("gs1", None)
        ctx.name_en_var.set("")
        ctx.name_si_var.set("")
        ctx.category_var.set("")
        ctx.unit_var.set("pcs")
        ctx.cost_var.set("")
        ctx.cash_var.set("")
        ctx.credit_var.set("")
        ctx.wholesale_var.set("")
        ctx.pack_size_var.set("1")
        ctx.reorder_var.set("10")
        ctx.initial_qty_var.set("0")
        ctx.expiry_var.set("")
        ctx.perishable_var.set(False)
        ctx.staple_var.set(False)
        ctx.child_var.set(False)
        if message is not None:
            ctx.status_label.configure(text=message, text_color=theme.TEXT_MUTED)
        self._addproduct_check_code(ctx, keep_status=True)
        ctx.code_entry.focus_set()

    def _addproduct_save_existing(self, ctx) -> None:
        code = ctx.code_var.get().strip()
        product = pos.get_product_by_code(self.conn, code)
        if product is None:
            ctx.status_label.configure(
                text="That barcode no longer matches a product - re-check it.",
                text_color=theme.DANGER_RED,
            )
            self._addproduct_check_code(ctx)
            return
        payment_choice = ctx.payment_var.get()
        method = {"Cash": "cash", "Cheque": "cheque", "Not paid yet (credit)": "credit"}[payment_choice]
        supplier_id = self._addproduct_resolve_supplier_id(ctx)
        if method != "cash" and supplier_id is None:
            ctx.status_label.configure(
                text="A cheque or credit purchase needs a supplier selected above - who is it owed to?",
                text_color=theme.DANGER_RED,
            )
            return
        try:
            marked = float(ctx.existing_marked_var.get()) if ctx.existing_marked_var.get().strip() else None
            new_batch = pos.receive_stock(
                self.conn, product_id=product["id"],
                qty=float(ctx.qty_received_var.get() or 0),
                cost_price=float(ctx.existing_cost_var.get()) if ctx.existing_cost_var.get().strip() else None,
                expiry_date=ctx.existing_expiry_var.get().strip() or None,
                supplier_id=supplier_id, payment_method=method,
                cheque_number=ctx.cheque_number_var.get(), cheque_date=ctx.cheque_date_var.get().strip() or None,
                mfg_date=ctx.existing_mfg_var.get().strip() or None,
                expiry_period_days=expiry_module.PERIODS.get(ctx.existing_period_var.get()),
                lot_no=ctx.existing_lot_var.get().strip() or None,
                expiry_source=self._addproduct_expiry_source(ctx, ctx.existing_expiry_var.get()),
                marked_price=marked,
            )
            price_note = ""
            if marked is not None and marked > float(product["cash_price"]) + 0.005 and ctx.raise_price_var.get():
                kept = pos.raise_price_with_new_stock(self.conn, product["id"], marked, new_batch)
                price_note = (f" Shelf price is now LKR {marked:,.2f}"
                              + (f"; the {kept:g} older pack(s) keep LKR {float(product['cash_price']):,.2f}." if kept else "."))
            rotation = shelf_module.rotation_note(self.conn, product["id"], new_batch) or ""
        except ValueError as e:
            # A plain in-dialog message rather than messagebox.showerror
            # here - on this specific dialog, a popped-up messagebox was
            # reported to leave the "Add / Scan Item" window looking
            # like it had closed/gone back to the main page once the
            # messagebox was dismissed (very likely a Windows focus/
            # z-order quirk between a native modal dialog and this
            # CTkToplevel, not an actual close - but confusing either
            # way). Everything already typed stays exactly as it was;
            # only the status line changes color/text to show the error.
            ctx.status_label.configure(text=str(e), text_color=theme.DANGER_RED)
            return
        except Exception as e:  # noqa: BLE001 - anything unexpected still leaves everything you typed in place
            ctx.status_label.configure(
                text=f"Something went wrong and this wasn't saved: {e} - nothing you entered "
                     "was lost, fix the problem (or click Clear to start over) and try again.",
                text_color=theme.DANGER_RED,
            )
            return
        self.refresh()
        ctx.session_count["n"] += 1
        self._addproduct_update_session_label(ctx)
        ctx.status_label.configure(
            text=f"Added {ctx.qty_received_var.get()} {product['unit']} to '{product['name_en']}'.{price_note} "
                 + (f"\n{rotation}\n" if rotation else "")
                 + "Ready for the next item - scan/type its code, or click Done to finish.",
            text_color=theme.ACCENT_AMBER_HOVER if rotation else theme.SUCCESS_GREEN,
        )
        self._addproduct_reset_form(ctx)

    def _addproduct_save_new(self, ctx) -> None:
        new_name = ctx.name_en_var.get().strip()
        payment_choice = ctx.payment_var.get()
        method = {"Cash": "cash", "Cheque": "cheque", "Not paid yet (credit)": "credit"}[payment_choice]
        supplier_id = self._addproduct_resolve_supplier_id(ctx)
        initial_qty = float(ctx.initial_qty_var.get() or 0)
        if method != "cash" and initial_qty > 0 and supplier_id is None:
            ctx.status_label.configure(
                text="A cheque or credit purchase needs a supplier selected above - who is it owed to?",
                text_color=theme.DANGER_RED,
            )
            return
        try:
            pos.add_product(
                self.conn,
                code=ctx.code_var.get(),
                name_en=ctx.name_en_var.get(),
                name_si=ctx.name_si_var.get(),
                category=ctx.category_var.get(),
                unit=ctx.unit_var.get() or "pcs",
                cost_price=float(ctx.cost_var.get() or 0),
                cash_price=float(ctx.cash_var.get() or 0),
                credit_price=float(ctx.credit_var.get()) if ctx.credit_var.get().strip() else None,
                wholesale_price=float(ctx.wholesale_var.get()) if ctx.wholesale_var.get().strip() else None,
                pack_size=int(ctx.pack_size_var.get() or 1),
                reorder_level=int(ctx.reorder_var.get() or 0),
                is_perishable=ctx.perishable_var.get(),
                is_staple=ctx.staple_var.get(),
                child_target=ctx.child_var.get(),
                initial_qty=initial_qty,
                expiry_date=ctx.expiry_var.get().strip() or None,
                supplier_id=supplier_id, payment_method=method,
                cheque_number=ctx.cheque_number_var.get(), cheque_date=ctx.cheque_date_var.get().strip() or None,
                shelf_life_days=int(ctx.shelf_life_var.get()) if ctx.shelf_life_var.get().strip() else None,
                mfg_date=ctx.mfg_var.get().strip() or None,
                expiry_period_days=expiry_module.PERIODS.get(ctx.period_var.get()),
                lot_no=ctx.lot_var.get().strip() or None,
                expiry_source=self._addproduct_expiry_source(ctx, ctx.expiry_var.get()),
                marked_price=float(ctx.marked_var.get()) if ctx.marked_var.get().strip() else None,
            )
        except ValueError as e:
            # See the matching comment in _addproduct_save_existing() above -
            # a native messagebox popup on THIS dialog was reported to
            # leave the window looking like it had closed/gone back to
            # the main page after being dismissed, so this stays an
            # in-dialog message instead; nothing typed is lost either way.
            ctx.status_label.configure(text=str(e), text_color=theme.DANGER_RED)
            return
        except Exception as e:  # noqa: BLE001 - anything unexpected still leaves everything you typed in place
            ctx.status_label.configure(
                text=f"Something went wrong and this wasn't saved: {e} - nothing you entered "
                     "was lost, fix the problem (or click Clear to start over) and try again.",
                text_color=theme.DANGER_RED,
            )
            return
        self.refresh()
        ctx.session_count["n"] += 1
        self._addproduct_update_session_label(ctx)
        ctx.status_label.configure(
            text=f"'{new_name}' was added to the catalog. "
                 f"Ready for the next item - scan/type its code, or click Done to finish.",
            text_color=theme.SUCCESS_GREEN,
        )
        self._addproduct_reset_form(ctx)

    def _addproduct_refresh_scroll_region(self, ctx) -> None:
        """ctx.body (the whole form above the buttons) is a
        CTkScrollableFrame, and on Windows in particular its inner
        canvas can fail to notice that the content changed height the
        instant a child frame (existing_frame/new_frame/cheque_fields)
        gets pack_forget()'d or pack()'d back mid-dialog - the widgets
        are all really there and correctly configured (the Save
        button's own text/state proves the code above ran fine), but
        the canvas's scroll region goes stale and the visible area can
        render as a totally blank page until something else forces a
        redraw (resizing the window, scrolling, etc). That's the
        reported "Add / Scan Item goes blank" - a rendering glitch in
        the scroll container, not a crash and not lost data. Forcing
        an idle-task flush plus a fresh scrollregion recompute after
        every visibility change fixes that. Best-effort and silent:
        _parent_canvas is a private CustomTkinter attribute that has
        been stable across the 5.x line but isn't guaranteed forever,
        so if a future version renames it this just quietly does
        nothing rather than breaking the dialog over a cosmetic fix."""
        try:
            ctx.dialog.update_idletasks()
            canvas = ctx.body._parent_canvas
            canvas.configure(scrollregion=canvas.bbox("all"))
        except Exception:  # noqa: BLE001
            pass

    def _addproduct_read_gs1(self, ctx, code: str) -> str:
        """3.2: a scanned GS1 QR / DataMatrix code carries the item's GTIN and
        often its expiry, manufacture date and lot. Fill those in and put the
        plain product code back in the code box. Returns the code to look up."""
        info = expiry_module.parse_gs1(code)
        if info is None:
            return code
        plain = info["gtin"]
        for cand in expiry_module.gtin_candidates(info["gtin"]):
            if pos.get_product_by_code(self.conn, cand) is not None:
                plain = cand
                break
        else:
            plain = expiry_module.gtin_candidates(info["gtin"])[1] if len(expiry_module.gtin_candidates(info["gtin"])) > 1 else plain
        ctx.state["gs1"] = info
        for var_name, key in (("existing_expiry_var", "expiry"), ("expiry_var", "expiry"),
                              ("existing_mfg_var", "production"), ("mfg_var", "production"),
                              ("existing_lot_var", "lot"), ("lot_var", "lot")):
            if info.get(key):
                getattr(ctx, var_name).set(info[key])
        ctx.code_var.set(plain)
        return plain

    @staticmethod
    def _addproduct_expiry_source(ctx, typed_expiry: str) -> str | None:
        info = ctx.state.get("gs1")
        if info and info.get("expiry") and info["expiry"] == (typed_expiry or "").strip():
            return "qr"
        return None

    def _addproduct_check_code(self, ctx, keep_status: bool = False) -> None:
        """keep_status=True is used right after a successful save (via
        _addproduct_reset_form): the code field is now blank again, but we
        don't want to stomp on the green "added!" confirmation
        ctx.status_label just showed - it should stay up until the user
        starts on the next item."""
        try:
            # The live suggestion list (code_suggestions) never closes
            # itself on <Return> by design - only on a click/Escape/
            # focus-out, or picking one - so a code committed by
            # pressing Enter (typed or scanned) would otherwise leave
            # that popup sitting there looking like it's still
            # offering choices after this already acted on one.
            # Always close it the moment this dialog is about to act
            # on whatever's in the box.
            ctx.code_suggestions.close()
            code = ctx.code_var.get().strip()
            code = self._addproduct_read_gs1(ctx, code)
            if not code:
                ctx.existing_frame.pack_forget()
                ctx.new_frame.pack_forget()
                ctx.save_btn.configure(state="disabled")
                if not keep_status:
                    ctx.status_label.configure(
                        text="Type, scan with a USB/Bluetooth scanner, tap \"Scan with Phone\", "
                             "or pick from the list above - a suggestion list appears as you go, "
                             "but nothing happens until you press Enter or click a suggestion.",
                        text_color=theme.TEXT_MUTED,
                    )
                ctx.state["mode"] = None
                ctx.state["product"] = None
                return
            # Everything below this point does real work (a DB lookup,
            # then hiding one frame and showing another) with no
            # safety net of its own - unlike every button click in
            # this dialog (Save, Add Stock, etc), which is wrapped in
            # its own try/except and reports a problem via
            # status_label. Before this try/except existed, an
            # unexpected error partway through (e.g. right after
            # new_frame.pack_forget() but before existing_frame.pack()
            # ran) left BOTH frames hidden - the whole dialog looking
            # like it had simply gone blank, with no error shown
            # anywhere to explain why. Wrapping the whole thing means
            # that instead always ends in a real error message, never
            # silent blankness.
            try:
                product = pos.get_product_by_code(self.conn, code)
            except Exception as e:  # noqa: BLE001
                ctx.existing_frame.pack_forget()
                ctx.new_frame.pack_forget()
                ctx.save_btn.configure(state="disabled")
                ctx.status_label.configure(
                    text=f"Couldn't look up that code: {e} - try again, or click Clear to start over.",
                    text_color=theme.DANGER_RED,
                )
                ctx.state["mode"] = None
                ctx.state["product"] = None
                return
            try:
                self._addproduct_apply_code_lookup_result(ctx, code, product)
            except Exception as e:  # noqa: BLE001
                ctx.existing_frame.pack_forget()
                ctx.new_frame.pack_forget()
                ctx.save_btn.configure(state="disabled")
                ctx.status_label.configure(
                    text=f"Something went wrong showing that item: {e} - try again, or click Clear "
                         "to start over. Nothing was saved.",
                    text_color=theme.DANGER_RED,
                )
                ctx.state["mode"] = None
                ctx.state["product"] = None
        finally:
            # Runs on every path through the above (blank code, a
            # found product, a new one, or either error branch) so a
            # stale-canvas blank page can never survive to be the last
            # thing check_code leaves on screen.
            self._addproduct_refresh_scroll_region(ctx)

    def _addproduct_apply_code_lookup_result(self, ctx, code: str, product) -> None:
        if product is not None:
            ctx.save_btn.configure(state="normal")
            ctx.state["mode"] = "existing"
            ctx.new_frame.pack_forget()
            # A NEW product deserves fresh per-item fields, not
            # whatever was typed for the LAST existing product checked
            # here - otherwise a quantity/cost/expiry typed for one
            # item could silently carry over and get applied to a
            # completely different one if the phone scans the next
            # item before this one's Save is clicked (continuous
            # scanning means that next scan can arrive at any moment,
            # not just after the cashier is done with this one).
            # Guarded on the product actually changing so check_code
            # re-firing for the SAME still-unsaved code (e.g. a
            # redundant FocusOut) doesn't wipe out mid-typed values.
            # Payment is deliberately NOT reset here (see
            # _addproduct_reset_form) - it's a whole-delivery choice,
            # not a per-item one, so switching to a different
            # not-yet-saved item mid-session should keep whatever was
            # already picked.
            if ctx.state["product"] != product["id"]:
                ctx.qty_received_var.set("10")
                ctx.existing_cost_var.set("")
                ctx.existing_expiry_var.set("")
            ctx.state["product"] = product["id"]
            on_hand = pos.get_stock_on_hand(self.conn, product["id"])
            ctx.existing_info.configure(
                text=f"Already in the catalog: {product['name_en']} ({product['category']}) - "
                     f"{on_hand:.0f} {product['unit']} in stock now. Just enter how many more came in."
            )
            ctx.existing_frame.pack(fill="x")
            ctx.status_label.configure(text=f"Found an existing product for code '{code}'.", text_color=theme.TEXT_MUTED)
            ctx.save_btn.configure(text="Add Stock", command=lambda: self._addproduct_save_existing(ctx))
        else:
            ctx.state["mode"] = "new"
            ctx.state["product"] = None
            ctx.existing_frame.pack_forget()
            ctx.new_frame.pack(fill="x")
            ctx.status_label.configure(text=f"Code '{code}' isn't in the catalog yet - fill in the new "
                                             f"product's details below. Save New Product unlocks once "
                                             f"the name, category, and cash price are filled in.",
                                        text_color=theme.TEXT_MUTED)
            ctx.save_btn.configure(text="Save New Product", command=lambda: self._addproduct_save_new(ctx))
            self._addproduct_update_save_button_state(ctx)

    # _open_phone_capture_dialog moved to BaseScreen - POSScreen's search box
    # uses it too now, not just this dialog's barcode field.

    def open_stock_take_dialog(self):
        """Physical stock count, one category at a time - see stock_take.py.
        Admin/Owner only, same bar as every other stock-affecting action on
        this screen."""
        if not self._is_admin():
            messagebox.showwarning("Admin/Owner only", "Log in as Admin or Owner to run a stock take.")
            return

        categories = pos.list_categories(self.conn)
        if not categories:
            messagebox.showinfo("No products", "There are no active products to count yet.")
            return

        dialog = ctk.CTkToplevel(self)
        dialog.title("Stock Take")
        fit_dialog(dialog, 640, 640)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        top = ctk.CTkFrame(dialog, fg_color="transparent")
        top.pack(fill="x", padx=16, pady=(16, 8))
        ctk.CTkLabel(top, text="Category:", text_color=theme.TEXT_DARK).pack(side="left")
        category_var = tk.StringVar(value=categories[0])

        ctk.CTkLabel(
            dialog,
            text="Counted quantity is pre-filled with what the system currently expects - overtype "
                 "any row that's actually different on the shelf. A row you leave unchanged is "
                 "recorded as matching the system exactly, so count every row you can see.",
            text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11), wraplength=600, justify="left",
        ).pack(anchor="w", padx=16, pady=(0, 8))

        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=16, pady=(0, 8))

        state = {"rows": []}  # [(product_id, system_qty, unit_cost, counted_var), ...]

        def load_category():
            for w in body.winfo_children():
                w.destroy()
            state["rows"] = []
            products = stock_take_module.products_for_count(self.conn, category_var.get())
            header = ctk.CTkFrame(body, fg_color="transparent")
            header.pack(fill="x", pady=(0, 4))
            ctk.CTkLabel(header, text="Product", width=260, anchor="w",
                         font=ctk.CTkFont(weight="bold")).pack(side="left")
            ctk.CTkLabel(header, text="System Qty", width=90, anchor="w",
                         font=ctk.CTkFont(weight="bold")).pack(side="left")
            ctk.CTkLabel(header, text="Counted Qty", width=90, anchor="w",
                         font=ctk.CTkFont(weight="bold")).pack(side="left")
            for p in products:
                row = ctk.CTkFrame(body, fg_color="transparent")
                row.pack(fill="x", pady=2)
                ctk.CTkLabel(row, text=p["name_en"], width=260, anchor="w").pack(side="left")
                ctk.CTkLabel(row, text=f"{p['system_qty']:g}", width=90, anchor="w").pack(side="left")
                counted_var = tk.StringVar(value=f"{p['system_qty']:g}")
                ctk.CTkEntry(row, textvariable=counted_var, width=80).pack(side="left")
                state["rows"].append((p["product_id"], p["system_qty"], p["cost_price"], counted_var))
            if not products:
                ctk.CTkLabel(body, text="No active products in this category.",
                             text_color=theme.TEXT_MUTED).pack(pady=10)

        ctk.CTkOptionMenu(
            top, values=categories, variable=category_var, command=lambda _c: load_category(),
        ).pack(side="left", padx=8)
        load_category()

        apply_var = tk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            dialog, text="Apply these counts to stock now (otherwise just record the variance report)",
            variable=apply_var,
        ).pack(anchor="w", padx=16, pady=(0, 4))

        def save_and_finish():
            counts = []
            for product_id, system_qty, unit_cost, counted_var in state["rows"]:
                try:
                    counted = float(counted_var.get().strip())
                except ValueError:
                    messagebox.showerror("Invalid number", "Every counted quantity must be a number.")
                    return
                if counted < 0:
                    messagebox.showerror("Invalid number", "Counted quantity can't be negative.")
                    return
                counts.append((product_id, system_qty, counted, unit_cost))
            if not counts:
                messagebox.showwarning("Nothing to count", "No products in this category.")
                return

            staff_row = self.conn.execute(
                "SELECT name FROM staff WHERE id=?", (self.app.current_staff_id,)
            ).fetchone()
            stock_take_id = stock_take_module.start_session(
                self.conn, self.app.current_staff_id, category_var.get(),
            )
            stock_take_module.save_counts(self.conn, stock_take_id, counts)
            summary = stock_take_module.finish_session(
                self.conn, stock_take_id, apply_adjustments=apply_var.get(),
                actor_staff_id=self.app.current_staff_id,
                actor_name=staff_row["name"] if staff_row else "Someone",
            )
            messagebox.showinfo(
                "Stock take saved",
                f"{summary['lines_counted']} item(s) counted, {summary['lines_with_variance']} with a "
                f"variance.\nNet variance LKR {summary['total_variance_value']:,.2f} "
                f"(shortfall LKR {summary['shortfall_value']:,.2f}).\n\n"
                + ("Stock has been adjusted to match the count." if apply_var.get()
                   else "Stock was NOT changed - this was recorded as a report only.")
                + "\n\nSee Reports > Stock Take History for the full record."
            )
            dialog.destroy()
            self.refresh()

        styled_button(dialog, "Save Stock Take", save_and_finish, kind="success").pack(pady=14)


def open_write_off_dialog(screen, product_id: int) -> None:
    """Write off (expired/damaged/...) or correct the stock of one product."""
    conn = screen.conn
    product = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
    if product is None:
        return
    dialog = ctk.CTkToplevel(screen)
    dialog.title(f"Write Off / Correct Stock - {product['name_en']}")
    fit_dialog(dialog, 440, 470)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    on_hand = pos.get_stock_on_hand(conn, product_id)
    ctk.CTkLabel(dialog, text=f"{product['name_en']}  -  on hand now: {on_hand:g} {product['unit']}",
                 text_color=theme.TEXT_DARK, font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w", padx=16, pady=(16, 8))
    kinds = ["Write off (loss)", "Correct count: ADD stock", "Correct count: REMOVE stock"]
    kind_var = tk.StringVar(value=kinds[0])
    ctk.CTkOptionMenu(dialog, values=kinds, variable=kind_var, width=380).pack(padx=16)
    ctk.CTkLabel(dialog, text="Quantity:").pack(anchor="w", padx=16, pady=(12, 0))
    qty_var = tk.StringVar()
    ctk.CTkEntry(dialog, textvariable=qty_var, width=380).pack(padx=16)
    ctk.CTkLabel(dialog, text="Write-off reason:").pack(anchor="w", padx=16, pady=(12, 0))
    reason_var = tk.StringVar(value="expired")
    ctk.CTkOptionMenu(dialog, values=list(inventory_module.WRITE_OFF_REASONS), variable=reason_var,
                      width=380).pack(padx=16)
    ctk.CTkLabel(dialog, text="Note (required for a correction):").pack(anchor="w", padx=16, pady=(12, 0))
    note_var = tk.StringVar()
    ctk.CTkEntry(dialog, textvariable=note_var, width=380).pack(padx=16)

    def save():
        staff_id = screen.app.current_staff_id
        permission = "stock.write_off" if kind_var.get() == kinds[0] else "stock.adjust"
        if not permissions_module.can(conn, staff_id, permission):
            if permission not in permissions_module.APPROVABLE or not ask_manager_approval(
                    dialog, conn, permission, for_staff_id=staff_id, details=product["name_en"]):
                messagebox.showwarning("Not allowed", "This needs an Admin or the Owner.", parent=dialog)
                return
        try:
            qty = float(qty_var.get())
            if kind_var.get() == kinds[0]:
                lost = inventory_module.write_off(conn, product_id, qty, reason_var.get(), note=note_var.get(),
                                                  staff_id=staff_id)
                msg = f"Written off {qty:g}. Value lost at cost: LKR {lost:,.2f}"
            else:
                change = qty if kind_var.get() == kinds[1] else -qty
                try:  # 3.0: corrections worth more than the shop's limit wait for approval
                    catalog_ext.request_adjustment(conn, product_id, change, reason=note_var.get(), staff_id=staff_id)
                    msg = f"Stock corrected by {change:+g}."
                except catalog_ext.AdjustmentPending as pending:
                    msg = str(pending)
        except ValueError as e:
            messagebox.showerror("Can't save", str(e), parent=dialog)
            return
        messagebox.showinfo("Saved", msg, parent=dialog)
        dialog.destroy()
        screen.refresh()

    styled_button(dialog, "Save", save, kind="danger").pack(pady=16)


def open_barcodes_dialog(screen, product_id: int) -> None:
    conn = screen.conn
    product = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
    if product is None:
        return
    dialog = ctk.CTkToplevel(screen)
    dialog.title(f"Barcodes - {product['name_en']}")
    fit_dialog(dialog, 420, 420)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    ctk.CTkLabel(dialog, text=f"Main code: {product['code']}", text_color=theme.TEXT_DARK).pack(anchor="w", padx=16, pady=(16, 4))
    ctk.CTkLabel(dialog, text="Extra barcodes (scan any of them at checkout):",
                 text_color=theme.TEXT_MUTED).pack(anchor="w", padx=16)
    tree = make_treeview(dialog, ["Barcode"], {"Barcode": 340}, rows=8)
    tree.master_frame.pack(fill="both", expand=True, padx=16, pady=8)

    def refresh():
        tree_clear(tree)
        for b in pos.list_barcodes(conn, product_id):
            tree_insert(tree, (b,), iid=b)

    entry_var = tk.StringVar()
    row = ctk.CTkFrame(dialog, fg_color="transparent")
    row.pack(fill="x", padx=16, pady=(0, 12))
    entry = ctk.CTkEntry(row, textvariable=entry_var, width=200, placeholder_text="Scan or type barcode")
    entry.pack(side="left")
    entry.focus_set()

    def add():
        try:
            pos.add_barcode(conn, product_id, entry_var.get())
        except ValueError as e:
            messagebox.showerror("Can't add", str(e), parent=dialog)
            return
        entry_var.set("")
        refresh()

    def remove():
        sel = tree.selection()
        if sel:
            pos.remove_barcode(conn, sel[0])
            refresh()

    entry.bind("<Return>", lambda e: add())
    styled_button(row, "Add", add, kind="primary").pack(side="left", padx=6)
    styled_button(row, "Remove Selected", remove, kind="danger").pack(side="left")
    refresh()


def open_shelf_check_dialog(screen) -> None:
    """3.3: products whose shelf may not match the records - customers took
    newer packs from the back, or old and new printed prices are mixed.
    Staff look at the shelf, then count by date / price or confirm it matches."""
    conn = screen.conn
    dialog = ctk.CTkToplevel(screen)
    dialog.title("Shelf Check")
    fit_dialog(dialog, 860, 560)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    ctk.CTkLabel(dialog, wraplength=820, justify="left", text=(
        "Customers often take packs from the back of the shelf, so older packs can stay behind while the records "
        "say they were sold. Check these items: bring older packs to the front, keep packs with different printed "
        "prices apart, then 'Count by date / price' (or 'Shelf matches' if all is right). Items flagged 'Till' "
        "had a pack sold that the records didn't expect.")).pack(anchor="w", padx=16, pady=(12, 4))
    tree = make_treeview(dialog, ["Item", "Code", "In stock", "Oldest expiry", "Why"],
                         {"Item": 200, "Code": 110, "In stock": 70, "Oldest expiry": 100, "Why": 330}, rows=12)
    tree.master_frame.pack(fill="both", expand=True, padx=16, pady=6)

    def load():
        tree_clear(tree)
        for it in shelf_module.check_list(conn):
            tag = "overdue" if "till" in it["reasons"] else ("critical_3day" if "rotation" in it["reasons"] else None)
            tree_insert(tree, (it["name"], it["code"], f"{it['qty']:g}", it["oldest_expiry"] or "-", it["why"]),
                        tag=tag, iid=str(it["product_id"]))

    def selected():
        sel = tree.selection()
        if not sel:
            messagebox.showinfo("Select", "Select an item first.", parent=dialog)
            return None
        return int(sel[0])

    def count():
        pid = selected()
        if pid is not None:
            open_shelf_count_dialog(screen, pid, on_done=load, parent=dialog)

    def matches():
        pid = selected()
        if pid is not None:
            shelf_module.dismiss(conn, pid, staff_id=screen.app.current_staff_id)
            load()

    row = ctk.CTkFrame(dialog, fg_color="transparent")
    row.pack(pady=10)
    styled_button(row, "Count by date / price", count, kind="primary").pack(side="left", padx=6)
    styled_button(row, "Shelf matches", matches, kind="secondary").pack(side="left", padx=6)
    styled_button(row, "Close", dialog.destroy, kind="secondary").pack(side="left", padx=6)
    load()


def open_shelf_count_dialog(screen, product_id: int, on_done=None, parent=None) -> None:
    """Count packs on the shelf for each expiry date / printed price; the
    system moves quantities between batches to match (shelf.recount)."""
    conn = screen.conn
    if not permissions_module.can(conn, screen.app.current_staff_id, "stock.adjust"):
        messagebox.showwarning("Not allowed", "Ask a manager or the Owner to save shelf counts.", parent=parent)
        return
    p = conn.execute("SELECT name_en, cash_price FROM products WHERE id=?", (product_id,)).fetchone()
    cands = shelf_module.recount_candidates(conn, product_id)
    if not cands:
        messagebox.showinfo("Shelf count", "No recent batches to count for this item.", parent=parent)
        return
    win = ctk.CTkToplevel(parent or screen)
    win.title(f"Count on the shelf - {p['name_en']}")
    fit_dialog(win, 640, 520)
    win.configure(fg_color=theme.BG_LIGHT)
    win.grab_set()
    ctk.CTkLabel(win, wraplength=600, justify="left", text=(
        "Count the packs on the shelf (and in the store room) for each expiry date / printed price. Leave a box as it "
        "is if you didn't check that batch. Packs you can't match to any line: add them to the closest date.")
                 ).pack(anchor="w", padx=16, pady=(12, 6))
    body = ctk.CTkScrollableFrame(win, fg_color="transparent")
    body.pack(fill="both", expand=True, padx=16)
    entries = {}
    for c in cands:
        r = ctk.CTkFrame(body, fg_color="transparent")
        r.pack(fill="x", pady=3)
        price = c["marked_price"] if c["marked_price"] is not None else p["cash_price"]
        src = expiry_module.SOURCE_LABELS.get(c["expiry_source"], c["expiry_source"])
        ctk.CTkLabel(r, width=430, anchor="w", text=(
            f"Expiry {c['expiry_date'] or 'none'} ({src}) - LKR {price:,.2f}"
            f"{' printed' if c['marked_price'] is not None else ''} - received {c['received_date']} - "
            f"records: {c['qty_remaining']:g}")).pack(side="left")
        v = tk.StringVar(value=f"{c['qty_remaining']:g}")
        ctk.CTkEntry(r, textvariable=v, width=80).pack(side="left", padx=8)
        entries[c["id"]] = (v, c["qty_remaining"])

    def save():
        counts = {}
        try:
            for bid, (v, old) in entries.items():
                txt = v.get().strip()
                if txt == "":
                    continue
                q = float(txt)
                if abs(q - float(old)) > 1e-9:
                    counts[bid] = q
        except ValueError:
            messagebox.showerror("Count", "Counts must be numbers.", parent=win)
            return
        if not counts:
            shelf_module.dismiss(conn, product_id, staff_id=screen.app.current_staff_id)
            win.destroy()
            if on_done:
                on_done()
            return
        try:
            res = shelf_module.recount(conn, product_id, counts, staff_id=screen.app.current_staff_id)
        except ValueError as e:
            messagebox.showerror("Count", str(e), parent=win)
            return
        msg = f"Saved. {res['moved']:g} unit(s) moved between dates/prices."
        if abs(res["difference"]) > 1e-9:
            msg += f"\nTotal stock changed by {res['difference']:+g} (recorded as a stock count)."
        messagebox.showinfo("Shelf count", msg, parent=win)
        win.destroy()
        screen.refresh()
        if on_done:
            on_done()

    styled_button(win, "Save count", save, kind="success").pack(pady=12)


def open_expired_stock_dialog(screen) -> None:
    """3.2: batches past their expiry that still have stock. Staff take them
    off the shelf and confirm (written off as 'expired', found by the expiry
    check), or correct the date if the pack shows a later one."""
    conn = screen.conn
    dialog = ctk.CTkToplevel(screen)
    dialog.title("Expired Stock - remove from shelf")
    fit_dialog(dialog, 860, 560)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    info = ctk.CTkLabel(dialog, text="", wraplength=820, justify="left")
    info.pack(anchor="w", padx=16, pady=(12, 4))
    tree = make_treeview(dialog, ["Item", "Batch", "Expiry", "Days over", "Qty", "Value", "Date from", "What to do"],
                         {"Item": 190, "Batch": 90, "Expiry": 85, "Days over": 70, "Qty": 55, "Value": 80,
                          "Date from": 130, "What to do": 200}, rows=12)
    tree.configure(selectmode="extended")
    tree.master_frame.pack(fill="both", expand=True, padx=16, pady=6)

    def load():
        tree_clear(tree)
        items = waste_module.expired_stock(conn)
        for it in items:
            tree_insert(tree, (it["name_en"], it["batch_no"] or "", it["expiry_date"], it["days_over"],
                               f"{it['qty_remaining']:g}", f"{it['value']:,.2f}",
                               expiry_module.SOURCE_LABELS.get(it["expiry_source"], it["expiry_source"]),
                               it["action"]), tag="overdue" if it["exact"] else "critical_3day", iid=str(it["batch_id"]))
        total = sum(i["value"] for i in items)
        info.configure(text=(f"{len(items)} expired batch(es) still in stock, LKR {total:,.2f} at cost. "
                             "Take them off the shelf, select them and press 'Removed - write off'. "
                             "If the pack shows a later date (common when the date was only estimated), "
                             "use 'Correct date'.") if items else "No expired stock. Well done.")

    def remove():
        sel = [int(i) for i in tree.selection()]
        if not sel:
            messagebox.showinfo("Select", "Select the batches you have taken off the shelf.", parent=dialog)
            return
        if not permissions_module.can(conn, screen.app.current_staff_id, "stock.write_off"):
            messagebox.showwarning("Not allowed", "Ask a manager or the Owner to confirm write-offs.", parent=dialog)
            return
        if not messagebox.askyesno("Write off", f"Write off {len(sel)} batch(es) as expired?", parent=dialog):
            return
        lost = waste_module.remove_expired(conn, sel, staff_id=screen.app.current_staff_id)
        messagebox.showinfo("Done", f"Written off: LKR {lost:,.2f} at cost.", parent=dialog)
        load()
        screen.refresh()

    def correct():
        sel = tree.selection()
        if len(sel) != 1:
            messagebox.showinfo("Select", "Select one batch.", parent=dialog)
            return
        new = simpledialog.askstring("Correct expiry", "Expiry date printed on the pack (YYYY-MM-DD):", parent=dialog)
        if not new:
            return
        try:
            waste_module.correct_expiry(conn, int(sel[0]), new, staff_id=screen.app.current_staff_id)
        except ValueError as e:
            messagebox.showerror("Check the date", str(e), parent=dialog)
            return
        load()

    row = ctk.CTkFrame(dialog, fg_color="transparent")
    row.pack(pady=10)
    styled_button(row, "Removed - write off", remove, kind="danger").pack(side="left", padx=6)
    styled_button(row, "Correct date", correct, kind="secondary").pack(side="left", padx=6)
    styled_button(row, "Close", dialog.destroy, kind="secondary").pack(side="left", padx=6)
    load()


def open_shelf_life_defaults_dialog(screen) -> None:
    """3.2: the starting guesses used when a delivery has no expiry date and
    the product has no shelf life of its own. One 'word = days' per line."""
    conn = screen.conn
    if not permissions_module.can(conn, screen.app.current_staff_id, "product.edit"):
        messagebox.showwarning("Not allowed", "Ask a manager or the Owner to change these.")
        return
    dialog = ctk.CTkToplevel(screen)
    dialog.title("Shelf-life Defaults")
    fit_dialog(dialog, 520, 600)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    ctk.CTkLabel(dialog, wraplength=480, justify="left", text=(
        "Used only when a delivery is entered with no expiry date, no manufacture date, no period, and the "
        "product has no shelf life of its own. The first word found in the item's category or name decides. "
        f"Anything else: {expiry_module.GLOBAL_DEFAULT_DAYS} days. These dates are marked 'Default guess' - "
        "they never trigger discounts, and research can leave them out. Perishable items always need a real "
        "date or period.\nOne per line:  word = days")).pack(anchor="w", padx=16, pady=(12, 6))
    box = ctk.CTkTextbox(dialog, height=380)
    box.pack(fill="both", expand=True, padx=16)
    rows = expiry_module._defaults(conn)
    box.insert("1.0", "\n".join(f"{w} = {d}" for w, d in rows))

    def save():
        pairs = []
        for line in box.get("1.0", "end").splitlines():
            if "=" in line:
                w, _, d = line.partition("=")
                try:
                    pairs.append((w.strip(), int(d.strip())))
                except ValueError:
                    messagebox.showerror("Check", f"Not a number of days: {line}", parent=dialog)
                    return
        expiry_module.save_defaults(conn, pairs)
        dialog.destroy()

    styled_button(dialog, "Save", save, kind="primary").pack(pady=12)


def open_delivery_dialog(screen) -> None:
    """Receive a whole supplier delivery (several items, one supplier
    invoice) as one GRN document - purchases.receive_purchase."""
    conn = screen.conn
    suppliers_rows = suppliers_module.list_suppliers(conn)
    if not suppliers_rows:
        messagebox.showwarning("No suppliers", "Add the supplier first (Suppliers screen).")
        return
    dialog = ctk.CTkToplevel(screen)
    dialog.title("Receive Delivery (GRN)")
    fit_dialog(dialog, 760, 600)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    top = ctk.CTkFrame(dialog, fg_color="transparent")
    top.pack(fill="x", padx=16, pady=(14, 4))
    sup_names = [s["name"] for s in suppliers_rows]
    sup_var = tk.StringVar(value=sup_names[0])
    ctk.CTkLabel(top, text="Supplier:").grid(row=0, column=0, sticky="w")
    ctk.CTkOptionMenu(top, values=sup_names, variable=sup_var, width=200).grid(row=0, column=1, padx=6)
    ctk.CTkLabel(top, text="Their invoice no:").grid(row=0, column=2, sticky="w")
    inv_var = tk.StringVar()
    ctk.CTkEntry(top, textvariable=inv_var, width=140).grid(row=0, column=3, padx=6)
    ctk.CTkLabel(top, text="Payment:").grid(row=1, column=0, sticky="w", pady=6)
    pay_var = tk.StringVar(value="cash")
    ctk.CTkOptionMenu(top, values=["cash", "credit", "cheque", "consignment"], variable=pay_var,
                      width=200).grid(row=1, column=1, padx=6)
    ctk.CTkLabel(top, text="Cheque no / date:").grid(row=1, column=2, sticky="w")
    cheque_row = ctk.CTkFrame(top, fg_color="transparent")
    cheque_row.grid(row=1, column=3, padx=6)
    cheque_no_var, cheque_date_var = tk.StringVar(), tk.StringVar()
    ctk.CTkEntry(cheque_row, textvariable=cheque_no_var, width=80).pack(side="left")
    ctk.CTkEntry(cheque_row, textvariable=cheque_date_var, width=95, placeholder_text="YYYY-MM-DD").pack(side="left", padx=4)
    # 3.4: the total on the supplier's invoice, checked against what is received (finance.supplier_invoice_check)
    ctk.CTkLabel(top, text="Their invoice total:").grid(row=2, column=0, sticky="w")
    inv_total_var = tk.StringVar()
    ctk.CTkEntry(top, textvariable=inv_total_var, width=200, placeholder_text="optional").grid(row=2, column=1, padx=6)

    add_row = ctk.CTkFrame(dialog, fg_color="transparent")
    add_row.pack(fill="x", padx=16, pady=(8, 0))
    code_var, qty_var, cost_var, exp_var = tk.StringVar(), tk.StringVar(), tk.StringVar(), tk.StringVar()
    mrp_var = tk.StringVar()   # 3.3: price printed on the packs
    for label, var, width in (("Barcode", code_var, 130), ("Qty", qty_var, 55), ("Cost each", cost_var, 75),
                              ("Expiry YYYY-MM-DD", exp_var, 115), ("Pack price (MRP)", mrp_var, 110)):
        ctk.CTkEntry(add_row, textvariable=var, width=width, placeholder_text=label).pack(side="left", padx=(0, 6))
    # 3.2: no date on the pack -> pick how long it keeps; QR codes fill the date
    period_var = tk.StringVar(value="(no period)")
    ctk.CTkOptionMenu(add_row, values=["(no period)", *expiry_module.PERIODS], variable=period_var,
                      width=110).pack(side="left", padx=(0, 6))
    lines: list[dict] = []
    tree = make_treeview(dialog, ["Item", "Qty", "Cost", "Line Total", "Expiry"],
                         {"Item": 260, "Qty": 70, "Cost": 90, "Line Total": 100, "Expiry": 100}, rows=10)
    tree.master_frame.pack(fill="both", expand=True, padx=16, pady=8)
    total_label = ctk.CTkLabel(dialog, text="Total: LKR 0.00", font=ctk.CTkFont(size=14, weight="bold"))
    total_label.pack(anchor="e", padx=16)

    def redraw():
        tree_clear(tree)
        for i, ln in enumerate(lines):
            tree_insert(tree, (ln["name"], f"{ln['qty']:g}", f"{ln['cost_price']:,.2f}",
                               f"{ln['qty'] * ln['cost_price']:,.2f}",
                               ln["expiry_date"] or ln.get("period_label") or "default"), iid=str(i))
        total_label.configure(text=f"Total: LKR {sum(l['qty'] * l['cost_price'] for l in lines):,.2f}")

    def add_line():
        product, gs1 = pos.scan_code(conn, code_var.get().strip())
        if product is None:
            messagebox.showerror("Not found", "No active product with that barcode.", parent=dialog)
            return
        if gs1 and gs1.get("expiry") and not exp_var.get().strip():
            exp_var.set(gs1["expiry"])
        period = expiry_module.PERIODS.get(period_var.get())
        try:   # check now (e.g. a perishable with no date) rather than when saving the whole delivery
            expiry_module.resolve(conn, product, expiry_date=exp_var.get().strip() or None,
                                  mfg_date=(gs1 or {}).get("production"), period_days=period)
        except ValueError as e:
            messagebox.showerror("Expiry needed", str(e), parent=dialog)
            return
        try:
            qty = float(qty_var.get())
            cost = float(cost_var.get() or product["cost_price"])
        except ValueError:
            messagebox.showerror("Check the numbers", "Quantity and cost must be numbers.", parent=dialog)
            return
        exp = exp_var.get().strip() or None
        try:
            mrp = float(mrp_var.get()) if mrp_var.get().strip() else None
        except ValueError:
            messagebox.showerror("Pack price", "The printed price must be a number.", parent=dialog)
            return
        lines.append({"product_id": product["id"], "name": product["name_en"], "qty": qty, "cost_price": cost,
                      "marked_price": mrp,
                      "expiry_date": exp, "mfg_date": (gs1 or {}).get("production"),
                      "lot_no": (gs1 or {}).get("lot"), "expiry_period_days": period,
                      "period_label": period_var.get() if period else None,
                      "expiry_source": "qr" if gs1 and gs1.get("expiry") and gs1["expiry"] == exp else None})
        for v in (code_var, qty_var, cost_var, exp_var, mrp_var):
            v.set("")
        period_var.set("(no period)")
        redraw()

    def remove_line():
        sel = tree.selection()
        if sel:
            lines.pop(int(sel[0]))
            redraw()

    styled_button(add_row, "Add Line", add_line, kind="primary").pack(side="left")
    styled_button(add_row, "Remove", remove_line, kind="danger").pack(side="left", padx=6)

    def save():
        staff_id = screen.app.current_staff_id
        if not permissions_module.can(conn, staff_id, "stock.receive"):
            messagebox.showwarning("Admin required", "Log in as Admin or Owner to receive deliveries.", parent=dialog)
            return
        supplier = suppliers_rows[sup_names.index(sup_var.get())]
        try:
            purchase_id = purchases_module.receive_purchase(
                conn, supplier_id=supplier["id"], lines=lines, payment_method=pay_var.get(),
                supplier_invoice_no=inv_var.get(), staff_id=staff_id,
                cheque_number=cheque_no_var.get(), cheque_date=cheque_date_var.get().strip() or None,
                supplier_invoice_amount=float(inv_total_var.get()) if inv_total_var.get().strip() else None,
            )
        except ValueError as e:
            messagebox.showerror("Can't save delivery", str(e), parent=dialog)
            return
        grn = conn.execute("SELECT grn_no, total FROM purchases WHERE id=?", (purchase_id,)).fetchone()
        # 3.3: older stock to bring to the front, and higher printed prices
        notes, raises = [], []
        for r in conn.execute("SELECT pi.product_id, pi.batch_id, b.marked_price, p.cash_price, p.name_en "
                              "FROM purchase_items pi JOIN stock_batches b ON b.id=pi.batch_id "
                              "JOIN products p ON p.id=pi.product_id WHERE pi.purchase_id=?", (purchase_id,)).fetchall():
            n = shelf_module.rotation_note(conn, r["product_id"], r["batch_id"])
            if n:
                notes.append(n)
            if r["marked_price"] is not None and r["marked_price"] > r["cash_price"] + 0.005:
                raises.append(r)
        for r in raises:
            if messagebox.askyesno("New printed price", (
                    f"{r['name_en']}: the new packs show LKR {r['marked_price']:,.2f}, the shelf price is "
                    f"LKR {r['cash_price']:,.2f}.\n\nMake LKR {r['marked_price']:,.2f} the shelf price? Packs "
                    "already in the shop keep selling at their old price."), parent=dialog):
                pos.raise_price_with_new_stock(conn, r["product_id"], r["marked_price"], r["batch_id"])
        inv_note = ""
        if inv_total_var.get().strip():
            diff = float(inv_total_var.get()) - float(grn["total"])
            if abs(diff) > 1:
                inv_note = (f"\n\nThe supplier's invoice is LKR {diff:+,.2f} "
                            f"{'MORE' if diff > 0 else 'LESS'} than the goods received - check before paying.")
        messagebox.showinfo("Delivery saved", f"{grn['grn_no']} saved - LKR {grn['total']:,.2f}." + inv_note
                            + ("\n\nPut older stock in front:\n- " + "\n- ".join(notes) if notes else ""),
                            parent=dialog)
        dialog.destroy()
        screen.refresh()

    styled_button(dialog, "Save Delivery", save, kind="success").pack(pady=12)



# ---------------------------------------------------------------------------
# 3.0 inventory dialogs
# ---------------------------------------------------------------------------

def open_bulk_price_dialog(screen) -> None:
    staff_id = _logged_in_staff(screen)
    if staff_id is None:
        return
    conn = screen.conn
    if not permissions_module.can(conn, staff_id, "product.edit"):
        messagebox.showwarning("Not allowed", "Your role can't change prices.", parent=screen)
        return
    cats = sorted(catalog_ext.category_tree(conn))
    dialog = ctk.CTkToplevel(screen)
    dialog.title("Bulk Price Update")
    fit_dialog(dialog, 560, 640)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    form = ctk.CTkFrame(dialog, fg_color="transparent")
    form.pack(fill="x", padx=12, pady=10)
    cat_var = tk.StringVar(value=cats[0] if cats else "")
    field_var = tk.StringVar(value="cash_price")
    mode_var = tk.StringVar(value="percent")
    value_var, round_var, reason_var = tk.StringVar(value="5"), tk.StringVar(value="0"), tk.StringVar()
    ctk.CTkOptionMenu(form, values=cats or ["-"], variable=cat_var, width=180).grid(row=0, column=0, padx=4, pady=4)
    ctk.CTkOptionMenu(form, values=list(catalog_ext.PRICE_FIELDS), variable=field_var, width=150).grid(row=0, column=1)
    ctk.CTkOptionMenu(form, values=["percent", "amount", "set"], variable=mode_var, width=110).grid(row=0, column=2, padx=4)
    ctk.CTkEntry(form, textvariable=value_var, width=80, placeholder_text="value").grid(row=1, column=0, sticky="w", padx=4)
    ctk.CTkEntry(form, textvariable=round_var, width=120, placeholder_text="round to (e.g. 5)").grid(row=1, column=1)
    ctk.CTkEntry(form, textvariable=reason_var, width=200, placeholder_text="reason").grid(row=1, column=2, padx=4)
    tree = make_treeview(dialog, ["Code", "Item", "Now", "New"], {"Code": 90, "Item": 220, "Now": 80, "New": 80}, rows=14)
    tree.master_frame.pack(fill="both", expand=True, padx=12)
    state = {"plan": []}

    def preview():
        try:
            state["plan"] = catalog_ext.bulk_price_plan(conn, field=field_var.get(), mode=mode_var.get(),
                                                        value=float(value_var.get()), category=cat_var.get(),
                                                        round_to=float(round_var.get() or 0))
        except ValueError as e:
            messagebox.showerror("Check", str(e), parent=dialog)
            return
        tree_clear(tree)
        for p in state["plan"]:
            tree.insert("", "end", values=(p["code"], p["name"], f"{p['old']:,.2f}", f"{p['new']:,.2f}"))

    def apply():
        if not state["plan"]:
            messagebox.showwarning("Preview first", "Press Preview to see the changes first.", parent=dialog)
            return
        if not messagebox.askyesno("Apply", f"Change {len(state['plan'])} prices?", parent=dialog):
            return
        try:
            n = catalog_ext.apply_bulk_price(conn, state["plan"], field=field_var.get(), reason=reason_var.get(),
                                             staff_id=staff_id)
        except ValueError as e:
            messagebox.showerror("Not saved", str(e), parent=dialog)
            return
        messagebox.showinfo("Done", f"{n} prices changed.", parent=dialog)
        dialog.destroy()
        screen.refresh()

    row = ctk.CTkFrame(dialog, fg_color="transparent")
    row.pack(pady=10)
    styled_button(row, "Preview", preview, kind="secondary").pack(side="left", padx=6)
    styled_button(row, "Apply", apply, kind="success").pack(side="left", padx=6)


def open_import_dialog(screen) -> None:
    staff_id = _logged_in_staff(screen)
    if staff_id is None:
        return
    conn = screen.conn
    if not permissions_module.can(conn, staff_id, "product.edit"):
        messagebox.showwarning("Not allowed", "Your role can't import products.", parent=screen)
        return
    path = filedialog.askopenfilename(parent=screen, title="Product list",
                                      filetypes=[("Excel or CSV", "*.xlsx *.csv"), ("All files", "*.*")])
    if not path:
        return
    try:
        rows = catalog_ext.read_product_sheet(path)
        res = catalog_ext.import_products(conn, rows, dry_run=True)
    except Exception as e:
        messagebox.showerror("Can't read the file", str(e), parent=screen)
        return
    msg = f"New items: {res['add']}\nItems to update: {res['update']}\nProblems: {len(res['errors'])}"
    if res["errors"]:
        show_text_report(screen, "Import problems", "\n".join(res["errors"]))
        messagebox.showwarning("Fix the file first", msg + "\n\nNothing was imported.", parent=screen)
        return
    if messagebox.askyesno("Import", msg + "\n\nImport now?", parent=screen):
        catalog_ext.import_products(conn, rows, dry_run=False)
        messagebox.showinfo("Imported", "Done. New items start with zero stock - receive a delivery to add stock.",
                            parent=screen)
        screen.refresh()


def open_adjustment_requests(screen) -> None:
    staff_id = _logged_in_staff(screen)
    if staff_id is None:
        return
    conn = screen.conn
    rows = catalog_ext.pending_adjustments(conn)
    if not rows:
        messagebox.showinfo("Nothing waiting", "No stock adjustments are waiting for approval.", parent=screen)
        return
    for r in rows:
        ans = messagebox.askyesnocancel(
            "Approve adjustment?",
            f"{r['name_en']}: {r['qty_change']:+g}  (LKR {r['value']:,.2f})\nReason: {r['reason']}\n"
            f"Asked by {r['requested_by_name']} at {r['requested_at'][:16]}\n\nYes = approve, No = reject",
            parent=screen)
        if ans is None:
            break
        try:
            catalog_ext.decide_adjustment(conn, r["id"], approve=ans, staff_id=staff_id)
        except ValueError as e:
            messagebox.showerror("Not done", str(e), parent=screen)
            break
    screen.refresh()


def open_turnover_report(screen) -> None:
    turn = catalog_ext.inventory_turnover(screen.conn, 90)
    age = catalog_ext.stock_ageing(screen.conn)
    lines = ["STOCK AGEING (value at cost)"] + [f"  {k:<10} days  LKR {v:>12,.2f}" for k, v in age.items() if k != "rows"]
    lines += ["", "TURNOVER - last 90 days (slowest first)", f"{'Item':<28}{'Stock':>8}{'Sold':>8}{'Turns':>7}{'Days':>7}"]
    for r in sorted(turn, key=lambda x: (x["turns"] or 0))[:60]:
        lines.append(f"{r['name'][:27]:<28}{r['stock']:>8g}{r['sold']:>8g}{(r['turns'] or 0):>7.1f}"
                     f"{(r['days_cover'] or 0):>7.0f}")
    show_text_report(screen, "Turnover & ageing", "\n".join(lines))


def open_labels_dialog(screen) -> None:
    from ... import labels
    conn = screen.conn
    sel = [int(i) for i in screen.tree.selection()]
    choice = simpledialog.askstring(
        "Print labels", "Which items?\n  s = the items selected in the list\n  r = items whose price changed "
        "in the last 7 days\nThen copies and layout, e.g. 's, 1, a4_24'\nLayouts: " + ", ".join(labels.LAYOUTS),
        initialvalue="s, 1, a4_24", parent=screen)
    if not choice:
        return
    try:
        which, copies, layout = [x.strip() for x in choice.split(",")]
        ids = sel if which == "s" else labels.recently_repriced(conn)
        if not ids:
            raise ValueError("No items to print - select some in the list first.")
        pdf = labels.make_labels_pdf(labels.items_for_products(conn, ids, int(copies)), layout=layout)
    except ValueError as e:
        messagebox.showerror("Labels", str(e) or "Use: s, 1, a4_24", parent=screen)
        return
    path = filedialog.asksaveasfilename(parent=screen, defaultextension=".pdf", initialfile="labels.pdf",
                                        filetypes=[("PDF", "*.pdf")])
    if path:
        Path(path).write_bytes(pdf)
        receipts_module.open_for_printing(Path(path))

