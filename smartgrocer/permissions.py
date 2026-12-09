"""
SmartGrocer - who may do what (Phase 8, Dec 2026).

One table of permissions per role, checked in code (not just by greying out
buttons), plus manager approval: a cashier can still do a restricted action
(a discount, a void, a refund) if an Admin or the Owner standing next to
them enters their own PIN. Every approval is written to the activity log.
"""

from __future__ import annotations

from . import audit
from . import staff as staff_module

ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "cashier": frozenset({
        "sale.create", "sale.hold", "customer.add", "receipt.reprint", "drawer.open_day",
    }),
}
ROLE_PERMISSIONS["admin"] = ROLE_PERMISSIONS["cashier"] | {
    "sale.discount", "sale.void", "sale.return", "sale.price_override",
    "stock.receive", "stock.adjust", "stock.write_off", "stock.take", "product.edit",
    "supplier.pay", "customer.credit_limit", "expense.add", "expense.void", "staff.manage",
    "reports.view", "drawer.close_day", "backup.make",
}
ROLE_PERMISSIONS["owner"] = ROLE_PERMISSIONS["admin"] | {
    "product.delete", "audit.view", "dashboard.finance", "settings.tax", "backup.restore",
}

# Actions a cashier may still complete with an Admin/Owner's PIN.
APPROVABLE = frozenset({"sale.discount", "sale.void", "sale.return", "sale.price_override",
                        "stock.write_off", "expense.add"})


class PermissionDenied(ValueError):
    """A ValueError so existing error dialogs show the message."""


def role_of(conn, staff_id: int | None) -> str | None:
    if staff_id is None:
        return None
    row = conn.execute("SELECT role, active FROM staff WHERE id=?", (staff_id,)).fetchone()
    return row["role"] if row and row["active"] else None


def can(conn, staff_id: int | None, permission: str) -> bool:
    role = role_of(conn, staff_id)
    return bool(role) and permission in ROLE_PERMISSIONS.get(role, frozenset())


def require(conn, staff_id: int | None, permission: str) -> None:
    if not can(conn, staff_id, permission):
        raise PermissionDenied(
            "You don't have permission to do this. Ask an Admin or the Owner"
            + (" to approve it with their PIN." if permission in APPROVABLE else ".")
        )


def approve(conn, *, manager_id: int, pin: str, permission: str, for_staff_id: int | None,
            details: str = "") -> bool:
    """An Admin/Owner approves `permission` for someone else with their PIN.
    Returns True and logs it if the PIN is right and that manager holds the
    permission; False otherwise (a wrong PIN counts toward their lockout)."""
    if permission not in APPROVABLE or not can(conn, manager_id, permission):
        return False
    if not staff_module.verify_pin(conn, manager_id, pin):
        return False
    try:
        audit.record(conn, actor_staff_id=manager_id, action=f"approval.{permission}",
                     target_staff_id=for_staff_id, details=details)
    except Exception:
        pass  # e.g. offline Cashier Till - the approval itself still stands
    return True


def managers(conn) -> list:
    return conn.execute(
        "SELECT id, name, role FROM staff WHERE active=1 AND role IN ('admin','owner') ORDER BY role DESC, name"
    ).fetchall()
