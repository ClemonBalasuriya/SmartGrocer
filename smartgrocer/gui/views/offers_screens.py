"""Till screens: OffersScreen, PromoRulesScreen, LoyaltyScreen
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
from .common import _codes_for_ids, _product_ids_from_codes  # noqa: F401

# --------------------------------------------------------------------------- #
# Offers (manual, staff-created discounts - see offers.py)
# --------------------------------------------------------------------------- #

class OffersScreen(BaseScreen):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("🎁 Promotional Offers & Discounts", subtitle="Configure percentage or fixed-amount discounts across products or categories")
        ctk.CTkLabel(
            self, text="Discounts staff set up on purpose - a product or a whole category, for "
                        "everyone or for loyalty members only. Applied automatically at checkout.\n"
                        "(For automatic near-expiry clearance discounts instead, see Promotions & Expiry.)",
            text_color=theme.TEXT_MUTED, font=ctk.CTkFont(size=11), justify="left",
        ).pack(anchor="w", padx=12, pady=(0, 8))

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12)
        styled_button(top, "Refresh", self.refresh, kind="secondary").pack(side="left")
        styled_button(top, "New Offer", self.open_add_dialog, kind="primary").pack(side="left", padx=8)
        styled_button(top, "Turn Off Selected", self.deactivate_selected, kind="danger").pack(side="left", padx=8)

        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12, pady=10)
        self.tree = make_treeview(
            tree_frame, ["Name", "Applies To", "Discount", "For", "Starts", "Ends", "Active"],
            {"Name": 150, "Applies To": 170, "Discount": 80, "For": 90, "Starts": 90, "Ends": 90, "Active": 60},
        )
        self.tree.master_frame.pack(fill="both", expand=True)

    def on_show(self):
        self.refresh()

    def refresh(self):
        tree_clear(self.tree)
        for o in offers_module.list_offers(self.conn):
            applies_to = o["product_name"] if o["product_id"] else f"Category: {o['category']}"
            for_ = "Loyalty only" if o["scope"] == offers_module.SCOPE_LOYALTY else "Everyone"
            tree_insert(
                self.tree,
                (o["name"], applies_to, f"{o['discount_pct']:g}%", for_,
                 o["start_date"] or "-", o["end_date"] or "-", "Yes" if o["active"] else "No"),
                iid=str(o["id"]),
            )

    def _selected_offer_id(self):
        sel = self.tree.selection()
        return int(sel[0]) if sel else None

    def deactivate_selected(self):
        offer_id = self._selected_offer_id()
        if offer_id is None:
            messagebox.showwarning("Select an offer", "Select an offer in the list first.")
            return
        if not messagebox.askyesno(
            "Turn off offer",
            "Turn this offer off? It stops applying at checkout immediately - the offer itself "
            "stays on record (not deleted), so it can be reviewed or turned back on later.",
        ):
            return
        offers_module.set_active(self.conn, offer_id, False)
        self.refresh()

    def open_add_dialog(self):
        dialog = ctk.CTkToplevel(self)
        dialog.title("New Offer")
        fit_dialog(dialog, 420, 620)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True)

        ctk.CTkLabel(body, text="Offer name:").pack(anchor="w", padx=16, pady=(14, 0))
        name_var = tk.StringVar()
        ctk.CTkEntry(body, textvariable=name_var, width=340).pack(padx=16)

        ctk.CTkLabel(body, text="Applies to:").pack(anchor="w", padx=16, pady=(12, 0))
        target_kind_var = tk.StringVar(value="One product")
        ctk.CTkOptionMenu(body, values=["One product", "Whole category"], variable=target_kind_var,
                           width=340).pack(padx=16)

        products = self.conn.execute("SELECT id, name_en FROM products WHERE active=1 ORDER BY name_en").fetchall()
        product_names = [p["name_en"] for p in products]
        product_var = tk.StringVar(value=product_names[0] if product_names else "")
        product_menu = SearchableDropdown(body, values=product_names or ["(no products)"],
                                           variable=product_var, width=340, label="Product")
        product_menu.pack(padx=16, pady=(6, 0))

        categories = pos.list_categories(self.conn)
        category_var = tk.StringVar(value=categories[0] if categories else "")
        category_menu = SearchableDropdown(body, values=categories or ["(no categories)"],
                                            variable=category_var, width=340, label="Category")

        def on_target_kind_change(*_a):
            if target_kind_var.get() == "One product":
                category_menu.pack_forget()
                product_menu.pack(padx=16, pady=(6, 0))
            else:
                product_menu.pack_forget()
                category_menu.pack(padx=16, pady=(6, 0))

        target_kind_var.trace_add("write", on_target_kind_change)

        ctk.CTkLabel(body, text="Discount %:").pack(anchor="w", padx=16, pady=(12, 0))
        pct_var = tk.StringVar(value="10")
        ctk.CTkEntry(body, textvariable=pct_var, width=340).pack(padx=16)

        ctk.CTkLabel(body, text="For:").pack(anchor="w", padx=16, pady=(12, 0))
        scope_var = tk.StringVar(value="Everyone")
        ctk.CTkOptionMenu(body, values=["Everyone", "Loyalty members only"], variable=scope_var,
                           width=340).pack(padx=16)

        ctk.CTkLabel(body, text="Starts (YYYY-MM-DD, optional):").pack(anchor="w", padx=16, pady=(12, 0))
        start_var = tk.StringVar()
        ctk.CTkEntry(body, textvariable=start_var, width=340).pack(padx=16)

        ctk.CTkLabel(body, text="Ends (YYYY-MM-DD, optional):").pack(anchor="w", padx=16, pady=(12, 0))
        end_var = tk.StringVar()
        ctk.CTkEntry(body, textvariable=end_var, width=340).pack(padx=16)

        def save():
            name = name_var.get().strip()
            if not name:
                messagebox.showerror("Missing name", "Give this offer a short name.")
                return
            try:
                pct = float(pct_var.get())
            except ValueError:
                messagebox.showerror("Invalid discount", "Discount % must be a number.")
                return

            product_id = None
            category = None
            if target_kind_var.get() == "One product":
                if not products:
                    messagebox.showerror("No products", "There are no active products to pick from.")
                    return
                match = next((p for p in products if p["name_en"] == product_var.get()), None)
                if match is None:
                    messagebox.showerror("Pick a product", "Select a product from the list.")
                    return
                product_id = match["id"]
            else:
                if not categories:
                    messagebox.showerror("No categories", "There are no categories to pick from.")
                    return
                category = category_var.get()

            for label, value in (("Start date", start_var.get()), ("End date", end_var.get())):
                if value.strip():
                    try:
                        date.fromisoformat(value.strip())
                    except ValueError:
                        messagebox.showerror("Invalid date", f"{label} must be in YYYY-MM-DD form.")
                        return

            try:
                offers_module.add_offer(
                    self.conn, name, pct, product_id=product_id, category=category,
                    scope=offers_module.SCOPE_LOYALTY if scope_var.get() == "Loyalty members only"
                    else offers_module.SCOPE_ALL,
                    start_date=start_var.get().strip() or None, end_date=end_var.get().strip() or None,
                )
            except ValueError as e:
                messagebox.showerror("Can't save offer", str(e))
                return
            dialog.destroy()
            self.refresh()

        dialog.bind("<Return>", lambda e: save())
        styled_button(dialog, "Save Offer", save, kind="primary", width=160).pack(pady=18)


class PromoRulesScreen(BaseScreen):
    """Rule-based promotions: buy-one-get-one, buy X get Y, bundle prices,
    happy hours, % or LKR off - with dates, limits and stacking."""

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("🎯 Promotion Rules",
                    subtitle="BOGO, buy X get Y, bundles, happy hours - applied automatically at checkout")
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12)
        styled_button(top, "New Promotion", lambda: self.open_editor(None), kind="primary").pack(side="left")
        styled_button(top, "Edit Selected", self.edit_selected, kind="secondary").pack(side="left", padx=6)
        styled_button(top, "Switch On / Off", self.toggle_selected, kind="secondary").pack(side="left")
        styled_button(top, "Results (30 days)", self.show_results, kind="secondary").pack(side="left", padx=6)
        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12, pady=10)
        self.tree = make_treeview(
            tree_frame, ["Name", "Type", "When", "Stacks", "Who", "Uses", "Status"],
            {"Name": 200, "Type": 130, "When": 220, "Stacks": 60, "Who": 110, "Uses": 70, "Status": 80})
        self.tree.master_frame.pack(fill="both", expand=True)

    def _allowed(self) -> bool:
        return self.app.logged_in and permissions_module.can(self.conn, self.app.current_staff_id, "promotion.manage")

    def on_show(self):
        self.refresh()

    def refresh(self):
        tree_clear(self.tree)
        from ... import promotions_engine as pe
        for r in pe.list_rules(self.conn):
            when = " ".join(x for x in [
                f"{(r['starts_at'] or '')[:10]}→{(r['ends_at'] or '')[:10]}" if (r["starts_at"] or r["ends_at"]) else "",
                f"{r['time_from']}-{r['time_to']}" if r["time_from"] else "",
                f"days {r['days_of_week']}" if r["days_of_week"] else ""] if x) or "always"
            who = (r["min_tier"] or "").capitalize() or ("customers" if r["customer_only"] else "everyone")
            uses = pe._uses(self.conn, r["id"])
            limit = f"/{r['max_uses_total']}" if r["max_uses_total"] else ""
            self.tree.insert("", "end", iid=str(r["id"]), values=(
                r["name"], pe.KIND_LABELS.get(r["kind"], r["kind"]), when, "yes" if r["stackable"] else "no",
                who, f"{uses}{limit}", "ON" if r["active"] else "off"))

    def _selected(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showwarning("Nothing selected", "Select a promotion first.", parent=self)
            return None
        return int(sel[0])

    def toggle_selected(self):
        rid = self._selected()
        if rid is None or not self._check():
            return
        from ... import promotions_engine as pe
        row = self.conn.execute("SELECT active FROM promotion_rules WHERE id=?", (rid,)).fetchone()
        pe.set_active(self.conn, rid, not row["active"])
        self.refresh()

    def _check(self) -> bool:
        if not self._allowed():
            messagebox.showwarning("Not allowed", "Your role can't change promotions.", parent=self)
            return False
        return True

    def edit_selected(self):
        rid = self._selected()
        if rid is not None:
            self.open_editor(rid)

    def show_results(self):
        from ... import promotions_engine as pe
        from datetime import timedelta
        start = (date.today() - timedelta(days=30)).isoformat()
        end = (date.today() + timedelta(days=1)).isoformat()
        rows = pe.performance(self.conn, start, end)
        lines = [f"{'Promotion':<24}{'Sales':>6}{'Discount':>12}{'Revenue':>12}", "-" * 54]
        lines += [f"{r['name'][:23]:<24}{r['sales']:>6}{r['discount']:>12,.2f}{r['revenue']:>12,.2f}" for r in rows]
        show_text_report(self, "Promotion results - last 30 days", "\n".join(lines))

    def open_editor(self, rule_id):
        if not self._check():
            return
        import json
        from ... import promotions_engine as pe
        r = self.conn.execute("SELECT * FROM promotion_rules WHERE id=?", (rule_id,)).fetchone() if rule_id else None
        cfg = json.loads(r["config_json"]) if r else {}
        dialog = ctk.CTkToplevel(self)
        dialog.title("Promotion")
        fit_dialog(dialog, 520, 720)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()
        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=10, pady=6)
        kinds = list(pe.KIND_LABELS.values())
        fields: dict[str, tk.StringVar] = {}

        def field(label, key, value="", hint=""):
            ctk.CTkLabel(body, text=label, text_color=theme.TEXT_DARK, anchor="w").pack(fill="x", pady=(6, 0))
            v = tk.StringVar(value="" if value is None else str(value))
            ctk.CTkEntry(body, textvariable=v, placeholder_text=hint).pack(fill="x")
            fields[key] = v

        field("Name", "name", r["name"] if r else "")
        ctk.CTkLabel(body, text="Type", text_color=theme.TEXT_DARK, anchor="w").pack(fill="x", pady=(6, 0))
        kind_var = tk.StringVar(value=pe.KIND_LABELS[r["kind"]] if r else kinds[0])
        ctk.CTkOptionMenu(body, values=kinds, variable=kind_var).pack(fill="x")
        field("Products (codes, comma separated)", "products", _codes_for_ids(self.conn, cfg.get("products")),
              "e.g. R001, S12")
        field("Categories (comma separated)", "categories", ", ".join(cfg.get("categories") or []))
        field("Percent off (for % / happy hour)", "percent", cfg.get("percent", ""))
        field("LKR off each (for LKR off)", "amount_each", cfg.get("amount_each", ""))
        field("Buy qty / Get qty (for Buy X get Y)", "buyget",
              f"{cfg.get('buy_qty', '')}/{cfg.get('get_qty', '')}" if cfg.get("buy_qty") else "", "2/1")
        field("'Get' products (codes; blank = same products)", "get_products",
              _codes_for_ids(self.conn, cfg.get("get_products")))
        field("'Get' discount % (100 = free)", "get_percent", cfg.get("get_percent", 100))
        field("Bundle items (code x qty, comma separated)", "bundle",
              ", ".join(f"{_codes_for_ids(self.conn, [i['product']])} x {i.get('qty', 1)}" for i in cfg.get("items", [])),
              "R001 x 1, T01 x 2")
        field("Bundle price (LKR)", "price", cfg.get("price", ""))
        field("Starts (YYYY-MM-DD, blank = now)", "starts_at", (r["starts_at"] or "")[:10] if r else "")
        field("Ends (YYYY-MM-DD, blank = no end)", "ends_at", (r["ends_at"] or "")[:10] if r else "")
        field("Days (0=Mon ... 6=Sun, e.g. 5,6; blank = every day)", "days", r["days_of_week"] if r else "")
        field("From time (HH:MM)", "time_from", r["time_from"] if r else "")
        field("To time (HH:MM)", "time_to", r["time_to"] if r else "")
        field("Priority (lower runs first)", "priority", r["priority"] if r else 100)
        field("Max uses in total (blank = no limit)", "max_total", r["max_uses_total"] if r else "")
        field("Max uses per customer (blank = no limit)", "max_customer", r["max_uses_per_customer"] if r else "")
        ctk.CTkLabel(body, text="Minimum loyalty tier", text_color=theme.TEXT_DARK, anchor="w").pack(fill="x", pady=(6, 0))
        tier_var = tk.StringVar(value=(r["min_tier"] or "none") if r else "none")
        ctk.CTkOptionMenu(body, values=["none", "silver", "gold", "platinum"], variable=tier_var).pack(fill="x")
        stack_var = tk.IntVar(value=r["stackable"] if r else 0)
        cust_var = tk.IntVar(value=r["customer_only"] if r else 0)
        active_var = tk.IntVar(value=r["active"] if r else 1)
        ctk.CTkCheckBox(body, text="Can stack on top of other discounts", variable=stack_var).pack(anchor="w", pady=4)
        ctk.CTkCheckBox(body, text="Named customers only", variable=cust_var).pack(anchor="w", pady=4)
        ctk.CTkCheckBox(body, text="Switched on", variable=active_var).pack(anchor="w", pady=4)

        def num(key, cast=float):
            raw = fields[key].get().strip()
            return cast(raw) if raw else None

        def save():
            try:
                kind = next(k for k, lab in pe.KIND_LABELS.items() if lab == kind_var.get())
                config = {"products": _product_ids_from_codes(self.conn, fields["products"].get()),
                          "categories": [c.strip() for c in fields["categories"].get().split(",") if c.strip()]}
                if kind in ("percent", "happy_hour"):
                    config["percent"] = num("percent")
                elif kind == "fixed_off":
                    config["amount_each"] = num("amount_each")
                elif kind == "buy_x_get_y":
                    b, _, g = fields["buyget"].get().partition("/")
                    config.update(buy_qty=int(b), get_qty=int(g), get_percent=num("get_percent") or 100,
                                  get_products=_product_ids_from_codes(self.conn, fields["get_products"].get()))
                elif kind == "bundle_price":
                    items = []
                    for part in [x for x in fields["bundle"].get().split(",") if x.strip()]:
                        code, _, q = part.partition("x")
                        items.append({"product": _product_ids_from_codes(self.conn, code)[0],
                                      "qty": int(q.strip() or 1)})
                    config = {"items": items, "price": num("price")}
                pe.save_rule(
                    self.conn, rule_id=rule_id, name=fields["name"].get(), kind=kind, config=config,
                    starts_at=fields["starts_at"].get().strip() or None, ends_at=fields["ends_at"].get().strip() or None,
                    days_of_week=fields["days"].get().strip() or None,
                    time_from=fields["time_from"].get().strip() or None, time_to=fields["time_to"].get().strip() or None,
                    priority=num("priority", int) or 100, stackable=bool(stack_var.get()),
                    customer_only=bool(cust_var.get()),
                    min_tier=None if tier_var.get() == "none" else tier_var.get(),
                    max_uses_total=num("max_total", int), max_uses_per_customer=num("max_customer", int),
                    active=bool(active_var.get()), created_by=self.app.current_staff_id)
            except (ValueError, TypeError) as e:
                messagebox.showerror("Can't save", str(e) or "Check the numbers.", parent=dialog)
                return
            dialog.destroy()
            self.refresh()

        styled_button(dialog, "Save Promotion", save, kind="success").pack(pady=10)


class LoyaltyScreen(BaseScreen):
    """Points, tiers, birthdays and vouchers in one place."""

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("⭐ Loyalty & Vouchers", subtitle="Points, Silver/Gold/Platinum tiers, birthday rewards, vouchers")
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12)
        styled_button(top, "Tier Settings", self.edit_tiers, kind="secondary").pack(side="left")
        styled_button(top, "Recalculate Tiers", self.recalc, kind="secondary").pack(side="left", padx=6)
        styled_button(top, "Customer Points History", self.history, kind="secondary").pack(side="left")
        styled_button(top, "Points → Voucher", self.points_to_voucher, kind="secondary").pack(side="left", padx=6)
        styled_button(top, "Voucher → Points", self.voucher_to_points, kind="secondary").pack(side="left")
        styled_button(top, "Print Selected Voucher", self.print_voucher, kind="secondary").pack(side="left", padx=6)
        row2 = ctk.CTkFrame(self, fg_color="transparent")
        row2.pack(fill="x", padx=12, pady=(6, 0))
        styled_button(row2, "Customer Segments", self.show_segments, kind="secondary").pack(side="left")
        styled_button(row2, "Personal Offers", self.personal_offers, kind="primary").pack(side="left", padx=6)
        styled_button(row2, "Offer Test (control group)", self.offer_test, kind="secondary").pack(side="left")
        styled_button(row2, "Offer Test Results", self.offer_test_results, kind="secondary").pack(side="left", padx=6)
        from .. import screens_ext   # 3.4
        styled_button(row2, "Voucher Tools", lambda: screens_ext.open_voucher_tools(self),
                      kind="secondary").pack(side="left")
        self.summary = ctk.CTkLabel(self, text="", text_color=theme.TEXT_DARK, font=ctk.CTkFont(size=12, weight="bold"))
        self.summary.pack(anchor="w", padx=12, pady=(8, 0))
        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12, pady=8)
        self.tree = make_treeview(tree_frame, ["Code", "Customer", "Original", "Balance", "Expires", "Status"],
                                  {"Code": 170, "Customer": 180, "Original": 90, "Balance": 90, "Expires": 100,
                                   "Status": 90})
        self.tree.master_frame.pack(fill="both", expand=True)

    def _allowed(self) -> bool:
        ok = self.app.logged_in and permissions_module.can(self.conn, self.app.current_staff_id, "customer.loyalty")
        if not ok:
            messagebox.showwarning("Not allowed", "Your role can't change loyalty settings.", parent=self)
        return ok

    def on_show(self):
        self.refresh()

    def refresh(self):
        tree_clear(self.tree)
        cfg = loyalty_module.settings(self.conn)
        counts = {t["name"]: 0 for t in loyalty_module.tiers(self.conn)}
        for row in self.conn.execute("SELECT tier, COUNT(*) n FROM customers WHERE tier IS NOT NULL GROUP BY tier"):
            counts[row["tier"]] = row["n"]
        self.summary.configure(text=(
            f"Loyalty is {'ON' if cfg['loyalty_enabled'] else 'OFF (Customers → Loyalty Settings)'}   ·   "
            + "   ".join(f"{k.capitalize()}: {v}" for k, v in counts.items())
            + f"   ·   Voucher money still owed: LKR {loyalty_module.voucher_liability(self.conn):,.2f}"))
        for v in loyalty_module.list_vouchers(self.conn):
            status = "cancelled" if v["voided_at"] else ("used up" if not v["active"] else "live")
            self.tree.insert("", "end", iid=str(v["id"]), values=(
                v["code"], v["customer_name"] or "-", f"{v['original_amount']:,.2f}", f"{v['balance']:,.2f}",
                (v["expires_at"] or "")[:10], status))

    def _customer(self):
        phone = simpledialog.askstring("Customer", "Customer phone number:", parent=self)
        if not phone:
            return None
        row = self.conn.execute("SELECT * FROM customers WHERE phone=?", (phone.strip(),)).fetchone()
        if row is None:
            messagebox.showwarning("Not found", "No customer with that phone number.", parent=self)
        return row

    def edit_tiers(self):
        if not self._allowed():
            return
        for t in loyalty_module.tiers(self.conn):
            raw = simpledialog.askstring(
                f"{t['name'].capitalize()} tier",
                "12-month spend (LKR), points multiplier, birthday points - comma separated:",
                initialvalue=f"{t['min_spend_12m']:.0f}, {t['points_multiplier']:g}, {t['birthday_points']}",
                parent=self)
            if raw is None:
                return
            try:
                spend, mult, bday = [x.strip() for x in raw.split(",")]
                loyalty_module.save_tier(self.conn, t["name"], min_spend_12m=float(spend),
                                         points_multiplier=float(mult), birthday_points=int(bday))
            except ValueError as e:
                messagebox.showerror("Not saved", str(e) or "Enter three numbers.", parent=self)
                return
        self.recalc()

    def recalc(self):
        changed = loyalty_module.refresh_tiers(self.conn)
        messagebox.showinfo("Tiers", f"{len(changed)} customer(s) changed tier.", parent=self)
        self.refresh()

    def history(self):
        c = self._customer()
        if c is None:
            return
        lines = [f"{c['name']}  ·  tier: {(c['tier'] or '-').capitalize()}  ·  balance: "
                 f"{loyalty_module.balance(self.conn, c['id']):,} points", "-" * 60]
        for h in loyalty_module.history(self.conn, c["id"]):
            lines.append(f"{h['created_at'][:16]}  {h['entry_type']:<8}{h['points']:>8,}  "
                         f"{(h['invoice_no'] or '')}  {h['reason'] or ''}")
        show_text_report(self, "Points history", "\n".join(lines))

    def points_to_voucher(self):
        if not self._allowed():
            return
        c = self._customer()
        if c is None:
            return
        pts = simpledialog.askinteger("Points", f"How many points? (has {loyalty_module.balance(self.conn, c['id']):,})",
                                      parent=self, minvalue=1)
        if not pts:
            return
        try:
            v = loyalty_module.points_to_voucher(self.conn, c["id"], pts)
        except ValueError as e:
            messagebox.showerror("Not done", str(e), parent=self)
            return
        messagebox.showinfo("Voucher", f"Voucher {v['code']} for LKR {v['original_amount']:,.2f}", parent=self)
        self.refresh()

    def voucher_to_points(self):
        if not self._allowed():
            return
        code = simpledialog.askstring("Voucher", "Voucher code:", parent=self)
        c = self._customer() if code else None
        if c is None:
            return
        try:
            pts = loyalty_module.voucher_to_points(self.conn, code, c["id"])
        except ValueError as e:
            messagebox.showerror("Not done", str(e), parent=self)
            return
        messagebox.showinfo("Points", f"{pts:,} points added to {c['name']}.", parent=self)
        self.refresh()

    def show_segments(self):
        from ...intelligence import segments as seg
        summary = seg.segment_summary(self.conn)
        lines = [f"{'Segment':<14}{'Customers':>10}{'Spend 12m':>14}   What to do", "-" * 72]
        lines += [f"{r['segment']:<14}{r['customers']:>10}{r['spend_12m']:>14,.0f}   {r['help']}" for r in summary]
        lines += ["", "AT RISK - win them back:"]
        lines += [f"  {r['name'][:24]:<26}{r['phone'] or '':<14}{r['why']}"
                  for r in seg.segment_customers(self.conn) if r["segment"] == "At risk"][:30]
        show_text_report(self, "Customer segments", "\n".join(lines))

    def personal_offers(self):
        if not self._allowed():
            return
        from ...intelligence import personal_offers as po
        props = po.propose(self.conn)
        auto = settings_store.get(self.conn, "personal_offers_auto", "0") == "1"
        live = len(po.live_offers(self.conn))
        if not props:
            msg = f"No new offers to make right now ({live} still live)."
        else:
            msg = "\n".join(f"{p['customer'][:20]} ({p['segment']}): {p['percent']}% off {p['product'][:22]} - {p['reason']}"
                            for p in props[:15]) + (f"\n... and {len(props) - 15} more" if len(props) > 15 else "")
        msg += (f"\n\nAutomatic weekly offers are {'ON' if auto else 'OFF'}. {live} offer(s) live now.")
        if props and messagebox.askyesno("Personal offers",
                                         msg + f"\n\nCreate these {len(props)} offers now (valid {po.DAYS_VALID} days, "
                                         "one use each)?", parent=self):
            n = po.create_offers(self.conn, props, created_by=self.app.current_staff_id)
            messagebox.showinfo("Personal offers", f"{n} offer(s) created. The till applies them when the customer "
                                "is chosen, and their receipt reminds them.", parent=self)
        elif not props:
            messagebox.showinfo("Personal offers", msg, parent=self)
        if messagebox.askyesno("Automatic offers", f"Make offers automatically once a week?\n(now: {'ON' if auto else 'OFF'})",
                               parent=self):
            settings_store.set(self.conn, "personal_offers_auto", "1")
        else:
            settings_store.set(self.conn, "personal_offers_auto", "0")

    def offer_test(self):
        """3.2: personal offers with a fair comparison - half the eligible
        customers (chosen at random within each segment) get the offer, the
        other half don't; both are recorded."""
        if not self._allowed():
            return
        from ...intelligence import experiments
        share = simpledialog.askinteger("Offer test", "What % of eligible customers should be the CONTROL group "
                                        "(no offer)? 50 is best for a fair test.", initialvalue=50, minvalue=10,
                                        maxvalue=90, parent=self)
        if share is None:
            return
        days = simpledialog.askinteger("Offer test", "How many days should the test run?", initialvalue=14,
                                       minvalue=3, maxvalue=60, parent=self)
        if days is None:
            return
        name = simpledialog.askstring("Offer test", "Name for this test:", initialvalue=f"Offer test {date.today()}",
                                      parent=self) or ""
        try:
            res = experiments.create(self.conn, name, control_share=share / 100, days=days,
                                     created_by=self.app.current_staff_id)
        except ValueError as e:
            messagebox.showerror("Offer test", str(e), parent=self)
            return
        messagebox.showinfo("Offer test started", (
            f"{res['offer']} customer(s) got an offer, {res['control']} are the control group (no offer).\n"
            f"Random seed {res['seed']} saved. Results: 'Offer Test Results' after {days} days."
            + (f"\n\n{res['warning']}" if res["warning"] else "")), parent=self)

    def offer_test_results(self):
        from ...intelligence import experiments
        exps = experiments.list_experiments(self.conn)
        if not exps:
            messagebox.showinfo("Offer tests", "No offer tests yet.", parent=self)
            return
        lines = []
        for e in exps[:10]:
            a = experiments.analyse(self.conn, e["id"], permutations=2000)
            u, sp = a["metrics"]["units"], a["metrics"]["spend"]
            verdict = ("likely a real effect" if u["p_value"] < 0.05 else "could be chance - need more customers")
            lines.append(
                f"{e['name']}  ({e['starts_at']} to {e['ends_at']}{'' if a['finished'] else ', still running'})\n"
                f"  Offer group {u['offer_n']}: {u['offer_mean']:g} units each, LKR {sp['offer_mean']:,.0f}\n"
                f"  Control {u['control_n']}: {u['control_mean']:g} units each, LKR {sp['control_mean']:,.0f}\n"
                f"  Extra per customer: {u['uplift_per_customer']:+g} units (p = {u['p_value']}) - {verdict}\n"
                f"  Offers used: {a['offers_used']}\n")
        show_text_report(self, "Offer test results", "\n".join(lines))

    def print_voucher(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showwarning("Nothing selected", "Select a voucher first.", parent=self)
            return
        v = self.conn.execute("SELECT * FROM vouchers WHERE id=?", (int(sel[0]),)).fetchone()
        from ... import vouchers_print
        if printing_module.is_configured():
            try:
                vouchers_print.print_voucher(v, settings_store.get(self.conn, "shop_name"))
                return
            except Exception as e:
                messagebox.showwarning("Not printed", str(e), parent=self)
        show_text_report(self, "Voucher", vouchers_print.voucher_text(v, settings_store.get(self.conn, "shop_name")))

