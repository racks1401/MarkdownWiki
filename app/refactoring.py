"""Atomic note rename/move and cross-file [[wikilink]] refactoring."""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from app.indexer import discover_vault_files, sync_vault
from app.repository import resolve_safe_path, write_note_file
from app.revisions import record_revision_if_changed
from app.wikilinks import WikilinkMatch, resolve_wikilink, rewrite_prose_wikilinks


@dataclass
class RenameResult:
    """Summary of an atomic note rename and link refactoring operation."""

    old_path: str
    new_path: str
    files_updated: int
    links_rewritten: int
    affected_files: list[str]


def _prune_empty_parents(start_dir: Path, vault_root: Path) -> None:
    """Remove empty parent directories up to (but excluding) vault_root."""
    parent = start_dir
    while parent != vault_root and parent.is_relative_to(vault_root):
        try:
            parent.rmdir()
        except OSError:
            break
        parent = parent.parent


def rename_note(
    conn: sqlite3.Connection,
    vault_dir: Path,
    raw_old_path: str,
    raw_new_path: str,
) -> RenameResult:
    """Atomically move/rename a note and rewrite all incoming prose [[wikilinks]]."""
    old_rel, old_abs = resolve_safe_path(vault_dir, raw_old_path)
    new_rel, new_abs = resolve_safe_path(vault_dir, raw_new_path)

    if old_rel == new_rel:
        raise ValueError("New path must be different from the current path.")
    if not old_abs.is_file():
        raise FileNotFoundError(f"Source note not found: {old_rel}")
    if new_abs.exists():
        raise FileExistsError(f"Destination note already exists: {new_rel}")

    pre_files = discover_vault_files(vault_dir)
    pre_rel_paths = sorted(pre_files.keys())

    # Preserve pre-rename revision of the moved note
    old_content = old_abs.read_text(encoding="utf-8")
    with conn:
        record_revision_if_changed(conn, old_rel, old_content, summary="Pre-rename snapshot")

    # Move the file safely on disk
    new_abs.parent.mkdir(parents=True, exist_ok=True)
    os.replace(old_abs, new_abs)
    _prune_empty_parents(old_abs.parent, vault_dir.resolve())

    # Carry revision history forward to the new path
    with conn:
        conn.execute(
            "UPDATE note_revisions SET note_rel_path = ? WHERE note_rel_path = ?",
            (new_rel, old_rel),
        )
        conn.execute(
            "UPDATE notes SET rel_path = ? WHERE rel_path = ?",
            (new_rel, old_rel),
        )

    new_target_stem = new_rel[:-3] if new_rel.lower().endswith(".md") else new_rel
    post_files = discover_vault_files(vault_dir)

    files_updated = 0
    links_rewritten = 0
    affected_files: list[str] = []

    for curr_rel, curr_abs in post_files.items():
        source_for_resolution = old_rel if curr_rel == new_rel else curr_rel
        raw_text = curr_abs.read_text(encoding="utf-8")

        def _replace_match(match: WikilinkMatch) -> str | None:
            if not match.target_raw:
                return None
            resolved = resolve_wikilink(
                match.target_raw,
                pre_rel_paths,
                source_rel_path=source_for_resolution,
                heading=match.heading,
            )
            if resolved.status == "resolved" and resolved.target_path == old_rel:
                heading_part = f"#{match.heading}" if match.heading else ""
                alias_part = f"|{match.alias}" if match.alias else ""
                return f"[[{new_target_stem}{heading_part}{alias_part}]]"
            return None

        updated_text, count = rewrite_prose_wikilinks(raw_text, _replace_match)
        if count > 0:
            with conn:
                record_revision_if_changed(conn, curr_rel, raw_text, summary="Pre-refactor snapshot")
            write_note_file(vault_dir, curr_rel, updated_text)
            with conn:
                record_revision_if_changed(
                    conn,
                    curr_rel,
                    updated_text,
                    summary=f"Refactored links from {old_rel} to {new_rel}",
                )
            files_updated += 1
            links_rewritten += count
            affected_files.append(curr_rel)

    sync_vault(conn, vault_dir, force=True)
    return RenameResult(
        old_path=old_rel,
        new_path=new_rel,
        files_updated=files_updated,
        links_rewritten=links_rewritten,
        affected_files=affected_files,
    )
