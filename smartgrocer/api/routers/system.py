from __future__ import annotations

from fastapi import APIRouter, Depends

from ... import __version__
from ..dependencies import get_db, require_roles

router = APIRouter(prefix="/api/system", tags=["system"])


@router.get("/health")
def health():
    """Liveness only - no database work, so anyone on the shop network
    calling it cannot slow the tills down."""
    return {"data": {"status": "ok", "version": __version__}}


@router.get("/integrity")
def integrity(conn=Depends(get_db), user=Depends(require_roles("owner", "admin"))):
    """Full database check. Owner/Admin only: it reads the whole file."""
    result = conn.execute("PRAGMA quick_check").fetchone()[0]
    invoices = conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0]
    return {"data": {"status": "ok" if result == "ok" else "error", "integrity": result, "invoices": invoices}}
