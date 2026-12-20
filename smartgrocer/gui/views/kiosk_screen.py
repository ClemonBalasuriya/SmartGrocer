"""Self-checkout kiosk (3.7).

A full-screen till for customers: they scan their own items and press
Finish. The bill is saved as a held bill with a short number; the customer
pays at the counter, where the cashier resumes it (Resume Held) and takes
cash, card or LankaQR as usual. This works with a normal USB barcode/QR
scanner and needs no payment hardware.

Paying at the kiosk itself needs an integrated card terminal or LankaQR
provider API - not possible until the bank / provider supplies one (see
card_terminal.py). Leaving kiosk mode needs a staff PIN.
"""

from __future__ import annotations

from .common import *  # noqa: F401,F403
from ... import pos, staff as staff_module_k


class KioskWindow(ctk.CTkToplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.conn = app.conn
        self.lines: list[dict] = []
        self.title("SmartGrocer Self-Checkout")
        self.configure(fg_color=theme.BG_LIGHT)
        try:
            self.attributes("-fullscreen", True)
        except Exception:  # noqa: BLE001
            pass
        self.protocol("WM_DELETE_WINDOW", self.exit_kiosk)
        self.bind("<Escape>", lambda _e: self.exit_kiosk())
        ctk.CTkLabel(self, text="Scan your items", font=("Segoe UI", 34, "bold"),
                     text_color=theme.TEXT_DARK).pack(pady=(30, 6))
        ctk.CTkLabel(self, text="Hold each barcode under the scanner. Ask staff for loose items sold by weight.",
                     font=("Segoe UI", 16), text_color=theme.TEXT_MUTED).pack()
        self.scan_var = tk.StringVar()
        self.entry = ctk.CTkEntry(self, textvariable=self.scan_var, width=420, height=44, font=("Segoe UI", 18),
                                  placeholder_text="scanner types here")
        self.entry.pack(pady=14)
        self.entry.bind("<Return>", lambda _e: self.scan())
        self.msg = ctk.CTkLabel(self, text="", font=("Segoe UI", 16))
        self.msg.pack()
        self.listbox = ctk.CTkTextbox(self, width=760, height=330, font=("Consolas", 18))
        self.listbox.pack(pady=10)
        self.total_label = ctk.CTkLabel(self, text="Total  LKR 0.00", font=("Segoe UI", 30, "bold"))
        self.total_label.pack(pady=6)
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(pady=14)
        styled_button(row, "Remove last item", self.remove_last, kind="secondary", height=52, width=220).pack(side="left", padx=10)
        styled_button(row, "Finish - pay at the counter", self.finish, kind="success", height=52, width=320).pack(side="left", padx=10)
        styled_button(row, "Start again", self.clear, kind="danger", height=52, width=180).pack(side="left", padx=10)
        self.after(300, self.entry.focus_set)

    def _redraw(self):
        self.listbox.delete("1.0", "end")
        total = 0.0
        for ln in self.lines:
            line_total = ln["qty"] * ln["price"]
            total += line_total
            self.listbox.insert("end", f"{ln['name'][:30]:30} {ln['qty']:>4g} x {ln['price']:>9,.2f} {line_total:>11,.2f}\n")
        self.total_label.configure(text=f"Total  LKR {total:,.2f}")
        self.entry.focus_set()

    def scan(self):
        code = self.scan_var.get().strip()
        self.scan_var.set("")
        if not code:
            return
        p, gs1 = pos.scan_code(self.conn, code)
        if p is None:
            self.msg.configure(text="Item not found - please ask staff.", text_color=theme.DANGER_RED)
            return
        if gs1 and gs1.get("expired"):
            self.msg.configure(text=f"{p['name_en']} looks expired - please hand it to staff.", text_color=theme.DANGER_RED)
            return
        choices = pos.price_choices(self.conn, p["id"])
        price = min(c["price"] for c in choices) if choices else float(p["cash_price"])
        for ln in self.lines:   # same item again -> one more
            if ln["product_id"] == p["id"] and not gs1:
                ln["qty"] += 1
                break
        else:
            self.lines.append({"product_id": p["id"], "name": p["name_en"], "qty": 1, "price": price,
                               "expiry_hint": (gs1 or {}).get("expiry"), "lot_hint": (gs1 or {}).get("lot")})
        self.msg.configure(text=f"Added {p['name_en']}", text_color=theme.SUCCESS_GREEN)
        self._redraw()

    def remove_last(self):
        if self.lines:
            ln = self.lines[-1]
            ln["qty"] -= 1
            if ln["qty"] <= 0:
                self.lines.pop()
        self._redraw()

    def clear(self):
        self.lines = []
        self.msg.configure(text="")
        self._redraw()

    def finish(self):
        if not self.lines:
            return
        cart = [pos.CartLine(ln["product_id"], ln["qty"], expiry_hint=ln.get("expiry_hint"), lot_hint=ln.get("lot_hint"))
                for ln in self.lines]
        hid = pos.hold_cart(self.conn, staff_id=self.app.current_staff_id, cart=cart, price_tier="cash",
                            note="Self-checkout")
        total = sum(ln["qty"] * ln["price"] for ln in self.lines)
        self.clear()
        messagebox.showinfo("Thank you", f"Your bill number is  {hid}\n\nTotal about LKR {total:,.2f}.\n"
                                         "Please pay at the counter and give this number to the cashier.", parent=self)

    def exit_kiosk(self):
        pin = simpledialog.askstring("Staff only", "Staff PIN to leave self-checkout:", show="*", parent=self)
        if pin and staff_module_k.verify_pin(self.conn, self.app.current_staff_id, pin):
            self.destroy()


def open_kiosk(app) -> None:
    if not messagebox.askyesno("Self-checkout", "Start the self-checkout screen on this till?\n\n"
                               "Customers scan items and pay at the counter. Leaving needs your PIN."):
        return
    KioskWindow(app)
