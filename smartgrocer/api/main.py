from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI

from .. import db
from .routers import auth, dashboard, system


def create_app(db_path: Path | str = db.DEFAULT_DB_PATH) -> FastAPI:
    show_docs = os.environ.get("SMARTGROCER_API_DOCS") == "1"   # off on the shop network by default
    app = FastAPI(
        title="SmartGrocer API",
        version="1.0",
        description="Read-only REST services for the SmartGrocer POS.",
        docs_url="/api/docs" if show_docs else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if show_docs else None,
    )
    app.state.db_path = Path(db_path)
    app.include_router(system.router)
    app.include_router(auth.router)
    app.include_router(dashboard.router)
    return app

