"""Till screens: prompt_split_payment, POSScreen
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
# POS / Checkout
# --------------------------------------------------------------------------- #

def prompt_split_payment(parent, total: float) -> list[tuple[str, float]] | None:
    """Modal dialog for a mixed-tender sale (e.g. part cash, part card, part
    credit) - matches the sample POS system's "Mix Payment" button. Returns
    a list of (method, amount) tuples that sum to `total`, or None if the
    cashier cancelled."""
    result: dict = {"payments": None}
    dialog = ctk.CTkToplevel(parent)
    dialog.title("Split / Mixed Payment")
    fit_dialog(dialog, 480, 430)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()

    # Fields go in a scrollable body, packed BEFORE the button row below -
    # guarantees the buttons their own space regardless of Windows display
    # scaling; see open_login_dialog in app.py for the full reasoning.
    body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
    body.pack(fill="both", expand=True)

    ctk.CTkLabel(body, text=f"Total to collect: LKR {total:,.2f}",
                 font=ctk.CTkFont(size=14, weight="bold"), text_color=theme.NAVY_DARK).pack(pady=(16, 10))

    method_vars: dict[str, tk.StringVar] = {}
    ref_vars: dict[str, tk.StringVar] = {}
    labels = {"cash": "Cash", "card": "Card", "bank": "Bank transfer", "qr": "LankaQR", "cheque": "Cheque",
              "credit": "Credit"}
    for method in ["cash", "card", "bank", "qr", "cheque", "credit"]:
        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=4)
        ctk.CTkLabel(row, text=labels[method] + ":", width=100, anchor="w",
                     text_color=theme.TEXT_DARK).pack(side="left")
        v = tk.StringVar(value="0")
        ctk.CTkEntry(row, textvariable=v, width=100).pack(side="left")
        method_vars[method] = v
        if method in ("card", "bank", "qr", "cheque"):
            r = tk.StringVar(value="")
            ctk.CTkEntry(row, textvariable=r, width=130, placeholder_text="reference / slip no").pack(
                side="left", padx=(6, 0))
            ref_vars[method] = r

    def submit():
        try:
            payments = [(m, float(v.get()), ref_vars[m].get().strip() if m in ref_vars else "")
                        for m, v in method_vars.items() if float(v.get() or 0) > 0]
        except ValueError:
            messagebox.showerror("Invalid amount", "Enter numbers only.")
            return
        if not payments:
            messagebox.showerror("Nothing entered", "Enter at least one payment amount.")
            return
        try:   # 3.7: card payments may need the terminal's approval code
            from ... import card_terminal
            conn_ = getattr(parent, "conn", None)
            for m_, _amt, ref_ in payments:
                problem = card_terminal.check_reference(conn_, m_, ref_) if conn_ is not None else None
                if problem:
                    messagebox.showerror("Card approval code", problem)
                    return
        except ImportError:
            pass
        paid_sum = round(sum(p[1] for p in payments), 2)
        if abs(paid_sum - total) > 0.01:
            messagebox.showerror("Amount mismatch",
                                  f"Payments total LKR {paid_sum:,.2f}, expected LKR {total:,.2f}.")
            return
        result["payments"] = payments
        dialog.destroy()

    btn_row = ctk.CTkFrame(dialog, fg_color="transparent")
    btn_row.pack(pady=20)
    styled_button(btn_row, "Confirm", submit, kind="success").pack(side="left", padx=6)
    styled_button(btn_row, "Cancel", dialog.destroy, kind="secondary").pack(side="left", padx=6)

    dialog.wait_window()
    return result["payments"]


class POSScreen(BaseScreen):
    def __init__(self, parent, app):
        super().__init__(parent, app)

        # ====================================================================
        # HEADER BAR — full-width dark bar (no scrolling, always visible)
        # ====================================================================
        pos_hdr = ctk.CTkFrame(self, fg_color=theme.CHARCOAL_DARK, corner_radius=0, height=58)
        pos_hdr.pack(fill="x")
        pos_hdr.pack_propagate(False)

        # Left side: icon + title + offline badge
        hdr_left = ctk.CTkFrame(pos_hdr, fg_color="transparent")
        hdr_left.pack(side="left", padx=18, pady=0, fill="y")
        ctk.CTkLabel(hdr_left, text="🛒",
                     font=ctk.CTkFont(family="Segoe UI", size=22),
                     text_color=theme.TEAL).pack(side="left", padx=(0, 8))
        title_col = ctk.CTkFrame(hdr_left, fg_color="transparent")
        title_col.pack(side="left")
        ctk.CTkLabel(title_col, text="POINT OF SALE",
                     font=ctk.CTkFont(family="Segoe UI", size=15, weight="bold"),
                     text_color=theme.TEXT_ON_DARK).pack(anchor="w")
        ctk.CTkLabel(title_col, text="Balasuriya Group · SmartGrocer",
                     font=ctk.CTkFont(family="Segoe UI", size=9),
                     text_color="#64748B").pack(anchor="w")

        self.offline_badge = ctk.CTkLabel(hdr_left, text="",
                                           font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
                                           text_color=theme.DANGER_RED)
        self.offline_badge.pack(side="left", padx=(18, 0))

        # Right side: cashier pill chip
        hdr_right = ctk.CTkFrame(pos_hdr, fg_color=theme.CHARCOAL_MED, corner_radius=20,
                                 border_width=1, border_color=theme.BORDER_DARK)
        hdr_right.pack(side="right", padx=16, pady=10)
        hdr_right_inner = ctk.CTkFrame(hdr_right, fg_color="transparent")
        hdr_right_inner.pack(padx=14, pady=5)
        ctk.CTkLabel(hdr_right_inner, text="CASHIER:",
                     font=ctk.CTkFont(family="Segoe UI", size=9, weight="bold"),
                     text_color="#64748B").pack(side="left", padx=(0, 6))
        self.cashier_label = ctk.CTkLabel(hdr_right_inner, text="Not logged in",
                                           font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
                                           text_color="#CBD5E1")
        self.cashier_label.pack(side="left")

        # Teal accent divider
        ctk.CTkFrame(self, height=2, fg_color=theme.TEAL, corner_radius=0).pack(fill="x")

        # ====================================================================
        # TWO-COLUMN BODY — left (search/input) | right (cart/checkout)
        # No CTkScrollableFrame as the root container — both panels use
        # fill+expand inside a grid row. Same split layout as Square / Shopify.
        # ====================================================================
        self.cart: list[dict] = []

        body_row = ctk.CTkFrame(self, fg_color=theme.BG_MAIN, corner_radius=0)
        body_row.pack(fill="both", expand=True)
        body_row.grid_columnconfigure(0, weight=0)   # left panel: fixed width
        body_row.grid_columnconfigure(1, weight=1)   # right panel: fills rest
        body_row.grid_rowconfigure(0, weight=1)

        # ====================================================================
        # LEFT PANEL — product discovery & entry (scrollable)
        # ====================================================================
        left_panel = ctk.CTkScrollableFrame(body_row, fg_color=theme.BG_MAIN,
                                             corner_radius=0, width=490)
        left_panel.grid(row=0, column=0, sticky="nsew")
        left_panel.grid_columnconfigure(0, weight=1)

        # ── PRODUCT SEARCH CARD ──────────────────────────────────────────────
        search_card = ctk.CTkFrame(left_panel, fg_color=theme.CARD_BG, corner_radius=12,
                                    border_width=1, border_color=theme.BORDER)
        search_card.pack(fill="x", padx=12, pady=(12, 0))

        search_hdr = ctk.CTkFrame(search_card, fg_color=theme.CHARCOAL_MED, corner_radius=0,
                                   height=36)
        search_hdr.pack(fill="x")
        search_hdr.pack_propagate(False)
        ctk.CTkLabel(search_hdr, text="🔍  PRODUCT SEARCH",
                     font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
                     text_color=theme.TEXT_ON_DARK).pack(side="left", padx=14, pady=0, fill="y")

        search_body = ctk.CTkFrame(search_card, fg_color="transparent")
        search_body.pack(fill="x", padx=12, pady=10)

        ctk.CTkLabel(search_body, text="Scan / Search:", text_color=theme.TEXT_MUTED,
                     font=ctk.CTkFont(family="Segoe UI", size=10)).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(search_body, text="Category:", text_color=theme.TEXT_MUTED,
                     font=ctk.CTkFont(family="Segoe UI", size=10)).grid(row=0, column=1, padx=(12, 0), sticky="w")

        self.search_var = tk.StringVar()
        self.search_entry = ctk.CTkEntry(search_body, textvariable=self.search_var, width=220,
                                          height=34, corner_radius=8,
                                          placeholder_text="Barcode or product name\u2026",
                                          font=ctk.CTkFont(family="Segoe UI", size=11))
        self.search_entry.grid(row=1, column=0, sticky="ew")
        self.search_entry.bind("<Return>", lambda e: self.do_search())

        self._search_debounce_id: str | None = None
        self.search_var.trace_add("write", lambda *a: self._on_search_changed())
        self.search_entry.bind("<FocusIn>", lambda e: self._mark_focus("search"))
        self.search_entry.bind("<Button-1>", lambda e: self._mark_focus("search"), add="+")
        self.search_entry.bind("<KeyRelease>", lambda e: self._mark_focus("search"), add="+")

        self.category_var = tk.StringVar(value="All categories")
        self.category_menu = SearchableDropdown(
            search_body, values=["All categories"], variable=self.category_var,
            width=150, label="Category")
        self.category_menu.grid(row=1, column=1, padx=(12, 0), sticky="ew")
        self.category_var.trace_add("write", lambda *a: self._on_search_changed())

        ctk.CTkLabel(search_body, text="Qty:", text_color=theme.TEXT_MUTED,
                     font=ctk.CTkFont(family="Segoe UI", size=10)).grid(row=2, column=0, sticky="w", pady=(8, 0))
        qty_row = ctk.CTkFrame(search_body, fg_color="transparent")
        qty_row.grid(row=3, column=0, columnspan=2, sticky="ew")
        self.qty_var = tk.StringVar(value="1")
        ctk.CTkEntry(qty_row, textvariable=self.qty_var, width=70, height=34,
                     corner_radius=8, font=ctk.CTkFont(family="Segoe UI", size=11)).pack(side="left")
        styled_button(qty_row, "\uff0b  Add to Cart", self.add_selected_to_cart,
                      kind="primary", height=34, width=160,
                      font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold")).pack(side="left", padx=(10, 0))

        search_body.grid_columnconfigure(0, weight=1)
        search_body.grid_columnconfigure(1, weight=1)

        self.search_status_label = ctk.CTkLabel(
            search_card, text="", text_color=theme.DANGER_RED,
            font=ctk.CTkFont(family="Segoe UI", size=10),
            wraplength=440, justify="left")
        self.search_status_label.pack(fill="x", padx=14, pady=(0, 4), anchor="w")

        results_wrap = ctk.CTkFrame(search_card, fg_color=theme.BG_MAIN, corner_radius=8)
        results_wrap.pack(fill="x", padx=12, pady=(0, 12))
        self.results_tree = make_treeview(
            results_wrap, ["Code", "Name", "Cash Price", "Stock"],
            {"Code": 80, "Name": 210, "Cash Price": 90, "Stock": 70},
            rows=5)
        self.results_tree.master_frame.configure(height=130)
        self.results_tree.master_frame.grid_propagate(False)
        self.results_tree.master_frame.pack(fill="x")
        self.results_tree.bind("<Double-1>", lambda e: self.add_selected_to_cart())

        self._search_results: list = []

        # ── SALE SETTINGS CARD ──────────────────────────────────────────────
        sale_card = ctk.CTkFrame(left_panel, fg_color=theme.CARD_BG, corner_radius=12,
                                  border_width=1, border_color=theme.BORDER)
        sale_card.pack(fill="x", padx=12, pady=(10, 0))

        sale_hdr = ctk.CTkFrame(sale_card, fg_color=theme.CHARCOAL_MED, corner_radius=0, height=36)
        sale_hdr.pack(fill="x")
        sale_hdr.pack_propagate(False)
        ctk.CTkLabel(sale_hdr, text="\u2699  SALE SETTINGS",
                     font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
                     text_color=theme.TEXT_ON_DARK).pack(side="left", padx=14, fill="y")

        sale_body = ctk.CTkFrame(sale_card, fg_color="transparent")
        sale_body.pack(fill="x", padx=12, pady=10)

        ctk.CTkLabel(sale_body, text="Price Tier:", text_color=theme.TEXT_MUTED,
                     font=ctk.CTkFont(family="Segoe UI", size=10)).grid(row=0, column=0, sticky="w")
        self.tier_var = tk.StringVar(value="cash")
        ctk.CTkOptionMenu(sale_body, values=["cash", "credit", "wholesale"], variable=self.tier_var,
                          height=32, fg_color=theme.BG_MAIN, text_color=theme.TEXT_DARK,
                          button_color=theme.TEAL, button_hover_color=theme.TEAL_HOVER,
                          corner_radius=6, font=ctk.CTkFont(family="Segoe UI", size=10),
                          dropdown_font=ctk.CTkFont(family="Segoe UI", size=10)
                          ).grid(row=1, column=0, sticky="ew")

        ctk.CTkLabel(sale_body, text="Payment:", text_color=theme.TEXT_MUTED,
                     font=ctk.CTkFont(family="Segoe UI", size=10)).grid(row=0, column=1, padx=(12, 0), sticky="w")
        self.payment_var = tk.StringVar(value="cash")
        ctk.CTkOptionMenu(sale_body, values=["cash", "card", "cheque", "credit", "split"],
                          variable=self.payment_var, height=32,
                          fg_color=theme.BG_MAIN, text_color=theme.TEXT_DARK,
                          button_color=theme.TEAL, button_hover_color=theme.TEAL_HOVER,
                          corner_radius=6, font=ctk.CTkFont(family="Segoe UI", size=10),
                          dropdown_font=ctk.CTkFont(family="Segoe UI", size=10)
                          ).grid(row=1, column=1, padx=(12, 0), sticky="ew")

        ctk.CTkLabel(sale_body, text="Customer (phone):", text_color=theme.TEXT_MUTED,
                     font=ctk.CTkFont(family="Segoe UI", size=10)).grid(row=2, column=0, columnspan=2,
                                                                          sticky="w", pady=(8, 0))
        cust_row = ctk.CTkFrame(sale_body, fg_color="transparent")
        cust_row.grid(row=3, column=0, columnspan=2, sticky="ew")
        self.customer_lookup_var = tk.StringVar()
        self.customer_lookup_entry = ctk.CTkEntry(cust_row, textvariable=self.customer_lookup_var,
                                                   width=160, height=32, corner_radius=8,
                                                   placeholder_text="Phone number\u2026",
                                                   font=ctk.CTkFont(family="Segoe UI", size=11))
        self.customer_lookup_entry.pack(side="left")
        self.customer_lookup_entry.bind("<Return>", lambda e: self.identify_customer(self.customer_lookup_var.get()))
        self.customer_lookup_entry.bind("<FocusIn>", lambda e: self._mark_focus("customer"))
        self.customer_lookup_entry.bind("<Button-1>", lambda e: self._mark_focus("customer"), add="+")
        self.customer_lookup_entry.bind("<KeyRelease>", lambda e: self._mark_focus("customer"), add="+")

        self.customer_found_label = ctk.CTkLabel(cust_row, text="Walk-in",
                                                  font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
                                                  text_color=theme.TEXT_MUTED)
        self.customer_found_label.pack(side="left", padx=(10, 0))

        def _customer_suggestions(q: str):
            if not q:
                return [("\U0001f6b6 Walk-in (not a loyalty customer)", None)]
            return [(f"{c['phone']} \u2014 {c['name']}", c) for c in customers_module.search_customers(self.conn, q)]

        def _on_customer_suggestion(payload):
            self.identify_customer(payload["phone"] if payload is not None else "")

        self.customer_suggestion_box = SuggestionBox(
            self.customer_lookup_entry, self.customer_lookup_var,
            fetch_fn=_customer_suggestions, on_select=_on_customer_suggestion, min_chars=0)

        self.customer_var = tk.StringVar(value="Walk-in")
        self.customer_var.trace_add("write", lambda *a: self._on_customer_changed())

        ctk.CTkLabel(sale_body, text="Redeem points:", text_color=theme.TEXT_MUTED,
                     font=ctk.CTkFont(family="Segoe UI", size=10)).grid(row=4, column=0,
                                                                          sticky="w", pady=(8, 0))
        self.loyalty_points_var = tk.StringVar(value="0")
        ctk.CTkEntry(sale_body, textvariable=self.loyalty_points_var, width=120, height=32,
                     placeholder_text="0", font=ctk.CTkFont(family="Segoe UI", size=11)
                     ).grid(row=5, column=0, sticky="ew")
        ctk.CTkLabel(sale_body, text="Voucher code:", text_color=theme.TEXT_MUTED,
                     font=ctk.CTkFont(family="Segoe UI", size=10)).grid(row=4, column=1,
                                                                          sticky="w", padx=(8, 0), pady=(8, 0))
        self.voucher_code_var = tk.StringVar(value="")
        ctk.CTkEntry(sale_body, textvariable=self.voucher_code_var, width=140, height=32,
                     placeholder_text="SG-XXXXX-XXXXXX", font=ctk.CTkFont(family="Segoe UI", size=11)
                     ).grid(row=5, column=1, sticky="ew", padx=(8, 0))

        sale_body.grid_columnconfigure(0, weight=1)
        sale_body.grid_columnconfigure(1, weight=1)

        # ── QUICK ADD CARD ───────────────────────────────────────────────────
        quick_card = ctk.CTkFrame(left_panel, fg_color=theme.CARD_BG, corner_radius=12,
                                   border_width=1, border_color=theme.BORDER)
        quick_card.pack(fill="x", padx=12, pady=(10, 0))

        qi_hdr = ctk.CTkFrame(quick_card, fg_color=theme.CHARCOAL_MED, corner_radius=0, height=36)
        qi_hdr.pack(fill="x")
        qi_hdr.pack_propagate(False)
        ctk.CTkLabel(qi_hdr, text="\u26a1  QUICK ADD  \u2014  Top Sellers",
                     font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
                     text_color=theme.TEXT_ON_DARK).pack(side="left", padx=14, fill="y")

        self.quick_items_frame = ctk.CTkFrame(quick_card, fg_color="transparent")
        self.quick_items_frame.pack(fill="x", padx=10, pady=10)
        self.tier_var.trace_add("write", lambda *a: self._refresh_quick_items())

        # ── ADD ITEM DIRECTLY CARD ───────────────────────────────────────────
        add_card = ctk.CTkFrame(left_panel, fg_color=theme.CARD_BG, corner_radius=12,
                                 border_width=1, border_color=theme.BORDER)
        add_card.pack(fill="x", padx=12, pady=(10, 12))

        add_hdr = ctk.CTkFrame(add_card, fg_color=theme.CHARCOAL_MED, corner_radius=0, height=36)
        add_hdr.pack(fill="x")
        add_hdr.pack_propagate(False)
        ctk.CTkLabel(add_hdr, text="\U0001f4e5  ADD ITEM DIRECTLY",
                     font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
                     text_color=theme.TEXT_ON_DARK).pack(side="left", padx=14, fill="y")

        add_body = ctk.CTkFrame(add_card, fg_color="transparent")
        add_body.pack(fill="x", padx=12, pady=10)

        ctk.CTkLabel(add_body, text="Barcode:", text_color=theme.TEXT_MUTED,
                     font=ctk.CTkFont(family="Segoe UI", size=10)).grid(row=0, column=0, sticky="w")
        self.cart_add_barcode_var = tk.StringVar()
        self.cart_add_barcode_entry = ctk.CTkEntry(add_body, textvariable=self.cart_add_barcode_var,
                                                    width=130, height=32, corner_radius=8,
                                                    font=ctk.CTkFont(family="Segoe UI", size=11))
        self.cart_add_barcode_entry.grid(row=1, column=0, sticky="ew")
        self.cart_add_barcode_entry.bind("<Return>", lambda e: self.add_item_by_barcode())
        self.cart_add_barcode_entry.bind("<FocusIn>", lambda e: self._mark_focus("barcode"))
        self.cart_add_barcode_entry.bind("<Button-1>", lambda e: self._mark_focus("barcode"), add="+")
        self.cart_add_barcode_entry.bind("<KeyRelease>", lambda e: self._mark_focus("barcode"), add="+")
        SuggestionBox(
            self.cart_add_barcode_entry, self.cart_add_barcode_var,
            fetch_fn=lambda q: [(f"{p['code']} \u2014 {p['name_en']}", p) for p in pos.search_products_by_code(self.conn, q)],
            on_select=self._add_product_from_suggestion(self.cart_add_barcode_entry))

        ctk.CTkLabel(add_body, text="Item Name:", text_color=theme.TEXT_MUTED,
                     font=ctk.CTkFont(family="Segoe UI", size=10)).grid(row=0, column=1, padx=(12, 0), sticky="w")
        self.cart_add_name_var = tk.StringVar()
        self.cart_add_name_entry = ctk.CTkEntry(add_body, textvariable=self.cart_add_name_var,
                                                 width=150, height=32, corner_radius=8,
                                                 font=ctk.CTkFont(family="Segoe UI", size=11))
        self.cart_add_name_entry.grid(row=1, column=1, padx=(12, 0), sticky="ew")
        self.cart_add_name_entry.bind("<Return>", lambda e: self.add_item_by_name())
        self.cart_add_name_entry.bind("<FocusIn>", lambda e: self._mark_focus("name"))
        self.cart_add_name_entry.bind("<Button-1>", lambda e: self._mark_focus("name"), add="+")
        self.cart_add_name_entry.bind("<KeyRelease>", lambda e: self._mark_focus("name"), add="+")
        SuggestionBox(
            self.cart_add_name_entry, self.cart_add_name_var,
            fetch_fn=lambda q: [(f"{p['name_en']} ({p['code']})", p) for p in pos.search_products(self.conn, q)],
            on_select=self._add_product_from_suggestion(self.cart_add_name_entry))

        ctk.CTkLabel(add_body, text="Qty:", text_color=theme.TEXT_MUTED,
                     font=ctk.CTkFont(family="Segoe UI", size=10)).grid(row=0, column=2, padx=(12, 0), sticky="w")
        self.cart_add_qty_var = tk.StringVar(value="1")
        ctk.CTkEntry(add_body, textvariable=self.cart_add_qty_var, width=50,
                     height=32, corner_radius=8,
                     font=ctk.CTkFont(family="Segoe UI", size=11)).grid(row=1, column=2, padx=(12, 0), sticky="ew")
        styled_button(add_body, "\uff0b Add", self._add_item_from_whichever_box_has_text,
                      kind="primary", height=32, width=70,
                      font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold")
                      ).grid(row=1, column=3, padx=(8, 0), sticky="ew")

        self.cart_add_status_label = ctk.CTkLabel(
            add_body, text="", text_color=theme.DANGER_RED,
            font=ctk.CTkFont(family="Segoe UI", size=10),
            wraplength=440, justify="left")
        self.cart_add_status_label.grid(row=2, column=0, columnspan=4, sticky="w", pady=(4, 0))

        self.cart_add_barcode_var.trace_add("write", self._on_cart_add_changed)
        self.cart_add_name_var.trace_add("write", self._on_cart_add_changed)

        add_body.grid_columnconfigure(0, weight=2)
        add_body.grid_columnconfigure(1, weight=3)
        add_body.grid_columnconfigure(2, weight=1)
        add_body.grid_columnconfigure(3, weight=1)

        # ====================================================================
        # RIGHT PANEL — cart + checkout (fills remaining horizontal space)
        # ====================================================================
        right_panel = ctk.CTkFrame(body_row, fg_color=theme.BG_MAIN, corner_radius=0)
        right_panel.grid(row=0, column=1, sticky="nsew")
        right_panel.grid_rowconfigure(0, weight=1)   # cart treeview grows with window
        right_panel.grid_rowconfigure(1, weight=0)   # edit-qty strip
        right_panel.grid_rowconfigure(2, weight=0)   # summary checkout bar
        right_panel.grid_rowconfigure(3, weight=0)   # action buttons row
        right_panel.grid_columnconfigure(0, weight=1)

        # ── CART CARD (fills available height) ──────────────────────────────
        cart_card = ctk.CTkFrame(right_panel, fg_color=theme.CARD_BG, corner_radius=12,
                                  border_width=1, border_color=theme.BORDER)
        cart_card.grid(row=0, column=0, sticky="nsew", padx=10, pady=(12, 0))
        cart_card.grid_rowconfigure(1, weight=1)
        cart_card.grid_columnconfigure(0, weight=1)

        cart_hdr = ctk.CTkFrame(cart_card, fg_color=theme.CHARCOAL_DARK, corner_radius=0, height=36)
        cart_hdr.grid(row=0, column=0, sticky="ew")
        cart_hdr.grid_columnconfigure(0, weight=1)
        cart_hdr.grid_propagate(False)
        self.cart_hdr_label = ctk.CTkLabel(cart_hdr, text="\U0001f6d2  CART  \u2014  0 items",
                     font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
                     text_color=theme.TEXT_ON_DARK)
        self.cart_hdr_label.grid(row=0, column=0, sticky="w", padx=14)
        ctk.CTkLabel(cart_hdr, text="Del=remove  +/\u2212=qty  F2=checkout",
                     font=ctk.CTkFont(family="Segoe UI", size=8),
                     text_color="#475569").grid(row=0, column=1, sticky="e", padx=14)

        cart_inner = ctk.CTkFrame(cart_card, fg_color="transparent")
        cart_inner.grid(row=1, column=0, sticky="nsew", padx=4, pady=4)
        cart_inner.grid_rowconfigure(0, weight=1)
        cart_inner.grid_columnconfigure(0, weight=1)

        self.cart_tree = make_treeview(
            cart_inner, ["Item", "Qty", "Unit Price", "Discount", "Line Total"],
            {"Item": 260, "Qty": 60, "Unit Price": 90, "Discount": 90, "Line Total": 100},
            rows=12)
        self.cart_tree.master_frame.grid(row=0, column=0, sticky="nsew")
        self.cart_tree.master_frame.grid_rowconfigure(0, weight=1)
        self.cart_tree.master_frame.grid_columnconfigure(0, weight=1)
        self.cart_tree.bind("<<TreeviewSelect>>", lambda e: self._on_cart_line_selected())

        # ── EDIT-QTY STRIP ──────────────────────────────────────────────────
        eq_wrap = ctk.CTkFrame(right_panel, fg_color=theme.CARD_BG, corner_radius=0,
                                border_width=1, border_color=theme.BORDER)
        eq_wrap.grid(row=1, column=0, sticky="ew", padx=10, pady=(4, 0))
        eq_row = ctk.CTkFrame(eq_wrap, fg_color="transparent")
        eq_row.pack(fill="x", padx=14, pady=8)
        ctk.CTkLabel(eq_row, text="Selected qty:",
                     text_color=theme.TEXT_MUTED,
                     font=ctk.CTkFont(family="Segoe UI", size=10)).pack(side="left")
        self.cart_edit_qty_var = tk.StringVar()
        ctk.CTkEntry(eq_row, textvariable=self.cart_edit_qty_var, width=65, height=30,
                     corner_radius=6, font=ctk.CTkFont(family="Segoe UI", size=11)
                     ).pack(side="left", padx=6)
        styled_button(eq_row, "\u270e Update Qty", self.update_selected_line_qty,
                      kind="secondary", height=30,
                      font=ctk.CTkFont(family="Segoe UI", size=10)).pack(side="left")
        styled_button(eq_row, "\u20a8 Change Price", self.change_selected_line_price,
                      kind="secondary", height=30,
                      font=ctk.CTkFont(family="Segoe UI", size=10)).pack(side="left", padx=(6, 0))
        styled_button(eq_row, "\u2715 Remove", self.remove_selected_line,
                      kind="danger", height=30,
                      font=ctk.CTkFont(family="Segoe UI", size=10)).pack(side="left", padx=6)
        styled_button(eq_row, "\U0001f5d1 Clear All", self.clear_cart,
                      kind="secondary", height=30,
                      font=ctk.CTkFont(family="Segoe UI", size=10)).pack(side="left")

        # ── CHECKOUT SUMMARY BAR ─────────────────────────────────────────────
        summary_bar = ctk.CTkFrame(right_panel, fg_color=theme.CHARCOAL_DARK,
                                    corner_radius=0, height=110)
        summary_bar.grid(row=2, column=0, sticky="ew", padx=10, pady=(6, 0))
        summary_bar.grid_propagate(False)
        summary_bar.grid_columnconfigure(0, weight=1)
        summary_bar.grid_columnconfigure(1, weight=0)

        sb_left = ctk.CTkFrame(summary_bar, fg_color="transparent")
        sb_left.grid(row=0, column=0, sticky="w", padx=20, pady=8)

        self.total_label = ctk.CTkLabel(sb_left, text="Net Total: LKR 0.00",
                                         font=ctk.CTkFont(family="Segoe UI", size=14, weight="bold"),
                                         text_color=theme.TEXT_ON_DARK)
        self.total_label.pack(anchor="w")

        disc_row = ctk.CTkFrame(sb_left, fg_color="transparent")
        disc_row.pack(anchor="w", pady=(6, 0))
        ctk.CTkLabel(disc_row, text="Manual Discount:",
                     text_color="#94A3B8",
                     font=ctk.CTkFont(family="Segoe UI", size=10)).pack(side="left")
        self.discount_mode_var = tk.StringVar(value="LKR")
        self.discount_mode_var.trace_add("write", lambda *a: self._update_payable_label())
        self.discount_mode_menu = ctk.CTkOptionMenu(
            disc_row, values=["LKR", "%"], variable=self.discount_mode_var,
            width=65, height=28, fg_color=theme.CHARCOAL_MED,
            button_color=theme.CHARCOAL_HOVER, text_color=theme.TEXT_ON_DARK,
            corner_radius=6, state="disabled",
            font=ctk.CTkFont(family="Segoe UI", size=10),
            dropdown_font=ctk.CTkFont(family="Segoe UI", size=10))
        self.discount_mode_menu.pack(side="left", padx=(8, 0))
        self.manual_discount_var = tk.StringVar(value="0")
        self.manual_discount_var.trace_add("write", lambda *a: self._update_payable_label())
        self.manual_discount_entry = ctk.CTkEntry(
            disc_row, textvariable=self.manual_discount_var, width=90, height=28,
            corner_radius=6, fg_color=theme.CHARCOAL_MED, text_color=theme.TEXT_ON_DARK,
            border_color=theme.BORDER_DARK, state="disabled",
            font=ctk.CTkFont(family="Segoe UI", size=11))
        self.manual_discount_entry.pack(side="left", padx=(6, 0))

        sb_right = ctk.CTkFrame(summary_bar, fg_color="transparent")
        sb_right.grid(row=0, column=1, sticky="e", padx=20, pady=10)

        self.payable_label = ctk.CTkLabel(
            sb_right, text="TOTAL: LKR 0.00",
            font=ctk.CTkFont(family="Segoe UI", size=20, weight="bold"),
            text_color=theme.SUCCESS_GREEN)
        self.payable_label.pack(anchor="e")

        styled_button(sb_right, "\u2714  CHECKOUT", self.checkout, kind="success",
                      width=200, height=42,
                      font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold")
                      ).pack(anchor="e", pady=(6, 0))

        # ── SECONDARY ACTION BUTTONS ─────────────────────────────────────────
        bottom_bar = ctk.CTkFrame(right_panel, fg_color=theme.BG_MAIN, corner_radius=0)
        bottom_bar.grid(row=3, column=0, sticky="ew", padx=10, pady=(4, 10))
        for col in range(5):
            bottom_bar.grid_columnconfigure(col, weight=1, uniform="bb")
        styled_button(bottom_bar, "\u23f8  Hold", self.hold_invoice, kind="secondary",
                      height=34, font=ctk.CTkFont(family="Segoe UI", size=10)
                      ).grid(row=0, column=0, sticky="ew", padx=(0, 3))
        styled_button(bottom_bar, "\u25b6  Resume", self.resume_invoice, kind="secondary",
                      height=34, font=ctk.CTkFont(family="Segoe UI", size=10)
                      ).grid(row=0, column=1, sticky="ew", padx=3)
        styled_button(bottom_bar, "\u21a9  Return", self.open_return_dialog, kind="danger",
                      height=34, font=ctk.CTkFont(family="Segoe UI", size=10)
                      ).grid(row=0, column=2, sticky="ew", padx=3)
        styled_button(bottom_bar, "\U0001f5a8  Reprint", self.open_reprint_dialog, kind="secondary",
                      height=34, font=ctk.CTkFont(family="Segoe UI", size=10)
                      ).grid(row=0, column=3, sticky="ew", padx=3)
        styled_button(bottom_bar, "\u2297  Void Sale", self.open_void_dialog, kind="danger",
                      height=34, font=ctk.CTkFont(family="Segoe UI", size=10)
                      ).grid(row=0, column=4, sticky="ew", padx=(3, 0))

        # Track which entry box had focus last (for phone scanner routing)
        self._mark_focus("search")

        # ── KEYBOARD SHORTCUTS ───────────────────────────────────────────────
        # Industry-standard POS keyboard shortcuts for speed:
        #   F1          → focus search box (most common action)
        #   F2          → proceed to checkout
        #   F3          → hold invoice
        #   F4          → resume held invoice
        #   Delete      → remove selected cart line
        #   Escape      → clear search box, refocus search
        #   + / =       → increment qty on selected cart line by 1
        #   - / _       → decrement qty on selected cart line by 1
        #   F5          → refresh quick-add tiles
        self.after(100, self._setup_keyboard_shortcuts)

    # ── KEYBOARD SHORTCUT HANDLERS ───────────────────────────────────────────

    def _setup_keyboard_shortcuts(self) -> None:
        """Binds POS shortcuts to the root window safely (avoiding CTkBaseClass.bind_all).
        Guards all actions so they only execute if POSScreen is currently visible."""
        try:
            root = self.winfo_toplevel()
        except Exception:
            return

        def _pos_only(fn):
            def handler(event=None):
                if not self.winfo_ismapped():
                    return None
                return fn()
            return handler

        root.bind("<F1>", _pos_only(lambda: self.search_entry.focus_set()), add="+")
        root.bind("<F2>", _pos_only(lambda: self.checkout()), add="+")
        root.bind("<F3>", _pos_only(lambda: self.hold_invoice()), add="+")
        root.bind("<F4>", _pos_only(lambda: self.resume_invoice()), add="+")
        root.bind("<Delete>", _pos_only(self._kb_delete), add="+")
        root.bind("<Escape>", _pos_only(self._kb_escape), add="+")
        root.bind("<equal>", _pos_only(lambda: self._kb_adjust_qty(+1)), add="+")
        root.bind("<plus>", _pos_only(lambda: self._kb_adjust_qty(+1)), add="+")
        root.bind("<KP_Add>", _pos_only(lambda: self._kb_adjust_qty(+1)), add="+")
        root.bind("<minus>", _pos_only(lambda: self._kb_adjust_qty(-1)), add="+")
        root.bind("<underscore>", _pos_only(lambda: self._kb_adjust_qty(-1)), add="+")
        root.bind("<KP_Subtract>", _pos_only(lambda: self._kb_adjust_qty(-1)), add="+")
        root.bind("<F5>", _pos_only(self._refresh_quick_items), add="+")

    def _kb_delete(self) -> None:
        """Delete key: remove the currently selected cart line — only fires
        when an entry box doesn't consume the Delete key itself (i.e. the
        cart tree has focus or no focused widget is an entry)."""
        try:
            focused = self.focus_get()
            if focused and str(focused).endswith(".entry"):
                return  # let Delete work normally inside text boxes
        except Exception:
            pass
        self.remove_selected_line()

    def _kb_escape(self) -> None:
        """Escape: clear the search box and re-focus it for the next scan."""
        self.search_var.set("")
        tree_clear(self.results_tree)
        self._search_results = []
        self.search_status_label.configure(text="")
        self.search_entry.focus_set()

    def _kb_adjust_qty(self, delta: int) -> None:
        """+ or - key: increment/decrement the quantity of the selected cart
        line by `delta`. Respects offer discounts (re-prices the line). The
        +/- keys are only wired here so they still type normally in entry
        boxes — the guard below catches that."""
        try:
            focused = self.focus_get()
            if focused and str(focused).endswith(".entry"):
                return  # let +/- type into text boxes normally
        except Exception:
            pass
        sel = self.cart_tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        if not (0 <= idx < len(self.cart)):
            return
        line = self.cart[idx]
        new_qty = max(1, line["qty"] + delta)
        p = self.conn.execute("SELECT category FROM products WHERE id=?", (line["product_id"],)).fetchone()
        category = p["category"] if p else None
        discount, offer_name = offers_module.line_discount_amount(
            self.conn, line["product_id"], category, new_qty, line["unit_price"], self._current_is_loyalty())
        line["qty"] = new_qty
        line["discount"] = discount
        line["offer_name"] = offer_name
        self.refresh_cart()
        # Re-select the same row after refresh
        if idx < len(self.cart):
            self.cart_tree.selection_set(str(idx))
            self.cart_tree.focus(str(idx))

    def on_show(self):
        if isinstance(self.app.conn, offline_sync.OfflineConnection) and not self.app.conn.is_online:
            pending = self.app.conn.pending_count
            self.offline_badge.configure(
                text=f"\u26a0 OFFLINE - {pending} queued, will sync automatically" if pending
                     else "\u26a0 OFFLINE - sales queue locally until reconnected"
            )
        else:
            self.offline_badge.configure(text="")

        # No dropdown to refresh any more - just make sure whoever was
        # attached to the sale (if not Walk-in) is still a real, active
        # customer before trusting that name for pricing/quick-items.
        if self.customer_var.get() != "Walk-in":
            still_active = self.conn.execute(
                "SELECT id FROM customers WHERE active=1 AND name=?", (self.customer_var.get(),)
            ).fetchone()
            if still_active is None:
                self.customer_var.set("Walk-in")

        categories = ["All categories"] + pos.list_categories(self.conn)
        self.category_menu.configure(values=categories)
        if self.category_var.get() not in categories:
            self.category_var.set("All categories")

        if self.app.logged_in:
            staff = self.conn.execute("SELECT name FROM staff WHERE id=?", (self.app.current_staff_id,)).fetchone()
            self.cashier_label.configure(text=staff["name"] if staff else "Unknown",
                                          text_color=theme.TEAL)
        else:
            self.cashier_label.configure(text="Not logged in",
                                          text_color="#94A3B8")


        # The checkout discount (LKR or %) is Admin/Owner only - re-checked
        # every time this screen shows, since login/logout happens from the
        # sidebar and app.py's refresh_current_frame() re-runs on_show()
        # right after (see the comment there). A plain cashier gets both
        # controls disabled and any leftover value cleared, rather than a
        # discount silently surviving past the Admin who set it logging out.
        discount_state = "normal" if self._is_admin() else "disabled"
        self.discount_mode_menu.configure(state=discount_state)
        self.manual_discount_entry.configure(state=discount_state)
        if not self._is_admin():
            self.manual_discount_var.set("0")

        self._refresh_quick_items()
        self._update_customer_found_label()
        self.customer_suggestion_box.suppress_next_change()
        self.customer_lookup_var.set("")
        # Most USB/Bluetooth barcode scanners are "keyboard wedge" devices -
        # they just type the code + Enter into whatever field has focus, no
        # driver needed. Focusing the search box here means a cashier can
        # scan the moment this screen appears without clicking into it first.
        self.search_entry.focus_set()

    def _selected_customer_row(self):
        name = self.customer_var.get()
        row = self.conn.execute("SELECT * FROM customers WHERE name=?", (name,)).fetchone()
        return row

    def _current_is_loyalty(self) -> bool:
        return customers_module.is_loyalty_member(self._selected_customer_row())

    def _current_role(self) -> str | None:
        if not self.app.logged_in:
            return None
        row = self.conn.execute(
            "SELECT role FROM staff WHERE id=?", (self.app.current_staff_id,)
        ).fetchone()
        return row["role"] if row else None

    def _is_owner(self) -> bool:
        return self._current_role() == "owner"

    def _is_admin(self) -> bool:
        """True when the logged-in person may use this screen's manager buttons
        (SCREEN_PRIVILEGE["pos"] in permissions.py - the Owner can change who has it)."""
        return self.app.logged_in and permissions_module.can(
            self.conn, self.app.current_staff_id, permissions_module.SCREEN_PRIVILEGE["pos"])

    def _on_customer_changed(self):
        self._update_customer_found_label()
        self._reprice_cart()
        self._refresh_quick_items()

    def _update_customer_found_label(self):
        """Keeps the "suitable place" the matched name shows in - right
        next to the phone-number box, inline - in sync with customer_var,
        whichever of the (several) ways it can change just happened: a
        successful phone lookup, a held invoice being resumed with its
        own customer, or this screen resetting a no-longer-active
        customer back to Walk-in in on_show(). No separate loyalty tag
        alongside it any more - loyalty status is still tracked
        internally (_current_is_loyalty(), used for offer pricing), it
        just isn't its own label on screen. The phone number shows
        alongside the name too - looked up fresh from the customer's own
        record (not the lookup box, which is cleared right after a
        successful identify_customer()) so it's right even when the
        customer got attached some other way, like resuming a held
        invoice."""
        name = self.customer_var.get()
        if name == "Walk-in":
            self.customer_found_label.configure(text="Walk-in", text_color=theme.TEXT_MUTED)
            return
        row = self._selected_customer_row()
        phone = row["phone"] if row is not None else ""
        points = loyalty_module.balance(self.conn, row["id"] ) if row is not None else 0
        identity = f"→ {name} ({phone})" if phone else f"→ {name}"
        text = f"{identity}  |  {points:,} pts"
        self.customer_found_label.configure(text=text, text_color=theme.SUCCESS_GREEN)

    def _reprice_cart(self):
        """Recompute every cart line's offer discount for whichever
        customer is now selected - a loyalty-only offer switches on/off
        with them, so a line added before the customer was identified
        needs re-pricing too, not just lines added afterward. Leaves qty
        and unit_price alone; only the discount/offer_name can change."""
        if not self.cart:
            return
        is_loyalty = self._current_is_loyalty()
        for line in self.cart:
            p = self.conn.execute("SELECT category FROM products WHERE id=?", (line["product_id"],)).fetchone()
            category = p["category"] if p else None
            discount, offer_name = offers_module.line_discount_amount(
                self.conn, line["product_id"], category, line["qty"], line["unit_price"], is_loyalty)
            line["discount"] = discount
            line["offer_name"] = offer_name
        self.refresh_cart()

    def identify_customer(self, raw_text: str):
        """The one way a customer gets attached to a sale - a phone number
        IS their loyalty ID (see customers.py), so this single box does
        what used to take a separate name dropdown plus a separate "Find"
        button. Looks the number up, sets customer_var to their name
        (which shows it in customer_found_label and re-prices the cart via
        _on_customer_changed), and offers to register them on the spot if
        the number doesn't match anyone yet. Clearing the box and pressing
        Enter puts the sale back to an anonymous Walk-in one."""
        phone = (raw_text or "").strip()
        if not phone:
            self.customer_var.set("Walk-in")
            return

        row = customers_ext.find_by_member_code(self.conn, phone)   # 3.0: member card QR / number
        if row is not None:
            self.customer_var.set(row["name"])
            return
        row = customers_module.find_customer_by_phone(self.conn, phone)
        if row is None:
            self.customer_found_label.configure(text="Not found", text_color=theme.DANGER_RED)
            if not messagebox.askyesno(
                "No loyalty account found",
                f"No loyalty customer is registered with the phone number '{phone}'.\n\n"
                "Register them now?",
            ):
                return
            row = open_customer_registration_dialog(
                self, self.conn, prefill_phone=phone, allow_credit_limit=self._is_admin())
            if row is None:
                return  # cashier cancelled the registration dialog

        self.customer_var.set(row["name"])
        self.customer_suggestion_box.suppress_next_change()
        self.customer_lookup_var.set("")
        self.customer_lookup_entry.focus_set()

    def _refresh_quick_items(self):
        for w in self.quick_items_frame.winfo_children():
            w.destroy()
        # A loyalty customer's own most-bought items make a more useful
        # quick-add list than the shop-wide top sellers once one's been
        # identified at checkout - falls back to the shop-wide list for a
        # Walk-in sale, or a loyalty customer with no purchase history yet.
        #
        # "Top sellers" is a ROLLING window (days=30 below), not a fixed
        # snapshot - every call to this method re-runs best_sellers/
        # customer_top_items against the database as of right now, so the
        # list naturally shifts as sales happen and the 30-day window
        # moves forward. This already runs every time it plausibly needs
        # to (screen open, customer identified/cleared, price tier
        # changed) - that refresh-on-relevant-change behaviour must keep
        # working; don't replace it with something that only computes the
        # list once and caches it.
        customer_row = self._selected_customer_row()
        rows = []
        # 8 (not 12) at 4 per row - two rows instead of three. Enough to
        # be a genuinely quick tap for the handful of things that come up
        # most, without eating the vertical space a third row took.
        quick_items_shown = 8
        if customer_row is not None and customers_module.is_loyalty_member(customer_row):
            rows = reports.customer_top_items(self.conn, customer_row["id"], top_n=quick_items_shown)
        if not rows:
            rows = reports.best_sellers(self.conn, days=30, top_n=quick_items_shown)
        tier_field = {"cash": "cash_price", "credit": "credit_price", "wholesale": "wholesale_price"}[self.tier_var.get()]
        cols = 4
        for i, r in enumerate(rows):
            product_id = r["product_id"]
            p = self.conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
            if p is None:
                continue
            price = p[tier_field]
            name_short = p["name_en"][:18] + ("…" if len(p["name_en"]) > 18 else "")
            btn = styled_button(
                self.quick_items_frame,
                f"{name_short}\nLKR {price:,.2f}",
                lambda pid=product_id: self._quick_add(pid), kind="secondary",
                font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"), height=56,
            )
            btn.grid(row=i // cols, column=i % cols, padx=3, pady=3, sticky="nsew")
        for c in range(cols):
            self.quick_items_frame.grid_columnconfigure(c, weight=1)

    def _quick_add(self, product_id: int):
        p = self.conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        if p is None:
            return
        tier_field = {"cash": "cash_price", "credit": "credit_price", "wholesale": "wholesale_price"}[self.tier_var.get()]
        unit_price = p[tier_field]
        discount, offer_name = offers_module.line_discount_amount(
            self.conn, product_id, p["category"], 1.0, unit_price, self._current_is_loyalty())
        self.cart.append({"product_id": product_id, "name": p["name_en"], "qty": 1.0, "unit_price": unit_price,
                           "discount": discount, "offer_name": offer_name})
        self.refresh_cart()

    def handle_phone_scan(self, code: str) -> dict:
        """Called from the phone-scanner's own background HTTP thread
        (see mobile_scan.MobileScanServer) - never the Tkinter thread, so
        this opens its own database connection rather than touching
        self.conn, and hands the actual UI update back to the main thread
        via .after() instead of touching any widget here directly.
        Routing to a specific box (_route_scanned_code) happens over
        there, on the main thread; this only needs its own DB lookup for
        the immediate "added"/"unknown" reply shown on the phone itself,
        which is right for the overwhelmingly common case (a product
        barcode) even though _route_scanned_code might land the code
        somewhere other than the cart if a different box has the cursor."""
        conn = db_module.get_conn(self.app.db_path)
        try:
            product, _qty = catalog_ext.lookup_scan(conn, code)
        finally:
            conn.close()
        self.after(0, lambda: self._route_scanned_code(code))
        return {"name": product["name_en"], "added": True} if product is not None else {"unknown": True}

    def _mark_focus(self, name: str) -> None:
        """Called by every box's own <FocusIn>/<Button-1>/<KeyRelease>
        binding to record which one most recently had a click or
        keystroke land in it - the fallback _current_focus_target (below)
        uses if Tk's own focus_get() can't be matched to one of these
        boxes at the exact moment a scan arrives."""
        self._last_focused_input = name

    def _current_focus_target(self) -> str:
        """Which of this screen's own boxes a scan should land in, checked
        FRESH at the moment the scan arrives via Tkinter's own
        focus_get(), rather than trusted from _last_focused_input's cached
        <FocusIn>-binding value. That cached flag turned out not to be
        reliable enough to trust on its own - cashiers reported a scan
        landing in the barcode box even right after clicking into the
        search box, which means that click's <FocusIn> either didn't fire
        or fired too late/was overwritten before the scan arrived. Asking
        Tk directly "which widget actually has the keyboard cursor right
        now" sidesteps that entirely, since it's the same live truth Tk
        itself uses to decide where a keystroke would go.

        focus_get() usually returns a CTkEntry's own small internal entry
        widget rather than the CTkEntry object itself, so this can't just
        compare focus_get()'s result to self.search_entry etc. directly -
        instead it compares Tk's own widget PATH NAMES (e.g.
        ".!ctkframe.!ctkentry.!entry"), which is a plain string and is
        always exactly the parent's path plus ".something" for any
        descendant, no matter what CustomTkinter's internal wrapper
        structure looks like. That sidesteps needing to guess whether
        some internal widget's own .master attribute actually points back
        to the CTkEntry we created, the way SuggestionBox's click/focus
        checks above do - a guess that isn't safe to make twice over."""
        try:
            focused = self.focus_get()
        except Exception:  # noqa: BLE001 - focus_get() can raise mid-teardown/dialog-transition
            focused = None
        if focused is not None:
            focused_path = str(focused)
            for widget, name in (
                (self.cart_add_barcode_entry, "barcode"),
                (self.cart_add_name_entry, "name"),
                (self.customer_lookup_entry, "customer"),
                (self.search_entry, "search"),
            ):
                widget_path = str(widget)
                if focused_path == widget_path or focused_path.startswith(widget_path + "."):
                    return name
        # Nothing on this screen currently has the focus at all (e.g. the
        # very first scan right after this screen opened, before clicking
        # anywhere, or the desktop window not being the active window at
        # all right now) - fall back to whichever box a click or
        # keystroke most recently landed in (see the <Button-1>/
        # <KeyRelease> bindings added alongside each box's <FocusIn>
        # above), defaulting to "search" if that's never fired either.
        return getattr(self, "_last_focused_input", "search")

    def _route_scanned_code(self, code: str) -> None:
        """Where a scan from the ONE linked phone scanner actually lands -
        whichever of this screen's own boxes currently has the keyboard
        cursor (_current_focus_target, above), the same way a real USB/
        Bluetooth barcode scanner would just type into whatever's
        focused. Defaults to the search box, since on_show focuses it the
        moment this screen opens - so scanning right after walking up to
        the till, before clicking anywhere, shows the match in the results
        table above rather than adding anything on its own (see
        do_search)."""
        target = self._current_focus_target()
        if target == "barcode":
            self.cart_add_barcode_var.set(code)
            self.add_item_by_barcode()
        elif target == "name":
            self.cart_add_name_var.set(code)
            self.add_item_by_name()
        elif target == "customer":
            self.customer_lookup_var.set(code)
            self.identify_customer(code)
        else:
            self.search_var.set(code)
            self.do_search()

    def open_phone_scanner_dialog(self):
        if getattr(self.app, "mobile_scan_server", None) is None:
            self.app.mobile_scan_server = mobile_scan.MobileScanServer(self.handle_phone_scan)
        server = self.app.mobile_scan_server
        # The background scanner server is shared by the whole app (one
        # phone, one connection, whichever screen is using it) - Inventory's
        # "Add / Scan Item" -> "Scan with Phone" (and any other screen using
        # _open_phone_capture_dialog) borrows it for a while and points
        # on_scan at itself, then hands it back when done. If THIS dialog
        # is opened when the server already existed (created by one of
        # those screens first, not by POS), the `is None` check above never
        # runs, so on_scan could still be pointed at whatever that other
        # screen left it as (its own placeholder, say) instead of this
        # screen's handle_phone_scan - a scan would silently do nothing at
        # all here (no fill-in for search/add-by-barcode, nothing routed by
        # _route_scanned_code) with no error shown anywhere, exactly the
        # "linked but scanning doesn't do anything here anymore" symptom
        # reported. Setting it here unconditionally, every time this dialog
        # opens, makes the till reclaim its own scanner regardless of what
        # any other screen did with it beforehand.
        server.on_scan = self.handle_phone_scan
        if not server.running:
            try:
                server.start()
            except OSError as e:
                messagebox.showerror("Could not start phone scanner", str(e))
                return

        dialog = ctk.CTkToplevel(self)
        dialog.title("Link Phone Scanner")
        fit_dialog(dialog, 400, 700)
        dialog.configure(fg_color=theme.BG_LIGHT)
        # Deliberately NOT dialog.grab_set() - this used to be modal, which
        # silently broke the cursor-routing feature this dialog itself
        # describes ("click into whichever box you want a scan to fill"):
        # a grab traps every click inside the dialog, so the cashier
        # physically couldn't click into the customer/name/search boxes
        # behind it to change where a scan should land - whatever box was
        # focused before the dialog opened (almost always "Add item -
        # barcode", the box used most) was the only place a scan could
        # ever go, no matter what the phone actually scanned next. Leaving
        # it non-modal lets the cashier click other boxes on the POS
        # screen while this stays open (or leave it open the whole shift -
        # it's just a QR code and a pairing code, nothing on it needs to
        # block the rest of the till). Clicking the main window brings it
        # to the front like any other ordinary window, exactly as needed
        # to click into a POS box; clicking the dialog again (or its
        # taskbar entry) brings the QR/pairing code back if it's needed
        # again.

        # Scrollable, same reasoning as the POS screen itself: this has a
        # fair amount stacked vertically (QR code, address, pairing code,
        # two blocks of instructions) and a resizable Toplevel is easy to
        # leave too short on a smaller screen with nothing below the fold
        # reachable otherwise.
        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True)

        ctk.CTkLabel(body, text="Scan this with your phone's camera app", font=ctk.CTkFont(size=13, weight="bold"),
                     text_color=theme.NAVY_DARK).pack(pady=(16, 6))

        try:
            from PIL import Image
            import io
            png_bytes = mobile_scan.generate_qr_png_bytes(server.url)
            qr_img = Image.open(io.BytesIO(png_bytes))
            ctk_qr = ctk.CTkImage(light_image=qr_img, dark_image=qr_img, size=(220, 220))
            ctk.CTkLabel(body, image=ctk_qr, text="").pack(pady=6)
        except Exception:
            pass  # the URL/code below still work even if the QR image can't be rendered here

        ctk.CTkLabel(body, text="or open this address in the phone's browser:",
                     text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11)).pack(pady=(6, 0))
        ctk.CTkLabel(body, text=server.url, font=ctk.CTkFont(size=13, weight="bold"),
                     text_color=theme.ACCENT_BLUE).pack(pady=(0, 12))

        ctk.CTkLabel(body, text="Then enter this pairing code once on the phone:",
                     text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11)).pack()
        ctk.CTkLabel(body, text=server.pairing_code, font=ctk.CTkFont(size=30, weight="bold"),
                     text_color=theme.NAVY_DARK).pack(pady=(2, 14))

        warning_card = ctk.CTkFrame(body, fg_color=theme.CARD_BG_ALT, corner_radius=8)
        warning_card.pack(fill="x", padx=20, pady=(0, 10))
        ctk.CTkLabel(
            warning_card,
            text="The FIRST time you open that address, the phone will warn "
                 "\"Connection not private\" / \"Not Secure\" - that's expected, not a "
                 "problem: it's this PC talking to your phone directly, not the "
                 "internet. On Android/Chrome tap Advanced, then \"Proceed\". On "
                 "iPhone/Safari tap Show Details, then \"visit this website\". You "
                 "only need to do this once per phone.\n\n"
                 "Also, the FIRST time this Phone Scanner screen is opened on this "
                 "PC, Windows itself may pop up \"Windows Defender Firewall has "
                 "blocked some features of this app\" (it may appear behind this "
                 "window - check the taskbar if nothing seems to happen). Click "
                 "\"Allow access\", with both Private and Public networks ticked. "
                 "Until that's allowed, the phone can't reach this PC at all, and "
                 "every scan attempt will simply fail to connect no matter how good "
                 "the barcode looks - this only needs doing once, ever, on this PC.",
            text_color=theme.TEXT_DARK, font=ctk.CTkFont(size=11), wraplength=320, justify="left",
        ).pack(padx=12, pady=10)

        ctk.CTkLabel(
            body,
            text="Both devices must be on the same Wi-Fi. Once linked, this is the only "
                 "scanner button this screen needs: a scan lands wherever the cursor "
                 "already is - the search box, the barcode/name boxes above the "
                 "checkout list, or the customer phone box - exactly like typing it "
                 "there yourself would. Click into whichever box you want a scan to "
                 "fill before scanning; with nothing clicked into yet it goes to the "
                 "search box by default, which adds an exact barcode match straight to "
                 "the cart. Scans keep landing wherever the cursor is even while this "
                 "window is closed - close it and keep ringing up items at the same "
                 "time.",
            text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11), wraplength=320, justify="left",
        ).pack(padx=20, pady=(0, 14))

        def stop_server():
            server.stop()
            dialog.destroy()

        styled_button(dialog, "Unlink Phone Scanner", stop_server, kind="danger", width=200).pack(pady=(0, 16))

    def _selected_category(self) -> str | None:
        category = self.category_var.get()
        return None if category in ("", "All categories") else category

    def _on_search_changed(self, *_args) -> None:
        """Bound to search_var's and category_var's write trace, so this
        runs after every keystroke in the search box or every change of the
        category filter - the results list fills in live with whatever
        matches so far, instead of waiting for Enter or a click on
        "Search". No popup here even when nothing matches yet - a popup on
        every keystroke while someone is still mid-word would be unusable;
        do_search (Enter/Search/scanner) still shows one when a *finished*
        search comes up empty.

        Debounced rather than querying/rebuilding the results table on
        every single keystroke: a barcode scanner "types" a whole code
        (often 8-13 digits) far faster than anyone could by hand, and each
        one of those characters used to run its own synchronous DB query
        and full table rebuild right here - a burst of work that visibly
        lagged behind the actual, near-instant scan, which is what showed
        up as a scan seeming slow to register. <Return> (do_search, bound
        separately) always reads the fully-typed value directly and
        immediately, so accuracy never depends on this timer having
        fired - only the live preview's snappiness does."""
        self.search_status_label.configure(text="")  # a fresh keystroke/scan retires any stale "not found" line
        if self._search_debounce_id is not None:
            try:
                self.search_entry.after_cancel(self._search_debounce_id)
            except Exception:  # noqa: BLE001 - widget may already be gone during teardown
                pass
        self._search_debounce_id = self.search_entry.after(120, self._run_search_query)

    def _on_cart_add_changed(self, *_args) -> None:
        """Bound to both cart_add_barcode_var's and cart_add_name_var's
        write trace - retires any stale "Not found" line under the "Add
        item" row the moment either box's text changes at all (typing,
        deleting, a suggestion picked, or a fresh scan overwriting it),
        the same way _on_search_changed already does for the search box's
        own status line above. Unlike that one, there's no live results
        table to keep in sync here - add_item_by_barcode/add_item_by_name
        only look anything up once, on Enter/the Add button/a scan - so
        this needs no debounce, it's just clearing a label."""
        self.cart_add_status_label.configure(text="")

    def _run_search_query(self) -> None:
        self._search_debounce_id = None
        query = self.search_var.get().strip()
        category = self._selected_category()
        if not query and not category:
            self._search_results = []
            tree_clear(self.results_tree)
            return
        self._search_results = pos.search_products(self.conn, query, category=category)
        tree_clear(self.results_tree)
        for p in self._search_results:
            stock = pos.get_stock_on_hand(self.conn, p["id"])
            tree_insert(self.results_tree, (p["code"], p["name_en"], f"{p['cash_price']:.2f}", f"{stock:.0f}"),
                        iid=str(p["id"]))

    def do_search(self):
        """Run the search and show results. If exactly ONE product matches
        (typical for a barcode scan that produces a unique code), add it
        to the cart immediately — this is the standard behavior on all
        professional POS systems when a scanner lands in the search box.
        With multiple matches, show them in the results table for the
        cashier to pick from. With no match, show the not-found hint."""
        query = self.search_var.get().strip()
        if not query:
            self.search_status_label.configure(text="")
            return

        self._search_results = pos.search_products(self.conn, query, category=self._selected_category())

        # ── AUTO-ADD on exact / single match ────────────────────────────────
        # If the search yields exactly one result (overwhelmingly common for
        # a barcode scan), add it to the cart immediately and clear the box —
        # the cashier doesn't need to select it from the table first.
        if len(self._search_results) == 1:
            self._add_product_to_cart(self._search_results[0]["id"])
            self.search_var.set("")
            self.qty_var.set("1")
            self.search_status_label.configure(text="")
            tree_clear(self.results_tree)
            self._search_results = []
            return

        tree_clear(self.results_tree)
        for p in self._search_results:
            stock = pos.get_stock_on_hand(self.conn, p["id"])
            tree_insert(self.results_tree, (p["code"], p["name_en"], f"{p['cash_price']:.2f}", f"{stock:.0f}"),
                        iid=str(p["id"]))
        if not self._search_results:
            self.search_status_label.configure(
                text=f"Not found: '{query}' isn't in the catalog. If you just added this item, check "
                     "Inventory's Code column for the exact code and compare it with what you're "
                     "scanning/typing here - they must match exactly.",
            )
        else:
            self.search_status_label.configure(text="")

    def add_selected_to_cart(self):
        sel = self.results_tree.selection()
        if not sel:
            messagebox.showwarning("No item selected", "Search and select an item first.")
            return
        self._add_product_to_cart(int(sel[0]))

    def _cart_add_qty(self) -> float | None:
        """Shared quantity read for both add-item boxes: returns None (and
        shows the error itself) on anything invalid, so a caller can just
        bail out on a None result."""
        try:
            qty = float(self.cart_add_qty_var.get() or "1")
        except ValueError:
            messagebox.showerror("Invalid quantity", "Quantity must be a number.")
            return None
        if qty <= 0:
            messagebox.showerror("Invalid quantity", "Quantity must be greater than zero.")
            return None
        return qty

    def add_item_by_barcode(self):
        """The "Add item - barcode" box right above the checkout list: an
        exact-code lookup only (typed, scanned by a USB/BT scanner, or
        routed here by the linked phone scanner - see
        _route_scanned_code), at this row's shared quantity."""
        code = self.cart_add_barcode_var.get().strip()
        if not code:
            self.cart_add_status_label.configure(text="")
            return
        qty = self._cart_add_qty()
        if qty is None:
            return
        # 3.0: also understands pack barcodes (a case adds 12) and scale labels (weight inside).
        product, per_scan = catalog_ext.lookup_scan(self.conn, code)
        if product is not None and per_scan != 1.0:
            qty = round(qty * per_scan, 3)
        if product is None:
            # A quiet inline line, not a popup - see cart_add_status_label's
            # own comment above for why a blocking dialog here would stall
            # every scan after this one during a continuous scanning run.
            self.cart_add_status_label.configure(text=f"Not found: no product matches barcode '{code}'.")
            return
        gs1 = expiry_module.parse_gs1(code)   # 3.2: the item's own QR code says it has expired
        if gs1 and gs1.get("expiry") and gs1["expiry"] < date.today().isoformat():
            if not messagebox.askyesno(
                    "Expired item",
                    f"The QR code on this {product['name_en']} says it expired on {gs1['expiry']}.\n\n"
                    "Do not sell expired food. Add it to the bill anyway?", icon="warning"):
                self.cart_add_status_label.configure(text=f"Not added: {product['name_en']} expired {gs1['expiry']}.")
                self.cart_add_barcode_var.set("")
                return
        self.cart_add_status_label.configure(text="")
        self._add_product_to_cart(product["id"], qty, gs1=gs1)
        self.cart_add_barcode_var.set("")
        self.cart_add_qty_var.set("1")
        self.cart_add_barcode_entry.focus_set()

    def add_item_by_name(self):
        """The "Add item - or item name" box right above the checkout
        list: a name/code search, same matching do_search() uses - exactly
        one match adds straight to the cart at this row's quantity; more
        than one drops the matches into the results list at the top of the
        screen (leaving the quantity for the cashier to apply after
        picking one there, since a single number can't be presumed to
        apply to whichever of several different items they end up
        choosing)."""
        query = self.cart_add_name_var.get().strip()
        if not query:
            self.cart_add_status_label.configure(text="")
            return
        qty = self._cart_add_qty()
        if qty is None:
            return

        matches = pos.search_products(self.conn, query, category=self._selected_category())
        if len(matches) == 1:
            self.cart_add_status_label.configure(text="")
            self._add_product_to_cart(matches[0]["id"], qty)
            self.cart_add_name_var.set("")
            self.cart_add_qty_var.set("1")
            self.cart_add_name_entry.focus_set()
            return
        if not matches:
            # Quiet inline line rather than a popup - same reasoning as
            # add_item_by_barcode just above.
            self.cart_add_status_label.configure(text=f"Not found: no product matches '{query}'.")
            return
        self.cart_add_status_label.configure(text="")

        self.search_var.set(query)
        self.do_search()
        self.cart_add_name_var.set("")
        messagebox.showinfo(
            "Multiple matches",
            f"{len(matches)} products match '{query}' - pick the right one from the results list above.",
        )

    def _add_item_from_whichever_box_has_text(self):
        """The single shared "Add" button next to the barcode/name pair -
        prefers the barcode box (an exact code is unambiguous) when both
        somehow have text, otherwise uses whichever one does."""
        if self.cart_add_barcode_var.get().strip():
            self.add_item_by_barcode()
        elif self.cart_add_name_var.get().strip():
            self.add_item_by_name()

    def _add_product_from_suggestion(self, entry: ctk.CTkEntry):
        """Returns a SuggestionBox on_select callback for either add-item
        box: picking a suggestion is already an unambiguous, specific
        product, so this adds it directly at the row's current quantity
        rather than re-running a fresh search on the display text."""
        def _select(product_row: sqlite3.Row) -> None:
            qty = self._cart_add_qty()
            if qty is None:
                return
            self._add_product_to_cart(product_row["id"], qty)
            self.cart_add_qty_var.set("1")
            entry.focus_set()
        return _select

    def _ask_pack_price(self, product, choices) -> float | None:
        """3.3: packs of this item are on the shelf at more than one printed
        price (old and new stock). Ask which price is on the pack in the
        customer's hand - one tap. None = cancelled."""
        win = ctk.CTkToplevel(self)
        win.title("Which price is on the pack?")
        win.configure(fg_color=theme.BG_LIGHT)
        win.grab_set()
        picked = {"price": None}
        ctk.CTkLabel(win, text=f"{product['name_en']}\nWhich price is printed on the customer's pack?",
                     font=("Segoe UI", 15, "bold"), justify="left").pack(padx=20, pady=(16, 10), anchor="w")

        def choose(price):
            picked["price"] = price
            win.destroy()
        for c in choices:
            styled_button(win, c["label"], lambda pr=c["price"]: choose(pr),
                          kind="primary" if c is choices[-1] else "secondary").pack(fill="x", padx=20, pady=4)
        styled_button(win, "Cancel", win.destroy, kind="secondary").pack(pady=(10, 16))
        win.bind("<Escape>", lambda _e: win.destroy())
        self.wait_window(win)
        return picked["price"]

    def _add_product_to_cart(self, product_id: int, qty: float | None = None, gs1: dict | None = None):
        """Shared by the manual 'select a result + Add to Cart' flow, an
        exact-barcode scan into the search box, and the code/barcode box
        right above the checkout list - all add the same way. qty defaults
        to whatever's in the search section's own Qty box when the caller
        doesn't have a quantity of its own to pass (so a scanner reading a
        multi-pack barcode there still respects a cashier-entered quantity
        if they typed one first)."""
        if qty is None:
            try:
                qty = float(self.qty_var.get())
            except ValueError:
                messagebox.showerror("Invalid quantity", "Quantity must be a number.")
                return
        p = self.conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        if p is None:
            return
        tier_field = {"cash": "cash_price", "credit": "credit_price", "wholesale": "wholesale_price"}[self.tier_var.get()]
        unit_price = p[tier_field]
        hints = {}
        name = p["name_en"]
        if gs1 and (gs1.get("lot") or gs1.get("expiry")):
            # the pack's own QR code says which batch it is (3.3)
            hints = {"expiry_hint": gs1.get("expiry"), "lot_hint": gs1.get("lot")}
        else:
            try:
                choices = pos.price_choices(self.conn, product_id, self.tier_var.get())
            except Exception:  # noqa: BLE001 - never block a sale over this
                choices = []
            if len(choices) > 1:
                price = self._ask_pack_price(p, choices)
                if price is None:
                    return
                hints = {"pack_price": price}
                unit_price = min(unit_price, price)
                name = f"{p['name_en']} (pack LKR {price:,.0f})"
            elif len(choices) == 1 and choices[0]["price"] < unit_price:
                unit_price = choices[0]["price"]     # every pack in stock shows a lower printed price
        try:   # 3.4: stock reserved for customer orders / nothing left -> offer a swap
            from ... import stock_ext
            from ...intelligence import insights_ext
            in_cart = sum(c["qty"] for c in self.cart if c["product_id"] == product_id)
            into_reserved = stock_ext.selling_into_reserved(self.conn, product_id, in_cart + qty)
            if into_reserved > 0 and stock_ext.reserved(self.conn, product_id) > 0 and not self.__dict__.get("_loading_order", False):
                if not messagebox.askyesno("Reserved stock", (
                        f"{into_reserved:g} of these are reserved for a customer order. Sell them anyway?")):
                    return
            if pos.get_stock_on_hand(self.conn, product_id) <= 0:
                subs = insights_ext.substitutes(self.conn, product_id)
                if subs:
                    self.cart_add_status_label.configure(text=(
                        f"{p['name_en']} shows no stock. Similar items in stock: "
                        + ", ".join(f"{x['name']} (LKR {x['price']:,.0f})" for x in subs)))
        except Exception:  # noqa: BLE001 - advice only, never block a sale
            pass
        discount, offer_name = offers_module.line_discount_amount(
            self.conn, product_id, p["category"], qty, unit_price, self._current_is_loyalty())
        self.cart.append({"product_id": product_id, "name": name, "qty": qty, "unit_price": unit_price,
                           "discount": discount, "offer_name": offer_name, **hints})
        self.refresh_cart()

    def refresh_cart(self):
        self._apply_customer_prices()
        try:   # 3.4: the bill in progress survives a crash or power cut (reliability.py)
            from ... import reliability
            reliability.save_cart(self.app.data_dir_for_recovery(), self.cart,
                                  {"customer": self.customer_var.get(), "tier": self.tier_var.get()})
        except Exception:  # noqa: BLE001
            pass
        tree_clear(self.cart_tree)
        total = 0.0
        total_qty = sum(line["qty"] for line in self.cart)
        for i, line in enumerate(self.cart):
            discount = line.get("discount", 0.0)
            line_total = line["qty"] * line["unit_price"] - discount
            total += line_total
            # A brief tooltip-style label isn't available on a plain
            # Treeview cell, so the offer's name only shows up as the
            # amount here - the offer that produced it is one glance away
            # on the Offers screen if a cashier or the Owner needs to
            # check "why did this get 15% off".
            discount_text = f"-{discount:.2f}" if discount else "-"
            tree_insert(
                self.cart_tree,
                (line["name"], line["qty"], f"{line['unit_price']:.2f}", discount_text, f"{line_total:.2f}"),
                iid=str(i),
            )
        # Update cart header badge with live item / qty count
        n = len(self.cart)
        if n == 0:
            badge = "🛒  CART  —  empty"
        elif total_qty == n:
            badge = f"🛒  CART  —  {n} item{'s' if n != 1 else ''}"
        else:
            badge = f"🛒  CART  —  {n} line{'s' if n != 1 else ''}, {total_qty:.0f} units"
        self.cart_hdr_label.configure(text=badge)
        # Scroll to last row so cashier sees the item just added
        if self.cart:
            self.cart_tree.see(str(len(self.cart) - 1))
        promo = self._promotion_preview()
        self.total_label.configure(text=f"Net Total: LKR {total - promo:,.2f}"
                                   + (f"   (promotions -{promo:,.2f})" if promo else ""))
        self._update_payable_label()

    def _manual_discount_amount(self, total: float) -> float:
        """Turns whatever's typed in the Admin-only discount box into an
        LKR amount off `total`, honoring whichever mode (flat LKR or %)
        is currently selected. Shared by the live Payable preview and the
        real calculation at checkout() so the two can never disagree -
        an invalid/blank box is silently treated as no discount rather
        than erroring here (checkout() does the actual validation before
        the sale is posted)."""
        try:
            raw = float(self.manual_discount_var.get() or "0")
        except ValueError:
            return 0.0
        if raw <= 0:
            return 0.0
        if self.discount_mode_var.get() == "%":
            return total * raw / 100.0
        return raw

    def _update_payable_label(self):
        """Keeps the "Payable" figure (Net Total minus the manual discount
        typed in beside it) live as either one changes, so a cashier sees
        the actual amount to collect before hitting Checkout rather than
        finding out only after confirming payment."""
        total = sum(line["qty"] * line["unit_price"] - line.get("discount", 0.0) for line in self.cart)
        promo = self._promotion_preview()
        total -= promo
        payable = max(0.0, total - self._manual_discount_amount(total))
        self.payable_label.configure(text=f"TOTAL: LKR {payable:,.2f}")
        display = getattr(self.app, "customer_display", None)
        if display is not None:
            try:
                display.show_cart(self.cart, payable, promo + sum(ln.get("discount", 0.0) for ln in self.cart))
            except Exception:  # the window was closed
                self.app.customer_display = None

    def _promotion_preview(self) -> float:
        """Savings from promotion rules (promotions_engine) for the cart as
        it stands - the same calculation checkout makes."""
        if not self.cart:
            return 0.0
        try:
            from ... import promotions_engine
            row = self._selected_customer_row() if hasattr(self, "customer_var") else None
            cid = row["id"] if row is not None else None
            lines = []
            for line in self.cart:
                p = self.conn.execute("SELECT category FROM products WHERE id=?", (line["product_id"],)).fetchone()
                lines.append(promotions_engine.Line(product_id=line["product_id"], qty=line["qty"],
                                                    unit_price=line["unit_price"],
                                                    category=p["category"] if p else None,
                                                    discount=line.get("discount", 0.0)))
            promotions_engine.evaluate(self.conn, lines, customer_id=cid,
                                       tier=loyalty_module.customer_tier(self.conn, cid))
            return round(sum(ln.extra for ln in lines), 2)
        except Exception:
            return 0.0

    def _apply_customer_prices(self):
        """A customer with special prices (Customers -> Special Prices) sees
        them on screen as soon as they are chosen; checkout charges the same
        prices (pos.create_invoice reads customer_prices too)."""
        row = self._selected_customer_row() if hasattr(self, "customer_var") else None
        cid = row["id"] if row is not None else None
        special = pos._customer_prices(self.conn, cid, [ln["product_id"] for ln in self.cart]) if cid else {}
        for line in self.cart:
            if line.get("price_override") is not None or line.get("pack_price") is not None:
                continue
            if line["product_id"] in special:
                line.setdefault("tier_price", line["unit_price"])
                line["unit_price"] = special[line["product_id"]]
            elif "tier_price" in line:
                line["unit_price"] = line.pop("tier_price")

    def change_selected_line_price(self):
        """Change the price of one line (damaged pack, price-match). Needs
        the sale.price_override permission or a manager's PIN, and a reason;
        both are kept on the invoice line."""
        sel = self.cart_tree.selection()
        if not sel:
            messagebox.showwarning("No line selected", "Select a line in the checkout list first.")
            return
        line = self.cart[int(sel[0])]
        new_price = simpledialog.askfloat("Change price", f"New unit price for {line['name']} (LKR):",
                                          parent=self, minvalue=0.0, initialvalue=line["unit_price"])
        if new_price is None:
            return
        reason = simpledialog.askstring("Reason", "Why is the price changed? (kept on the invoice)", parent=self)
        if not reason or not reason.strip():
            messagebox.showwarning("Reason needed", "A reason is needed to change a price.")
            return
        staff_id = self.app.current_staff_id
        if not permissions_module.can(self.conn, staff_id, "sale.price_override"):
            if not ask_manager_approval(self, self.conn, "sale.price_override", for_staff_id=staff_id,
                                        details=f"{line['name']}: {line['unit_price']:.2f} -> {new_price:.2f}"):
                return
        line.setdefault("list_price", line["unit_price"])
        line["unit_price"] = round(new_price, 2)
        line["price_override"] = round(new_price, 2)
        line["override_reason"] = reason.strip()
        self.refresh_cart()

    def _on_cart_line_selected(self):
        sel = self.cart_tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        if 0 <= idx < len(self.cart):
            self.cart_edit_qty_var.set(str(self.cart[idx]["qty"]))

    def remove_selected_line(self):
        sel = self.cart_tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        del self.cart[idx]
        self.cart_edit_qty_var.set("")
        self.refresh_cart()

    def update_selected_line_qty(self):
        """Changes the quantity of a line already sitting in the checkout
        list, without removing and re-adding it. Re-runs the same
        offer-discount calculation _add_product_to_cart does, since some
        offers scale with quantity."""
        sel = self.cart_tree.selection()
        if not sel:
            messagebox.showwarning("No line selected", "Select a line in the checkout list first.")
            return
        try:
            qty = float(self.cart_edit_qty_var.get())
        except ValueError:
            messagebox.showerror("Invalid quantity", "Quantity must be a number.")
            return
        if qty <= 0:
            messagebox.showerror("Invalid quantity", "Quantity must be greater than zero - "
                                                        "use Remove Selected Line to take an item off the sale.")
            return
        idx = int(sel[0])
        line = self.cart[idx]
        p = self.conn.execute("SELECT category FROM products WHERE id=?", (line["product_id"],)).fetchone()
        category = p["category"] if p else None
        discount, offer_name = offers_module.line_discount_amount(
            self.conn, line["product_id"], category, qty, line["unit_price"], self._current_is_loyalty())
        line["qty"] = qty
        line["discount"] = discount
        line["offer_name"] = offer_name
        self.cart_edit_qty_var.set("")
        self.refresh_cart()

    def clear_cart(self):
        self.cart = []
        self.cart_edit_qty_var.set("")
        self.manual_discount_var.set("0")
        self.refresh_cart()

    def checkout(self):
        if not self.cart:
            messagebox.showwarning("Empty cart", "Add at least one item before checking out.")
            return
        if not self.app.logged_in:
            messagebox.showwarning(
                "Not logged in", "Log in from the sidebar (Login / Open Day) before ringing up a sale."
            )
            return
        staff_id = self.app.current_staff_id
        customer_row = self._selected_customer_row()
        cart_lines = [pos.CartLine(product_id=c["product_id"], qty=c["qty"], discount=c.get("discount", 0.0),
                                   unit_price=c.get("price_override"), override_reason=c.get("override_reason", ""),
                                   pack_price=c.get("pack_price"), expiry_hint=c.get("expiry_hint"),
                                   lot_hint=c.get("lot_hint"))
                      for c in self.cart]
        net_total = sum(c["qty"] * c["unit_price"] - c.get("discount", 0.0) for c in self.cart)
        net_total -= self._promotion_preview()

        try:
            raw_discount = round(float(self.manual_discount_var.get() or "0"), 2)
        except ValueError:
            messagebox.showerror("Invalid discount", "Discount must be a number.")
            return
        if raw_discount < 0:
            messagebox.showerror("Invalid discount", "Discount can't be negative.")
            return
        discount_mode = self.discount_mode_var.get()
        if discount_mode == "%" and raw_discount > 100:
            messagebox.showerror("Invalid discount", "Discount % can't be more than 100.")
            return
        manual_discount = round(net_total * raw_discount / 100.0, 2) if discount_mode == "%" else raw_discount
        # Admin/Owner only, checked here too (not just the disabled entry
        # box) - the box only ever reaches this point non-zero if it was
        # left over from an Admin session, so this is a backstop, not the
        # main gate.
        if manual_discount > 0 and not self._is_admin():
            if not ask_manager_approval(self, self.conn, "sale.discount", for_staff_id=self.app.current_staff_id,
                                        details=f"discount LKR {manual_discount:,.2f}"):
                return
        if manual_discount > net_total + 1e-6:
            messagebox.showerror("Invalid discount", "Discount can't be more than the sale's total.")
            return
        discount_reason = ""
        if manual_discount > 0:
            # 3.0: the bill discount is stored on the invoice with its reason
            # (pos spreads it over the lines so returns refund the real price).
            discount_reason = simpledialog.askstring(
                "Discount reason", f"Reason for the LKR {manual_discount:,.2f} discount (kept on the invoice):",
                parent=self) or ""
            net_total = round(net_total - manual_discount, 2)

        try:
            redeem_points = int(self.loyalty_points_var.get().strip() or "0")
        except ValueError:
            messagebox.showerror("Invalid loyalty points", "Loyalty points must be a whole number.")
            return
        if redeem_points < 0:
            messagebox.showerror("Invalid loyalty points", "Loyalty points cannot be negative.")
            return
        voucher_code = self.voucher_code_var.get().strip() or None
        try:
            points_value, voucher_value = pos.quote_redemptions(
                self.conn, customer_row["id"] if customer_row else None, redeem_points, voucher_code,
                round(net_total, 2))
        except ValueError as e:
            messagebox.showerror("Points / voucher", str(e))
            return
        due_now = round(net_total - points_value - voucher_value, 2)

        payment_choice = self.payment_var.get()
        payments = None
        payment_type = payment_choice
        cash_paid = None
        if payment_choice == "split":
            payments = prompt_split_payment(self, due_now)
            if payments is None:
                return  # cashier cancelled the split-payment dialog
        elif payment_choice == "credit":
            cash_paid = 0.0
        elif payment_choice == "card":
            from ... import card_terminal   # 3.7: approval code from the terminal slip, when required
            if card_terminal.settings(self.conn)["require_approval"] and due_now > 0:
                code = simpledialog.askstring(
                    "Card payment", f"Charge LKR {due_now:,.2f} on the card terminal, then enter its approval code\n"
                    "(optionally / last 4 digits, e.g. 123456/4417):", parent=self)
                if code is None:
                    return
                problem = card_terminal.check_reference(self.conn, "card", code)
                if problem:
                    messagebox.showerror("Card approval code", problem)
                    return
                payments = [("card", due_now, code.strip().upper())]

        sale_kwargs = dict(
            staff_id=staff_id, cart=cart_lines, price_tier=self.tier_var.get(),
            payment_type=payment_type, customer_name=customer_row["name"] if customer_row else "Walk-in",
            customer_id=customer_row["id"] if customer_row else None, cash_paid=cash_paid, payments=payments,
            loyalty_points_redeem=redeem_points, voucher_code=voucher_code,
            bill_discount=manual_discount, discount_reason=discount_reason,
            apply_promotions=True,
        )
        warnings = pos.price_warnings(self.conn, cart_lines, self.tier_var.get())
        if warnings and not messagebox.askyesno(
                "Price check", "\n".join(warnings[:8]) + "\n\nContinue with this sale?", parent=self):
            return
        try:
            try:
                result = pos.create_invoice(self.conn, **sale_kwargs)
            except pos.PriceRuleError as e:
                if not permissions_module.can(self.conn, staff_id, "sale.below_cost") and not ask_manager_approval(
                        self, self.conn, "sale.below_cost", for_staff_id=staff_id, details=str(e)[:200]):
                    return
                result = pos.create_invoice(self.conn, price_approved=True, **sale_kwargs)
        except pos.InsufficientStockError as e:
            messagebox.showerror("Insufficient stock", str(e))
            return
        except customers_module.CreditLimitExceededError as e:
            messagebox.showerror("Credit limit exceeded", str(e))
            return
        except ValueError as e:
            messagebox.showerror("Cannot complete sale", str(e))
            return

        self.loyalty_points_var.set("0")
        self.voucher_code_var.set("")
        display = getattr(self.app, "customer_display", None)
        if display is not None:
            try:
                display.show_change(result.cash_paid, result.balance)
            except Exception:
                self.app.customer_display = None

        # ── POST-SALE: save receipt then show cash-tendered / confirmation ──
        try:
            receipt_path = receipts_module.save_receipt(self.conn, result.invoice_id)
        except Exception:
            receipt_path = None
        if printing_module.is_configured():
            print_receipt_for(self, self.conn, result.invoice_id)
        order_id = self.__dict__.get("_order_to_close")
        if order_id:   # 3.4: this bill was a customer order - release its reservation
            try:
                from ... import stock_ext
                stock_ext.close_order(self.conn, order_id, invoice_id=result.invoice_id)
            except ValueError:
                pass
            self._order_to_close = None
        self._show_sale_complete(result, manual_discount, payment_choice, receipt_path)
        self.clear_cart()
        tree_clear(self.results_tree)
        self.customer_suggestion_box.suppress_next_change()
        self.customer_lookup_var.set("")
        self.customer_var.set("Walk-in")
        self._refresh_quick_items()

    def _show_sale_complete(self, result, manual_discount: float, payment_choice: str, receipt_path) -> None:
        """Professional post-checkout dialog.
        - For CASH: shows total, lets cashier enter amount tendered, displays
          change in large green text — updated live as they type.
        - For all other payments: a clean confirmation card with invoice#,
          total, and a 'Next Customer' button to dismiss.
        Uses a Toplevel (not messagebox) so it can be styled properly."""
        payable = result.net_total

        dialog = ctk.CTkToplevel(self)
        dialog.title("Sale Complete")
        dialog.configure(fg_color=theme.CHARCOAL_DARK)
        fit_dialog(dialog, 420, 380 if payment_choice == "cash" else 280)
        dialog.grab_set()
        dialog.resizable(False, False)

        # Header
        hdr = ctk.CTkFrame(dialog, fg_color=theme.SUCCESS_GREEN, corner_radius=0, height=52)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        ctk.CTkLabel(hdr, text="✔  SALE COMPLETE",
                     font=ctk.CTkFont(family="Segoe UI", size=15, weight="bold"),
                     text_color="#FFFFFF").pack(expand=True)

        body = ctk.CTkFrame(dialog, fg_color=theme.CHARCOAL_MED, corner_radius=0)
        body.pack(fill="both", expand=True, padx=0, pady=0)

        # Invoice details
        info_row = ctk.CTkFrame(body, fg_color="transparent")
        info_row.pack(fill="x", padx=24, pady=(16, 0))
        ctk.CTkLabel(info_row, text=f"Invoice:  {result.invoice_no}",
                     font=ctk.CTkFont(family="Segoe UI", size=11),
                     text_color="#94A3B8").pack(side="left")
        if manual_discount > 0:
            ctk.CTkLabel(info_row, text=f"  |  Discount: LKR {manual_discount:,.2f}",
                         font=ctk.CTkFont(family="Segoe UI", size=11),
                         text_color="#94A3B8").pack(side="left")

        # Total payable (large)
        ctk.CTkLabel(body, text=f"LKR {payable:,.2f}",
                     font=ctk.CTkFont(family="Segoe UI", size=32, weight="bold"),
                     text_color=theme.SUCCESS_GREEN).pack(pady=(8, 0))
        ctk.CTkLabel(body, text=f"Payment: {payment_choice.upper()}",
                     font=ctk.CTkFont(family="Segoe UI", size=11),
                     text_color="#64748B").pack()

        if payment_choice == "cash":
            # CASH TENDERED section
            ctk.CTkFrame(body, height=1, fg_color="#334155", corner_radius=0).pack(fill="x", padx=20, pady=(12, 8))

            ctk.CTkLabel(body, text="Amount Tendered  (LKR):",
                         font=ctk.CTkFont(family="Segoe UI", size=11),
                         text_color="#94A3B8").pack(anchor="w", padx=24)

            tendered_var = tk.StringVar()
            tendered_entry = ctk.CTkEntry(body, textvariable=tendered_var,
                                          width=200, height=42, corner_radius=8,
                                          font=ctk.CTkFont(family="Segoe UI", size=18, weight="bold"),
                                          fg_color=theme.CHARCOAL_DARK, text_color=theme.TEXT_ON_DARK,
                                          border_color=theme.TEAL, border_width=2)
            tendered_entry.pack(pady=(4, 0))
            tendered_entry.focus_set()

            change_label = ctk.CTkLabel(body, text="Change:  LKR 0.00",
                                         font=ctk.CTkFont(family="Segoe UI", size=20, weight="bold"),
                                         text_color="#64748B")
            change_label.pack(pady=(10, 0))

            def _update_change(*_):
                try:
                    given = float(tendered_var.get() or "0")
                    change = given - payable
                    if change >= 0:
                        change_label.configure(
                            text=f"Change:  LKR {change:,.2f}",
                            text_color=theme.SUCCESS_GREEN)
                    else:
                        change_label.configure(
                            text=f"Short by:  LKR {abs(change):,.2f}",
                            text_color=theme.DANGER_RED)
                except ValueError:
                    change_label.configure(text="Change:  LKR 0.00", text_color="#64748B")

            tendered_var.trace_add("write", _update_change)
            tendered_entry.bind("<Return>", lambda e: dialog.destroy())

        btn_row = ctk.CTkFrame(body, fg_color="transparent")
        btn_row.pack(fill="x", padx=24, pady=(16, 20))
        styled_button(btn_row, "→  Next Customer", dialog.destroy, kind="success",
                      width=180, height=40,
                      font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold")).pack(side="right")
        if receipt_path:
            ctk.CTkLabel(btn_row, text=f"Receipt: {receipt_path.name if hasattr(receipt_path, 'name') else str(receipt_path)}",
                         font=ctk.CTkFont(family="Segoe UI", size=9),
                         text_color="#475569", wraplength=220).pack(side="left")

        dialog.wait_window()

    def hold_invoice(self):
        if not self.cart:
            messagebox.showwarning("Empty cart", "Nothing to hold.")
            return
        if not self.app.logged_in:
            messagebox.showwarning("Not logged in", "Log in from the sidebar before holding a cart.")
            return
        staff_id = self.app.current_staff_id
        customer_row = self._selected_customer_row()
        cart_lines = [pos.CartLine(product_id=c["product_id"], qty=c["qty"], discount=c.get("discount", 0.0),
                                   pack_price=c.get("pack_price"), expiry_hint=c.get("expiry_hint"),
                                   lot_hint=c.get("lot_hint"))
                      for c in self.cart]
        try:
            pos.hold_cart(self.conn, staff_id=staff_id, cart=cart_lines, price_tier=self.tier_var.get(),
                           customer_id=customer_row["id"] if customer_row else None)
        except ValueError as e:  # e.g. offline_sync.OfflineWriteBlocked - this till can't reach the Main Till
            messagebox.showwarning("Can't hold this cart right now", str(e))
            return
        messagebox.showinfo("Held", "Cart held. Use 'Resume Held' to bring it back later.")
        self.clear_cart()

    def resume_invoice(self):
        held = pos.list_held_invoices(self.conn)
        if not held:
            messagebox.showinfo("No held invoices", "There are no held invoices right now.")
            return

        dialog = ctk.CTkToplevel(self)
        dialog.title("Resume Held Invoice")
        fit_dialog(dialog, 460, 320)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        tree = make_treeview(dialog, ["Held At", "Customer", "Note"],
                              {"Held At": 150, "Customer": 140, "Note": 140})
        tree.master_frame.pack(fill="both", expand=True, padx=12, pady=12)
        for h in held:
            tree_insert(tree, (h["held_at"], h["customer_name"], h["note"] or ""), iid=str(h["id"]))

        def do_resume():
            sel = tree.selection()
            if not sel:
                return
            held_id = int(sel[0])
            cart_lines, tier, customer_id = pos.resume_held_invoice(self.conn, held_id)
            self.tier_var.set(tier)
            if customer_id:
                crow = customers_module.get_customer(self.conn, customer_id)
                if crow:
                    self.on_show()
                    self.customer_var.set(crow["name"])
            # Re-price fresh rather than trusting the flat discount amount
            # stored when this was held - an offer may have started,
            # ended, or been switched off in the meantime, exactly like
            # _reprice_cart above.
            is_loyalty = self._current_is_loyalty()
            tier_field = {"cash": "cash_price", "credit": "credit_price", "wholesale": "wholesale_price"}[tier]
            new_cart = []
            for line in cart_lines:
                p = self.conn.execute("SELECT * FROM products WHERE id=?", (line.product_id,)).fetchone()
                if p is None:
                    continue
                unit_price = p[tier_field]
                hints = {k: getattr(line, k) for k in ("pack_price", "expiry_hint", "lot_hint")
                         if getattr(line, k) is not None}
                name = p["name_en"]
                if line.pack_price is not None:
                    unit_price = min(unit_price, line.pack_price)
                    name = f"{p['name_en']} (pack LKR {line.pack_price:,.0f})"
                discount, offer_name = offers_module.line_discount_amount(
                    self.conn, line.product_id, p["category"], line.qty, unit_price, is_loyalty)
                new_cart.append({"product_id": line.product_id, "name": name, "qty": line.qty,
                                  "unit_price": unit_price, "discount": discount, "offer_name": offer_name, **hints})
            self.cart = new_cart
            pos.delete_held_invoice(self.conn, held_id)
            self.refresh_cart()
            dialog.destroy()

        styled_button(dialog, "Resume Selected", do_resume, kind="primary").pack(pady=10)

    def open_return_dialog(self):
        dialog = ctk.CTkToplevel(self)
        dialog.title("Return / Refund")
        fit_dialog(dialog, 500, 460)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        ctk.CTkLabel(dialog, text="Invoice No:", text_color=theme.TEXT_DARK).pack(anchor="w", padx=16, pady=(16, 0))
        inv_row = ctk.CTkFrame(dialog, fg_color="transparent")
        inv_row.pack(fill="x", padx=16)
        inv_var = tk.StringVar()
        ctk.CTkEntry(inv_row, textvariable=inv_var, width=200).pack(side="left")

        tree = make_treeview(dialog, ["Item", "Returnable Qty", "Unit Price"],
                              {"Item": 230, "Returnable Qty": 120, "Unit Price": 100})
        tree.master_frame.pack(fill="both", expand=True, padx=16, pady=10)

        state = {"invoice_id": None, "items": []}

        def load():
            inv = self.conn.execute(
                "SELECT id FROM invoices WHERE invoice_no=? AND voided=0", (inv_var.get().strip(),)
            ).fetchone()
            if not inv:
                messagebox.showerror("Not found", "No such invoice (or it was voided).")
                return
            state["invoice_id"] = inv["id"]
            state["items"] = pos.returnable_items(self.conn, inv["id"])
            tree_clear(tree)
            for it in state["items"]:
                tree_insert(tree, (it["name_en"], f"{it['returnable_qty']:.2f}", f"{it['unit_price']:.2f}"),
                            iid=str(it["invoice_item_id"]))
            if not state["items"]:
                messagebox.showinfo("Nothing left to return", "Every line on this invoice is already fully returned.")

        styled_button(inv_row, "Load Invoice", load, kind="secondary").pack(side="left", padx=8)

        qty_row = ctk.CTkFrame(dialog, fg_color="transparent")
        qty_row.pack(fill="x", padx=16, pady=6)
        ctk.CTkLabel(qty_row, text="Return qty (selected line):", text_color=theme.TEXT_DARK).pack(side="left")
        return_qty_var = tk.StringVar(value="1")
        ctk.CTkEntry(qty_row, textvariable=return_qty_var, width=80).pack(side="left", padx=8)

        reason_row = ctk.CTkFrame(dialog, fg_color="transparent")
        reason_row.pack(fill="x", padx=16, pady=4)
        ctk.CTkLabel(reason_row, text="Reason:", text_color=theme.TEXT_DARK).pack(side="left")
        reason_var = tk.StringVar()
        ctk.CTkEntry(reason_row, textvariable=reason_var, width=260).pack(side="left", padx=8)

        def do_return():
            sel = tree.selection()
            if not sel or state["invoice_id"] is None:
                messagebox.showwarning("Select a line", "Load an invoice and select a line to return.")
                return
            item_id = int(sel[0])
            item = next((it for it in state["items"] if it["invoice_item_id"] == item_id), None)
            if item is None:
                return
            try:
                qty = float(return_qty_var.get())
            except ValueError:
                messagebox.showerror("Invalid quantity", "Enter a number.")
                return
            if qty <= 0 or qty > item["returnable_qty"] + 1e-6:
                messagebox.showerror("Invalid quantity", f"Max returnable is {item['returnable_qty']:.2f}.")
                return
            if not self._is_admin() and not ask_manager_approval(
                    dialog, self.conn, "sale.return", for_staff_id=self.app.current_staff_id,
                    details=f"return on invoice {inv_var.get().strip()}"):
                return
            try:
                refund = pos.return_items(
                    self.conn, state["invoice_id"], [(item["product_id"], item["batch_id"], qty)],
                    reason=reason_var.get().strip(), staff_id=self.app.current_staff_id,
                )
            except ValueError as e:
                messagebox.showerror("Can't process this return", str(e))
                return
            note = self.conn.execute(
                "SELECT note_no FROM credit_notes WHERE invoice_id=? ORDER BY id DESC LIMIT 1", (state["invoice_id"],)
            ).fetchone()
            messagebox.showinfo("Returned", f"Refunded LKR {refund:,.2f}"
                                + (f" - credit note {note['note_no']}" if note else ""))
            load()

        styled_button(dialog, "Process Return", do_return, kind="danger").pack(pady=14)

    def open_reprint_dialog(self):
        """Re-saves and re-opens the receipt file for any past invoice by
        its invoice number - covers a first print that failed, was closed
        before Ctrl+P, or a customer asking for a copy later. Works for a
        voided invoice too - the receipt just reflects whatever the
        invoice record still says, same as build_receipt_text always did."""
        dialog = ctk.CTkToplevel(self)
        dialog.title("Reprint Receipt")
        fit_dialog(dialog, 380, 170)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        ctk.CTkLabel(dialog, text="Invoice No:", text_color=theme.TEXT_DARK).pack(anchor="w", padx=16, pady=(16, 0))
        inv_row = ctk.CTkFrame(dialog, fg_color="transparent")
        inv_row.pack(fill="x", padx=16, pady=(0, 10))
        inv_var = tk.StringVar()
        entry = ctk.CTkEntry(inv_row, textvariable=inv_var, width=220)
        entry.pack(side="left")
        entry.focus_set()

        def do_reprint():
            inv = self.conn.execute(
                "SELECT id FROM invoices WHERE invoice_no=?", (inv_var.get().strip(),)
            ).fetchone()
            if not inv:
                messagebox.showerror("Not found", "No invoice with that number.")
                return
            print_receipt_for(dialog, self.conn, inv["id"], duplicate=True)
            messagebox.showinfo("Reprinted", "Duplicate receipt sent for printing.")
            dialog.destroy()

        entry.bind("<Return>", lambda e: do_reprint())
        styled_button(dialog, "Reprint", do_reprint, kind="primary").pack(pady=(4, 16))

    def open_void_dialog(self):
        """Fully reverses a completed sale - restores its stock and undoes
        any credit-account charge it made (pos.void_invoice does the
        actual work). Unlike Return/Refund, which can take back just some
        of an invoice's items, this cancels the whole sale outright and
        can't itself be undone - so it's Owner-only and needs a reason
        typed in, logged to the audit trail like every other Owner-only
        action in this app."""
        if not self._is_owner() and not ask_manager_approval(
                self, self.conn, "sale.void", for_staff_id=self.app.current_staff_id,
                details="open void dialog", owner_only=True):
            return

        dialog = ctk.CTkToplevel(self)
        dialog.title("Void Sale")
        fit_dialog(dialog, 440, 320)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        ctk.CTkLabel(dialog, text="Invoice No:", text_color=theme.TEXT_DARK).pack(anchor="w", padx=16, pady=(16, 0))
        inv_row = ctk.CTkFrame(dialog, fg_color="transparent")
        inv_row.pack(fill="x", padx=16)
        inv_var = tk.StringVar()
        ctk.CTkEntry(inv_row, textvariable=inv_var, width=200).pack(side="left")

        summary_label = ctk.CTkLabel(dialog, text="", text_color=theme.TEXT_DARK, justify="left")
        summary_label.pack(anchor="w", padx=16, pady=(12, 0))

        state = {"invoice_id": None, "invoice_no": None}

        def load():
            inv = self.conn.execute(
                "SELECT * FROM invoices WHERE invoice_no=?", (inv_var.get().strip(),)
            ).fetchone()
            state["invoice_id"] = None
            if not inv:
                messagebox.showerror("Not found", "No invoice with that number.")
                summary_label.configure(text="")
                return
            if inv["voided"]:
                messagebox.showinfo("Already voided", "This invoice was already voided.")
                summary_label.configure(text="")
                return
            state["invoice_id"] = inv["id"]
            state["invoice_no"] = inv["invoice_no"]
            summary_label.configure(
                text=f"Date: {inv['datetime']}\nCustomer: {inv['customer_name']}\n"
                     f"Net total: LKR {inv['net_total']:,.2f}"
            )

        styled_button(inv_row, "Load Invoice", load, kind="secondary").pack(side="left", padx=8)

        reason_row = ctk.CTkFrame(dialog, fg_color="transparent")
        reason_row.pack(fill="x", padx=16, pady=(20, 4))
        ctk.CTkLabel(reason_row, text="Reason:", text_color=theme.TEXT_DARK).pack(side="left")
        reason_var = tk.StringVar()
        ctk.CTkEntry(reason_row, textvariable=reason_var, width=260).pack(side="left", padx=8)

        def do_void():
            if state["invoice_id"] is None:
                messagebox.showwarning("Load an invoice", "Load a valid, not-already-voided invoice first.")
                return
            if not reason_var.get().strip():
                messagebox.showwarning("Reason required", "Enter a reason for voiding this sale.")
                return
            if not messagebox.askyesno(
                "Void this sale?",
                f"This reverses invoice {state['invoice_no']} completely - its stock is restored and "
                "any credit charge it made is undone. This cannot be undone. Continue?",
            ):
                return
            pos.void_invoice(self.conn, state["invoice_id"], staff_id=self.app.current_staff_id,
                             reason=reason_var.get().strip())
            audit.record(
                self.conn, actor_staff_id=self.app.current_staff_id, action="invoice.void",
                details=f"{state['invoice_no']} - {reason_var.get().strip()}",
            )
            messagebox.showinfo("Voided", f"Invoice {state['invoice_no']} has been voided.")
            dialog.destroy()

        styled_button(dialog, "Void Sale", do_void, kind="danger").pack(pady=14)


from .customers_screen import open_customer_registration_dialog  # noqa: E402,F401  (used at run time)
