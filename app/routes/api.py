"""JSON API routes for live Markdown preview and indexing."""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.db import db_session
from app.indexer import sync_vault
from app.parser import parse_note, render_markdown

router = APIRouter(prefix="/api", tags=["api"])


class PreviewRequest(BaseModel):
    """Payload for live Markdown preview rendering."""

    content: str = ""
    rel_path: str | None = None


@router.post("/preview")
def preview_markdown(payload: PreviewRequest) -> dict:
    """Render Markdown + frontmatter using the server's exact sanitized renderer."""
    parsed = parse_note(payload.content, rel_path=payload.rel_path)
    rendered_html = render_markdown(parsed.body)
    return {
        "html": rendered_html,
        "title": parsed.title,
        "tags": parsed.tags,
        "word_count": parsed.word_count,
        "frontmatter_valid": parsed.frontmatter_valid,
        "frontmatter_error": parsed.frontmatter_error,
    }


@router.post("/reindex")
def api_reindex(request: Request) -> dict:
    """Trigger an incremental vault reindex and return sync statistics."""
    settings = request.app.state.settings
    with db_session(settings.db_path) as conn:
        stats = sync_vault(conn, settings.vault_dir)
    return {
        "scanned": stats.scanned,
        "added": stats.added,
        "updated": stats.updated,
        "unchanged": stats.unchanged,
        "deleted": stats.deleted,
    }
