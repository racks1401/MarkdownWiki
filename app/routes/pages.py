"""Server-rendered HTML page routes for browsing, editing, searching, and tagging."""

from __future__ import annotations

import datetime as dt
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.db import db_session
from app.indexer import sync_vault
from app.parser import parse_note, render_markdown
from app.repository import (
    build_folder_tree,
    delete_note_file,
    get_note_by_path,
    list_notes,
    list_tags,
    read_note_file,
    resolve_safe_path,
    search_notes,
    write_note_file,
)

router = APIRouter()


def _base_context(request: Request, conn, **extra) -> dict:
    """Build shared template context with sidebar folder tree and tag counts."""
    folder_tree = build_folder_tree(conn)
    tags = list_tags(conn)
    total_notes = conn.execute("SELECT COUNT(*) AS cnt FROM notes").fetchone()["cnt"]
    return {
        "request": request,
        "folder_tree": folder_tree,
        "tags": tags,
        "total_notes": total_notes,
        "search_query": "",
        "active_tag": None,
        "active_path": None,
        **extra,
    }


def _note_url(rel_path: str) -> str:
    """Build a URL-encoded view link for a note rel_path."""
    return "/note/" + quote(rel_path, safe="/")


@router.get("/", response_class=HTMLResponse)
def home(request: Request):
    """Render the vault home page with summary stats and recent notes."""
    settings = request.app.state.settings
    templates = request.app.state.templates
    with db_session(settings.db_path) as conn:
        recent_notes = list_notes(conn, limit=25)
        ctx = _base_context(request, conn, recent_notes=recent_notes)
    return templates.TemplateResponse(request, "home.html", ctx)


@router.get("/note/{note_path:path}", response_class=HTMLResponse)
def view_note(request: Request, note_path: str):
    """Render a Markdown note with metadata, tags, and sanitized HTML."""
    settings = request.app.state.settings
    templates = request.app.state.templates

    rel_path, _abs_path, raw_content = _safe_read_or_404(settings.vault_dir, note_path)
    parsed = parse_note(raw_content, rel_path=rel_path)
    rendered_html = render_markdown(parsed.body)

    with db_session(settings.db_path) as conn:
        db_note = get_note_by_path(conn, rel_path)
        if db_note is None:
            sync_vault(conn, settings.vault_dir)
            db_note = get_note_by_path(conn, rel_path)
        ctx = _base_context(
            request,
            conn,
            note=db_note,
            rel_path=rel_path,
            parsed=parsed,
            rendered_html=rendered_html,
            active_path=rel_path,
        )
    return templates.TemplateResponse(request, "note_view.html", ctx)


def _safe_read_or_404(vault_dir, note_path: str):
    """Read a note safely, returning HTTP 404 if missing (and 400 on InvalidPathError)."""
    try:
        return read_note_file(vault_dir, note_path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/new", response_class=HTMLResponse)
def new_note_page(request: Request, path: str = Query(default="")):
    """Render the split-pane editor for creating a new note."""
    settings = request.app.state.settings
    templates = request.app.state.templates

    if path.strip():
        rel_path, _ = resolve_safe_path(settings.vault_dir, path)
    else:
        rel_path = ""

    today = dt.date.today().isoformat()
    starter_content = (
        "---\n"
        "title: New Engineering Note\n"
        "tags:\n"
        "  - notes\n"
        f"created: {today}\n"
        f"updated: {today}\n"
        "---\n\n"
        "# New Engineering Note\n\n"
        "Write your note here.\n"
    )
    parsed = parse_note(starter_content, rel_path=rel_path or "new-note.md")
    preview_html = render_markdown(parsed.body)

    with db_session(settings.db_path) as conn:
        ctx = _base_context(
            request,
            conn,
            mode="new",
            rel_path=rel_path,
            content=starter_content,
            preview_html=preview_html,
        )
    return templates.TemplateResponse(request, "note_edit.html", ctx)


@router.get("/edit/{note_path:path}", response_class=HTMLResponse)
def edit_note_page(request: Request, note_path: str):
    """Render the split-pane editor pre-filled with an existing note."""
    settings = request.app.state.settings
    templates = request.app.state.templates

    rel_path, _abs_path, raw_content = _safe_read_or_404(settings.vault_dir, note_path)
    parsed = parse_note(raw_content, rel_path=rel_path)
    preview_html = render_markdown(parsed.body)

    with db_session(settings.db_path) as conn:
        ctx = _base_context(
            request,
            conn,
            mode="edit",
            rel_path=rel_path,
            content=raw_content,
            preview_html=preview_html,
            active_path=rel_path,
        )
    return templates.TemplateResponse(request, "note_edit.html", ctx)


@router.post("/save")
def save_note(
    request: Request,
    rel_path: str = Form(...),
    content: str = Form(...),
):
    """Atomically save a note to disk, re-sync SQLite FTS5, and redirect to view."""
    settings = request.app.state.settings
    saved_rel, _ = write_note_file(settings.vault_dir, rel_path, content)
    with db_session(settings.db_path) as conn:
        sync_vault(conn, settings.vault_dir)
    return RedirectResponse(url=_note_url(saved_rel), status_code=303)


@router.post("/delete/{note_path:path}")
def delete_note(request: Request, note_path: str):
    """Delete a note from disk, sync SQLite FTS5, and redirect home."""
    settings = request.app.state.settings
    _rel, existed = delete_note_file(settings.vault_dir, note_path)
    if not existed:
        raise HTTPException(status_code=404, detail="Note not found.")
    with db_session(settings.db_path) as conn:
        sync_vault(conn, settings.vault_dir)
    return RedirectResponse(url="/", status_code=303)


@router.post("/delete")
def delete_note_form(request: Request, rel_path: str = Form(...)):
    """Delete a note specified via form field."""
    return delete_note(request, rel_path)


@router.get("/search", response_class=HTMLResponse)
def search_page(
    request: Request,
    q: str = Query(default=""),
    tag: str = Query(default=""),
    folder: str = Query(default=""),
):
    """Search notes using FTS5 and render results with snippets."""
    settings = request.app.state.settings
    templates = request.app.state.templates
    clean_tag = tag.strip().lower() or None
    clean_folder = folder.strip().strip("/") or None

    with db_session(settings.db_path) as conn:
        results = search_notes(conn, query=q, tag=clean_tag, folder=clean_folder)
        ctx = _base_context(
            request,
            conn,
            search_query=q,
            active_tag=clean_tag,
            active_folder=clean_folder,
            results=results,
        )
    return templates.TemplateResponse(request, "search.html", ctx)


@router.get("/tag/{tag_name}", response_class=HTMLResponse)
def tag_page(request: Request, tag_name: str):
    """List notes associated with a specific tag."""
    settings = request.app.state.settings
    templates = request.app.state.templates
    clean_tag = tag_name.strip().lower()

    with db_session(settings.db_path) as conn:
        results = search_notes(conn, query="", tag=clean_tag)
        ctx = _base_context(
            request,
            conn,
            active_tag=clean_tag,
            results=results,
        )
    return templates.TemplateResponse(request, "search.html", ctx)


@router.post("/reindex")
def reindex_page(request: Request):
    """Trigger a vault reindex from the UI and redirect back to home."""
    settings = request.app.state.settings
    with db_session(settings.db_path) as conn:
        sync_vault(conn, settings.vault_dir)
    return RedirectResponse(url="/", status_code=303)
