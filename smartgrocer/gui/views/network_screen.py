"""Till screens: NetworkScreen, open_printer_settings_dialog, open_field_test_report, open_research_export, open_forecast_masking_setting, open_tax_settings_dialog, open_encrypted_backup_dialog, open_setup_wizard, open_customer_display, open_scale_settings, open_backup_copy_settings, open_update_check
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
# Multi-till networking
# --------------------------------------------------------------------------- #

class NetworkScreen(BaseScreen):
    """Connect more than one till to the same live data, wired or
    wireless - one PC (the "Main Till") keeps the real database and shares
    it over the shop's network; any other PC ("Cashier Till") connects to
    it here instead of keeping its own separate copy. See netserver.py /
    netclient.py for how the connection itself works; this screen is just
    the on/off switch and pairing UI for it, in the same spirit as the
    Phone Scanner dialog on the POS screen."""

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("🌐 Network & Multi-Till Sync", subtitle="Connect and synchronize multiple cash registers over local network")  # stays fixed at the top, outside the scrollable area below

        # Everything below goes in a scrollable frame, not straight into
        # `self` - this screen has no treeview or other expanding widget to
        # absorb extra space, so on a smaller screen or with Windows display
        # scaling above 100% its content could overflow with no way at all
        # to reach the rest (see DashboardScreen/POSScreen for the fuller
        # explanation of this same fix).
        body = ctk.CTkScrollableFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True)

        self.hint = ctk.CTkLabel(
            body, text="Connect more than one till to the same stock and sales data - wired Ethernet "
                       "or Wi-Fi both work, this only cares that the tills are on the same network.",
            font=ctk.CTkFont(size=12), text_color=theme.TEXT_MUTED, wraplength=760, justify="left",
        )
        self.hint.pack(anchor="w", padx=12, pady=(0, 10))

        self.status_card = ctk.CTkFrame(body, fg_color=theme.CARD_BG_ALT, corner_radius=10)
        self.status_card.pack(fill="x", padx=12, pady=(0, 14))
        self.status_label = ctk.CTkLabel(
            self.status_card, text="", font=ctk.CTkFont(size=14, weight="bold"),
            text_color=theme.NAVY_DARK, justify="left", wraplength=700,
        )
        self.status_label.pack(anchor="w", padx=16, pady=(14, 4))
        self.status_detail = ctk.CTkLabel(
            self.status_card, text="", font=ctk.CTkFont(size=12), text_color=theme.TEXT_MUTED,
            justify="left", wraplength=700,
        )
        self.status_detail.pack(anchor="w", padx=16, pady=(0, 14))

        btn_row = ctk.CTkFrame(body, fg_color="transparent")
        btn_row.pack(fill="x", padx=12)
        self.share_btn = styled_button(btn_row, "Share This Till's Data", self.start_sharing, kind="primary")
        self.share_btn.pack(side="left")
        self.stop_share_btn = styled_button(btn_row, "Stop Sharing", self.stop_sharing, kind="danger")
        self.stop_share_btn.pack(side="left", padx=8)
        self.connect_btn = styled_button(btn_row, "Connect to Another Till", self.open_connect_dialog,
                                          kind="secondary")
        self.connect_btn.pack(side="left", padx=8)
        self.sync_now_btn = styled_button(btn_row, "Sync Now", self.sync_now, kind="primary")
        self.sync_now_btn.pack(side="left", padx=8)
        self.disconnect_btn = styled_button(btn_row, "Disconnect (Use This PC's Own Data)",
                                             self.disconnect, kind="danger")
        self.disconnect_btn.pack(side="left", padx=8)
        styled_button(btn_row, "Receipt Printer", lambda: open_printer_settings_dialog(self),
                      kind="secondary").pack(side="left", padx=8)
        styled_button(btn_row, "Owner Dashboard", self.open_owner_dashboard,
                      kind="primary").pack(side="left", padx=8)

        setup_row = ctk.CTkFrame(body, fg_color="transparent")
        setup_row.pack(fill="x", padx=12, pady=(10, 0))
        ctk.CTkLabel(setup_row, text="Shop setup:", text_color=theme.TEXT_MUTED).pack(side="left", padx=(0, 6))
        for label, cmd in (("Shop Details", lambda: open_setup_wizard(self, first_run=False)),
                           ("Customer Display", lambda: open_customer_display(self)),
                           ("Scale Labels", lambda: open_scale_settings(self)),
                           ("Backup Copy Folder", lambda: open_backup_copy_settings(self)),
                           ("Check for Updates", lambda: open_update_check(self))):
            styled_button(setup_row, label, cmd, kind="secondary").pack(side="left", padx=4)
        # 3.2: research tools
        research_row = ctk.CTkFrame(body, fg_color="transparent")
        research_row.pack(fill="x", padx=12, pady=(8, 0))
        ctk.CTkLabel(research_row, text="Research:", text_color=theme.TEXT_MUTED).pack(side="left", padx=(0, 6))
        for label, cmd in (("Offline Field Test Report", lambda: open_field_test_report(self)),
                           ("Research Export (anonymised)", lambda: open_research_export(self)),
                           ("Forecast: out-of-stock days", lambda: open_forecast_masking_setting(self))):
            styled_button(research_row, label, cmd, kind="secondary").pack(side="left", padx=4)
        from .. import screens_ext   # 3.4
        styled_button(research_row, "Background Jobs & Backup Check", lambda: screens_ext.open_jobs_dialog(self),
                      kind="secondary").pack(side="left", padx=4)
        styled_button(research_row, "Research Results", lambda: screens_ext.open_research_results(self),
                      kind="primary").pack(side="left", padx=4)
        # 3.7: cloud / branches, card terminal, self-checkout
        cloud_row = ctk.CTkFrame(body, fg_color="transparent")
        cloud_row.pack(fill="x", padx=12, pady=(8, 0))
        ctk.CTkLabel(cloud_row, text="Cloud & devices:", text_color=theme.TEXT_MUTED).pack(side="left", padx=(0, 6))
        for label, fn in (("Cloud & Branches", screens_ext.open_cloud_dialog),
                          ("Card Terminal", screens_ext.open_card_terminal_dialog),
                          ("Start Self-Checkout", screens_ext.open_kiosk)):
            styled_button(cloud_row, label, lambda f=fn: f(self), kind="secondary").pack(side="left", padx=4)

        warning_card = ctk.CTkFrame(body, fg_color=theme.CARD_BG_ALT, corner_radius=8)
        warning_card.pack(fill="x", padx=12, pady=(16, 0))
        ctk.CTkLabel(
            warning_card,
            text="One till has to be the \"Main Till\" - the one whose database is the real one - and "
                 "every other till connects to it as a \"Cashier Till\". Pick whichever PC is least "
                 "likely to be turned off during the day. The first time another till connects, its "
                 "browser/app will show a one-time \"connection not private\" warning, same as the "
                 "phone-scanner feature - that's expected for a private shop network, not a problem.",
            text_color=theme.TEXT_DARK, font=ctk.CTkFont(size=11), wraplength=740, justify="left",
        ).pack(padx=14, pady=12)

    def on_show(self):
        self.refresh()

    def refresh(self):
        is_client = self.app.is_client_till()
        server = self.app.net_server

        if is_client:
            host = self.app.till_config.get("server_host")
            port = self.app.till_config.get("server_port")
            reachable = self.app.conn.ping() if hasattr(self.app.conn, "ping") else False
            is_offline_conn = isinstance(self.app.conn, offline_sync.OfflineConnection)
            pending = self.app.conn.pending_count if is_offline_conn else 0
            self.status_label.configure(
                text=f"Cashier Till - connected to {host}:{port}" if reachable else
                     f"Cashier Till - OFFLINE ({host}:{port} unreachable right now)"
            )
            if reachable:
                self.status_detail.configure(
                    text="This till is using the Main Till's shared data. Disconnect to go back to a "
                         "database that only this PC uses."
                )
            elif is_offline_conn:
                self.status_detail.configure(
                    text=(f"Working offline - {pending} sale(s) queued and will sync automatically "
                          f"once the Main Till is reachable again (checked every 20s), or press \"Sync Now\". "
                          "Selling keeps working from this till's own copy of the shop's data; other changes "
                          "(customers, stock, held carts, settings) wait until the till is back online."
                          if pending else
                          "Working offline - nothing queued yet. Sales made now will sync automatically "
                          "once the Main Till is reachable again, or press \"Sync Now\". Other changes "
                          "(customers, stock, held carts, settings) wait until the till is back online.")
                )
            else:
                self.status_detail.configure(
                    text="Can't reach the Main Till right now - check it's turned on and both PCs are on the "
                         "same network."
                )
        elif server is not None and server.running:
            self.status_label.configure(text="Main Till - sharing this PC's data")
            self.status_detail.configure(
                text=f"Address: {server.url}    Pairing code: {server.pairing_code}\n"
                     f"Connected cashier tills right now: {server.connected_till_count}\n"
                     "On each other till, open the Network screen -> \"Connect to Another Till\" and "
                     "enter this PC's address and pairing code."
            )
        else:
            self.status_label.configure(text="Standalone - this till's data isn't shared")
            self.status_detail.configure(
                text="This is the normal single-till setup: everything stays on this PC. Use "
                     "\"Share This Till's Data\" to let other cashier tills connect to it, or "
                     "\"Connect to Another Till\" if this PC should use another till's data instead."
            )

        self.share_btn.configure(state="disabled" if (is_client or (server and server.running)) else "normal")
        self.stop_share_btn.configure(state="normal" if (server and server.running) else "disabled")
        self.connect_btn.configure(state="disabled" if (is_client or (server and server.running)) else "normal")
        self.disconnect_btn.configure(state="normal" if is_client else "disabled")
        self.sync_now_btn.configure(
            state="normal" if (is_client and isinstance(self.app.conn, offline_sync.OfflineConnection)
                                and not self.app.conn.is_online) else "disabled"
        )

    def start_sharing(self):
        try:
            self.app.start_sharing()
        except OSError as e:
            messagebox.showerror("Could not start sharing", str(e))
            return
        self.refresh()
        messagebox.showinfo(
            "Now sharing",
            f"This till is now the Main Till.\n\nAddress: {self.app.net_server.url}\n"
            f"Pairing code: {self.app.net_server.pairing_code}\n\n"
            "Enter these on each other till's Network screen (\"Connect to Another Till\").",
        )

    def stop_sharing(self):
        if self.app.net_server and self.app.net_server.connected_till_count > 0:
            if not messagebox.askyesno(
                "Cashier tills are connected",
                f"{self.app.net_server.connected_till_count} other till(s) are currently using this "
                "PC's data. Stopping sharing will disconnect them immediately - they won't be able to "
                "ring up sales until reconnected. Stop sharing anyway?",
            ):
                return
        self.app.stop_sharing()
        self.refresh()

    def open_connect_dialog(self):
        dialog = ctk.CTkToplevel(self)
        dialog.title("Connect to Another Till")
        fit_dialog(dialog, 380, 340)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        # Fields go in a scrollable body, packed BEFORE the Connect button -
        # guarantees the button its own space regardless of Windows display
        # scaling; see open_login_dialog in app.py for the full reasoning.
        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True)

        ctk.CTkLabel(
            body, text="Enter the address and pairing code shown on the Main Till's Network screen:",
            wraplength=340, justify="left",
        ).pack(anchor="w", padx=16, pady=(16, 10))

        ctk.CTkLabel(body, text="Main Till address (e.g. 192.168.1.5):").pack(anchor="w", padx=16)
        host_var = tk.StringVar()
        ctk.CTkEntry(body, textvariable=host_var).pack(fill="x", padx=16)

        ctk.CTkLabel(body, text="Port (leave as shown on the Main Till):").pack(anchor="w", padx=16, pady=(10, 0))
        port_var = tk.StringVar(value=str(netserver.DEFAULT_PORT))
        ctk.CTkEntry(body, textvariable=port_var).pack(fill="x", padx=16)

        ctk.CTkLabel(body, text="Pairing code:").pack(anchor="w", padx=16, pady=(10, 0))
        code_var = tk.StringVar()
        ctk.CTkEntry(body, textvariable=code_var).pack(fill="x", padx=16)

        def connect():
            host = host_var.get().strip()
            if not host:
                messagebox.showerror("Invalid input", "Enter the Main Till's address.")
                return
            try:
                port = int(port_var.get().strip())
            except ValueError:
                messagebox.showerror("Invalid input", "Port must be a number.")
                return
            try:
                self.app.connect_to_till(host, port, code_var.get().strip())
            except netclient.RemoteError as e:
                messagebox.showerror("Could not connect", str(e))
                return
            dialog.destroy()
            self.refresh()
            messagebox.showinfo("Connected", "This till is now using the Main Till's shared data.")

        dialog.bind("<Return>", lambda e: connect())
        styled_button(dialog, "Connect", connect, kind="primary", width=140).pack(pady=18)

    def open_owner_dashboard(self):
        """Start the owner dashboard and show the address to open on a phone/laptop on the shop Wi-Fi."""
        try:
            url = self.app.start_dashboard()
        except ImportError:
            messagebox.showerror(
                "Dashboard not installed",
                "The dashboard needs three more packages. On this PC run:\n\n"
                "    venv\\Scripts\\pip install -r requirements.txt\n\nthen restart SmartGrocer.")
            return
        except (ValueError, OSError) as e:
            messagebox.showerror("Can't start the dashboard", str(e))
            return
        messagebox.showinfo(
            "Owner Dashboard",
            f"Open this address on a phone or laptop connected to the shop Wi-Fi:\n\n{url}\n\n"
            "Log in with an Owner or Admin PIN. The first time, the browser warns the connection is "
            "\"not private\" (the certificate is made by this PC, not bought) - choose Advanced, then Continue.")

    def sync_now(self):
        conn = self.app.conn
        if not isinstance(conn, offline_sync.OfflineConnection):
            return
        self.sync_now_btn.configure(state="disabled")

        def work():
            return conn.try_reconnect()

        def done(outcome):
            if outcome["still_offline"]:
                messagebox.showwarning(
                    "Still can't reach the Main Till",
                    "No luck this time" + (f" - {outcome['failed']} transaction(s) remain queued."
                                            if outcome["failed"] else ".") + " Will keep retrying automatically.",
                )
            else:
                messagebox.showinfo(
                    "Synced",
                    f"Reconnected - {outcome['synced']} queued sale(s) synced to the Main Till."
                    if outcome["synced"] else "Reconnected to the Main Till.",
                )
            if outcome.get("review"):
                _show_sync_review(self, conn)
            self.refresh()

        run_in_background(self, work, done, lambda e: (self.sync_now_btn.configure(state="normal"), self.refresh()))

    def disconnect(self):
        if not messagebox.askyesno(
            "Disconnect this till?",
            "This till will go back to using a database that only this PC can see, starting empty "
            "unless it had one before. Any sales made while connected (including anything still queued "
            "offline and not yet synced) stay on the Main Till/this till's own offline queue - they "
            "won't be copied here. Continue?",
        ):
            return
        self.app.disconnect_from_till()
        self.refresh()


def _show_sync_review(parent, conn) -> None:
    """Tell the cashier/owner about offline sales the Main Till could not
    accept automatically (e.g. a product deleted while this till was
    offline), so nobody assumes they synced. Details stay in the outbox;
    nothing is lost."""
    entries = [e for e in conn.sync_log(limit=200) if e["status"] == "review"]
    if not entries:
        return
    lines = [
        f"- {e['local_invoice_no'] or 'entry ' + str(e['id'])} ({e['queued_at']}): {e['last_error']}"
        for e in entries[:10]
    ]
    more = f"\n...and {len(entries) - 10} more." if len(entries) > 10 else ""
    messagebox.showwarning(
        "Some offline sales need checking",
        f"{len(entries)} offline sale(s) could not be added to the Main Till automatically. "
        "They are kept safely on this till. Check them with the Owner:\n\n" + "\n".join(lines) + more,
        parent=parent,
    )


def open_printer_settings_dialog(parent) -> None:
    config = printing_module.load_config()
    dialog = ctk.CTkToplevel(parent)
    dialog.title("Receipt Printer")
    fit_dialog(dialog, 420, 520)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
    body.pack(fill="both", expand=True)
    modes = {"No thermal printer (open receipt to print)": "none", "Printer installed in Windows": "windows",
             "Network / Wi-Fi printer (IP address)": "network"}
    mode_label = next((k for k, v in modes.items() if v == config["mode"]), list(modes)[0])
    ctk.CTkLabel(body, text="How is the receipt printer connected?").pack(anchor="w", padx=16, pady=(14, 0))
    mode_var = tk.StringVar(value=mode_label)
    ctk.CTkOptionMenu(body, values=list(modes), variable=mode_var, width=360).pack(padx=16)
    ctk.CTkLabel(body, text="Windows printer name (exactly as in Settings > Printers):").pack(anchor="w", padx=16, pady=(12, 0))
    name_var = tk.StringVar(value=config["printer_name"])
    ctk.CTkEntry(body, textvariable=name_var, width=360).pack(padx=16)
    ctk.CTkLabel(body, text="Network printer IP address (port 9100):").pack(anchor="w", padx=16, pady=(12, 0))
    host_var = tk.StringVar(value=config["host"])
    ctk.CTkEntry(body, textvariable=host_var, width=360).pack(padx=16)
    drawer_var = tk.BooleanVar(value=bool(config["open_drawer_on_cash"]))
    ctk.CTkCheckBox(body, text="Open the cash drawer after a cash sale", variable=drawer_var).pack(anchor="w", padx=16, pady=14)

    def current() -> dict:
        return {"mode": modes[mode_var.get()], "printer_name": name_var.get().strip(),
                "host": host_var.get().strip(), "open_drawer_on_cash": drawer_var.get()}

    def save():
        try:
            printing_module.save_config(current())
        except ValueError as e:
            messagebox.showerror("Check the settings", str(e), parent=dialog)
            return
        messagebox.showinfo("Saved", "Printer settings saved for this till.", parent=dialog)
        dialog.destroy()

    def test():
        cfg = {**printing_module.load_config(), **current()}
        try:
            printing_module.send(printing_module.receipt_bytes(
                "SmartGrocer\nPrinter test\n" + "-" * 32 + "\nIf you can read this, printing works.", open_drawer=False), cfg)
        except Exception as e:
            messagebox.showerror("Test failed", str(e), parent=dialog)
            return
        messagebox.showinfo("Sent", "A test page was sent to the printer.", parent=dialog)

    row = ctk.CTkFrame(dialog, fg_color="transparent")
    row.pack(pady=12)
    styled_button(row, "Print Test Page", test, kind="secondary").pack(side="left", padx=6)
    styled_button(row, "Save", save, kind="primary").pack(side="left", padx=6)


def open_field_test_report(screen) -> None:
    """3.2 (Objective 6b): measurements for the offline field test - see
    the field-test protocol in the research documents for how to run the test at the shop."""
    from ... import field_test, offline_sync
    mirror = offline_sync.mirror_db_path(screen.app.db_path)
    if not mirror.exists():
        picked = filedialog.askopenfilename(parent=screen, title="Choose the Cashier Till's offline_mirror.db",
                                            filetypes=[("SQLite database", "*.db"), ("All files", "*.*")])
        if not picked:
            return
        mirror = Path(picked)
    start = simpledialog.askstring("Field test", "Test start date (YYYY-MM-DD, blank = everything):", parent=screen)
    if start is None:
        return
    try:
        rep = field_test.report(mirror, screen.conn, start=start.strip() or None)
    except (OSError, ValueError, sqlite3.Error) as e:
        messagebox.showerror("Field test", str(e), parent=screen)
        return
    try:   # 3.8: keep the result for Objective 6b in Research Results (only on the Main Till's own database)
        if isinstance(screen.conn, sqlite3.Connection):
            from ...intelligence import research_monitor
            research_monitor.save_field_test(screen.conn, rep)
    except Exception:  # noqa: BLE001
        pass
    text = field_test.as_text(rep)
    show_text_report(screen, "Offline field test", text)
    path = filedialog.asksaveasfilename(parent=screen, title="Save the field test result (optional)",
                                        defaultextension=".json", initialfile=f"field_test_{date.today()}.json",
                                        filetypes=[("JSON", "*.json")])
    if path:
        import json
        with open(path, "w", encoding="utf-8") as f:
            json.dump(rep, f, indent=2, default=str)


def open_research_export(screen) -> None:
    from ... import research_export
    if not permissions_module.can(screen.conn, screen.app.current_staff_id, "customer.erase"):
        messagebox.showwarning("Owner required", "Only the Owner can make a research export.", parent=screen)
        return
    if not isinstance(screen.conn, sqlite3.Connection):
        messagebox.showwarning("Main Till only", "Make the research export on the Main Till.", parent=screen)
        return
    folder = filedialog.askdirectory(parent=screen, title="Folder for the research export (not inside OneDrive)")
    if not folder:
        return

    def done(path):
        messagebox.showinfo("Research export", f"Saved in:\n{path}\n\nNames, phone numbers and other personal "
                            "details were removed. Read README.txt there for what each file holds.", parent=screen)
    run_in_background(screen, lambda: research_export.export(screen.conn, folder), done,
                      lambda e: messagebox.showerror("Research export", str(e), parent=screen))


def open_forecast_masking_setting(screen) -> None:
    from ...intelligence import availability
    on = availability.mask_enabled(screen.conn)
    if messagebox.askyesno("Forecasts and out-of-stock days", (
            "Days when an item was out of stock show zero sales, but people still wanted it. If those days are "
            "used as they are, forecasts order too little.\n\nWhen this is ON, the reorder list replaces "
            "out-of-stock days with the item's usual sales before forecasting. (The thesis results were made "
            f"with it OFF.)\n\nNow: {'ON' if on else 'OFF'}.\n\nTurn it ON?"), parent=screen):
        settings_store.set(screen.conn, "forecast_mask_unavailable", "1")
    else:
        settings_store.set(screen.conn, "forecast_mask_unavailable", "0")


def open_tax_settings_dialog(screen) -> None:
    conn = screen.conn
    if not permissions_module.can(conn, screen.app.current_staff_id, "settings.tax"):
        messagebox.showwarning("Owner required", "Only the Owner can change VAT settings.")
        return
    st = tax_module.settings(conn)
    dialog = ctk.CTkToplevel(screen)
    dialog.title("Tax / VAT Settings")
    fit_dialog(dialog, 480, 640)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
    body.pack(fill="both", expand=True)
    ctk.CTkLabel(body, text=("Only switch VAT on if the business is VAT-registered with the IRD "
                             "(required above LKR 60 million of taxable sales a year). Check the IRD's current "
                             "rates and exempt items first."),
                 wraplength=420, justify="left", text_color=theme.TEXT_MUTED).pack(anchor="w", padx=16, pady=(14, 6))
    fields = {}
    for key, label in (("business_name", "Business name"), ("business_address", "Business address"),
                       ("business_tin", "Business TIN"), ("vat_reg_no", "VAT registration number")):
        ctk.CTkLabel(body, text=label + ":").pack(anchor="w", padx=16, pady=(8, 0))
        var = tk.StringVar(value=st.get(key) or "")
        ctk.CTkEntry(body, textvariable=var, width=420).pack(padx=16)
        fields[key] = var
    vat_var = tk.BooleanVar(value=bool(st.get("vat_registered")))
    incl_var = tk.BooleanVar(value=bool(st.get("prices_include_vat", 1)))
    ctk.CTkCheckBox(body, text="This business is VAT-registered (show and record VAT)", variable=vat_var).pack(anchor="w", padx=16, pady=(14, 4))
    ctk.CTkCheckBox(body, text="Shelf prices already include VAT (normal for a shop)", variable=incl_var).pack(anchor="w", padx=16, pady=4)
    ctk.CTkLabel(body, text="Tax category for items not set individually:").pack(anchor="w", padx=16, pady=(10, 0))
    default_var = tk.StringVar(value=st.get("default_tax_category") or "STANDARD")
    ctk.CTkOptionMenu(body, values=list(tax_module.CATEGORIES), variable=default_var, width=420).pack(padx=16)

    ctk.CTkLabel(body, text="Set a whole product category at once:", font=ctk.CTkFont(weight="bold")).pack(anchor="w", padx=16, pady=(16, 2))
    row = ctk.CTkFrame(body, fg_color="transparent")
    row.pack(fill="x", padx=16)
    cats = pos.list_categories(conn) or ["(none)"]
    pcat_var, tcat_var = tk.StringVar(value=cats[0]), tk.StringVar(value="EXEMPT")
    ctk.CTkOptionMenu(row, values=cats, variable=pcat_var, width=200).pack(side="left")
    ctk.CTkOptionMenu(row, values=list(tax_module.CATEGORIES), variable=tcat_var, width=120).pack(side="left", padx=6)

    def apply_category():
        n = tax_module.set_category_for_product_category(conn, pcat_var.get(), tcat_var.get())
        messagebox.showinfo("Updated", f"{n} product(s) in {pcat_var.get()} set to {tcat_var.get()}.", parent=dialog)

    styled_button(row, "Apply", apply_category, kind="secondary").pack(side="left")
    rates = ", ".join(f"{r['category']} {r['rate_pct']:g}% from {r['valid_from']}" for r in tax_module.rate_history(conn)
                      if r["valid_to"] is None)
    ctk.CTkLabel(body, text=f"Rates in force: {rates}", wraplength=420, justify="left",
                 text_color=theme.TEXT_MUTED).pack(anchor="w", padx=16, pady=(12, 0))
    ctk.CTkLabel(body, text=("RAMIS e-invoicing: not connected. The IRD has not yet published the integration "
                             "specification for shops; SmartGrocer keeps a submission queue ready for it."),
                 wraplength=420, justify="left", text_color=theme.TEXT_MUTED).pack(anchor="w", padx=16, pady=(8, 0))

    def save():
        values = {k: v.get().strip() or None for k, v in fields.items()}
        values.update(prices_include_vat=1 if incl_var.get() else 0, default_tax_category=default_var.get())
        try:
            tax_module.update_settings(conn, **values)
            tax_module.update_settings(conn, vat_registered=1 if vat_var.get() else 0)
        except ValueError as e:
            messagebox.showerror("Check the settings", str(e), parent=dialog)
            return
        audit.record(conn, actor_staff_id=screen.app.current_staff_id, action="settings.tax",
                     details=f"VAT {'on' if vat_var.get() else 'off'}, prices {'incl.' if incl_var.get() else 'excl.'} VAT")
        messagebox.showinfo("Saved", "Tax settings saved.", parent=dialog)
        dialog.destroy()

    styled_button(dialog, "Save", save, kind="primary").pack(pady=12)


# --------------------------------------------------------------------------- #
# Phase 10 (Dec 2026): encrypted backup for copies that leave the shop.
# --------------------------------------------------------------------------- #

def open_encrypted_backup_dialog(screen) -> None:
    if not permissions_module.can(screen.conn, screen.app.current_staff_id, "backup.make"):
        messagebox.showwarning("Admin required", "Log in as Admin or Owner to make backups.")
        return
    dialog = ctk.CTkToplevel(screen)
    dialog.title("Encrypted Backup (USB / cloud)")
    fit_dialog(dialog, 420, 330)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    ctk.CTkLabel(dialog, text=("For a copy you take out of the shop. Without the passphrase nobody can open it - "
                               "including you, so write it down and keep it safe."),
                 wraplength=380, justify="left", text_color=theme.TEXT_MUTED).pack(anchor="w", padx=16, pady=(16, 8))
    pw1, pw2 = tk.StringVar(), tk.StringVar()
    for label, var in (("Passphrase (8+ characters):", pw1), ("Repeat passphrase:", pw2)):
        ctk.CTkLabel(dialog, text=label).pack(anchor="w", padx=16, pady=(6, 0))
        ctk.CTkEntry(dialog, textvariable=var, width=380, show="●").pack(padx=16)

    def save():
        if pw1.get() != pw2.get():
            messagebox.showerror("Passphrases differ", "The two passphrases don't match.", parent=dialog)
            return
        folder = filedialog.askdirectory(parent=dialog, title="Where to save the encrypted backup (e.g. a USB drive)")
        if not folder:
            return
        try:
            path = reports.encrypted_backup(screen.app.db_path, folder, pw1.get())
        except (ValueError, OSError, sqlite3.Error) as e:
            messagebox.showerror("Backup failed", str(e), parent=dialog)
            return
        messagebox.showinfo("Saved", f"Encrypted backup saved:\n{path}", parent=dialog)
        dialog.destroy()

    styled_button(dialog, "Choose Folder and Save", save, kind="primary").pack(pady=16)



# ---------------------------------------------------------------------------
# 3.0 setup: first-run wizard, customer display, scale labels, backup copy,
# update check, label printing
# ---------------------------------------------------------------------------

def open_setup_wizard(parent, first_run: bool = False) -> None:
    """Shop name/address/phone and receipt footer; on first run also the
    Owner's own PIN (replacing the default) and loyalty on/off."""
    conn = parent.conn
    if not first_run:
        staff_id = _logged_in_staff(parent)
        if staff_id is None:
            return
        if permissions_module.role_of(conn, staff_id) not in ("owner", "admin"):
            messagebox.showwarning("Not allowed", "Only the Owner or an Admin can change shop details.", parent=parent)
            return
    shop = settings_store.shop(conn)
    dialog = ctk.CTkToplevel(parent)
    dialog.title("Welcome to SmartGrocer - shop setup" if first_run else "Shop details")
    fit_dialog(dialog, 460, 640 if first_run else 480)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
    body.pack(fill="both", expand=True, padx=12, pady=8)
    if first_run:
        ctk.CTkLabel(body, text="Let's set up your shop. You can change all of this later\n"
                     "(Network → Shop Details).", text_color=theme.TEXT_DARK, justify="left").pack(anchor="w", pady=6)
    vars_ = {}
    for key, label in (("shop_name", "Shop name (top of every receipt)"), ("shop_tagline", "Second line"),
                       ("shop_address", "Address"), ("shop_phone", "Phone"), ("receipt_footer", "Receipt footer")):
        ctk.CTkLabel(body, text=label, text_color=theme.TEXT_DARK, anchor="w").pack(fill="x", pady=(6, 0))
        v = tk.StringVar(value=shop[key])
        ctk.CTkEntry(body, textvariable=v).pack(fill="x")
        vars_[key] = v
    pin_var, pin2_var, loyalty_var = tk.StringVar(), tk.StringVar(), tk.IntVar(value=0)
    if first_run:
        ctk.CTkLabel(body, text="New Owner PIN (replaces the default 1234)", text_color=theme.TEXT_DARK,
                     anchor="w").pack(fill="x", pady=(10, 0))
        ctk.CTkEntry(body, textvariable=pin_var, show="•").pack(fill="x")
        ctk.CTkLabel(body, text="Type it again", text_color=theme.TEXT_DARK, anchor="w").pack(fill="x", pady=(6, 0))
        ctk.CTkEntry(body, textvariable=pin2_var, show="•").pack(fill="x")
        ctk.CTkCheckBox(body, text="Use loyalty points (1 point per Rs. 100; 100 points = Rs. 50)",
                        variable=loyalty_var).pack(anchor="w", pady=10)

    def save():
        try:
            if first_run:
                if pin_var.get() != pin2_var.get():
                    raise ValueError("The two PINs are different.")
                settings_store.complete_setup(
                    conn, shop_name=vars_["shop_name"].get(), tagline=vars_["shop_tagline"].get(),
                    address=vars_["shop_address"].get(), phone=vars_["shop_phone"].get(),
                    footer=vars_["receipt_footer"].get(), owner_pin=pin_var.get() or None,
                    loyalty_on=bool(loyalty_var.get()))
            else:
                if not vars_["shop_name"].get().strip():
                    raise ValueError("Enter the shop's name.")
                settings_store.set_many(conn, {k: v.get().strip() for k, v in vars_.items()})
        except ValueError as e:
            messagebox.showerror("Not saved", str(e), parent=dialog)
            return
        dialog.destroy()

    def later():
        settings_store.set(conn, "setup_done", "1")
        dialog.destroy()

    row = ctk.CTkFrame(dialog, fg_color="transparent")
    row.pack(pady=10)
    styled_button(row, "Save", save, kind="success").pack(side="left", padx=6)
    if first_run:
        styled_button(row, "Skip for now", later, kind="secondary").pack(side="left", padx=6)


def open_customer_display(parent) -> None:
    app = parent.app
    if getattr(app, "customer_display", None) is not None:
        try:
            app.customer_display.lift()
            return
        except Exception:
            app.customer_display = None
    from ..customer_display import CustomerDisplay
    app.customer_display = CustomerDisplay(app, settings_store.get(parent.conn, "shop_name"))
    app.customer_display.protocol("WM_DELETE_WINDOW", lambda: (app.customer_display.destroy(),
                                                              setattr(app, "customer_display", None)))
    messagebox.showinfo("Customer display", "Drag the window onto the customer's screen and press F11 for "
                        "full screen.", parent=parent)


def open_scale_settings(parent) -> None:
    conn = parent.conn
    cfg = catalog_ext.scale_settings(conn)
    raw = simpledialog.askstring(
        "Scale labels",
        "Labels from a weighing scale start with 2 (EAN-13).\n"
        "Enter: on/off, weight/price, digits in the item code\n"
        "(the usual setting is: on, weight, 5 - item code 5 digits, then the weight in grams)",
        initialvalue=f"{'on' if cfg['scale_enabled'] == '1' else 'off'}, {cfg['scale_mode']}, {cfg['scale_code_digits']}",
        parent=parent)
    if not raw:
        return
    try:
        on, mode, digits = [x.strip().lower() for x in raw.split(",")]
        if on not in ("on", "off") or mode not in ("weight", "price") or not (4 <= int(digits) <= 6):
            raise ValueError
    except ValueError:
        messagebox.showerror("Not saved", "Use: on, weight, 5", parent=parent)
        return
    settings_store.set_many(conn, {"scale_enabled": "1" if on == "on" else "0", "scale_mode": mode,
                                   "scale_code_digits": digits})


def open_backup_copy_settings(parent) -> None:
    conn = parent.conn
    folder = filedialog.askdirectory(parent=parent, title="Folder for a copy of each daily backup (USB or cloud folder)")
    if not folder:
        if messagebox.askyesno("Backup copy", "Stop copying backups to another folder?", parent=parent):
            settings_store.set(conn, "backup_copy_dir", "")
        return
    settings_store.set(conn, "backup_copy_dir", folder)
    messagebox.showinfo("Backup copy", f"Each daily backup will also be copied to:\n{folder}\n\n"
                        "Only the finished backup file is copied - the shop's live data stays on this PC.",
                        parent=parent)


def open_update_check(parent) -> None:
    from ... import updates
    conn = parent.conn
    url = settings_store.get(conn, "update_url")
    if not url:
        url = simpledialog.askstring("Updates", "Address of the update file (leave blank to install updates by hand):",
                                     parent=parent) or ""
        if not url:
            return
        settings_store.set(conn, "update_url", url.strip())

    def work():
        return updates.check(url)

    def done(res):
        if res["newer"]:
            messagebox.showinfo("Update available", f"Version {res['latest']} is available (you have {res['current']}).\n"
                                f"{res['link']}\n\nMake a backup, then run the installer when the shop is quiet.",
                                parent=parent)
        else:
            messagebox.showinfo("Up to date", f"You have the latest version ({res['current']}).", parent=parent)

    run_in_background(parent, work, done, lambda e: messagebox.showwarning("Update check", str(e), parent=parent))

