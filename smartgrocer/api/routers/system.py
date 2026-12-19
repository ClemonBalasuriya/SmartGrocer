from __future__ import annotations

from fastapi import APIRouter, Depends

from ..dependencies import get_db

router = APIRouter(prefix="/api/system", tags=["system"])


@router.get("/health")
def health(conn=Depends(get_db)):
    integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
    invoices = conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0]
    return {"data": {"status": "ok" if integrity == "ok" else "error", "integrity": integrity, "invoices": invoices}}
