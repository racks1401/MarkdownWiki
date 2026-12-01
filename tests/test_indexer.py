"""Tests for frontmatter parsing, incremental SHA-256 indexing, FTS5 search, and path safety."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.db import db_session, init_db
from app.indexer import sync_vault
from app.parser import parse_note, render_markdown
from app.repository import InvalidPathError, resolve_safe_path, search_notes, write_note_file


def test_parse_valid_missing_and_malformed_frontmatter():
    valid = "---\ntitle: Custom Title\ntags:\n  - Python\n  - SQLite\n  - python\ncreated: 2026-11-01\n---\n\n# Ignored H1\n\nBody text here."
    parsed = parse_note(valid, rel_path="db/test.md")
    assert parsed.frontmatter_valid is True
    assert parsed.title == "Custom Title"
    assert parsed.tags == ["python", "sqlite"]
    assert parsed.created_at == "2026-11-01"
    assert parsed.word_count == 6

    missing = "# Fallback Heading\n\nSome content words."
    parsed_missing = parse_note(missing, rel_path="systems/fallback.md")
    assert parsed_missing.frontmatter_valid is True
    assert parsed_missing.title == "Fallback Heading"
    assert parsed_missing.tags == []

    no_h1 = "Just plain paragraph text without heading."
    parsed_stem = parse_note(no_h1, rel_path="algorithms/binary-search.md")
    assert parsed_stem.title == "binary-search"

    malformed = "---\ntitle: [unclosed\ntags: : invalid\n---\n\n# Recovered Title\n\nStill works."
    parsed_bad = parse_note(malformed, rel_path="broken.md")
    assert parsed_bad.frontmatter_valid is False
    assert parsed_bad.frontmatter_error is not None
    assert parsed_bad.title == "Recovered Title"
    assert "Still works." in parsed_bad.body


def test_xss_sanitization():
    dangerous = '# Safe Heading\n\n<script>alert("xss")</script>\n\n<img src="x" onerror="alert(2)">\n\n[Bad](javascript:alert(3))'
    html = render_markdown(dangerous)
    assert "<script>" not in html
    assert "alert(" not in html
    assert "onerror" not in html
    assert "javascript:" not in html
    assert "Safe Heading" in html


def test_incremental_sync_and_full_rebuild_parity(tmp_path: Path):
    vault = tmp_path / "vault"
    db_path = tmp_path / "wiki.db"

    write_note_file(
        vault,
        "databases/wal.md",
        "---\ntitle: WAL Mode\ntags: [sqlite, storage]\n---\n\nWAL enables concurrent readers.\n",
    )
    write_note_file(
        vault,
        "systems/signals.md",
        "---\ntitle: Signals\ntags: [linux]\n---\n\nSIGTERM requests graceful shutdown.\n",
    )

    with db_session(db_path) as conn:
        init_db(conn)
        first = sync_vault(conn, vault)
        assert first.scanned == 2
        assert first.added == 2
        assert first.updated == 0

        # Re-running without changes skips re-parsing
        second = sync_vault(conn, vault)
        assert second.unchanged == 2
        assert second.added == 0
        assert second.updated == 0

        # Modify one note and delete the other on disk
        write_note_file(
            vault,
            "databases/wal.md",
            "---\ntitle: WAL Mode Updated\ntags: [sqlite]\n---\n\nCheckpoint merges WAL frames.\n",
        )
        (vault / "systems" / "signals.md").unlink()

        third = sync_vault(conn, vault)
        assert third.updated == 1
        assert third.deleted == 1

        # Old content & deleted note must not match FTS5
        assert search_notes(conn, "SIGTERM") == []
        hits = search_notes(conn, "Checkpoint")
        assert len(hits) == 1
        assert hits[0]["title"] == "WAL Mode Updated"
        assert "<mark>" in hits[0]["snippet"]

        # Orphaned tags ('linux', 'storage') should be pruned
        tag_names = [r["name"] for r in conn.execute("SELECT name FROM tags ORDER BY name").fetchall()]
        assert tag_names == ["sqlite"]

    # Delete DB completely and confirm full rebuild parity
    db_path.unlink()
    with db_session(db_path) as conn:
        init_db(conn)
        rebuilt = sync_vault(conn, vault)
        assert rebuilt.added == 1
        hits = search_notes(conn, "Checkpoint", tag="sqlite")
        assert len(hits) == 1
        assert hits[0]["rel_path"] == "databases/wal.md"


@pytest.mark.parametrize(
    "bad_path",
    [
        "",
        "../secret.md",
        "databases/../../secret.md",
        "/etc/passwd.md",
        "C:\\Windows\\system.md",
        "notes/readme.txt",
        ".hidden/note.md",
        "notes/.secret.md",
        "notes/bad\x00.md",
    ],
)
def test_path_traversal_and_invalid_paths_rejected(tmp_path: Path, bad_path: str):
    vault = tmp_path / "vault"
    vault.mkdir()
    with pytest.raises(InvalidPathError):
        resolve_safe_path(vault, bad_path)
