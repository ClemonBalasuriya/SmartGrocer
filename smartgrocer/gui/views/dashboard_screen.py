"""Till screens: DashboardScreen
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
# Dashboard
# --------------------------------------------------------------------------- #

class DashboardScreen(BaseScreen):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("📊 Executive Dashboard", subtitle="Real-time overview of today's trading activity and KPI metrics")

        # Everything below goes in a scrollable frame so smaller screens
        # can still reach every section without cutting anything off.
        body = ctk.CTkScrollableFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=0, pady=0)

        # ---- Section: KPI Cards -------------------------------------------
        section_label = ctk.CTkLabel(body, text="KEY PERFORMANCE INDICATORS",
                                      font=ctk.CTkFont(size=10, weight="bold"),
                                      text_color=theme.TEXT_MUTED)
        section_label.pack(anchor="w", padx=16, pady=(14, 6))

        self.cards_frame = ctk.CTkFrame(body, fg_color="transparent")
        self.cards_frame.pack(fill="x", padx=12, pady=(0, 6))
        self.card_labels: dict[str, ctk.CTkLabel] = {}

        # (key, label, icon, accent_color)
        specs = [
            ("today_sales_total",       "Today's Sales",          "💰", theme.TEAL),
            ("today_invoice_count",      "Invoices Today",         "🧾", theme.INFO_BLUE),
            ("today_gross_margin_pct",   "Gross Margin %",         "📊", theme.SUCCESS_GREEN),
            ("low_stock_count",          "Low Stock Alerts",       "📦", theme.ACCENT_AMBER),
            ("expiring_within_7_days",   "Expiring in 7 Days",     "⏰", theme.DANGER_RED),
            ("historical_waste_value_lkr","Total Waste (LKR)",     "♻️",  theme.TEXT_MUTED),
        ]
        for i, (key, label, icon, accent) in enumerate(specs):
            card = ctk.CTkFrame(self.cards_frame, corner_radius=12, fg_color=theme.CARD_BG,
                                border_width=1, border_color=theme.BORDER)
            card.grid(row=i // 3, column=i % 3, padx=8, pady=8, sticky="nsew")
            self.cards_frame.grid_columnconfigure(i % 3, weight=1)

            # Coloured top accent strip
            ctk.CTkFrame(card, height=4, fg_color=accent, corner_radius=0).pack(fill="x")

            inner = ctk.CTkFrame(card, fg_color="transparent")
            inner.pack(fill="both", padx=16, pady=(10, 14))

            icon_row = ctk.CTkFrame(inner, fg_color="transparent")
            icon_row.pack(fill="x")
            ctk.CTkLabel(icon_row, text=icon, font=ctk.CTkFont(size=20)).pack(side="left")
            ctk.CTkLabel(icon_row, text=label, font=ctk.CTkFont(size=11),
                         text_color=theme.TEXT_MUTED).pack(side="left", padx=(8, 0))

            value_lbl = ctk.CTkLabel(inner, text="—",
                                      font=ctk.CTkFont(family="Segoe UI", size=28, weight="bold"),
                                      text_color=accent)
            value_lbl.pack(anchor="w", pady=(6, 0))
            self.card_labels[key] = value_lbl

        # ---- Section: Top Seller ------------------------------------------
        top_row = ctk.CTkFrame(body, fg_color="transparent")
        top_row.pack(fill="x", padx=12, pady=(4, 8))
        ts_card = ctk.CTkFrame(top_row, corner_radius=12, fg_color=theme.CARD_BG,
                                border_width=1, border_color=theme.BORDER)
        ts_card.pack(fill="x")
        ts_inner = ctk.CTkFrame(ts_card, fg_color="transparent")
        ts_inner.pack(fill="x", padx=16, pady=12)
        ctk.CTkLabel(ts_inner, text="🏆  TOP SELLER (30 days)",
                     font=ctk.CTkFont(size=10, weight="bold"), text_color=theme.TEXT_MUTED).pack(side="left")
        self.top_seller_label = ctk.CTkLabel(ts_inner, text="—",
                                              font=ctk.CTkFont(size=14, weight="bold"),
                                              text_color=theme.CHARCOAL_DARK)
        self.top_seller_label.pack(side="left", padx=(16, 0))

        # ---- Section: Insights -------------------------------------------
        ctk.CTkLabel(body, text="SMART INSIGHTS",
                     font=ctk.CTkFont(size=10, weight="bold"),
                     text_color=theme.TEXT_MUTED).pack(anchor="w", padx=16, pady=(8, 6))

        insights_frame = ctk.CTkFrame(body, corner_radius=12, fg_color=theme.CARD_BG,
                                       border_width=1, border_color=theme.BORDER)
        insights_frame.pack(fill="x", padx=12, pady=(0, 10))
        self.insights_container = ctk.CTkFrame(insights_frame, fg_color="transparent")
        self.insights_container.pack(fill="x", padx=12, pady=12)

        # ---- Section: Ask AI ---------------------------------------------
        ctk.CTkLabel(body, text="ASK AI ASSISTANT",
                     font=ctk.CTkFont(size=10, weight="bold"),
                     text_color=theme.TEXT_MUTED).pack(anchor="w", padx=16, pady=(8, 6))

        ask_frame = ctk.CTkFrame(body, corner_radius=12, fg_color=theme.CARD_BG,
                                  border_width=1, border_color=theme.BORDER)
        ask_frame.pack(fill="x", padx=12, pady=(0, 10))

        ask_hdr = ctk.CTkFrame(ask_frame, fg_color=theme.CHARCOAL_DARK, corner_radius=0)
        ask_hdr.pack(fill="x")
        ctk.CTkLabel(ask_hdr,
                     text="💬  Ask a question about your shop's data",
                     font=ctk.CTkFont(size=12, weight="bold"),
                     text_color=theme.TEXT_ON_DARK).pack(anchor="w", padx=14, pady=10)

        ask_body = ctk.CTkFrame(ask_frame, fg_color="transparent")
        ask_body.pack(fill="x", padx=14, pady=10)
        ctk.CTkLabel(
            ask_body,
            text='Try: "What do I need to buy?"  ·  "What is fast moving?"  ·  '
                 '"What promotion should I give?"  ·  "How much did I sell today?"',
            font=ctk.CTkFont(size=11), text_color=theme.TEXT_MUTED, wraplength=900, justify="left",
        ).pack(anchor="w", pady=(0, 8))
        ask_row = ctk.CTkFrame(ask_body, fg_color="transparent")
        ask_row.pack(fill="x")
        self.ask_entry = ctk.CTkEntry(ask_row, placeholder_text="Type your question here - English or සිංහල...",
                                       height=38, corner_radius=8, border_color=theme.BORDER)
        self.ask_entry.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self.ask_entry.bind("<Return>", lambda _event: self.ask_question())
        self.ask_btn = styled_button(ask_row, "  Ask  ", self.ask_question, kind="primary",
                                      height=38, width=90)
        self.ask_btn.pack(side="left")

        # Answer card - hidden until a question is answered
        self.ask_answer_card = ctk.CTkFrame(ask_body, corner_radius=8, fg_color=theme.BG_MAIN)
        self.ask_answer_accent = ctk.CTkFrame(self.ask_answer_card, width=4, fg_color=theme.TEAL,
                                               corner_radius=0)
        self.ask_answer_accent.pack(side="left", fill="y")
        ask_answer_inner = ctk.CTkFrame(self.ask_answer_card, fg_color="transparent")
        ask_answer_inner.pack(side="left", fill="both", expand=True, padx=(12, 14), pady=12)
        self.ask_answer_icon = ctk.CTkLabel(ask_answer_inner, text="",
                                             font=ctk.CTkFont(size=16), text_color=theme.TEXT_DARK)
        self.ask_answer_icon.pack(side="left", anchor="n", padx=(0, 10))
        self.ask_answer_label = ctk.CTkLabel(
            ask_answer_inner, text="", font=ctk.CTkFont(size=12), text_color=theme.TEXT_DARK,
            wraplength=820, justify="left", anchor="w",
        )
        self.ask_answer_label.pack(side="left", fill="both", expand=True)
        # Not packed here on purpose - shown for the first time in ask_question()/done().

        # ---- Bottom action row -------------------------------------------
        btn_row = ctk.CTkFrame(body, fg_color="transparent")
        btn_row.pack(fill="x", padx=12, pady=(0, 16))
        styled_button(btn_row, "↺  Refresh", self.refresh, kind="secondary",
                      height=36).pack(side="left", padx=(0, 8))
        styled_button(btn_row, "⚠  Rebuild Demo Data", self.rebuild_demo_data,
                      kind="danger", height=36).pack(side="left")



    def on_show(self):
        self.refresh()

    def refresh(self):
        kpis = reports.dashboard_kpis(self.conn)
        self.card_labels["today_sales_total"].configure(text=f"{kpis['today_sales_total']:,.0f}")
        self.card_labels["today_invoice_count"].configure(text=str(kpis["today_invoice_count"]))
        self.card_labels["today_gross_margin_pct"].configure(text=f"{kpis['today_gross_margin_pct']}%")
        self.card_labels["low_stock_count"].configure(text=str(kpis["low_stock_count"]))
        self.card_labels["expiring_within_7_days"].configure(text=str(kpis["expiring_within_7_days"]))
        self.card_labels["historical_waste_value_lkr"].configure(text=f"{kpis['historical_waste_value_lkr']:,.0f}")
        self.top_seller_label.configure(text=f"Top seller (30d): {kpis['top_seller_30d'] or '-'}")

        for w in self.insights_container.winfo_children():
            w.destroy()

        cards = rag_insights.dashboard_insights(self.conn)
        try:   # 3.2: expired stock still on the shelf comes first
            gone = waste_module.summary(self.conn)
            if gone["count"]:
                cards = [{"kind": "expiry", "text": (
                    f"{gone['count']} expired batch(es) are still in stock (LKR {gone['value']:,.0f} at cost). "
                    "Take them off the shelf today: Inventory > Expired Stock.")}] + list(cards)
        except Exception:  # noqa: BLE001 - an alert must never break the dashboard
            pass
        try:   # 3.7: subscription licence reminder (selling never stops)
            from ... import cloud_sync
            if cloud_sync.is_configured(self.conn):
                lic = cloud_sync.licence_status(self.conn)
                if lic["state"] in ("grace", "expired", "invalid") or (lic["state"] == "active" and lic.get("days_left", 99) <= 14):
                    cards = [{"kind": "warning", "text": "SmartGrocer licence: " + lic["message"]}] + list(cards)
        except Exception:  # noqa: BLE001
            pass
        try:   # 3.3: shelf checks (older packs behind newer, two prices, till signals)
            sh = shelf_module.summary(self.conn)
            if sh["count"]:
                cards = list(cards)
                cards.insert(1 if cards and cards[0].get("kind") == "expiry" else 0, {"kind": "stock", "text": (
                    f"{sh['count']} item(s) to check on the shelf (older packs behind newer ones, or two printed "
                    f"prices{', ' + str(sh['till_signals']) + ' flagged by the till' if sh['till_signals'] else ''}). "
                    "Inventory > Shelf Check.")})
        except Exception:  # noqa: BLE001
            pass

        # Kind → action hint mapping for actionable insight types
        _action_hints = {
            "expiry":   "→  Open Promotions & Expiry screen to apply discounts",
            "stock":    "→  Open Inventory and use Receive Stock (GRN) to reorder",
            "festival": "→  Build stock of Snacks, Beverages, Bakery & Dairy now",
        }
        # Kind → human-readable badge label
        _kind_labels = {
            "festival": "🎉 UPCOMING FESTIVAL",
            "expiry":   "⏰ EXPIRY ALERT",
            "stock":    "📦 LOW STOCK",
            "ok":       "✅ ALL CLEAR",
        }

        for card in cards:
            icon, accent = theme.insight_style(card["kind"])
            kind_label = _kind_labels.get(card["kind"], card["kind"].upper())

            # Split text into title (first sentence) + body (rest)
            raw_text = card["text"]
            dot_idx = raw_text.find(". ")
            if dot_idx > 0 and dot_idx < 120:
                title_text = raw_text[: dot_idx + 1]
                body_text = raw_text[dot_idx + 2 :]
            else:
                title_text = raw_text
                body_text = ""

            row = ctk.CTkFrame(
                self.insights_container, corner_radius=10,
                fg_color=theme.BG_LIGHT,
                border_width=1, border_color=theme.BORDER,
            )
            row.pack(fill="x", pady=5)

            # Thick colored left accent stripe
            ctk.CTkFrame(row, width=6, fg_color=accent, corner_radius=0).pack(side="left", fill="y")

            inner = ctk.CTkFrame(row, fg_color="transparent")
            inner.pack(side="left", fill="both", expand=True, padx=(14, 16), pady=12)

            # Top row: icon + kind badge (right-aligned)
            top_row = ctk.CTkFrame(inner, fg_color="transparent")
            top_row.pack(fill="x")
            ctk.CTkLabel(
                top_row, text=icon,
                font=ctk.CTkFont(size=18), text_color=accent,
            ).pack(side="left", padx=(0, 8))
            ctk.CTkLabel(
                top_row, text=kind_label,
                font=ctk.CTkFont(family="Segoe UI", size=9, weight="bold"),
                text_color=accent,
            ).pack(side="right")

            # Title line (bold)
            ctk.CTkLabel(
                inner, text=title_text,
                font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
                text_color=theme.TEXT_DARK,
                wraplength=760, justify="left", anchor="w",
            ).pack(fill="x", pady=(4, 0))

            # Body text (smaller, if there is any)
            if body_text:
                ctk.CTkLabel(
                    inner, text=body_text,
                    font=ctk.CTkFont(family="Segoe UI", size=11),
                    text_color=theme.TEXT_MUTED,
                    wraplength=760, justify="left", anchor="w",
                ).pack(fill="x", pady=(2, 0))

            # Action hint for actionable card types
            hint = _action_hints.get(card["kind"])
            if hint:
                ctk.CTkLabel(
                    inner, text=hint,
                    font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
                    text_color=accent,
                    anchor="w",
                ).pack(anchor="w", pady=(6, 0))

    def ask_question(self):
        question = self.ask_entry.get().strip()
        if not question:
            return
        self.ask_btn.configure(state="disabled", text="Thinking...")

        def work():
            # This runs on a background thread (see run_in_background's
            # docstring) - sqlite3 connections can't cross threads, so this
            # opens its own rather than reusing self.conn. Reusing self.conn
            # here previously raised "SQLite objects created in a thread can
            # only be used in that same thread" on every single question,
            # which is what made the Ask-a-question box look completely
            # broken - it wasn't the RAG logic, it was this thread handoff.
            conn = db_module.get_conn(self.app.db_path)
            try:
                # 3.4: Sinhala and English (falls back to the English question box)
                from ...intelligence import assistant
                return assistant.answer(conn, question)
            finally:
                conn.close()

        def show_answer(text: str, kind: str):
            icon, accent = theme.insight_style(kind)
            self.ask_answer_icon.configure(text=icon)
            self.ask_answer_accent.configure(fg_color=accent)
            self.ask_answer_label.configure(text=text)
            if not self.ask_answer_card.winfo_ismapped():
                self.ask_answer_card.pack(fill="x", padx=16, pady=(10, 14))

        def done(result: dict):
            self.ask_btn.configure(state="normal", text="Ask")
            show_answer(result["text"], result["intent"] or "unmatched")

        def on_error(exc: Exception):
            self.ask_btn.configure(state="normal", text="Ask")
            show_answer(f"Sorry, something went wrong answering that: {exc}", "error")

        run_in_background(self, work, done, on_error)

    def rebuild_demo_data(self):
        if not messagebox.askyesno(
            "Rebuild demo data",
            "This deletes all current data (sales, stock, invoices) and regenerates the "
            "~9-month synthetic dataset. Use this to reset the demo, not on a shop's real data. Continue?",
        ):
            return
        from ... import data_generator
        self.app.conn.close()
        data_generator.build_demo_database()
        self.app.conn = db_module.get_conn()
        messagebox.showinfo("Done", "Synthetic demo data rebuilt.")
        self.refresh()

