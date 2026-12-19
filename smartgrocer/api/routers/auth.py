from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ..dependencies import get_db
from ..security import create_session

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    staff_id: int = Field(gt=0)
    pin: str = Field(min_length=4, max_length=12)


@router.post("/login")
def login(payload: LoginRequest, conn=Depends(get_db)):
    return {"data": create_session(conn, payload.staff_id, payload.pin)}
