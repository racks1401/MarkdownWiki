"""Server-rendered HTML page routes for browsing, editing, links, history, flashcards, and export."""

from __future__ import annotations

import datetime as dt
import io
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse

from app.db import db_session
from app.exporter import export_to_zip_bytes
from app.flashcards import get_due_flashcards, list_all_flashcards, review_flashcard
from app.health import get_backlinks_for_note, get_vault_health
from app.indexer import sync_vault
from app.parser import parse_note, render_markdown_with_toc
from app.refactoring import rename_note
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
from app.revisions import (
    compute_unified_diff,
    get_revision,
    list_revisions,
    record_revision_if_changed,
    restore_revision,
)
from app.templates_mgr import (
    list_note_templates,
    load_note_template,
    validate_frontmatter_schema,
)

router = APIRouter()


def _base_context(request: Request, conn, **extra) -> dict:
    """Build shared template context with sidebar folder tree, tag counts, and due flashcards."""
    folder_tree = build_folder_tree(conn)
    tags = list_tags(conn)
    total_notes = conn.execute("SELECT COUNT(*) AS cnt FROM notes").fetchone()["cnt"]
    today_str = dt.date.today().isoformat()
    due_cards_count = conn.execute(
        "SELECT COUNT(*) AS cnt FROM flashcards WHERE due_date <= ?",
        (today_str,),
    ).fetchone()["cnt"]
    return {
        "request": request,
        "folder_tree": folder_tree,
        "tags": tags,
        "total_notes": total_notes,
        "due_cards_count": due_cards_count,
        "search_query": "",
        "active_tag": None,
        "active_path": None,
        **extra,
    }


def _note_url(rel_path: str) -> str:
    """Build a URL-encoded view link for a note rel_path."""
    return "/note/" + quote(rel_path, safe="/")


def _safe_read_or_404(vault_dir, note_path: str):
    """Read a note safely, returning HTTP 404 if missing (and 400 on InvalidPathError)."""
    try:
        return read_note_file(vault_dir, note_path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _all_indexed_paths(conn) -> list[str]:
    rows = conn.execute("SELECT rel_path FROM notes ORDER BY rel_path ASC").fetchall()
    return [row["rel_path"] for row in rows]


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
    """Render a Markdown note with metadata, TOC, wikilinks, backlinks, and sanitized HTML."""
    settings = request.app.state.settings
    templates = request.app.state.templates

    rel_path, _abs_path, raw_content = _safe_read_or_404(settings.vault_dir, note_path)
    parsed = parse_note(raw_content, rel_path=rel_path)
    schema_issues = validate_frontmatter_schema(parsed)

    with db_session(settings.db_path) as conn:
        db_note = get_note_by_path(conn, rel_path)
        if db_note is None:
            sync_vault(conn, settings.vault_dir)
            db_note = get_note_by_path(conn, rel_path)

        all_paths = _all_indexed_paths(conn)
        rendered_html, toc = render_markdown_with_toc(
            parsed.body,
            all_rel_paths=all_paths,
            source_rel_path=rel_path,
        )
        backlinks = get_backlinks_for_note(conn, rel_path)
        revisions_count = conn.execute(
            "SELECT COUNT(*) AS cnt FROM note_revisions WHERE note_rel_path = ?",
            (rel_path,),
        ).fetchone()["cnt"]

        ctx = _base_context(
            request,
            conn,
            note=db_note,
            rel_path=rel_path,
            parsed=parsed,
            rendered_html=rendered_html,
            toc=toc,
            backlinks=backlinks,
            schema_issues=schema_issues,
            revisions_count=revisions_count,
            active_path=rel_path,
        )
    return templates.TemplateResponse(request, "note_view.html", ctx)


@router.get("/new", response_class=HTMLResponse)
def new_note_page(
    request: Request,
    path: str = Query(default=""),
    template: str = Query(default=""),
):
    """Render the split-pane editor for creating a new note, optionally from a template."""
    settings = request.app.state.settings
    templates = request.app.state.templates

    if path.strip():
        rel_path, _ = resolve_safe_path(settings.vault_dir, path)
    else:
        rel_path = ""

    available_templates = list_note_templates(settings.vault_dir)
    if template.strip():
        try:
            starter_content = load_note_template(settings.vault_dir, template)
        except (ValueError, FileNotFoundError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    else:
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

    with db_session(settings.db_path) as conn:
        all_paths = _all_indexed_paths(conn)
        parsed = parse_note(starter_content, rel_path=rel_path or "new-note.md")
        preview_html, _ = render_markdown_with_toc(
            parsed.body,
            all_rel_paths=all_paths,
            source_rel_path=rel_path or None,
        )
        ctx = _base_context(
            request,
            conn,
            mode="new",
            rel_path=rel_path,
            content=starter_content,
            preview_html=preview_html,
            available_templates=available_templates,
            selected_template=template.strip(),
        )
    return templates.TemplateResponse(request, "note_edit.html", ctx)


@router.get("/edit/{note_path:path}", response_class=HTMLResponse)
def edit_note_page(request: Request, note_path: str):
    """Render the split-pane editor pre-filled with an existing note."""
    settings = request.app.state.settings
    templates = request.app.state.templates

    rel_path, _abs_path, raw_content = _safe_read_or_404(settings.vault_dir, note_path)
    parsed = parse_note(raw_content, rel_path=rel_path)

    with db_session(settings.db_path) as conn:
        all_paths = _all_indexed_paths(conn)
        preview_html, _ = render_markdown_with_toc(
            parsed.body,
            all_rel_paths=all_paths,
            source_rel_path=rel_path,
        )
        ctx = _base_context(
            request,
            conn,
            mode="edit",
            rel_path=rel_path,
            content=raw_content,
            preview_html=preview_html,
            available_templates=[],
            selected_template="",
            active_path=rel_path,
        )
    return templates.TemplateResponse(request, "note_edit.html", ctx)


@router.post("/save")
def save_note(
    request: Request,
    rel_path: str = Form(...),
    content: str = Form(...),
):
    """Atomically save a note to disk, record revision history, re-sync SQLite, and redirect."""
    settings = request.app.state.settings
    safe_rel, abs_path = resolve_safe_path(settings.vault_dir, rel_path)

    pre_content: str | None = None
    if abs_path.is_file():
        pre_content = abs_path.read_text(encoding="utf-8")

    with db_session(settings.db_path) as conn:
        if pre_content is not None:
            with conn:
                record_revision_if_changed(conn, safe_rel, pre_content, summary="Pre-edit snapshot")

        saved_rel, _ = write_note_file(settings.vault_dir, safe_rel, content)

        with conn:
            summary = "Edited via web" if pre_content is not None else "Created via web"
            record_revision_if_changed(conn, saved_rel, content, summary=summary)

        sync_vault(conn, settings.vault_dir)

    return RedirectResponse(url=_note_url(saved_rel), status_code=303)


@router.post("/rename")
def rename_note_page(
    request: Request,
    old_path: str = Form(...),
    new_path: str = Form(...),
):
    """Rename or move a note and refactor all incoming prose wikilinks."""
    settings = request.app.state.settings
    with db_session(settings.db_path) as conn:
        try:
            result = rename_note(conn, settings.vault_dir, old_path, new_path)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except FileExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RedirectResponse(url=_note_url(result.new_path), status_code=303)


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
    """Search notes using structured operators + FTS5 BM25 and render highlighted snippets."""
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


@router.get("/health", response_class=HTMLResponse)
def health_page(request: Request):
    """Render the Vault Health audit dashboard."""
    settings = request.app.state.settings
    templates = request.app.state.templates
    with db_session(settings.db_path) as conn:
        health = get_vault_health(conn, settings.vault_dir)
        ctx = _base_context(request, conn, health=health)
    return templates.TemplateResponse(request, "health.html", ctx)


@router.get("/history/{note_path:path}", response_class=HTMLResponse)
def history_page(
    request: Request,
    note_path: str,
    rev_id: int | None = Query(default=None),
):
    """Render revision history and unified diff viewer for a note."""
    settings = request.app.state.settings
    templates = request.app.state.templates
    rel_path, _ = resolve_safe_path(settings.vault_dir, note_path)

    try:
        _, _, current_content = read_note_file(settings.vault_dir, rel_path)
    except FileNotFoundError:
        current_content = ""

    with db_session(settings.db_path) as conn:
        revisions = list_revisions(conn, rel_path)
        if not revisions and not current_content:
            raise HTTPException(status_code=404, detail=f"No note or history found for {rel_path}")

        selected_rev = None
        if rev_id is not None:
            selected_rev = get_revision(conn, rel_path, rev_id)
        elif len(revisions) >= 2:
            selected_rev = revisions[1]
        elif revisions:
            selected_rev = revisions[0]

        diff_lines = []
        if selected_rev is not None:
            _, diff_lines = compute_unified_diff(
                selected_rev["content"],
                current_content,
                from_label=f"revision-{selected_rev['id']}",
                to_label="current-disk",
            )

        ctx = _base_context(
            request,
            conn,
            rel_path=rel_path,
            revisions=revisions,
            selected_rev=selected_rev,
            diff_lines=diff_lines,
            current_content=current_content,
            active_path=rel_path,
        )
    return templates.TemplateResponse(request, "history.html", ctx)


@router.post("/history/{note_path:path}/restore/{rev_id}")
def restore_history_page(request: Request, note_path: str, rev_id: int):
    """Restore a selected revision to disk, record a new revision, and redirect to view."""
    settings = request.app.state.settings
    rel_path, _ = resolve_safe_path(settings.vault_dir, note_path)
    with db_session(settings.db_path) as conn:
        try:
            restore_revision(conn, settings.vault_dir, rel_path, rev_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    return RedirectResponse(url=_note_url(rel_path), status_code=303)


@router.get("/flashcards", response_class=HTMLResponse)
def flashcards_page(request: Request):
    """Render the daily SM-2 flashcard review queue and card overview."""
    settings = request.app.state.settings
    templates = request.app.state.templates
    with db_session(settings.db_path) as conn:
        due_cards = get_due_flashcards(conn)
        all_cards = list_all_flashcards(conn)
        ctx = _base_context(
            request,
            conn,
            due_cards=due_cards,
            all_cards=all_cards,
            current_card=due_cards[0] if due_cards else None,
        )
    return templates.TemplateResponse(request, "flashcards.html", ctx)


@router.post("/flashcards/{card_id}/review")
def flashcards_review_action(
    request: Request,
    card_id: int,
    quality: int = Form(...),
):
    """Record an SM-2 quality score (0..5) for a flashcard and redirect to queue."""
    settings = request.app.state.settings
    with db_session(settings.db_path) as conn:
        try:
            review_flashcard(conn, card_id, quality)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RedirectResponse(url="/flashcards", status_code=303)


@router.get("/export", response_class=HTMLResponse)
def export_page(request: Request):
    """Render static HTML & ZIP export options."""
    settings = request.app.state.settings
    templates = request.app.state.templates
    with db_session(settings.db_path) as conn:
        ctx = _base_context(request, conn)
    return templates.TemplateResponse(request, "export.html", ctx)


@router.get("/export/download")
def export_download(request: Request, tag: str = Query(default="")):
    """Generate and stream a self-contained static HTML ZIP archive."""
    settings = request.app.state.settings
    clean_tag = tag.strip().lower() or None
    with db_session(settings.db_path) as conn:
        zip_bytes, _count = export_to_zip_bytes(conn, settings.vault_dir, tag=clean_tag)

    filename = f"wiki-export-{clean_tag}.zip" if clean_tag else "wiki-export.zip"
    return StreamingResponse(
        io.BytesIO(zip_bytes),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/reindex")
def reindex_page(request: Request):
    """Trigger a vault reindex from the UI and redirect back to home."""
    settings = request.app.state.settings
    with db_session(settings.db_path) as conn:
        sync_vault(conn, settings.vault_dir)
    return RedirectResponse(url="/", status_code=303)
