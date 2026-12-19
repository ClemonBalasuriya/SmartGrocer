"""Customer-facing display (3.0): a second window for a second monitor or a
small screen turned towards the customer. Shows the last item scanned,
the running total and the change after payment. Drag it onto the second
screen and press F11 for full screen.

(Pole displays that plug into a serial/USB port use their own command
sets per model, so they aren't driven directly; a small HDMI/USB monitor
works with this window.)
"""

from __future__ import annotations

import customtkinter as ctk

from . import theme


class CustomerDisplay(ctk.CTkToplevel):
    def __init__(self, master, shop_name: str = "SmartGrocer"):
        super().__init__(master)
        self.title("Customer display")
        self.geometry("800x480")
        self.configure(fg_color=theme.CHARCOAL_DARK)
        self._full = False
        self.bind("<F11>", lambda e: self._toggle_full())
        self.bind("<Escape>", lambda e: self._set_full(False))
        ctk.CTkLabel(self, text=shop_name, text_color=theme.TEAL,
                     font=ctk.CTkFont(family="Segoe UI", size=34, weight="bold")).pack(pady=(30, 10))
        self.item = ctk.CTkLabel(self, text="Welcome!", text_color="#FFFFFF",
                                 font=ctk.CTkFont(family="Segoe UI", size=30))
        self.item.pack(pady=20)
        self.total = ctk.CTkLabel(self, text="", text_color="#FFFFFF",
                                  font=ctk.CTkFont(family="Segoe UI", size=56, weight="bold"))
        self.total.pack(pady=10)
        self.note = ctk.CTkLabel(self, text="", text_color=theme.TEXT_ON_DARK,
                                 font=ctk.CTkFont(family="Segoe UI", size=22))
        self.note.pack(pady=10)

    def _set_full(self, on: bool):
        self._full = on
        self.attributes("-fullscreen", on)

    def _toggle_full(self):
        self._set_full(not self._full)

    def show_cart(self, cart: list[dict], payable: float, savings: float = 0.0):
        if not cart:
            return  # keep "Change / Thank you" on screen until the next customer's first item
        last = cart[-1]
        qty = f"{last['qty']:g} x " if last["qty"] != 1 else ""
        self.item.configure(text=f"{qty}{last['name']}   Rs. {last['qty'] * last['unit_price']:,.2f}")
        self.total.configure(text=f"Total  Rs. {payable:,.2f}")
        self.note.configure(text=f"You save Rs. {savings:,.2f}" if savings > 0.004 else
                            f"{len(cart)} item{'s' if len(cart) != 1 else ''}")

    def show_change(self, paid: float, change: float):
        self.item.configure(text=f"Paid  Rs. {paid:,.2f}")
        self.total.configure(text=f"Change  Rs. {change:,.2f}" if change > 0.004 else "Thank you!")
        self.note.configure(text="Thank you for shopping with us!")
