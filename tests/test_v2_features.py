"""Comprehensive tests for all Version 2 features and CLI automation."""

from __future__ import annotations

import datetime as dt
import io
from pathlib import Path
import sqlite3
import zipfile

from fastapi.testclient import TestClient

from app.db import db_session, init_db
from app.exporter import export_to_directory
from app.flashcards import apply_sm2
from app.indexer import sync_vault
from app.main import create_app
from app.parser import render_markdown_with_toc
from app.refactoring import rename_note
from app.repository import search_notes, write_note_file
from app.wikilinks import extract_wikilinks
import wiki_cli


def test_code_aware_wikilink_extraction_and_resolution(tmp_path: Path):
    vault = tmp_path / "vault"
    db_path = tmp_path / "wiki.db"

    write_note_file(
        vault,
        "Source.md",
        "---\ntitle: Source\ntags: [wiki]\ncreated: 2026-11-20\n---\n\n"
        "Prose link [[Target|Custom Label]] and [[guides/Deep#Overview]].\n"
        "Inline code `[[IgnoredInline]]` and ``[[AlsoIgnored]]``.\n\n"
        "```python\n"
        "# [[Target]] inside fenced code block\n"
        "x = '[[BrokenInCode]]'\n"
        "```\n\n"
        "Missing link [[DoesNotExist]] on line 13.\n"
        "Ambiguous link [[Shared]] on line 14.\n",
    )
    write_note_file(
        vault,
        "Target.md",
        "---\ntitle: Target\ntags: [wiki]\ncreated: 2026-11-20\n---\n\nTarget body.\n",
    )
    write_note_file(
        vault,
        "guides/Deep.md",
        "---\ntitle: Deep Guide\ntags: [wiki]\ncreated: 2026-11-20\n---\n\n# Overview\n\nDetails.\n",
    )
    write_note_file(
        vault,
        "a/Shared.md",
        "---\ntitle: Shared A\ntags: [wiki]\ncreated: 2026-11-20\n---\n\nA.\n",
    )
    write_note_file(
        vault,
        "b/Shared.md",
        "---\ntitle: Shared B\ntags: [wiki]\ncreated: 2026-11-20\n---\n\nB.\n",
    )

    raw_src = (vault / "Source.md").read_text(encoding="utf-8")
    extracted = extract_wikilinks(raw_src)
    targets = [m.target_raw for m in extracted]
    assert targets == ["Target", "guides/Deep", "DoesNotExist", "Shared"]
    assert "IgnoredInline" not in targets
    assert "AlsoIgnored" not in targets
    assert "BrokenInCode" not in targets

    app = create_app(vault_dir=vault, db_path=db_path)
    with TestClient(app) as client:
        health = client.get("/api/health").json()
        assert health["summary"]["resolved_links"] == 2
        assert health["summary"]["broken_links"] == 1
        assert health["summary"]["ambiguous_links"] == 1
        assert health["broken_links"][0]["target_raw"] == "DoesNotExist"
        assert health["broken_links"][0]["line_number"] == 15
        assert sorted(health["ambiguous_links"][0]["candidates"]) == ["a/Shared.md", "b/Shared.md"]

        # Backlinks panel on Target.md
        target_html = client.get("/note/Target.md").text
        assert "Backlinks (1)" in target_html
        assert "Source.md:7" in target_html

        # Code blocks in Source.md must keep literal [[Target]] untouched
        source_html = client.get("/note/Source.md").text
        assert "Custom Label" in source_html
        assert "/note/Target.md" in source_html


def test_atomic_rename_refactoring_preserves_aliases_anchors_and_code_blocks(tmp_path: Path):
    vault = tmp_path / "vault"
    db_path = tmp_path / "wiki.db"

    write_note_file(
        vault,
        "Target.md",
        "---\ntitle: Target\ntags: [core]\ncreated: 2026-11-20\n---\n\n## Intro\n\nTarget content.\n",
    )
    write_note_file(
        vault,
        "Notes.md",
        "---\ntitle: Notes\ntags: [core]\ncreated: 2026-11-20\n---\n\n"
        "See [[Target|Custom Label]] and [[Target#Intro]].\n\n"
        "```python\n"
        "sample = '[[Target]]'\n"
        "```\n",
    )

    app = create_app(vault_dir=vault, db_path=db_path)
    with TestClient(app) as client:
        res = client.post(
            "/api/rename",
            json={"old_path": "Target.md", "new_path": "guides/NewTarget.md"},
        )
        assert res.status_code == 200
        payload = res.json()
        assert payload["files_updated"] == 1
        assert payload["links_rewritten"] == 2

        assert not (vault / "Target.md").exists()
        assert (vault / "guides" / "NewTarget.md").is_file()

        disk_notes = (vault / "Notes.md").read_text(encoding="utf-8")
        assert "[[guides/NewTarget|Custom Label]]" in disk_notes
        assert "[[guides/NewTarget#Intro]]" in disk_notes
        assert "sample = '[[Target]]'" in disk_notes

        # Collision must return HTTP 409
        collision = client.post(
            "/api/rename",
            json={"old_path": "Notes.md", "new_path": "guides/NewTarget.md"},
        )
        assert collision.status_code == 409


def test_revision_history_diff_and_non_destructive_restore(tmp_path: Path):
    vault = tmp_path / "vault"
    db_path = tmp_path / "wiki.db"
    write_note_file(
        vault,
        "doc.md",
        "---\ntitle: Doc v1\ntags: [notes]\ncreated: 2026-11-20\n---\n\nFirst version alpha.\n",
    )

    app = create_app(vault_dir=vault, db_path=db_path)
    with TestClient(app) as client:
        # Initial revision recorded at startup
        hist1 = client.get("/api/history/doc.md").json()
        assert len(hist1["revisions"]) == 1
        rev1_id = hist1["revisions"][0]["id"]

        # Saving identical content does not create duplicate revision
        client.post(
            "/save",
            data={
                "rel_path": "doc.md",
                "content": "---\ntitle: Doc v1\ntags: [notes]\ncreated: 2026-11-20\n---\n\nFirst version alpha.\n",
            },
            follow_redirects=False,
        )
        assert len(client.get("/api/history/doc.md").json()["revisions"]) == 1

        # Saving modified content records a second revision
        client.post(
            "/save",
            data={
                "rel_path": "doc.md",
                "content": "---\ntitle: Doc v2\ntags: [notes]\ncreated: 2026-11-20\n---\n\nSecond version beta.\n",
            },
            follow_redirects=False,
        )
        hist2 = client.get("/api/history/doc.md").json()
        assert len(hist2["revisions"]) == 2

        diff_page = client.get(f"/history/doc.md?rev_id={rev1_id}")
        assert diff_page.status_code == 200
        assert "-First version alpha." in diff_page.text
        assert "+Second version beta." in diff_page.text

        # Restore Rev 1 -> updates disk, records Rev 3 (never erases history), updates FTS5
        restore_res = client.post(f"/history/doc.md/restore/{rev1_id}", follow_redirects=False)
        assert restore_res.status_code == 303
        assert "First version alpha." in (vault / "doc.md").read_text(encoding="utf-8")

        hist3 = client.get("/api/history/doc.md").json()
        assert len(hist3["revisions"]) == 3
        assert "Doc v1" in client.get("/search", params={"q": "alpha"}).text
        assert "0 matching note(s)" in client.get("/search", params={"q": "beta"}).text


def test_deterministic_heading_anchors_and_sticky_toc():
    body = "# Overview\n\nText.\n\n## Overview\n\nMore.\n\n## Overview\n\nThird."
    rendered, toc = render_markdown_with_toc(body)
    assert [item.slug for item in toc] == ["overview", "overview-2", "overview-3"]
    assert '<h1 id="overview">Overview</h1>' in rendered
    assert '<h2 id="overview-2">Overview</h2>' in rendered
    assert '<h2 id="overview-3">Overview</h2>' in rendered


def test_flashcards_extraction_and_sm2_review(tmp_path: Path):
    vault = tmp_path / "vault"
    db_path = tmp_path / "wiki.db"

    write_note_file(
        vault,
        "study.md",
        "---\ntitle: Study\ntags: [study]\ncreated: 2026-11-20\n---\n\n"
        ":::flashcard\nQ: What is WAL?\nA: Write-Ahead Logging.\n:::\n\n"
        "```markdown\n:::flashcard\nQ: Ignored?\nA: Yes.\n:::\n```\n",
    )

    reps, interval, ef, _due = apply_sm2(0, 0, 2.5, 4, today=dt.date(2026, 12, 1))
    assert (reps, interval) == (1, 1)
    reps, interval, ef, _due = apply_sm2(reps, interval, ef, 4, today=dt.date(2026, 12, 2))
    assert (reps, interval) == (2, 6)
    reps, interval, ef, _due = apply_sm2(reps, interval, ef, 1, today=dt.date(2026, 12, 8))
    assert (reps, interval) == (0, 1)

    app = create_app(vault_dir=vault, db_path=db_path)
    with TestClient(app) as client:
        due = client.get("/api/flashcards/due").json()
        assert due["due_count"] == 1
        card_id = due["cards"][0]["id"]
        assert due["cards"][0]["question"] == "What is WAL?"

        rev_res = client.post(f"/flashcards/{card_id}/review", data={"quality": "5"}, follow_redirects=False)
        assert rev_res.status_code == 303

        due_after = client.get("/api/flashcards/due").json()
        assert due_after["due_count"] == 0


def test_structured_search_operators_and_bm25(tmp_path: Path):
    vault = tmp_path / "vault"
    db_path = tmp_path / "wiki.db"

    write_note_file(
        vault,
        "databases/sqlite-index.md",
        "---\ntitle: SQLite Index Internals\ntags: [sql, sqlite]\ncreated: 2026-11-20\n---\n\n"
        "B-tree index lookups and query planning.\n",
    )
    write_note_file(
        vault,
        "systems/http-index.md",
        "---\ntitle: HTTP Cache Index\ntags: [http]\ncreated: 2026-11-20\n---\n\n"
        "Cache validation headers.\n",
    )

    with db_session(db_path) as conn:
        init_db(conn)
        sync_vault(conn, vault)
        hits = search_notes(conn, query="tag:sql folder:databases title:index planning")
        assert len(hits) == 1
        assert hits[0]["rel_path"] == "databases/sqlite-index.md"
        assert "<mark>" in hits[0]["snippet"]


def test_static_html_zip_export_and_templates(tmp_path: Path):
    vault = tmp_path / "vault"
    db_path = tmp_path / "wiki.db"

    (vault / "_templates").mkdir(parents=True)
    (vault / "_templates" / "system-design.md").write_text(
        "---\ntitle: \"{{title}}\"\ntags:\n  - systems\ncreated: {{date}}\n---\n\n# {{title}}\n",
        encoding="utf-8",
    )
    write_note_file(
        vault,
        "databases/db.md",
        "---\ntitle: DB Note\ntags: [sql, exportme]\ncreated: 2026-11-20\n---\n\nLink to [[systems/sys|Sys]].\n",
    )
    write_note_file(
        vault,
        "systems/sys.md",
        "---\ntitle: Sys Note\ntags: [systems, exportme]\ncreated: 2026-11-20\n---\n\nSystem details.\n",
    )

    app = create_app(vault_dir=vault, db_path=db_path)
    with TestClient(app) as client:
        new_from_tpl = client.get("/new", params={"template": "system-design"})
        assert new_from_tpl.status_code == 200
        assert "New Engineering Note" in new_from_tpl.text

        zip_res = client.get("/export/download", params={"tag": "exportme"})
        assert zip_res.status_code == 200
        with zipfile.ZipFile(io.BytesIO(zip_res.content)) as zf:
            names = set(zf.namelist())
            assert {"index.html", "databases/db.html", "systems/sys.html"}.issubset(names)
            db_html = zf.read("databases/db.html").decode("utf-8")
            assert "../systems/sys.html" in db_html

    out_dir = tmp_path / "dist"
    with db_session(db_path) as conn:
        export_to_directory(conn, vault, out_dir)
    assert (out_dir / "index.html").is_file()
    assert (out_dir / "databases" / "db.html").is_file()


def test_headless_cli_commands(tmp_path: Path):
    vault = tmp_path / "vault"
    db_path = tmp_path / "wiki.db"

    write_note_file(
        vault,
        "Target.md",
        "---\ntitle: Target\ntags: [cli]\ncreated: 2026-11-20\n---\n\nTarget.\n",
    )
    write_note_file(
        vault,
        "Hub.md",
        "---\ntitle: Hub\ntags: [cli]\ncreated: 2026-11-20\n---\n\nSee [[Target|MyTarget]].\n",
    )

    assert wiki_cli.main(["--vault", str(vault), "--db", str(db_path), "reindex"]) == 0
    assert wiki_cli.main(["--vault", str(vault), "--db", str(db_path), "check-links"]) == 0

    assert (
        wiki_cli.main(
            ["--vault", str(vault), "--db", str(db_path), "rename", "Target.md", "guides/NewTarget.md"]
        )
        == 0
    )
    assert "[[guides/NewTarget|MyTarget]]" in (vault / "Hub.md").read_text(encoding="utf-8")

    # Add broken link -> check-links must return non-zero exit code 1
    write_note_file(
        vault,
        "Hub.md",
        "---\ntitle: Hub\ntags: [cli]\ncreated: 2026-11-20\n---\n\nSee [[MissingNote]].\n",
    )
    assert wiki_cli.main(["--vault", str(vault), "--db", str(db_path), "check-links"]) == 1

    zip_out = tmp_path / "out.zip"
    assert (
        wiki_cli.main(
            ["--vault", str(vault), "--db", str(db_path), "export-html", str(zip_out), "--zip"]
        )
        == 0
    )
    assert zip_out.is_file()
