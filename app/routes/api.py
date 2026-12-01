"""JSON API routes for preview, indexing, vault health, rename refactoring, history, and flashcards."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.db import db_session
from app.flashcards import get_due_flashcards
from app.health import get_vault_health
from app.indexer import sync_vault
from app.parser import parse_note, render_markdown_with_toc
from app.refactoring import rename_note
from app.repository import resolve_safe_path
from app.revisions import list_revisions
from app.templates_mgr import validate_frontmatter_schema

router = APIRouter(prefix="/api", tags=["api"])


class PreviewRequest(BaseModel):
    """Payload for live Markdown preview rendering."""

    content: str = ""
    rel_path: str | None = None


class RenameRequest(BaseModel):
    """Payload for atomic note rename and cross-file link refactoring."""

    old_path: str
    new_path: str


@router.post("/preview")
def preview_markdown(request: Request, payload: PreviewRequest) -> dict:
    """Render Markdown + frontmatter using the server's exact sanitized renderer."""
    settings = request.app.state.settings
    parsed = parse_note(payload.content, rel_path=payload.rel_path)

    with db_session(settings.db_path) as conn:
        all_paths = [
            row["rel_path"]
            for row in conn.execute("SELECT rel_path FROM notes ORDER BY rel_path ASC").fetchall()
        ]

    rendered_html, toc = render_markdown_with_toc(
        parsed.body,
        all_rel_paths=all_paths,
        source_rel_path=payload.rel_path,
    )
    return {
        "html": rendered_html,
        "title": parsed.title,
        "tags": parsed.tags,
        "word_count": parsed.word_count,
        "frontmatter_valid": parsed.frontmatter_valid,
        "frontmatter_error": parsed.frontmatter_error,
        "schema_issues": validate_frontmatter_schema(parsed),
        "toc": [{"level": t.level, "text": t.text, "slug": t.slug} for t in toc],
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


@router.get("/health")
def api_health(request: Request) -> dict:
    """Return full vault health diagnostics (broken/ambiguous links, orphans, schema)."""
    settings = request.app.state.settings
    with db_session(settings.db_path) as conn:
        return get_vault_health(conn, settings.vault_dir)


@router.post("/rename")
def api_rename(request: Request, payload: RenameRequest) -> dict:
    """Atomically rename/move a note and rewrite all incoming prose [[wikilinks]]."""
    settings = request.app.state.settings
    with db_session(settings.db_path) as conn:
        try:
            result = rename_note(conn, settings.vault_dir, payload.old_path, payload.new_path)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except FileExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "old_path": result.old_path,
        "new_path": result.new_path,
        "files_updated": result.files_updated,
        "links_rewritten": result.links_rewritten,
        "affected_files": result.affected_files,
    }


@router.get("/history/{note_path:path}")
def api_history(request: Request, note_path: str) -> dict:
    """List saved revisions for a note."""
    settings = request.app.state.settings
    rel_path, _ = resolve_safe_path(settings.vault_dir, note_path)
    with db_session(settings.db_path) as conn:
        revisions = list_revisions(conn, rel_path)
    return {
        "rel_path": rel_path,
        "revisions": [
            {
                "id": r["id"],
                "content_hash": r["content_hash"],
                "created_at": r["created_at"],
                "summary": r["summary"],
            }
            for r in revisions
        ],
    }


@router.get("/flashcards/due")
def api_due_flashcards(request: Request) -> dict:
    """Return all flashcards currently due for review."""
    settings = request.app.state.settings
    with db_session(settings.db_path) as conn:
        due = get_due_flashcards(conn)
    return {"due_count": len(due), "cards": due}
