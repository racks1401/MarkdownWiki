"""FastAPI application factory, lifespan index sync, and static/template wiring."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.config import Settings, get_settings
from app.db import db_session, init_db
from app.indexer import sync_vault
from app.repository import InvalidPathError
from app.routes import api, pages


def create_app(
    vault_dir: str | Path | None = None,
    db_path: str | Path | None = None,
) -> FastAPI:
    """Create and configure a FastAPI application instance."""
    settings: Settings = get_settings(vault_dir=vault_dir, db_path=db_path)

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        settings.vault_dir.mkdir(parents=True, exist_ok=True)
        with db_session(settings.db_path) as conn:
            init_db(conn)
            sync_vault(conn, settings.vault_dir)
        yield

    application = FastAPI(
        title="Engineering Wiki",
        description="Local-first Markdown vault with SQLite FTS5 search, wikilinks, revisions, and flashcards",
        version="2.0.0",
        lifespan=lifespan,
    )

    application.state.settings = settings
    application.state.templates = Jinja2Templates(directory=str(settings.templates_dir))

    application.mount(
        "/static",
        StaticFiles(directory=str(settings.static_dir)),
        name="static",
    )

    @application.exception_handler(InvalidPathError)
    async def invalid_path_handler(_request: Request, exc: InvalidPathError) -> HTMLResponse:
        return HTMLResponse(content=f"Invalid note path: {exc}", status_code=400)

    application.include_router(api.router)
    application.include_router(pages.router)
    return application


app = create_app()
