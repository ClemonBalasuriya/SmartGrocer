from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI

from .. import db
from .routers import auth, dashboard, system


def create_app(db_path: Path | str = db.DEFAULT_DB_PATH) -> FastAPI:
    app = FastAPI(
        title="SmartGrocer API",
        version="1.0",
        description="Read-only and future-integrated REST services for the SmartGrocer POS.",
    )
    app.state.db_path = Path(db_path)
    app.include_router(system.router)
    app.include_router(auth.router)
    app.include_router(dashboard.router)
    return app


app = create_app()
