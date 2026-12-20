"""
SmartGrocer - who may do what.

2.0 (Phase 8): one fixed table of permissions per role, checked in code (not
just by greying out buttons), plus manager approval: a cashier can still do a
restricted action (a discount, a void, a refund) if someone allowed to do it
enters their own PIN. Every approval is written to the activity log.

3.0: seven roles, and the Owner can switch any permission on or off for any
role (Staff -> Role Permissions). The defaults below are written to the
role_permissions table on first start; after that the table decides. The
Owner always has every permission, so the shop can never lock itself out.
"""

from __future__ import annotations

from datetime import datetime

from . import audit
from . import staff as staff_module

ROLES = ("owner", "admin", "manager", "supervisor", "stock_manager", "accountant", "cashier")
ROLE_LABELS = {
    "owner": "Owner", "admin": "Administrator", "manager": "Manager", "supervisor": "Supervisor",
    "stock_manager": "Stock Manager", "accountant": "Accountant", "cashier": "Cashier",
}

# Every permission the code checks, with a plain description for the matrix screen.
PERMISSIONS: dict[str, str] = {
    "sale.create": "Ring up sales",
    "sale.hold": "Hold and recall carts",
    "sale.discount": "Give discounts above the cashier limit",
    "sale.price_override": "Change an item's price at the till",
    "sale.below_cost": "Sell below cost or below minimum price",
    "sale.void": "Void a sale",
    "sale.return": "Take returns and give refunds",
    "receipt.reprint": "Reprint receipts",
    "customer.add": "Add customers",
    "customer.credit_limit": "Change customer credit limits",
    "customer.loyalty": "Loyalty settings, points adjustments and vouchers",
    "customer.erase": "Export or erase a customer's personal data (PDPA)",
    "finance.close": "Close and reopen accounting periods",
    "drawer.open_day": "Open the cash drawer for the day",
    "drawer.close_day": "Close the day (Z report)",
    "drawer.cash_move": "Cash in / cash out of the drawer",
    "drawer.handover": "Hand over a shift",
    "reports.x": "Print an X report (mid-day)",
    "reports.view": "View reports",
    "reports.export": "Export reports (PDF, Excel, CSV)",
    "dashboard.finance": "See profit, expenses and payables",
    "stock.receive": "Receive deliveries (GRN)",
    "stock.adjust": "Adjust stock",
    "stock.write_off": "Write off damaged or expired stock",
    "stock.take": "Run stock takes",
    "stock.approve": "Approve large stock adjustments",
    "product.edit": "Add and edit products and prices",
    "product.delete": "Delete products",
    "purchase.order": "Create purchase orders",
    "purchase.approve": "Approve purchase orders",
    "supplier.pay": "Pay suppliers",
    "expense.add": "Record expenses",
    "expense.void": "Cancel expenses",
    "promotion.manage": "Create and change promotions",
    "staff.manage": "Add staff and reset PINs",
    "audit.view": "See the activity log",
    "settings.tax": "Tax / VAT settings",
    "settings.permissions": "Change role permissions",
    "backup.make": "Make backups",
    "backup.restore": "Restore a backup",
}

_CASHIER = {"sale.create", "sale.hold", "customer.add", "receipt.reprint", "drawer.open_day"}
_SUPERVISOR = _CASHIER | {"sale.discount", "sale.price_override", "sale.void", "sale.return",
                          "drawer.cash_move", "drawer.handover", "reports.x"}
_STOCK = {"stock.receive", "stock.adjust", "stock.write_off", "stock.take", "product.edit",
          "purchase.order", "reports.view"}
_ACCOUNTANT = {"reports.view", "reports.export", "dashboard.finance", "supplier.pay", "expense.add",
               "expense.void", "customer.credit_limit", "drawer.close_day"}
# Profit, expenses and payables stay with the Owner and the Accountant unless the
# Owner gives them to another role (as in 2.0, where only the Owner saw them).
_MANAGER = (_SUPERVISOR | _STOCK | _ACCOUNTANT | {"sale.below_cost", "stock.approve", "purchase.approve",
                                                  "promotion.manage", "customer.loyalty", "backup.make"}
            ) - {"dashboard.finance"}
# Admin keeps everything it had in 2.0, plus the new day-to-day permissions.
_ADMIN = _MANAGER | {"staff.manage", "audit.view"}
_OWNER = set(PERMISSIONS)

DEFAULT_ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "cashier": frozenset(_CASHIER),
    "supervisor": frozenset(_SUPERVISOR),
    "stock_manager": frozenset(_CASHIER | _STOCK),
    "accountant": frozenset(_ACCOUNTANT),
    "manager": frozenset(_MANAGER),
    "admin": frozenset(_ADMIN),
    "owner": frozenset(_OWNER),
}
# Name kept from 2.0 (some code and tests read it): the built-in defaults.
ROLE_PERMISSIONS = DEFAULT_ROLE_PERMISSIONS

# Actions someone may still complete with the PIN of a person allowed to do them.
APPROVABLE = frozenset({"sale.discount", "sale.void", "sale.return", "sale.price_override", "sale.below_cost",
                        "stock.write_off", "stock.approve", "expense.add", "drawer.cash_move",
                        "purchase.approve"})

# Which permission unlocks the "manager" buttons on each till screen.
SCREEN_PRIVILEGE = {
    "pos": "sale.discount",
    "inventory": "stock.adjust",
    "customers": "customer.credit_limit",
    "suppliers": "supplier.pay",
    "staff": "staff.manage",
    "audit": "audit.view",
}


class PermissionDenied(ValueError):
    """A ValueError so existing error dialogs show the message."""


def seed_role_permissions(conn) -> None:
    """Write the defaults for any (role, permission) pair not yet in the
    table. Never overwrites a choice the Owner made. Called at start-up."""
    try:
        have = {(r[0], r[1]) for r in conn.execute("SELECT role, permission FROM role_permissions")}
    except Exception:
        return
    now = datetime.now().isoformat(timespec="seconds")
    rows = [(role, perm, 1 if perm in DEFAULT_ROLE_PERMISSIONS[role] else 0, now)
            for role in ROLES for perm in PERMISSIONS if (role, perm) not in have]
    if rows:
        conn.executemany(
            "INSERT INTO role_permissions (role, permission, allowed, updated_at) VALUES (?,?,?,?)", rows)


def role_of(conn, staff_id: int | None) -> str | None:
    if staff_id is None:
        return None
    row = conn.execute("SELECT role, active FROM staff WHERE id=?", (staff_id,)).fetchone()
    return row["role"] if row and row["active"] else None


def role_allows(conn, role: str | None, permission: str) -> bool:
    if not role:
        return False
    if role == "owner":
        return True
    try:
        row = conn.execute("SELECT allowed FROM role_permissions WHERE role=? AND permission=?",
                           (role, permission)).fetchone()
    except Exception:
        row = None
    if row is not None:
        return bool(row[0])
    return permission in DEFAULT_ROLE_PERMISSIONS.get(role, frozenset())


def can(conn, staff_id: int | None, permission: str) -> bool:
    return role_allows(conn, role_of(conn, staff_id), permission)


def require(conn, staff_id: int | None, permission: str) -> None:
    if not can(conn, staff_id, permission):
        raise PermissionDenied(
            "You don't have permission to do this. Ask a manager or the Owner"
            + (" to approve it with their PIN." if permission in APPROVABLE else ".")
        )


def matrix(conn) -> dict[str, dict[str, bool]]:
    """{role: {permission: allowed}} for the Role Permissions screen."""
    return {role: {perm: role_allows(conn, role, perm) for perm in PERMISSIONS} for role in ROLES}


def set_permission(conn, *, role: str, permission: str, allowed: bool, changed_by: int) -> None:
    """Owner-only. The Owner's own permissions cannot be changed."""
    if role_of(conn, changed_by) != "owner":
        raise PermissionDenied("Only the Owner can change role permissions.")
    if role not in ROLES or permission not in PERMISSIONS:
        raise ValueError("Unknown role or permission.")
    if role == "owner":
        raise ValueError("The Owner always has every permission.")
    now = datetime.now().isoformat(timespec="seconds")
    conn.execute(
        """INSERT INTO role_permissions (role, permission, allowed, updated_at, updated_by) VALUES (?,?,?,?,?)
           ON CONFLICT(role, permission) DO UPDATE SET allowed=excluded.allowed, updated_at=excluded.updated_at,
           updated_by=excluded.updated_by""",
        (role, permission, 1 if allowed else 0, now, changed_by),
    )
    conn.execute("INSERT INTO permission_changes (role, permission, allowed, changed_by, changed_at) VALUES (?,?,?,?,?)",
                 (role, permission, 1 if allowed else 0, changed_by, now))
    conn.commit()
    try:
        audit.record(conn, actor_staff_id=changed_by, action="permissions.change",
                     details=f"{ROLE_LABELS[role]}: {permission} {'allowed' if allowed else 'removed'}")
    except Exception:
        pass


def reset_role(conn, role: str, changed_by: int) -> None:
    """Put one role back to the built-in defaults."""
    for perm in PERMISSIONS:
        set_permission(conn, role=role, permission=perm, allowed=perm in DEFAULT_ROLE_PERMISSIONS[role],
                       changed_by=changed_by)


def approve(conn, *, manager_id: int, pin: str, permission: str, for_staff_id: int | None,
            details: str = "") -> bool:
    """Someone allowed to do `permission` approves it for someone else with
    their PIN. Returns True and logs it if the PIN is right and that person
    holds the permission; False otherwise (a wrong PIN counts toward their
    lockout). Nobody approves their own request."""
    if permission not in APPROVABLE or not can(conn, manager_id, permission):
        return False
    if for_staff_id is not None and manager_id == for_staff_id:
        return False
    if not staff_module.verify_pin(conn, manager_id, pin):
        return False
    try:
        audit.record(conn, actor_staff_id=manager_id, action=f"approval.{permission}",
                     target_staff_id=for_staff_id, details=details)
    except Exception:
        pass  # e.g. offline Cashier Till - the approval itself still stands
    return True


def managers(conn, permission: str | None = None) -> list:
    """Active staff who can approve (optionally: who hold `permission`)."""
    rows = conn.execute(
        "SELECT id, name, role FROM staff WHERE active=1 AND role IN ('owner','admin','manager','supervisor',"
        "'stock_manager','accountant') ORDER BY CASE role WHEN 'owner' THEN 0 WHEN 'admin' THEN 1 "
        "WHEN 'manager' THEN 2 ELSE 3 END, name"
    ).fetchall()
    if permission:
        rows = [r for r in rows if role_allows(conn, r["role"], permission)]
    return rows
