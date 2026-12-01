"""Recursive vault scanner and incremental SHA-256 SQLite FTS5 indexer."""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from app.parser import parse_note

IGNORED_DIRS = {".git", ".venv", "__pycache__", ".pytest_cache", "_templates"}


@dataclass
class SyncStats:
    """Summary counts from a vault index synchronization run."""

    scanned: int = 0
    added: int = 0
    updated: int = 0
    unchanged: int = 0
    deleted: int = 0


def compute_sha256(content: str) -> str:
    """Return hex SHA-256 digest of normalized UTF-8 note text."""
    normalized = content.replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def discover_vault_files(vault_dir: Path) -> dict[str, Path]:
    """Recursively discover all non-hidden .md files inside vault_dir."""
    if not vault_dir.exists():
        vault_dir.mkdir(parents=True, exist_ok=True)
        return {}

    vault_root = vault_dir.resolve()
    files: dict[str, Path] = {}
    for path in sorted(vault_root.rglob("*.md")):
        if not path.is_file():
            continue
        rel = path.relative_to(vault_root)
        parts = rel.parts
        if any(part.startswith(".") or part in IGNORED_DIRS for part in parts[:-1]):
            continue
        if parts[-1].startswith("."):
            continue
        files[rel.as_posix()] = path
    return files


def _sync_note_tags(conn: sqlite3.Connection, note_id: int, tags: list[str]) -> None:
    """Replace tag associations for a single note and prune unused tags."""
    conn.execute("DELETE FROM note_tags WHERE note_id = ?", (note_id,))
    for tag_name in tags:
        conn.execute("INSERT OR IGNORE INTO tags(name) VALUES (?)", (tag_name,))
        tag_row = conn.execute("SELECT id FROM tags WHERE name = ?", (tag_name,)).fetchone()
        if tag_row is not None:
            conn.execute(
                "INSERT OR IGNORE INTO note_tags(note_id, tag_id) VALUES (?, ?)",
                (note_id, tag_row["id"]),
            )


def _upsert_fts(
    conn: sqlite3.Connection,
    rel_path: str,
    title: str,
    tags: list[str],
    body: str,
) -> None:
    """Replace the FTS5 row for rel_path."""
    conn.execute("DELETE FROM notes_fts WHERE rel_path = ?", (rel_path,))
    conn.execute(
        "INSERT INTO notes_fts(rel_path, title, tags_text, body) VALUES (?, ?, ?, ?)",
        (rel_path, title, " ".join(tags), body),
    )


def sync_vault(conn: sqlite3.Connection, vault_dir: Path, force: bool = False) -> SyncStats:
    """Incrementally synchronize the Markdown vault on disk with SQLite and FTS5."""
    disk_files = discover_vault_files(vault_dir)
    existing_rows = conn.execute(
        "SELECT id, rel_path, content_hash, mtime FROM notes"
    ).fetchall()
    existing_by_path = {row["rel_path"]: dict(row) for row in existing_rows}

    stats = SyncStats(scanned=len(disk_files))

    with conn:
        # Remove deleted notes
        for rel_path, row in existing_by_path.items():
            if rel_path not in disk_files:
                conn.execute("DELETE FROM notes WHERE id = ?", (row["id"],))
                conn.execute("DELETE FROM notes_fts WHERE rel_path = ?", (rel_path,))
                stats.deleted += 1

        # Insert new or update modified notes
        for rel_path, abs_path in disk_files.items():
            raw_text = abs_path.read_text(encoding="utf-8")
            content_hash = compute_sha256(raw_text)
            mtime = abs_path.stat().st_mtime
            existing = existing_by_path.get(rel_path)

            if existing and not force and existing["content_hash"] == content_hash:
                if existing["mtime"] != mtime:
                    conn.execute(
                        "UPDATE notes SET mtime = ? WHERE id = ?",
                        (mtime, existing["id"]),
                    )
                stats.unchanged += 1
                continue

            parsed = parse_note(raw_text, rel_path=rel_path)
            folder = rel_path.rsplit("/", 1)[0] if "/" in rel_path else ""

            if existing is None:
                cur = conn.execute(
                    """
                    INSERT INTO notes(
                        rel_path, title, folder, word_count, content_hash, mtime, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rel_path,
                        parsed.title,
                        folder,
                        parsed.word_count,
                        content_hash,
                        mtime,
                        parsed.created_at,
                        parsed.updated_at,
                    ),
                )
                note_id = cur.lastrowid
                stats.added += 1
            else:
                note_id = existing["id"]
                conn.execute(
                    """
                    UPDATE notes
                    SET title = ?, folder = ?, word_count = ?, content_hash = ?,
                        mtime = ?, created_at = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        parsed.title,
                        folder,
                        parsed.word_count,
                        content_hash,
                        mtime,
                        parsed.created_at,
                        parsed.updated_at,
                        note_id,
                    ),
                )
                stats.updated += 1

            assert note_id is not None
            _sync_note_tags(conn, note_id, parsed.tags)
            _upsert_fts(conn, rel_path, parsed.title, parsed.tags, parsed.body)

        # Prune orphaned tags
        conn.execute("DELETE FROM tags WHERE id NOT IN (SELECT DISTINCT tag_id FROM note_tags)")

    return stats
