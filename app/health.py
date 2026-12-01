"""Vault health audit: broken links, ambiguous links, orphan notes, and frontmatter schema."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from app.indexer import discover_vault_files
from app.parser import parse_note
from app.templates_mgr import validate_frontmatter_schema
from app.wikilinks import resolve_wikilink


def get_vault_health(conn: sqlite3.Connection, vault_dir: Path) -> dict[str, Any]:
    """Audit wikilinks, orphans, and frontmatter schema compliance across the vault."""
    all_notes = conn.execute(
        "SELECT id, rel_path, title FROM notes ORDER BY rel_path ASC"
    ).fetchall()
    all_rel_paths = [row["rel_path"] for row in all_notes]

    link_rows = conn.execute(
        """
        SELECT
            nl.id,
            nl.source_note_id,
            s.rel_path AS source_path,
            s.title AS source_title,
            nl.target_raw,
            nl.target_path,
            nl.heading,
            nl.alias,
            nl.line_number,
            nl.status
        FROM note_links nl
        JOIN notes s ON s.id = nl.source_note_id
        ORDER BY s.rel_path ASC, nl.line_number ASC, nl.id ASC
        """
    ).fetchall()

    broken_links: list[dict[str, Any]] = []
    ambiguous_links: list[dict[str, Any]] = []
    resolved_count = 0
    connected_note_ids: set[int] = set()
    id_by_path = {row["rel_path"]: row["id"] for row in all_notes}

    for row in link_rows:
        item = dict(row)
        if item["status"] == "resolved":
            resolved_count += 1
            connected_note_ids.add(item["source_note_id"])
            target_id = id_by_path.get(item["target_path"] or "")
            if target_id is not None:
                connected_note_ids.add(target_id)
        elif item["status"] == "broken":
            broken_links.append(item)
        elif item["status"] == "ambiguous":
            res = resolve_wikilink(item["target_raw"], all_rel_paths)
            item["candidates"] = list(res.candidates)
            ambiguous_links.append(item)

    orphan_notes = [
        {"id": row["id"], "rel_path": row["rel_path"], "title": row["title"]}
        for row in all_notes
        if row["id"] not in connected_note_ids
    ]

    frontmatter_issues: list[dict[str, Any]] = []
    disk_files = discover_vault_files(vault_dir)
    for rel_path, abs_path in disk_files.items():
        raw_text = abs_path.read_text(encoding="utf-8")
        parsed = parse_note(raw_text, rel_path=rel_path)
        issues = validate_frontmatter_schema(parsed)
        if issues:
            frontmatter_issues.append(
                {
                    "rel_path": rel_path,
                    "title": parsed.title,
                    "issues": issues,
                }
            )

    return {
        "summary": {
            "total_notes": len(all_notes),
            "total_links": len(link_rows),
            "resolved_links": resolved_count,
            "broken_links": len(broken_links),
            "ambiguous_links": len(ambiguous_links),
            "orphan_notes": len(orphan_notes),
            "frontmatter_issues": len(frontmatter_issues),
        },
        "broken_links": broken_links,
        "ambiguous_links": ambiguous_links,
        "orphan_notes": orphan_notes,
        "frontmatter_issues": frontmatter_issues,
    }


def get_backlinks_for_note(conn: sqlite3.Connection, rel_path: str) -> list[dict[str, Any]]:
    """Return all incoming resolved wikilinks pointing to rel_path."""
    rows = conn.execute(
        """
        SELECT
            s.rel_path AS source_path,
            s.title AS source_title,
            nl.line_number,
            nl.heading,
            nl.alias
        FROM note_links nl
        JOIN notes s ON s.id = nl.source_note_id
        WHERE nl.status = 'resolved'
          AND nl.target_path = ?
          AND s.rel_path != ?
        ORDER BY s.title ASC, nl.line_number ASC
        """,
        (rel_path, rel_path),
    ).fetchall()
    return [dict(r) for r in rows]
