"""Path-safe disk repository, folder tree builder, and FTS5 search."""

from __future__ import annotations

import html
import os
import re
import sqlite3
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any


class InvalidPathError(ValueError):
    """Raised when a supplied note path is invalid or attempts traversal."""


_DRIVE_RE = re.compile(r"^[a-zA-Z]:")
_MARK_START = "__WIKI_MARK_START__"
_MARK_END = "__WIKI_MARK_END__"


def resolve_safe_path(vault_dir: Path, raw_rel_path: str) -> tuple[str, Path]:
    """Validate and canonicalize a relative .md path strictly inside vault_dir."""
    if not raw_rel_path or not isinstance(raw_rel_path, str):
        raise InvalidPathError("Note path cannot be empty.")
    if "\x00" in raw_rel_path:
        raise InvalidPathError("Null bytes are not permitted in note paths.")

    cleaned = raw_rel_path.strip().replace("\\", "/")
    if cleaned.startswith("/") or _DRIVE_RE.match(cleaned):
        raise InvalidPathError("Absolute paths are not permitted.")

    parts = [p for p in cleaned.split("/") if p != ""]
    if not parts:
        raise InvalidPathError("Note path cannot be empty.")

    for part in parts:
        if part in (".", ".."):
            raise InvalidPathError("Path traversal segments are not permitted.")
        if part.startswith("."):
            raise InvalidPathError("Hidden files or directories are not permitted.")

    posix_rel = str(PurePosixPath(*parts))
    if not posix_rel.lower().endswith(".md"):
        raise InvalidPathError("Only .md files are supported.")

    vault_root = vault_dir.resolve()
    candidate = (vault_root / posix_rel).resolve()
    if candidate == vault_root or not candidate.is_relative_to(vault_root):
        raise InvalidPathError("Path escapes the configured vault directory.")

    return posix_rel, candidate


def read_note_file(vault_dir: Path, raw_rel_path: str) -> tuple[str, Path, str]:
    """Read a note safely from disk and return (rel_path, abs_path, content)."""
    rel_path, abs_path = resolve_safe_path(vault_dir, raw_rel_path)
    if not abs_path.is_file():
        raise FileNotFoundError(f"Note not found: {rel_path}")
    content = abs_path.read_text(encoding="utf-8")
    return rel_path, abs_path, content


def write_note_file(vault_dir: Path, raw_rel_path: str, content: str) -> tuple[str, Path]:
    """Atomically write a UTF-8 note to disk using same-directory temp file + os.replace."""
    rel_path, abs_path = resolve_safe_path(vault_dir, raw_rel_path)
    abs_path.parent.mkdir(parents=True, exist_ok=True)

    normalized = content.replace("\r\n", "\n").replace("\r", "\n")
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=abs_path.parent,
            prefix=".tmp_",
            suffix=".md",
            delete=False,
            newline="\n",
        ) as handle:
            tmp_path = handle.name
            handle.write(normalized)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, abs_path)
        tmp_path = None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    return rel_path, abs_path


def delete_note_file(vault_dir: Path, raw_rel_path: str) -> tuple[str, bool]:
    """Delete a note from disk safely and prune empty subdirectories."""
    rel_path, abs_path = resolve_safe_path(vault_dir, raw_rel_path)
    if not abs_path.is_file():
        return rel_path, False

    abs_path.unlink()
    vault_root = vault_dir.resolve()
    parent = abs_path.parent
    while parent != vault_root and parent.is_relative_to(vault_root):
        try:
            parent.rmdir()
        except OSError:
            break
        parent = parent.parent

    return rel_path, True


def build_folder_tree(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Build a nested folder/note tree for the sidebar navigation."""
    rows = conn.execute(
        "SELECT id, rel_path, title, folder, word_count FROM notes ORDER BY rel_path ASC"
    ).fetchall()

    root: dict[str, Any] = {"folders": {}, "notes": []}
    for row in rows:
        parts = row["rel_path"].split("/")
        cursor = root
        for folder_part in parts[:-1]:
            if folder_part not in cursor["folders"]:
                cursor["folders"][folder_part] = {"folders": {}, "notes": []}
            cursor = cursor["folders"][folder_part]
        cursor["notes"].append(
            {
                "id": row["id"],
                "rel_path": row["rel_path"],
                "title": row["title"],
                "word_count": row["word_count"],
            }
        )

    def _to_list(node: dict[str, Any], prefix: str = "") -> tuple[list[dict[str, Any]], int]:
        items: list[dict[str, Any]] = []
        total_count = len(node["notes"])

        for folder_name in sorted(node["folders"].keys(), key=str.lower):
            folder_path = f"{prefix}/{folder_name}" if prefix else folder_name
            children, sub_count = _to_list(node["folders"][folder_name], folder_path)
            total_count += sub_count
            items.append(
                {
                    "type": "folder",
                    "name": folder_name,
                    "path": folder_path,
                    "count": sub_count,
                    "children": children,
                }
            )

        for note in sorted(node["notes"], key=lambda n: n["title"].lower()):
            items.append({"type": "note", **note})

        return items, total_count

    tree, _ = _to_list(root)
    return tree


def list_tags(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return all tags with their note counts."""
    rows = conn.execute(
        """
        SELECT t.name, COUNT(nt.note_id) AS note_count
        FROM tags t
        JOIN note_tags nt ON nt.tag_id = t.id
        GROUP BY t.id, t.name
        HAVING note_count > 0
        ORDER BY note_count DESC, t.name ASC
        """
    ).fetchall()
    return [{"name": row["name"], "count": row["note_count"]} for row in rows]


def get_note_by_path(conn: sqlite3.Connection, rel_path: str) -> dict[str, Any] | None:
    """Fetch a single note and its tags from SQLite."""
    row = conn.execute(
        "SELECT * FROM notes WHERE rel_path = ?",
        (rel_path,),
    ).fetchone()
    if row is None:
        return None
    tags_rows = conn.execute(
        """
        SELECT t.name
        FROM tags t
        JOIN note_tags nt ON nt.tag_id = t.id
        WHERE nt.note_id = ?
        ORDER BY t.name ASC
        """,
        (row["id"],),
    ).fetchall()
    result = dict(row)
    result["tags"] = [r["name"] for r in tags_rows]
    return result


def list_notes(
    conn: sqlite3.Connection,
    tag: str | None = None,
    folder: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """List notes optionally filtered by tag or folder."""
    clauses: list[str] = []
    params: list[Any] = []
    join_sql = ""

    if tag:
        join_sql = "JOIN note_tags nt ON nt.note_id = n.id JOIN tags t ON t.id = nt.tag_id"
        clauses.append("t.name = ?")
        params.append(tag.strip().lower())

    if folder:
        clean_folder = folder.strip().strip("/")
        clauses.append("(n.folder = ? OR n.folder LIKE ?)")
        params.extend([clean_folder, f"{clean_folder}/%"])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"""
        SELECT n.*
        FROM notes n
        {join_sql}
        {where_sql}
        ORDER BY COALESCE(n.updated_at, '') DESC, n.title ASC
        LIMIT ?
    """
    params.append(limit)
    rows = conn.execute(sql, params).fetchall()
    return _attach_tags(conn, [dict(r) for r in rows])


def _attach_tags(conn: sqlite3.Connection, notes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Attach normalized tag lists to a batch of note dicts."""
    if not notes:
        return notes
    note_ids = [n["id"] for n in notes]
    placeholders = ",".join("?" for _ in note_ids)
    tag_rows = conn.execute(
        f"""
        SELECT nt.note_id, t.name
        FROM note_tags nt
        JOIN tags t ON t.id = nt.tag_id
        WHERE nt.note_id IN ({placeholders})
        ORDER BY t.name ASC
        """,
        note_ids,
    ).fetchall()
    by_note: dict[int, list[str]] = {nid: [] for nid in note_ids}
    for tr in tag_rows:
        by_note[tr["note_id"]].append(tr["name"])
    for note in notes:
        note["tags"] = by_note.get(note["id"], [])
    return notes


def parse_search_query(raw_query: str) -> dict[str, Any]:
    """Parse structured operators (tag:, folder:, title:) and free-text terms."""
    tokens = re.findall(r'(?:tag|folder|title):(?:"[^"]+"|[^\s]+)|"[^"]+"|[^\s]+', raw_query.strip())
    tags: list[str] = []
    folders: list[str] = []
    titles: list[str] = []
    free_terms: list[str] = []

    for token in tokens:
        lowered = token.lower()
        if lowered.startswith("tag:"):
            val = token[4:].strip().strip('"').lower()
            if val and val not in tags:
                tags.append(val)
        elif lowered.startswith("folder:"):
            val = token[7:].strip().strip('"').replace("\\", "/").strip("/")
            if val:
                folders.append(val)
        elif lowered.startswith("title:"):
            val = token[6:].strip().strip('"')
            if val:
                titles.append(val)
        else:
            free_terms.append(token)

    return {
        "tags": tags,
        "folders": folders,
        "titles": titles,
        "free_text": " ".join(free_terms),
    }


def _build_fts_query(raw_query: str) -> str:
    """Convert raw user search text into a safe FTS5 MATCH expression."""
    tokens = re.findall(r'"[^"]+"|[^\s]+', raw_query.strip())
    parts: list[str] = []
    for token in tokens:
        if token.startswith('"') and token.endswith('"') and len(token) > 2:
            inner = token[1:-1].replace('"', '""').strip()
            if inner:
                parts.append(f'"{inner}"')
        else:
            cleaned = re.sub(r"[^\w\s-]", " ", token).strip()
            for sub in cleaned.split():
                if sub:
                    escaped = sub.replace('"', '""')
                    parts.append(f'"{escaped}"*')
    return " ".join(parts)


def _format_safe_snippet(raw_snippet: str | None) -> str:
    """HTML-escape FTS5 snippet text while preserving highlight <mark> tags."""
    if not raw_snippet:
        return ""
    escaped = html.escape(raw_snippet)
    return escaped.replace(_MARK_START, "<mark>").replace(_MARK_END, "</mark>")


def search_notes(
    conn: sqlite3.Connection,
    query: str = "",
    tag: str | None = None,
    folder: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Search notes using structured operators (tag:, folder:, title:) and FTS5 BM25 ranking."""
    parsed_q = parse_search_query(query)
    filter_tags: list[str] = list(parsed_q["tags"])
    if tag and tag.strip().lower() not in filter_tags:
        filter_tags.append(tag.strip().lower())

    filter_folders: list[str] = list(parsed_q["folders"])
    if folder and folder.strip().strip("/"):
        filter_folders.append(folder.strip().strip("/"))

    filter_titles: list[str] = list(parsed_q["titles"])
    fts_expr = _build_fts_query(parsed_q["free_text"])

    clauses: list[str] = []
    params: list[Any] = []

    if fts_expr:
        select_sql = """
            SELECT
                n.*,
                snippet(notes_fts, 3, ?, ?, '...', 24) AS raw_snippet,
                bm25(notes_fts, 0.0, 5.0, 2.0, 1.0) AS rank
            FROM notes_fts
            JOIN notes n ON n.rel_path = notes_fts.rel_path
        """
        params.extend([_MARK_START, _MARK_END])
        clauses.append("notes_fts MATCH ?")
        params.append(fts_expr)
        order_sql = "ORDER BY rank ASC, n.title ASC"
    else:
        select_sql = "SELECT n.* FROM notes n"
        order_sql = "ORDER BY COALESCE(n.updated_at, '') DESC, n.title ASC"

    for t in filter_tags:
        clauses.append(
            """
            EXISTS (
                SELECT 1
                FROM note_tags nt
                JOIN tags tg ON tg.id = nt.tag_id
                WHERE nt.note_id = n.id AND tg.name = ?
            )
            """
        )
        params.append(t)

    for f in filter_folders:
        clauses.append("(LOWER(n.folder) = LOWER(?) OR LOWER(n.folder) LIKE LOWER(?))")
        params.extend([f, f"{f}/%"])

    for title_term in filter_titles:
        clauses.append("LOWER(n.title) LIKE LOWER(?)")
        params.append(f"%{title_term}%")

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"""
        {select_sql}
        {where_sql}
        {order_sql}
        LIMIT ?
    """
    params.append(limit)
    rows = conn.execute(sql, params).fetchall()

    items: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["snippet"] = _format_safe_snippet(item.pop("raw_snippet", "")) if fts_expr else ""
        items.append(item)
    return _attach_tags(conn, items)
