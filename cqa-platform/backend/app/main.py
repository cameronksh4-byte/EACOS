"""FastAPI application factory."""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from .config import FRONTEND_DIR, Settings, get_settings
from .db import Database
from .routers import api, pages
from .seed import seed_if_empty


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    db = Database(settings.database_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db.create_all()
        with db.SessionLocal() as s:
            seed_if_empty(s)
        yield

    app = FastAPI(title="RGV CQA & Project Controls Toolkit", version="1.0.0", lifespan=lifespan)
    app.state.db = db
    app.state.settings = settings
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR / "static")), name="static")
    app.include_router(api.router)
    app.include_router(pages.router)
    return app


app = create_app()
