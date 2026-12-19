from __future__ import annotations

import secrets
import threading
from datetime import datetime, timedelta

from fastapi import HTTPException, status

from .. import staff

_SESSION_MINUTES = 30
_SESSIONS: dict[str, dict] = {}
_LOCK = threading.Lock()


def create_session(conn, staff_id: int, pin: str) -> dict:
    row = conn.execute(
        "SELECT id, name, role, active FROM staff WHERE id=?",
        (staff_id,),
    ).fetchone()
    if row is None or not row["active"]:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Account is inactive or unknown")
    if row["role"] not in ("owner", "admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Owner or Admin role required")
    if staff.lockout_minutes_left(conn, staff_id) > 0:
        raise HTTPException(status_code=status.HTTP_423_LOCKED, detail="Account is temporarily locked")
    if not staff.verify_pin(conn, staff_id, pin):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid PIN")

    token = secrets.token_urlsafe(32)
    expires = datetime.now() + timedelta(minutes=_SESSION_MINUTES)
    user = {"id": row["id"], "name": row["name"], "role": row["role"]}
    with _LOCK:
        _SESSIONS[token] = {"user": user, "expires": expires}
    return {"access_token": token, "token_type": "bearer", "expires_in": _SESSION_MINUTES * 60, "user": user}


def resolve_session(token: str) -> dict | None:
    now = datetime.now()
    with _LOCK:
        session = _SESSIONS.get(token)
        if session is None:
            return None
        if session["expires"] <= now:
            del _SESSIONS[token]
            return None
        session["expires"] = now + timedelta(minutes=_SESSION_MINUTES)
        return dict(session["user"])


def revoke_session(token: str) -> None:
    with _LOCK:
        _SESSIONS.pop(token, None)
