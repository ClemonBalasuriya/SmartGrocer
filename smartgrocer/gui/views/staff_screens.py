"""Till screens: StaffScreen, ActivityLogScreen, open_role_permissions_dialog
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
# Staff / cashiers
# --------------------------------------------------------------------------- #

class StaffScreen(BaseScreen):
    """Add cashiers/admins and set them up, without needing a developer to
    reach into the database by hand every time someone new joins the till.
    Everyone can see the list, since a cashier glancing at who's on shift is
    harmless. Adding staff or editing someone's saved contact info needs
    Admin or Owner. Activating/deactivating someone (this app's version of
    "removing" a staff member - see staff.py's docstring for why it's
    deactivate-not-delete) is Owner-only, same as removing an item in
    Inventory - a bigger call than Admin's day-to-day account upkeep.

    Nobody manages anyone else's PIN here anymore - not even the Owner.
    Every account only ever changes its OWN PIN, either directly ("Change
    My PIN" in the sidebar) or via a random one emailed/texted to itself if
    forgotten ("Forgot PIN?" on the Login screen) - see staff.py's module
    docstring for why a "reset someone else's PIN" feature was removed
    (an Admin/Owner being able to silently hand themselves access to any
    account was exactly the kind of thing worth not having at all). What
    THIS screen's "Edit Contact Info" is for: making sure someone actually
    HAS an email/phone on file, so Forgot PIN has somewhere to send their
    reset to if they ever need it.

    There is exactly one Owner account, always - db.py seeds it
    automatically, staff.add_staff refuses to create a second one, and
    staff.set_active refuses to deactivate it, so it can never be created,
    duplicated, or removed from here.

    Every sensitive change made here (adding staff, editing contact info,
    activating/deactivating) is written to the Activity Log (audit.py) with
    who did it, and a best-effort notification (notifications.py) is sent
    to the Owner so nothing has to be discovered after the fact."""

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("👤 Staff & Access Control", subtitle="Manage cashier accounts, role permissions, and access PIN credentials")

        self.hint = ctk.CTkLabel(
            self, text="", font=ctk.CTkFont(size=12), text_color=theme.TEXT_MUTED, wraplength=700,
        )
        self.hint.pack(anchor="w", padx=12, pady=(0, 8))

        # grid, not pack/side="left" - four buttons shrink to fit a narrower
        # window or a scaled-up-DPI screen instead of the last one or two
        # running off the edge.
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12)
        for col in range(4):
            top.grid_columnconfigure(col, weight=1, uniform="staff_top")
        styled_button(top, "Refresh", self.refresh, kind="secondary").grid(
            row=0, column=0, sticky="ew", padx=(0, 4))
        self.add_btn = styled_button(top, "Add Staff", self.open_add_dialog, kind="primary")
        self.add_btn.grid(row=0, column=1, sticky="ew", padx=4)
        self.contact_btn = styled_button(top, "Edit Contact Info", self.open_edit_contact_dialog, kind="secondary")
        self.contact_btn.grid(row=0, column=2, sticky="ew", padx=4)
        self.toggle_btn = styled_button(top, "Activate / Deactivate", self.toggle_active, kind="danger")
        self.toggle_btn.grid(row=0, column=3, sticky="ew", padx=(4, 0))
        self.perm_btn = styled_button(top, "Role Permissions", lambda: open_role_permissions_dialog(self),
                                      kind="secondary")
        self.perm_btn.grid(row=0, column=4, sticky="ew", padx=(8, 0))

        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12, pady=10)
        self.tree = make_treeview(
            tree_frame, ["Name", "Role", "Status"], {"Name": 220, "Role": 120, "Status": 120},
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
        """True for anyone holding "staff.manage" (Admin and Owner by default)."""
        return self.app.logged_in and permissions_module.can(
            self.conn, self.app.current_staff_id, permissions_module.SCREEN_PRIVILEGE["staff"])

    def _is_owner(self) -> bool:
        """Removing (deactivating) a staff member is Owner-only, same as
        removing an item in Inventory - Admin can add staff and fix their
        contact info, but taking someone off the roster is a bigger call
        reserved for the Owner."""
        return self._current_role() == "owner"

    def _actor_label(self) -> str:
        row = self.conn.execute(
            "SELECT name, role FROM staff WHERE id=?", (self.app.current_staff_id,)
        ).fetchone()
        if not row:
            return "Someone"
        return f"{row['role'].capitalize()} {row['name']}"

    def refresh(self):
        is_admin = self._is_admin()
        is_owner = self._is_owner()
        self.hint.configure(
            text="Logged in as " + ("Owner" if is_owner else "Admin")
            + (" - you can add staff, edit contact info, or activate/deactivate someone below."
               if is_owner else
               " - you can add staff or edit contact info. Only the Owner can activate/deactivate a staff member.")
            if is_admin else
            "Only Admin/Owner can add staff or edit contact info, and only the Owner can "
            "activate/deactivate someone - log in from the sidebar first. Anyone can view this list."
        )
        for btn in (self.add_btn, self.contact_btn):
            btn.configure(state="normal" if is_admin else "disabled")
        self.toggle_btn.configure(state="normal" if is_owner else "disabled")
        tree_clear(self.tree)
        for s in staff_module.list_staff(self.conn):
            tree_insert(
                self.tree,
                (s["name"], s["role"].capitalize(), "Active" if s["active"] else "Inactive"),
                iid=str(s["id"]),
            )

    def _require_admin(self) -> bool:
        if self._is_admin():
            return True
        messagebox.showwarning("Admin required", "Log in as Admin or Owner (sidebar) to manage staff.")
        return False

    def open_add_dialog(self):
        if not self._require_admin():
            return
        # "owner" is never offered here - there is exactly one Owner
        # account for the whole shop, seeded automatically (db.py), and
        # staff.add_staff refuses to create a second one even if this
        # dropdown were somehow bypassed.
        dialog = ctk.CTkToplevel(self)
        dialog.title("Add Staff")
        fit_dialog(dialog, 360, 460)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        # Fields go in a scrollable body, packed BEFORE the Save button -
        # guarantees the button its own space regardless of Windows display
        # scaling; see open_login_dialog in app.py for the full reasoning.
        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True)

        ctk.CTkLabel(body, text="Name:").pack(anchor="w", padx=16, pady=(16, 0))
        name_var = tk.StringVar()
        ctk.CTkEntry(body, textvariable=name_var, width=300).pack(padx=16)

        ctk.CTkLabel(body, text="Role:").pack(anchor="w", padx=16, pady=(12, 0))
        role_var = tk.StringVar(value="cashier")
        ctk.CTkOptionMenu(body, values=["cashier", "supervisor", "stock_manager", "accountant", "manager", "admin"],
                          variable=role_var, width=300).pack(padx=16)

        ctk.CTkLabel(body, text="PIN (numbers, used to log in at the till):").pack(
            anchor="w", padx=16, pady=(12, 0))
        pin_var = tk.StringVar()
        ctk.CTkEntry(body, textvariable=pin_var, width=300).pack(padx=16)

        ctk.CTkLabel(body, text="Email (optional - needed for them to use \"Forgot PIN?\" later):").pack(
            anchor="w", padx=16, pady=(12, 0))
        email_var = tk.StringVar()
        ctk.CTkEntry(body, textvariable=email_var, width=300).pack(padx=16)

        ctk.CTkLabel(body, text="Phone (optional - for SMS/WhatsApp, needs Twilio set up):").pack(
            anchor="w", padx=16, pady=(12, 0))
        phone_var = tk.StringVar()
        ctk.CTkEntry(body, textvariable=phone_var, width=300).pack(padx=16)

        def save():
            role = role_var.get()
            pin_saved = pin_var.get().strip()
            try:
                new_id = staff_module.add_staff(
                    self.conn, name_var.get(), role, pin_saved,
                    email=email_var.get(), phone=phone_var.get(),
                )
            except ValueError as e:
                messagebox.showerror("Cannot add staff", str(e))
                return
            name_saved = name_var.get().strip()
            audit.record(
                self.conn, actor_staff_id=self.app.current_staff_id, action="staff.add",
                target_staff_id=new_id, details=f"role={role}",
            )
            notifications.send(
                "SmartGrocer: staff added",
                f"{self._actor_label()} added a new {role} account: {name_saved}.",
            )
            target_email = email_var.get().strip() or None
            target_phone = phone_var.get().strip() or None
            if target_email or target_phone:
                notifications.send(
                    "SmartGrocer: welcome",
                    f"You've been added to SmartGrocer as {role} by {self._actor_label()}. "
                    f"Your login PIN is: {pin_saved}\n\n"
                    "You can change this PIN yourself any time from the sidebar's \"Change My PIN\".",
                    to_email=target_email, to_phone=target_phone,
                )
            dialog.destroy()
            self.refresh()

        dialog.bind("<Return>", lambda e: save())
        styled_button(dialog, "Save", save, kind="primary", width=140).pack(pady=20)

    def open_edit_contact_dialog(self):
        """Lets an Admin/Owner add or correct the email/phone saved for
        someone else - never their PIN. The main reason to use this: a
        cashier who was added without an email/phone has no way to use
        "Forgot PIN?" if they're ever locked out - this gives them one for
        next time. It does not change anyone's PIN by itself."""
        if not self._require_admin():
            return
        sel = self.tree.selection()
        if not sel:
            messagebox.showwarning("No staff selected", "Select a staff member first.")
            return
        staff_id = int(sel[0])
        row = self.conn.execute("SELECT * FROM staff WHERE id=?", (staff_id,)).fetchone()
        if row is None:
            return

        dialog = ctk.CTkToplevel(self)
        dialog.title(f"Edit Contact Info - {row['name']}")
        fit_dialog(dialog, 360, 320)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        # Fields go in a scrollable body, packed BEFORE the Save button -
        # guarantees the button its own space regardless of Windows display
        # scaling; see open_login_dialog in app.py for the full reasoning.
        body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True)

        ctk.CTkLabel(body, text="Email:").pack(anchor="w", padx=16, pady=(16, 0))
        email_var = tk.StringVar(value=row["email"] or "")
        ctk.CTkEntry(body, textvariable=email_var, width=300).pack(padx=16)

        ctk.CTkLabel(body, text="Phone:").pack(anchor="w", padx=16, pady=(12, 0))
        phone_var = tk.StringVar(value=row["phone"] or "")
        ctk.CTkEntry(body, textvariable=phone_var, width=300).pack(padx=16)

        ctk.CTkLabel(
            body, text="This doesn't change their PIN - only they can do that, themselves, from "
                        "\"Change My PIN\" or \"Forgot PIN?\".",
            font=ctk.CTkFont(size=10), text_color=theme.TEXT_MUTED, wraplength=320, justify="left",
        ).pack(anchor="w", padx=16, pady=(12, 0))

        def save():
            new_email = email_var.get().strip() or None
            new_phone = phone_var.get().strip() or None
            try:
                staff_module.update_contact(self.conn, staff_id, email_var.get(), phone_var.get())
            except ValueError as e:
                messagebox.showerror("Cannot save", str(e))
                return
            audit.record(
                self.conn, actor_staff_id=self.app.current_staff_id, action="staff.edit_contact",
                target_staff_id=staff_id,
            )
            notifications.send(
                "SmartGrocer: contact info edited",
                f"{self._actor_label()} edited the saved contact info for {row['name']}.",
            )
            # Confirm it TO that person too, at whichever address/number is
            # now on file - so a change they didn't make or expect (not
            # just a PIN change) still reaches them directly, not only the
            # Owner's "who did what" copy above.
            if new_email or new_phone:
                notifications.send(
                    "SmartGrocer: your contact info was updated",
                    f"Your saved email/phone for SmartGrocer was updated by {self._actor_label()}.\n\n"
                    "If you didn't expect this, contact the shop owner.",
                    to_email=new_email, to_phone=new_phone,
                )
            dialog.destroy()
            self.refresh()

        dialog.bind("<Return>", lambda e: save())
        styled_button(dialog, "Save", save, kind="primary", width=140).pack(pady=18)

    def toggle_active(self):
        if not self._is_owner():
            messagebox.showwarning(
                "Owner required", "Only the Owner can activate or deactivate a staff member."
            )
            return
        sel = self.tree.selection()
        if not sel:
            messagebox.showwarning("No staff selected", "Select a staff member first.")
            return
        staff_id = int(sel[0])
        row = self.conn.execute("SELECT * FROM staff WHERE id=?", (staff_id,)).fetchone()
        if row is None:
            return
        if row["active"] and staff_id == self.app.current_staff_id:
            messagebox.showerror("Cannot deactivate", "You cannot deactivate the account you're currently logged in as.")
            return
        new_active = not row["active"]
        try:
            staff_module.set_active(self.conn, staff_id, new_active)
        except ValueError as e:
            # e.g. "The Owner account cannot be deactivated" - there is
            # exactly one Owner, always, and this is enforced in staff.py
            # itself (not just by disabling a button), so this is the real
            # backstop, not just UI dressing.
            messagebox.showerror("Cannot deactivate", str(e))
            return
        audit.record(
            self.conn, actor_staff_id=self.app.current_staff_id,
            action="staff.activate" if new_active else "staff.deactivate",
            target_staff_id=staff_id,
        )
        verb = "activated" if new_active else "deactivated"
        # Owner's copy: who did it, to whom. The affected person's own copy
        # (only if they have contact info on file): what changed to THEIR
        # account - matching how every other account-affecting action here
        # (add, contact edit) also messages the individual, not just the
        # Owner.
        notifications.send(f"SmartGrocer: staff {verb}", f"{self._actor_label()} {verb} {row['name']}.")
        target_email = row["email"] or None
        target_phone = row["phone"] or None
        if target_email or target_phone:
            notifications.send(
                f"SmartGrocer: your account was {verb}",
                f"Your SmartGrocer account was {verb} by {self._actor_label()}.\n\n"
                "If you didn't expect this, contact the shop owner.",
                to_email=target_email, to_phone=target_phone,
            )
        self.refresh()


# --------------------------------------------------------------------------- #
# Activity log (Owner only)
# --------------------------------------------------------------------------- #

class ActivityLogScreen(BaseScreen):
    """View of every sensitive staff/account action ever taken - who added a
    cashier, who reset whose PIN, who deactivated whom or edited/removed an
    item, and when. This is the "who did that" answer without having to ask
    around - open to Admin as well as Owner, since an Admin managing staff
    day to day benefits from being able to check the same history. Deciding
    who gets NOTIFIED about these actions (the Notification Settings dialog,
    with the SMTP/Twilio credentials in it) stays Owner-only, though - that's
    a higher-trust configuration action than just reading the log."""

    COLUMNS = ["When", "Who", "Role", "Action", "Target", "Details"]
    ACTION_LABELS = {
        "staff.add": "Added staff",
        "staff.pin_reset": "Reset PIN",  # historical - this action is no longer generated (see staff.py)
        "staff.pin_self_change": "Changed own PIN",
        "staff.pin_forgot_reset": "Reset PIN (forgot)",
        "staff.edit_contact": "Edited contact info",
        "staff.activate": "Activated staff",
        "staff.deactivate": "Deactivated staff",
        "product.edit": "Edited item",
        "product.deactivate": "Removed item",
        "product.reactivate": "Restored item",
    }

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("📋 Security & Audit Trail", subtitle="Inspect system events, staff authorizations, PIN updates, and item alterations")

        self.hint = ctk.CTkLabel(
            self, text="", font=ctk.CTkFont(size=12), text_color=theme.TEXT_MUTED, wraplength=760, justify="left",
        )
        self.hint.pack(anchor="w", padx=12, pady=(0, 8))

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12)
        self.refresh_btn = styled_button(top, "Refresh", self.refresh, kind="secondary")
        self.refresh_btn.pack(side="left")
        self.notify_btn = styled_button(top, "Notification Settings", self.open_notification_settings, kind="secondary")
        self.notify_btn.pack(side="left", padx=8)

        tree_frame = ctk.CTkFrame(self, fg_color="transparent")
        tree_frame.pack(fill="both", expand=True, padx=12, pady=10)
        self.tree = make_treeview(
            tree_frame, self.COLUMNS,
            {"When": 140, "Who": 140, "Role": 80, "Action": 150, "Target": 140, "Details": 160},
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

    def _is_owner(self) -> bool:
        return self._current_role() == "owner"

    def _can_view(self) -> bool:
        return self.app.logged_in and permissions_module.can(
            self.conn, self.app.current_staff_id, permissions_module.SCREEN_PRIVILEGE["audit"])

    def refresh(self):
        can_view = self._can_view()
        is_owner = self._is_owner()
        self.hint.configure(
            text="Every add/deactivate/PIN-reset staff action and item edit/removal, newest first."
            if can_view else
            "Only Admin/Owner can view the Activity Log - log in from the sidebar first."
        )
        self.refresh_btn.configure(state="normal" if can_view else "disabled")
        self.notify_btn.configure(state="normal" if is_owner else "disabled")
        tree_clear(self.tree)
        if not can_view:
            return
        for row in audit.list_log(self.conn):
            tree_insert(
                self.tree,
                (
                    row["at"],
                    row["actor_name"],
                    row["actor_role"].capitalize(),
                    self.ACTION_LABELS.get(row["action"], row["action"]),
                    row["target_name"] or "",
                    row["details"] or "",
                ),
                iid=str(row["id"]),
            )

    def open_notification_settings(self):
        if not self._is_owner():
            messagebox.showwarning("Owner required", "Log in as Owner (sidebar) to change notification settings.")
            return

        config = notifications.load()

        dialog = ctk.CTkToplevel(self)
        dialog.title("Notification Settings")
        fit_dialog(dialog, 460, 620)
        dialog.configure(fg_color=theme.BG_LIGHT)
        dialog.grab_set()

        scroll = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        scroll.pack(fill="both", expand=True, padx=4, pady=4)

        def section(text):
            ctk.CTkLabel(
                scroll, text=text, font=ctk.CTkFont(size=13, weight="bold"), text_color=theme.NAVY_DARK,
            ).pack(anchor="w", padx=12, pady=(14, 2))

        def field(label, key, show=None):
            ctk.CTkLabel(scroll, text=label, font=ctk.CTkFont(size=11)).pack(anchor="w", padx=12, pady=(6, 0))
            var = tk.StringVar(value=str(config.get(key, "") or ""))
            ctk.CTkEntry(scroll, textvariable=var, width=400, show=show).pack(padx=12)
            return var

        ctk.CTkLabel(
            scroll,
            text="When an Admin or Owner adds staff, resets a PIN, or activates/deactivates someone, "
                 "send a notification here. Email works right away with a Gmail app password. SMS/"
                 "WhatsApp need a paid Twilio account - leave those blank to skip them.",
            font=ctk.CTkFont(size=11), text_color=theme.TEXT_MUTED, wraplength=400, justify="left",
        ).pack(anchor="w", padx=12, pady=(10, 0))

        section("Email")
        email_enabled_var = tk.BooleanVar(value=bool(config.get("email_enabled")))
        ctk.CTkCheckBox(scroll, text="Enable email notifications", variable=email_enabled_var).pack(
            anchor="w", padx=12, pady=(4, 0))
        smtp_host_var = field("SMTP host (usually smtp.gmail.com):", "smtp_host")
        smtp_port_var = field("SMTP port (usually 587):", "smtp_port")
        smtp_user_var = field("Sending Gmail address:", "smtp_user")
        smtp_pass_var = field("Gmail app password:", "smtp_app_password", show="*")
        owner_email_var = field("Owner's email (receives notifications):", "owner_email")

        section("SMS / WhatsApp (Twilio - optional, paid)")
        sid_var = field("Twilio Account SID:", "twilio_account_sid")
        token_var = field("Twilio Auth Token:", "twilio_auth_token", show="*")
        from_sms_var = field("Twilio SMS number (e.g. +14155551234):", "twilio_from_sms")
        from_wa_var = field("Twilio WhatsApp sender (e.g. whatsapp:+14155238886):", "twilio_from_whatsapp")
        owner_phone_var = field("Owner's phone (receives SMS/WhatsApp, e.g. +94771234567):", "owner_phone")

        # On `dialog`, not `scroll` - same as btn_row below - so both the
        # buttons and the result text are always visible without having to
        # scroll all the way down through this (fairly long) settings form.
        status_label = ctk.CTkLabel(
            dialog, text="", font=ctk.CTkFont(size=11), text_color=theme.TEXT_MUTED,
            wraplength=400, justify="left",
        )
        status_label.pack(anchor="w", padx=12, pady=(6, 0))

        def collect() -> dict:
            return {
                "email_enabled": bool(email_enabled_var.get()),
                "smtp_host": smtp_host_var.get().strip(),
                "smtp_port": int(smtp_port_var.get().strip() or 587) if smtp_port_var.get().strip().isdigit() else 587,
                "smtp_user": smtp_user_var.get().strip(),
                "smtp_app_password": smtp_pass_var.get(),
                "owner_email": owner_email_var.get().strip(),
                "twilio_account_sid": sid_var.get().strip(),
                "twilio_auth_token": token_var.get().strip(),
                "twilio_from_sms": from_sms_var.get().strip(),
                "twilio_from_whatsapp": from_wa_var.get().strip(),
                "owner_phone": owner_phone_var.get().strip(),
            }

        def save():
            notifications.save(collect())
            status_label.configure(text="Saved.", text_color=theme.TEXT_MUTED)

        def send_test():
            notifications.save(collect())
            sent, errors = notifications.send(
                "SmartGrocer: test notification", "This is a test notification from SmartGrocer.", debug=True,
            )
            if sent and not errors:
                status_label.configure(text=f"Saved and sent via: {', '.join(sent)}", text_color=theme.TEXT_MUTED)
            elif sent:
                status_label.configure(
                    text=f"Saved. Sent via: {', '.join(sent)}. Also failed: "
                         + "; ".join(f"{ch} - {why}" for ch, why in errors),
                    text_color=theme.TEXT_MUTED,
                )
            else:
                # Real reasons, not a bare "didn't work" - e.g. Gmail
                # rejecting the app password, so it's fixable without
                # guessing. Every other place in the app that sends a
                # notification deliberately hides this detail (a
                # notification failing must never block the action that
                # triggered it) - here, on this settings screen, showing it
                # is the whole point.
                reason = "; ".join(f"{ch}: {why}" for ch, why in errors) if errors else \
                    "Nothing is filled in above yet."
                status_label.configure(text=f"Saved, but nothing sent - {reason}", text_color=theme.TEXT_MUTED)

        btn_row = ctk.CTkFrame(dialog, fg_color="transparent")
        btn_row.pack(fill="x", padx=12, pady=(4, 12))
        styled_button(btn_row, "Save", save, kind="primary").pack(side="left")
        styled_button(btn_row, "Save & Send Test", send_test, kind="secondary").pack(side="left", padx=8)



def open_role_permissions_dialog(parent) -> None:
    """Owner-only: switch permissions on or off per role. Changes apply at
    once on every till and are written to the activity log."""
    staff_id = _logged_in_staff(parent)
    if staff_id is None:
        return
    conn = parent.conn
    if permissions_module.role_of(conn, staff_id) != "owner":
        messagebox.showwarning("Owner only", "Only the Owner can change role permissions.", parent=parent)
        return
    roles = [r for r in permissions_module.ROLES if r != "owner"]
    labels = [permissions_module.ROLE_LABELS[r] for r in roles]
    dialog = ctk.CTkToplevel(parent)
    dialog.title("Role Permissions")
    fit_dialog(dialog, 560, 680)
    dialog.configure(fg_color=theme.BG_LIGHT)
    dialog.grab_set()
    role_var = tk.StringVar(value=labels[-1])
    ctk.CTkOptionMenu(dialog, values=labels, variable=role_var, width=260,
                      command=lambda *_: load()).pack(pady=(14, 6))
    ctk.CTkLabel(dialog, text="Ticked = allowed. The Owner always has everything.",
                 text_color=theme.TEXT_MUTED).pack()
    body = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
    body.pack(fill="both", expand=True, padx=12, pady=8)
    boxes: dict[str, tk.IntVar] = {}
    for perm, desc in permissions_module.PERMISSIONS.items():
        v = tk.IntVar(value=0)
        ctk.CTkCheckBox(body, text=f"{desc}   ({perm})", variable=v).pack(anchor="w", pady=2)
        boxes[perm] = v

    def current_role():
        return roles[labels.index(role_var.get())]

    def load():
        allowed = permissions_module.matrix(conn)[current_role()]
        for perm, v in boxes.items():
            v.set(1 if allowed[perm] else 0)

    def save():
        role = current_role()
        allowed = permissions_module.matrix(conn)[role]
        changed = 0
        for perm, v in boxes.items():
            if bool(v.get()) != allowed[perm]:
                permissions_module.set_permission(conn, role=role, permission=perm, allowed=bool(v.get()),
                                                  changed_by=staff_id)
                changed += 1
        messagebox.showinfo("Saved", f"{changed} change(s) saved for {role_var.get()}.", parent=dialog)

    def reset():
        if messagebox.askyesno("Reset", f"Put {role_var.get()} back to the standard permissions?", parent=dialog):
            permissions_module.reset_role(conn, current_role(), staff_id)
            load()

    row = ctk.CTkFrame(dialog, fg_color="transparent")
    row.pack(pady=10)
    styled_button(row, "Save", save, kind="success").pack(side="left", padx=6)
    styled_button(row, "Reset to standard", reset, kind="secondary").pack(side="left", padx=6)
    styled_button(row, "Close", dialog.destroy, kind="secondary").pack(side="left", padx=6)
    load()

