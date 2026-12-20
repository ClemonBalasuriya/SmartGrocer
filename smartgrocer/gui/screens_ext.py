"""SmartGrocer 3.4 screens: store room and transfers, customer orders,
consignment, money checks, customer extras, vouchers, background jobs.

New screens go in their own module (not the very large screens.py) - the
first step of splitting the GUI into smaller files.
"""

from __future__ import annotations

import tkinter as tk
import webbrowser
from datetime import date, timedelta
from tkinter import messagebox, simpledialog

import customtkinter as ctk

from .. import crm, finance, permissions as permissions_module, pos, reliability, stock_ext
from . import theme
from .screens import (fit_dialog, make_treeview, run_in_background, show_text_report, styled_button, tree_clear,
                      tree_insert)


# --------------------------------------------------------------------------- helpers

def _dialog(parent, title: str, w: int = 820, h: int = 540):
    d = ctk.CTkToplevel(parent)
    d.title(title)
    fit_dialog(d, w, h)
    d.configure(fg_color=theme.BG_LIGHT)
    d.grab_set()
    return d


def _table(parent, columns, widths=None, rows=12):
    tree = make_treeview(parent, columns, widths or {}, rows=rows)
    tree.master_frame.pack(fill="both", expand=True, padx=16, pady=6)
    return tree


def _buttons(parent, items):
    row = ctk.CTkFrame(parent, fg_color="transparent")
    row.pack(pady=10)
    for label, cmd, kind in items:
        styled_button(row, label, cmd, kind=kind).pack(side="left", padx=5)
    return row


def _product_by_code(conn, parent, prompt="Product barcode / code:"):
    code = simpledialog.askstring("Product", prompt, parent=parent)
    if not code:
        return None
    p = pos.get_product_by_code(conn, code.strip())
    if p is None:
        messagebox.showerror("Not found", "No active product with that code.", parent=parent)
    return p


def _staff(screen):
    return screen.app.current_staff_id


def _need(screen, perm: str, parent=None) -> bool:
    if permissions_module.can(screen.conn, _staff(screen), perm):
        return True
    messagebox.showwarning("Not allowed", "Ask a manager or the Owner to do this.", parent=parent)
    return False


# --------------------------------------------------------------------------- store room / transfers

def open_locations_dialog(screen) -> None:
    conn = screen.conn
    d = _dialog(screen, "Store Room / Warehouse and Transfers")
    ctk.CTkLabel(d, wraplength=780, justify="left", text=(
        "Stock kept away from the shelf (store room, warehouse) is recorded by location. The shop floor holds the "
        "rest. Moving stock never changes the total.")).pack(anchor="w", padx=16, pady=(12, 4))
    tree = _table(d, ["When", "Item", "From", "To", "Qty", "Note"],
                  {"When": 130, "Item": 200, "From": 120, "To": 120, "Qty": 60, "Note": 160})

    def locs():
        return {l["id"]: l["name"] for l in stock_ext.list_locations(conn)}

    def load():
        tree_clear(tree)
        names = locs()
        for r in conn.execute("""SELECT t.*, p.name_en FROM stock_transfers t JOIN products p ON p.id=t.product_id
                                 ORDER BY t.id DESC LIMIT 200"""):
            tree_insert(tree, (r["at"][:16], r["name_en"], names.get(r["from_location_id"], stock_ext.SHOP_FLOOR),
                               names.get(r["to_location_id"], stock_ext.SHOP_FLOOR), f"{r['qty']:g}", r["note"] or ""))

    def new_location():
        if not _need(screen, "stock.adjust", d):
            return
        name = simpledialog.askstring("New location", "Name (e.g. Store room, Warehouse):", parent=d)
        if name:
            try:
                stock_ext.add_location(conn, name, "warehouse" if "ware" in name.lower() else "store")
            except Exception as e:  # noqa: BLE001
                messagebox.showerror("Location", str(e), parent=d)

    def move():
        if not _need(screen, "stock.adjust", d):
            return
        names = locs()
        if not names:
            messagebox.showinfo("Locations", "Add a location first (e.g. Store room).", parent=d)
            return
        p = _product_by_code(conn, d)
        if p is None:
            return
        where = stock_ext.location_stock(conn, p["id"])
        options = [stock_ext.SHOP_FLOOR, *names.values()]
        frm = simpledialog.askstring("From", f"{p['name_en']} now: " + ", ".join(f"{k} {v:g}" for k, v in where.items())
                                     + f"\n\nMove FROM ({' / '.join(options)}):", parent=d, initialvalue=options[0])
        to = simpledialog.askstring("To", f"Move TO ({' / '.join(options)}):", parent=d,
                                    initialvalue=options[1] if frm == options[0] else options[0])
        qty = simpledialog.askfloat("Quantity", "How many?", parent=d, minvalue=0.001)
        if not (frm and to and qty):
            return
        ids = {v.lower(): k for k, v in names.items()}
        try:
            stock_ext.transfer(conn, p["id"], qty, from_location=ids.get(frm.strip().lower()),
                               to_location=ids.get(to.strip().lower()), staff_id=_staff(screen))
        except ValueError as e:
            messagebox.showerror("Transfer", str(e), parent=d)
            return
        load()

    def refill():
        rows = stock_ext.shop_floor_low(conn)
        show_text_report(d, "Bring out from the store room", "\n".join(
            f"{r['name']}: {r['shop_floor']:g} on the shelf, {r['in_store']:g} in store" for r in rows)
            or "Nothing to bring out.")

    _buttons(d, [("Move Stock", move, "primary"), ("New Location", new_location, "secondary"),
                 ("Refill List", refill, "secondary"), ("Close", d.destroy, "secondary")])
    load()


# --------------------------------------------------------------------------- customer orders

def open_orders_dialog(screen) -> None:
    conn = screen.conn
    d = _dialog(screen, "Customer Orders (reserved stock)")
    tree = _table(d, ["#", "Customer", "Due", "Items", "Note"], {"#": 50, "Customer": 160, "Due": 90, "Items": 380, "Note": 120})

    def load():
        tree_clear(tree)
        for o in stock_ext.open_orders(conn):
            tree_insert(tree, (o["id"], o["customer"] or "-", o["due_date"] or "-",
                               ", ".join(f"{i['name_en']} x{i['qty']:g}" for i in o["items"]), o["note"] or ""),
                        iid=str(o["id"]))

    def new():
        phone = simpledialog.askstring("Customer order", "Customer phone (blank for none):", parent=d)
        cid = None
        if phone:
            from .. import customers
            c = customers.find_customer_by_phone(conn, phone.strip())
            if c is None:
                messagebox.showerror("Customer", "No customer with that phone.", parent=d)
                return
            cid = c["id"]
        text = simpledialog.askstring("Items", "Items, one per line or separated by ';':  code quantity\n"
                                      "e.g.  4791234567896 6; RICE5 2", parent=d)
        if not text:
            return
        items = []
        for part in text.replace("\n", ";").split(";"):
            bits = part.split()
            if len(bits) < 2:
                continue
            p = pos.get_product_by_code(conn, bits[0])
            if p is None:
                messagebox.showerror("Item", f"Unknown code {bits[0]}", parent=d)
                return
            items.append((p["id"], float(bits[1])))
        due = simpledialog.askstring("Due", "Collection date (YYYY-MM-DD, optional):", parent=d) or None
        try:
            stock_ext.create_order(conn, cid, items, due_date=due, staff_id=_staff(screen))
        except ValueError as e:
            messagebox.showerror("Order", str(e), parent=d)
            return
        load()

    def to_till():
        sel = tree.selection()
        if not sel:
            return
        oid = int(sel[0])
        lines, cid = stock_ext.order_cart(conn, oid)
        pos_frame = screen.app.frames.get("pos")
        if pos_frame is None:
            return
        pos_frame._loading_order = True
        try:
            pos_frame.clear_cart()
            for ln in lines:
                pos_frame._add_product_to_cart(ln.product_id, ln.qty)
        finally:
            pos_frame._loading_order = False
        pos_frame._order_to_close = oid
        d.destroy()
        screen.app.show_frame("pos")
        messagebox.showinfo("Order in the till", "The order is in the till. Complete the sale as normal - the "
                            "reservation is released when the bill is saved.")

    def cancel():
        sel = tree.selection()
        if sel and messagebox.askyesno("Cancel order", "Cancel this order and release the stock?", parent=d):
            stock_ext.close_order(conn, int(sel[0]), status="cancelled")
            load()

    _buttons(d, [("New Order", new, "primary"), ("Ring Up at Till", to_till, "success"),
                 ("Cancel Order", cancel, "danger"), ("Close", d.destroy, "secondary")])
    load()


# --------------------------------------------------------------------------- consignment

def open_consignment_dialog(screen) -> None:
    conn = screen.conn
    d = _dialog(screen, "Consignment stock", 760, 460)
    ctk.CTkLabel(d, wraplength=720, justify="left", text=(
        "Consignment stock belongs to the supplier until it is sold. Receive it with payment 'consignment'. "
        "The shop owes the cost of what has been sold.")).pack(anchor="w", padx=16, pady=(12, 4))
    tree = _table(d, ["Supplier", "Sold (cost)", "Paid", "Owed", "Still in shop (cost)"],
                  {"Supplier": 200, "Sold (cost)": 110, "Paid": 100, "Owed": 100, "Still in shop (cost)": 140})

    def load():
        tree_clear(tree)
        for r in stock_ext.consignment_balance(conn):
            tree_insert(tree, (r["supplier"], f"{r['sold_at_cost']:,.2f}", f"{r['paid']:,.2f}", f"{r['owed']:,.2f}",
                               f"{r['stock_in_shop_at_cost']:,.2f}"), iid=str(r["supplier_id"]))

    def pay():
        sel = tree.selection()
        if not sel or not _need(screen, "supplier.pay", d):
            return
        amt = simpledialog.askfloat("Pay supplier", "Amount paid (LKR):", parent=d, minvalue=0.01)
        if amt:
            try:
                stock_ext.settle_consignment(conn, int(sel[0]), amt, staff_id=_staff(screen))
            except ValueError as e:
                messagebox.showerror("Pay", str(e), parent=d)
            load()

    _buttons(d, [("Pay Supplier", pay, "primary"), ("Close", d.destroy, "secondary")])
    load()


# --------------------------------------------------------------------------- money checks

def open_money_checks(screen) -> None:
    conn = screen.conn
    if not _need(screen, "dashboard.finance"):
        return
    d = _dialog(screen, "Money Checks", 880, 560)
    out = ctk.CTkTextbox(d, height=330)
    out.pack(fill="both", expand=True, padx=16, pady=(12, 6))

    def show(text):
        out.delete("1.0", "end")
        out.insert("1.0", text)

    def settlements():
        rows = finance.settlement_check(conn)
        lines = ["Card / bank / LankaQR: money paid in vs till takings", ""]
        for r in rows:
            lines.append(f"{r['method']:10} {r['period_from']} to {r['period_to']}: paid in {r['amount_received']:,.2f} "
                         f"+ fees {r['fees']:,.2f} vs takings {r['till_takings']:,.2f} -> {r['difference']:+,.2f} {r['status']}")
        for method in ("card", "bank", "lankaqr"):
            days = finance.unsettled_days(conn, method)
            if days:
                lines.append(f"\n{method}: {len(days)} day(s) with takings not yet matched to a settlement: "
                             + ", ".join(days[:10]))
        show("\n".join(lines) if len(lines) > 2 else "No settlements recorded yet.")

    def record():
        method = simpledialog.askstring("Settlement", "Payment method (card / bank / lankaqr):", parent=d)
        if not method:
            return
        start = simpledialog.askstring("Settlement", "From date (YYYY-MM-DD):", parent=d,
                                       initialvalue=(date.today() - timedelta(days=1)).isoformat())
        end = simpledialog.askstring("Settlement", "To date (YYYY-MM-DD):", parent=d, initialvalue=start)
        amt = simpledialog.askfloat("Settlement", "Amount paid into the bank (LKR):", parent=d, minvalue=0)
        fees = simpledialog.askfloat("Settlement", "Fees deducted (LKR, 0 if none):", parent=d, minvalue=0,
                                     initialvalue=0)
        if None in (start, end, amt):
            return
        try:
            finance.record_settlement(conn, method=method.strip().lower(), period_from=start, period_to=end,
                                      amount_received=amt, fees=fees or 0, staff_id=_staff(screen))
        except ValueError as e:
            messagebox.showerror("Settlement", str(e), parent=d)
            return
        settlements()

    def periods():
        rows = finance.list_periods(conn)
        show("Closed periods (nothing dated inside can change):\n\n" + "\n".join(
            f"#{p['id']}  {p['period_from']} to {p['period_to']}  closed {p['closed_at'][:16]}"
            + (f"  - REOPENED {p['reopened_at'][:16]}: {p['reopen_reason']}" if p["reopened_at"] else "")
            for p in rows) if rows else "No closed periods.")

    def close():
        if not _need(screen, "finance.close", d):
            return
        first = date.today().replace(day=1)
        last_month_end = first - timedelta(days=1)
        start = simpledialog.askstring("Close period", "From (YYYY-MM-DD):", parent=d,
                                       initialvalue=last_month_end.replace(day=1).isoformat())
        end = simpledialog.askstring("Close period", "To (YYYY-MM-DD):", parent=d, initialvalue=last_month_end.isoformat())
        if not (start and end) or not messagebox.askyesno(
                "Close period", f"Close {start} to {end}? Sales, voids and expenses dated in it will be refused "
                "until the Owner reopens it.", parent=d):
            return
        try:
            finance.close_period(conn, start, end, staff_id=_staff(screen))
        except (ValueError, PermissionError) as e:
            messagebox.showerror("Close period", str(e), parent=d)
            return
        periods()

    def reopen():
        if not _need(screen, "finance.close", d):
            return
        pid = simpledialog.askinteger("Reopen", "Period number (#):", parent=d)
        reason = simpledialog.askstring("Reopen", "Reason:", parent=d) if pid else None
        if pid and reason:
            try:
                finance.reopen_period(conn, pid, staff_id=_staff(screen), reason=reason)
            except ValueError as e:
                messagebox.showerror("Reopen", str(e), parent=d)
            periods()

    def cash():
        rows = finance.cash_discrepancies(conn)
        th = finance.cash_alert_threshold(conn)
        show(f"Drawer counts more than LKR {th:,.0f} off (last 30 days):\n\n" + ("\n".join(
            f"{r['at'][:16]}  {r['kind']:15} {r['staff'] or '-':15} expected {r['expected_cash'] or 0:,.2f} "
            f"counted {r['counted_cash'] or 0:,.2f}  difference {r['variance'] or 0:+,.2f}"
            + (f"  ({r['repeat_shortages']} shortages by this person)" if r["repeat_shortages"] > 1 else "")
            for r in rows) or "None."))

    def threshold():
        v = simpledialog.askfloat("Cash alerts", "Alert when a count differs by more than (LKR):", parent=d,
                                  initialvalue=finance.cash_alert_threshold(conn), minvalue=0)
        if v is not None:
            finance._set(conn, "cash_alert_threshold", v)
            conn.commit()
            cash()

    def sscl():
        cfg = finance.sscl_settings(conn)
        today = date.today()
        q = (today.month - 1) // 3 + 1
        e = finance.sscl_estimate(conn, today.year, q)
        prev = finance.sscl_estimate(conn, today.year if q > 1 else today.year - 1, q - 1 if q > 1 else 4)
        show("SSCL estimate (Social Security Contribution Levy)\n\n" + "\n".join(
            f"{x['quarter']}: turnover {x['turnover']:,.2f}, liable ({x['liable_share_pct']:g}%) {x['liable_turnover']:,.2f}, "
            f"levy at {x['rate_pct']:g}% = {x['estimated_levy']:,.2f}"
            + ("  (over the registration threshold)" if x["over_threshold"] else "") for x in (prev, e))
            + f"\n\nSettings: rate {cfg['sscl_rate']}%, retail liable share {cfg['sscl_liable_share']}%, "
              f"quarter threshold LKR {float(cfg['sscl_quarter_threshold']):,.0f}.\n{e['note']}")

    def sscl_settings():
        cfg = finance.sscl_settings(conn)
        rate = simpledialog.askstring("SSCL", "Rate %:", parent=d, initialvalue=cfg["sscl_rate"])
        share = simpledialog.askstring("SSCL", "Liable share of turnover % (retail):", parent=d,
                                       initialvalue=cfg["sscl_liable_share"])
        th = simpledialog.askstring("SSCL", "Registration threshold per quarter (LKR):", parent=d,
                                    initialvalue=cfg["sscl_quarter_threshold"])
        if rate and share and th:
            finance.save_sscl_settings(conn, sscl_enabled="1", sscl_rate=rate, sscl_liable_share=share,
                                       sscl_quarter_threshold=th)
            sscl()

    def ageing():
        cust = finance.customer_ageing(conn)
        sup = finance.supplier_ageing(conn)
        show("CUSTOMERS WHO OWE THE SHOP\n" + "\n".join(
            f"{r['customer']:22} owes {r['owed']:>11,.2f}  overdue {r['overdue']:>11,.2f}  oldest unpaid {r['oldest_unpaid'] or '-'}"
            for r in cust) + "\n\nTHE SHOP OWES SUPPLIERS\n" + "\n".join(
            f"{r['supplier']:22} {r['owed']:>11,.2f}  (over 90 days {r['over 90 days']:,.2f}; consignment {r['consignment_owed']:,.2f})"
            for r in sup))

    def invoices():
        rows = finance.supplier_invoice_check(conn)
        show("Supplier invoice vs goods received\n\n" + ("\n".join(
            f"{r['received_at'][:10]} {r['supplier']:18} {r['grn_no']} inv {r['supplier_invoice_no'] or '-'}: "
            f"invoice {r['supplier_invoice_amount']:,.2f} vs received {r['total']:,.2f} -> {r['difference']:+,.2f} {r['status']}"
            for r in rows) or "No supplier invoice totals entered yet (enter them on Receive Delivery)."))

    row1 = ctk.CTkFrame(d, fg_color="transparent")
    row1.pack(pady=(4, 2))
    row2 = ctk.CTkFrame(d, fg_color="transparent")
    row2.pack(pady=(2, 10))
    for label, fn in (("Settlements", settlements), ("Record Settlement", record), ("Ageing", ageing),
                      ("Supplier Invoices", invoices), ("Cash Alerts", cash)):
        styled_button(row1, label, fn, kind="secondary").pack(side="left", padx=4)
    for label, fn in (("Alert Amount", threshold), ("Closed Periods", periods), ("Close a Period", close),
                      ("Reopen", reopen), ("SSCL Estimate", sscl), ("SSCL Settings", sscl_settings)):
        styled_button(row2, label, fn, kind="secondary").pack(side="left", padx=4)
    ageing()


# --------------------------------------------------------------------------- customers

def _selected_customer(screen):
    try:
        return screen._need_customer()
    except Exception:  # noqa: BLE001
        return None


def open_customer_extras(screen) -> None:
    conn = screen.conn
    cid = _selected_customer(screen)
    if cid is None:
        return
    c = conn.execute("SELECT name, phone, whatsapp_consent, referred_by FROM customers WHERE id=?", (cid,)).fetchone()
    choice = simpledialog.askstring(
        f"{c['name']}", "Type a number:\n1 = record who referred this customer\n"
        f"2 = WhatsApp receipts: {'ON' if c['whatsapp_consent'] else 'OFF'} (switch)\n"
        "3 = send the last bill on WhatsApp", parent=screen)
    if choice == "1":
        phone = simpledialog.askstring("Referral", "Phone number of the customer who referred them:", parent=screen)
        if phone:
            from .. import customers
            r = customers.find_customer_by_phone(conn, phone.strip())
            try:
                if r is None:
                    raise ValueError("No customer with that phone.")
                crm.set_referrer(conn, cid, r["id"])
                messagebox.showinfo("Referral", f"Saved. {r['name']} gets bonus points after the first purchase.")
            except ValueError as e:
                messagebox.showerror("Referral", str(e))
    elif choice == "2":
        new = not c["whatsapp_consent"]
        if new and not messagebox.askyesno("Consent", "Has the customer agreed to get receipts on WhatsApp?"):
            return
        crm.set_whatsapp_consent(conn, cid, new)
    elif choice == "3":
        inv = conn.execute("SELECT id FROM invoices WHERE customer_id=? AND voided=0 ORDER BY id DESC LIMIT 1",
                           (cid,)).fetchone()
        if inv is None:
            messagebox.showinfo("WhatsApp", "No bills for this customer.")
            return
        try:
            link = crm.whatsapp_receipt_link(conn, inv["id"], staff_id=_staff(screen))
        except (ValueError, PermissionError) as e:
            messagebox.showerror("WhatsApp", str(e))
            return
        webbrowser.open(link)   # opens WhatsApp (desktop app or web) with the receipt typed in - staff press Send


def open_feedback_dialog(screen) -> None:
    conn = screen.conn
    cid = None
    try:
        sel = screen.tree.selection()
        cid = int(sel[0]) if sel else None
    except Exception:  # noqa: BLE001
        cid = None
    d = _dialog(screen, "Customer feedback", 620, 520)
    rating = tk.IntVar(value=5)
    topic = tk.StringVar(value="service")
    ctk.CTkLabel(d, text="Rating (1 = very unhappy, 5 = very happy):").pack(anchor="w", padx=16, pady=(12, 0))
    ctk.CTkSegmentedButton(d, values=["1", "2", "3", "4", "5"],
                           command=lambda v: rating.set(int(v))).pack(fill="x", padx=16)
    ctk.CTkLabel(d, text="About:").pack(anchor="w", padx=16, pady=(8, 0))
    ctk.CTkOptionMenu(d, values=list(crm.FEEDBACK_TOPICS), variable=topic).pack(fill="x", padx=16)
    box = ctk.CTkTextbox(d, height=90)
    box.pack(fill="x", padx=16, pady=8)

    def save():
        crm.add_feedback(conn, rating.get(), customer_id=cid, topic=topic.get(), comment=box.get("1.0", "end"),
                         staff_id=_staff(screen))
        messagebox.showinfo("Thank you", "Feedback saved.", parent=d)
        d.destroy()

    def summary():
        rows = crm.feedback_summary(conn, (date.today() - timedelta(days=90)).isoformat(),
                                    (date.today() + timedelta(days=1)).isoformat())
        show_text_report(d, "Feedback, last 90 days", "\n".join(
            f"{r['topic']:13} {r['n']:4} answers, average {r['avg_rating']}, unhappy {r['unhappy']}" for r in rows)
            or "No feedback yet.")
    _buttons(d, [("Save", save, "primary"), ("Last 90 Days", summary, "secondary"), ("Close", d.destroy, "secondary")])


# --------------------------------------------------------------------------- vouchers

def open_voucher_tools(screen) -> None:
    conn = screen.conn
    d = _dialog(screen, "Voucher Tools", 820, 520)
    tree = _table(d, ["#", "Voucher", "Balance", "Change", "Reason", "Asked by"],
                  {"#": 50, "Voucher": 130, "Balance": 90, "Change": 90, "Reason": 240, "Asked by": 120}, rows=9)

    def load():
        tree_clear(tree)
        for a in crm.pending_voucher_adjustments(conn):
            tree_insert(tree, (a["id"], a["code"], f"{a['balance']:,.2f}", f"{a['amount_change']:+,.2f}", a["reason"],
                               a["requested_by_name"] or "-"), iid=str(a["id"]))

    def bulk():
        if not _need(screen, "customer.loyalty", d):
            return
        n = simpledialog.askinteger("Bulk vouchers", "How many vouchers?", parent=d, minvalue=1, maxvalue=500)
        amt = simpledialog.askfloat("Bulk vouchers", "Value of each (LKR):", parent=d, minvalue=1) if n else None
        if not (n and amt):
            return
        company = simpledialog.askstring("Bulk vouchers", "Company (for company/staff vouchers, blank for gift cards):",
                                         parent=d) or None
        exp = simpledialog.askstring("Bulk vouchers", "Expiry date (YYYY-MM-DD, blank = none):", parent=d) or None
        codes = crm.bulk_issue_vouchers(conn, n, amt, reason=f"Bulk issue{' - ' + company if company else ''}",
                                        company=company, expires_at=exp, staff_id=_staff(screen))
        show_text_report(d, "Vouchers issued", f"{len(codes)} x LKR {amt:,.2f}\n\n" + "\n".join(codes)
                         + "\n\nPrint them from the Loyalty screen (Print Voucher) - each has a QR code.")

    def request():
        code = simpledialog.askstring("Change a balance", "Voucher code:", parent=d)
        if not code:
            return
        from .. import loyalty
        v = loyalty.get_voucher(conn, code)
        if v is None:
            messagebox.showerror("Voucher", "Unknown code.", parent=d)
            return
        change = simpledialog.askfloat("Change a balance", f"Balance {v['balance']:,.2f}. Change by (use - to reduce):",
                                       parent=d)
        reason = simpledialog.askstring("Change a balance", "Reason:", parent=d) if change else None
        if change and reason:
            try:
                crm.request_voucher_adjustment(conn, v["id"], change, reason=reason, staff_id=_staff(screen))
            except ValueError as e:
                messagebox.showerror("Voucher", str(e), parent=d)
            load()

    def decide(approve):
        sel = tree.selection()
        if not sel:
            return
        try:
            crm.decide_voucher_adjustment(conn, int(sel[0]), approve=approve, staff_id=_staff(screen))
        except (ValueError, PermissionError) as e:
            messagebox.showerror("Voucher", str(e), parent=d)
        load()

    def liability():
        rows = crm.voucher_liability_detail(conn)
        show_text_report(d, "Money held for vouchers", "Vouchers are money already paid to the shop - kept apart from "
                         "loyalty points.\n\n" + "\n".join(
                             f"{r['holder']:24} {r['batch']:16} {r['vouchers']:4} vouchers  LKR {r['outstanding']:,.2f}"
                             f"  first expiry {r['first_expiry'] or '-'}" for r in rows))

    _buttons(d, [("Bulk / Company Vouchers", bulk, "primary"), ("Ask for a Balance Change", request, "secondary"),
                 ("Approve", lambda: decide(True), "success"), ("Reject", lambda: decide(False), "danger"),
                 ("Voucher Money Held", liability, "secondary"), ("Close", d.destroy, "secondary")])
    load()


# --------------------------------------------------------------------------- background jobs

def open_jobs_dialog(screen) -> None:
    conn = screen.conn
    d = _dialog(screen, "Background Jobs and Backup Checks", 860, 520)
    tree = _table(d, ["Job", "Last run", "Result", "Runs", "Failures", "Last error"],
                  {"Job": 210, "Last run": 130, "Result": 70, "Runs": 50, "Failures": 60, "Last error": 300}, rows=8)
    info = ctk.CTkLabel(d, text="", wraplength=820, justify="left")
    info.pack(anchor="w", padx=16)

    def load():
        tree_clear(tree)
        for t in reliability.task_status(conn):
            tree_insert(tree, (t["name"], (t["last_end"] or t["last_start"] or "")[:16],
                               {1: "OK", 0: "FAILED"}.get(t["last_ok"], "running"), t["runs"], t["failures"],
                               t["last_error"] or ""), tag="overdue" if t["last_ok"] == 0 else None)
        last = reliability.last_backup_check(conn)
        info.configure(text=("Last backup restore check: " + (f"{last['at'][:16]} - {'OK' if last['ok'] else 'FAILED'} "
                                                              f"({last['backup_file']})" if last else "never")))

    def check_now():
        from .. import db
        bdir = db.ensure_output_dir() / "backups"
        latest = reliability.latest_backup(bdir)
        if latest is None:
            messagebox.showinfo("Backup check", "No backups found yet. Make one first (Reports -> Backup).", parent=d)
            return

        def done(res):
            conn.execute("INSERT INTO backup_checks (at, backup_file, ok, detail) VALUES (?,?,?,?)",
                         (res["at"], res["file"], 1 if res["ok"] else 0, str(res["checks"])))
            conn.commit()
            messagebox.showinfo("Backup check", ("The backup restores correctly." if res["ok"] else
                                                 f"PROBLEM: {res['detail']}") + f"\n\n{res['checks']}", parent=d)
            load()
        run_in_background(d, lambda: reliability.verify_backup(latest), done,
                          lambda e: messagebox.showerror("Backup check", str(e), parent=d))

    _buttons(d, [("Check Latest Backup Now", check_now, "primary"), ("Refresh", load, "secondary"),
                 ("Close", d.destroy, "secondary")])
    load()


# --------------------------------------------------------------------------- 3.7 cloud, card terminal, kiosk

def open_cloud_dialog(screen) -> None:
    """Connect this till to SmartGrocer Cloud, sync, see the licence, ship/receive branch transfers."""
    from .. import cloud_sync
    conn = screen.conn
    d = _dialog(screen, "Cloud and Branches", 860, 560)
    info = ctk.CTkLabel(d, text="", wraplength=820, justify="left")
    info.pack(anchor="w", padx=16, pady=(12, 4))
    tree = _table(d, ["#", "Item", "Qty", "From", "To", "Status"],
                  {"#": 50, "Item": 240, "Qty": 60, "From": 150, "To": 150, "Status": 90}, rows=8)
    rows: dict[str, dict] = {}

    def refresh_info():
        if not cloud_sync.is_configured(conn):
            info.configure(text="Not connected. Ask SmartGrocer support for the cloud address and this branch's till key, "
                                "then press 'Connect'. Selling never depends on the cloud.")
            return
        lic = cloud_sync.licence_status(conn)
        last = conn.execute("SELECT value FROM app_settings WHERE key='cloud_last_sync'").fetchone()
        br = conn.execute("SELECT value FROM app_settings WHERE key='cloud_branch'").fetchone()
        info.configure(text=f"Connected as {br[0] if br else '?'}. Last sync: {last[0][:16] if last else 'never'}.\n"
                            f"Licence: {lic['message']}")

    def connect():
        if not _need(screen, "staff.manage", d):
            return
        url = simpledialog.askstring("Cloud", "Cloud address (https://...):", parent=d)
        key = simpledialog.askstring("Cloud", "This branch's till key (sgk_...):", parent=d, show="*") if url else None
        if url and key:
            try:
                cloud_sync.configure(conn, url, key)
            except ValueError as e:
                messagebox.showerror("Cloud", str(e), parent=d)
                return
            sync_now()

    def sync_now():
        def done(res):
            if not res["ok"]:
                messagebox.showwarning("Cloud", res.get("message", "Not synced."), parent=d)
            refresh_info()
            load_transfers()
        run_in_background(d, lambda: _with_conn(screen, cloud_sync.sync), done,
                          lambda e: messagebox.showerror("Cloud", f"Could not reach the cloud: {e}", parent=d))

    def load_transfers():
        tree_clear(tree)
        rows.clear()
        if not cloud_sync.is_configured(conn):
            return

        def done(res):
            me = res.get("branch_id")
            for t in res.get("transfers", []):
                rows[str(t["id"])] = {**t, "_out": t["from_branch"] == me}
                tree_insert(tree, (t["id"], t["name"] or t["code"], t["qty"], t["from_name"], t["to_name"], t["status"]),
                            iid=str(t["id"]))
        run_in_background(d, lambda: _with_conn(screen, cloud_sync.transfers), done, lambda e: None)

    def ship_or_receive():
        sel = tree.selection()
        if not sel:
            return
        t = rows[sel[0]]
        try:
            if t["_out"] and t["status"] == "requested":
                if not _need(screen, "stock.adjust", d) or not messagebox.askyesno(
                        "Send stock", f"Take {t['qty']:g} x {t['name'] or t['code']} out of stock here and send it to "
                        f"{t['to_name']}?", parent=d):
                    return
                cloud_sync.ship_transfer(conn, t, staff_id=_staff(screen))
            elif not t["_out"] and t["status"] == "shipped":
                if not _need(screen, "stock.receive", d):
                    return
                exp = simpledialog.askstring("Receive", "Expiry date on the packs (YYYY-MM-DD; blank if none):",
                                             parent=d) or None
                cloud_sync.receive_transfer(conn, t, expiry_date=exp)
            else:
                messagebox.showinfo("Transfer", "Nothing to do here for this transfer yet.", parent=d)
                return
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("Transfer", str(e), parent=d)
        load_transfers()

    _buttons(d, [("Connect", connect, "secondary"), ("Sync Now", sync_now, "primary"),
                 ("Send / Receive Selected", ship_or_receive, "success"), ("Close", d.destroy, "secondary")])
    refresh_info()
    load_transfers()


def _with_conn(screen, fn):
    """Background work needs its own database connection (SQLite threads)."""
    from .. import db
    c = db.get_conn(screen.app.db_path, check_same_thread=False)
    try:
        return fn(c)
    finally:
        c.close()


def open_card_terminal_dialog(screen) -> None:
    from .. import card_terminal
    conn = screen.conn
    s = card_terminal.settings(conn)
    devices = card_terminal.detect_devices()
    text = ("Card terminal\n\n" + "\n".join(f"- {k}: {v}" for k, v in card_terminal.MODES.items())
            + f"\n\nNow: {s['mode']}; approval code required: {'yes' if s['require_approval'] else 'no'}.\n\n"
            "Devices plugged into this PC:\n" + ("\n".join(f"  {x['port']}  {x['description']}" for x in devices)
                                                 or "  none found")
            + "\n\nA plugged-in bank terminal shows up here, but the till can only send it amounts after the bank "
              "provides its integration (ECR) specification. Until then use it standalone.")
    show_text_report(screen, "Card terminal", text)
    if _need(screen, "staff.manage") and messagebox.askyesno(
            "Card terminal", "Require the terminal's approval code for every card sale?\n"
                             "(Recommended - lets you match card sales to the bank's settlements.)"):
        card_terminal.save_settings(conn, mode="standalone", require_approval=True)
    elif _need(screen, "staff.manage"):
        card_terminal.save_settings(conn, mode="standalone", require_approval=False)


def open_kiosk(screen) -> None:
    from .views.kiosk_screen import open_kiosk as _open
    _open(screen.app)


# --------------------------------------------------------------------------- 3.8 research results

def open_research_results(screen) -> None:
    """All thesis objectives re-evaluated on the live shop data (weekly, or now)."""
    from ..intelligence import research_monitor
    conn = screen.conn
    from ..intelligence import findings
    res = research_monitor.latest(conn)
    show_text_report(screen, "Research findings in the software", findings.as_text())
    if res is not None:
        show_text_report(screen, "Research results", research_monitor.as_text(res))
    if res is None or messagebox.askyesno(
            "Research results", "Re-run every objective on the latest data now?\n(Takes a minute or two - the till "
                                "keeps working.)"):
        run_in_background(screen, lambda: _with_conn(screen, research_monitor.run),
                          lambda r: show_text_report(screen, "Research results", research_monitor.as_text(r)),
                          lambda e: messagebox.showerror("Research results", str(e)))


# --------------------------------------------------------------------------- 3.9 research findings in use

def open_clearance_plan(screen) -> None:
    """Objective 4 for this shop: each slow mover and what the research says to do."""
    from ..intelligence import findings
    conn = screen.conn
    d = _dialog(screen, "Slow Movers - Clearance Plan", 1000, 560)
    ctk.CTkLabel(d, text="Research finding: bundling a slow mover with a fast seller beat discounting in 83% of cases; "
                         "discounts raised revenue but not profit.", wraplength=950, justify="left",
                 text_color=theme.TEXT_MUTED).pack(anchor="w", padx=16, pady=(10, 0))
    tree = _table(d, ["Product", "On hand", "Sales vs usual", "Action", "Partner", "Bundle price", "Normal"],
                  {"Product": 200, "On hand": 70, "Sales vs usual": 100, "Action": 80, "Partner": 190,
                   "Bundle price": 90, "Normal": 80}, rows=12)
    why = ctk.CTkLabel(d, text="Select a product to see why.", wraplength=950, justify="left")
    why.pack(anchor="w", padx=16)
    rows: dict[str, dict] = {}

    def show_why(_e=None):
        sel = tree.selection()
        if sel and sel[0] in rows:
            why.configure(text=rows[sel[0]]["why"])

    tree.bind("<<TreeviewSelect>>", show_why)

    def fill(plan):
        tree_clear(tree)
        rows.clear()
        for r in plan:
            iid = str(r["product_id"])
            rows[iid] = r
            tree_insert(tree, (r["name"], r["on_hand"], f"{r['velocity_ratio']:.0%}", r["action"], r["partner"],
                               f"{r['bundle_price']:.2f}" if r["bundle_price"] else "",
                               f"{r['normal_price']:.2f}" if r["normal_price"] else ""),
                        tag="warning_7day" if r["action"] == "markdown" else None, iid=iid)
        why.configure(text=f"{len(plan)} slow movers with stock. Select one to see why." if plan
                      else "No slow movers with stock right now.")

    def load():
        why.configure(text="Working out the plan from your sales...")
        run_in_background(d, lambda: _with_conn(screen, findings.clearance_plan), fill,
                          lambda e: messagebox.showerror("Clearance plan", str(e), parent=d))

    def make_offer():
        sel = tree.selection()
        r = rows.get(sel[0]) if sel else None
        if r is None or r["action"] != "bundle":
            messagebox.showinfo("Bundle", "Select a product whose action is 'bundle'.", parent=d)
            return
        if not _need(screen, "promotion.manage", d):
            return
        if not messagebox.askyesno("Bundle", f"{r['name']} + {r['partner']} for {r['bundle_price']:.2f} "
                                             f"(normally {r['normal_price']:.2f}) for 14 days?", parent=d):
            return
        try:
            rid = findings.bundle_offer(conn, [r["product_id"], r["partner_id"]], r["bundle_price"],
                                        f"{r['name']} + {r['partner']}", created_by=_staff(screen))
        except ValueError as e:
            messagebox.showerror("Bundle", str(e), parent=d)
            return
        messagebox.showinfo("Bundle", f"Offer #{rid} is live at the till.", parent=d)

    _buttons(d, [("Create bundle offer", make_offer, "primary"), ("Refresh", load, "secondary"),
                 ("Close", d.destroy, "secondary")])
    load()


def open_findings(screen) -> None:
    from ..intelligence import findings
    show_text_report(screen, "Research findings in the software", findings.as_text())
