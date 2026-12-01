"""Local revision history, unified diff rendering, and safe revision restore."""

from __future__ import annotations

import datetime as dt
import difflib
import hashlib
import sqlite3
from pathlib import Path
from typing import Any

from app.repository import read_note_file, write_note_file


def _sha256(content: str) -> str:
    normalized = content.replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def record_revision_if_changed(
    conn: sqlite3.Connection,
    rel_path: str,
    content: str,
    summary: str = "",
) -> int | None:
    """Insert a deduplicated snapshot into note_revisions if content hash changed."""
    normalized = content.replace("\r\n", "\n").replace("\r", "\n")
    content_hash = _sha256(normalized)
    latest = conn.execute(
        """
        SELECT id, content_hash
        FROM note_revisions
        WHERE note_rel_path = ?
        ORDER BY id DESC
        LIMIT 1
        """,
        (rel_path,),
    ).fetchone()

    if latest is not None and latest["content_hash"] == content_hash:
        return None

    timestamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    cur = conn.execute(
        """
        INSERT INTO note_revisions(note_rel_path, content_hash, content, created_at, summary)
        VALUES (?, ?, ?, ?, ?)
        """,
        (rel_path, content_hash, normalized, timestamp, summary),
    )
    return cur.lastrowid


def list_revisions(conn: sqlite3.Connection, rel_path: str) -> list[dict[str, Any]]:
    """List all saved revisions for a note ordered newest first."""
    rows = conn.execute(
        """
        SELECT id, note_rel_path, content_hash, content, created_at, summary
        FROM note_revisions
        WHERE note_rel_path = ?
        ORDER BY id DESC
        """,
        (rel_path,),
    ).fetchall()
    return [dict(row) for row in rows]


def get_revision(conn: sqlite3.Connection, rel_path: str, rev_id: int) -> dict[str, Any] | None:
    """Fetch a single revision belonging to rel_path."""
    row = conn.execute(
        """
        SELECT id, note_rel_path, content_hash, content, created_at, summary
        FROM note_revisions
        WHERE id = ? AND note_rel_path = ?
        """,
        (rev_id, rel_path),
    ).fetchone()
    return dict(row) if row is not None else None


def compute_unified_diff(
    old_content: str,
    new_content: str,
    from_label: str = "revision",
    to_label: str = "current",
) -> tuple[str, list[dict[str, str]]]:
    """Build a unified diff string and structured lines for HTML rendering."""
    old_lines = old_content.replace("\r\n", "\n").splitlines(keepends=True)
    new_lines = new_content.replace("\r\n", "\n").splitlines(keepends=True)

    raw_lines = list(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=from_label,
            tofile=to_label,
            lineterm="",
        )
    )

    structured: list[dict[str, str]] = []
    for line in raw_lines:
        clean = line.rstrip("\n")
        if clean.startswith("+++") or clean.startswith("---"):
            kind = "meta"
        elif clean.startswith("@@"):
            kind = "hunk"
        elif clean.startswith("+"):
            kind = "add"
        elif clean.startswith("-"):
            kind = "del"
        else:
            kind = "ctx"
        structured.append({"type": kind, "text": clean})

    return "\n".join(line.rstrip("\n") for line in raw_lines), structured


def restore_revision(
    conn: sqlite3.Connection,
    vault_dir: Path,
    rel_path: str,
    rev_id: int,
) -> dict[str, Any]:
    """Restore a saved revision to disk, record a new revision, and re-sync indexes."""
    from app.indexer import sync_vault

    rev = get_revision(conn, rel_path, rev_id)
    if rev is None:
        raise FileNotFoundError(f"Revision #{rev_id} not found for {rel_path}")

    # Snapshot current disk state before restoring if the note currently exists
    try:
        _, _, current_disk = read_note_file(vault_dir, rel_path)
    except FileNotFoundError:
        current_disk = None

    with conn:
        if current_disk is not None:
            record_revision_if_changed(conn, rel_path, current_disk, summary="Pre-restore snapshot")

    write_note_file(vault_dir, rel_path, rev["content"])

    with conn:
        record_revision_if_changed(
            conn,
            rel_path,
            rev["content"],
            summary=f"Restored from revision #{rev_id}",
        )

    sync_vault(conn, vault_dir)
    return rev
