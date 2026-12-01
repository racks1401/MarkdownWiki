"""HTTP route tests for viewing, editing, searching, previewing, and traversal security."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app


def _make_client(tmp_path: Path) -> tuple[TestClient, Path, Path]:
    vault = tmp_path / "vault"
    vault.mkdir(parents=True, exist_ok=True)
    (vault / "databases").mkdir(exist_ok=True)
    (vault / "databases" / "intro.md").write_text(
        "---\ntitle: Intro to Databases\ntags: [sql, storage]\n---\n\nB-trees power disk indexes.\n",
        encoding="utf-8",
    )
    db_path = tmp_path / "test_wiki.db"
    app = create_app(vault_dir=vault, db_path=db_path)
    return TestClient(app), vault, db_path


def test_home_view_tag_and_search_routes(tmp_path: Path):
    client, _vault, _db = _make_client(tmp_path)
    with client:
        res_home = client.get("/")
        assert res_home.status_code == 200
        assert "Intro to Databases" in res_home.text

        res_view = client.get("/note/databases/intro.md")
        assert res_view.status_code == 200
        assert "B-trees power disk indexes." in res_view.text

        res_tag = client.get("/tag/sql")
        assert res_tag.status_code == 200
        assert "Intro to Databases" in res_tag.text

        res_search = client.get("/search", params={"q": "indexes"})
        assert res_search.status_code == 200
        assert "Intro to Databases" in res_search.text
        assert "<mark>" in res_search.text


def test_create_edit_delete_via_http_updates_disk_and_fts(tmp_path: Path):
    client, vault, _db = _make_client(tmp_path)
    with client:
        # Create new note via POST /save
        create_res = client.post(
            "/save",
            data={
                "rel_path": "systems/caching.md",
                "content": "---\ntitle: HTTP Caching\ntags: [http, systems]\n---\n\nETag validates cache freshness.\n",
            },
            follow_redirects=False,
        )
        assert create_res.status_code == 303
        assert create_res.headers["location"] == "/note/systems/caching.md"
        assert (vault / "systems" / "caching.md").is_file()

        # Verify immediately searchable via FTS5
        search_res = client.get("/search", params={"q": "freshness"})
        assert search_res.status_code == 200
        assert "HTTP Caching" in search_res.text

        # Edit existing note
        edit_page = client.get("/edit/systems/caching.md")
        assert edit_page.status_code == 200
        assert "ETag validates cache freshness." in edit_page.text

        update_res = client.post(
            "/save",
            data={
                "rel_path": "systems/caching.md",
                "content": "---\ntitle: HTTP Caching v2\ntags: [http]\n---\n\nCache-Control max-age governs TTL.\n",
            },
            follow_redirects=False,
        )
        assert update_res.status_code == 303
        stale_res = client.get("/search", params={"q": "freshness"})
        assert "0 matching note(s)" in stale_res.text
        assert "HTTP Caching v2" in client.get("/search", params={"q": "governs"}).text

        # Delete note
        del_res = client.post("/delete/systems/caching.md", follow_redirects=False)
        assert del_res.status_code == 303
        assert not (vault / "systems" / "caching.md").exists()
        after_del = client.get("/search", params={"q": "governs"})
        assert "0 matching note(s)" in after_del.text


def test_api_preview_and_xss_sanitization(tmp_path: Path):
    client, _vault, _db = _make_client(tmp_path)
    with client:
        res = client.post(
            "/api/preview",
            json={
                "content": "---\ntitle: Preview Test\ntags: [demo]\n---\n\nHello **world**!\n\n<script>alert('bad')</script>\n",
                "rel_path": "demo.md",
            },
        )
        assert res.status_code == 200
        payload = res.json()
        assert payload["title"] == "Preview Test"
        assert payload["tags"] == ["demo"]
        assert "<strong>world</strong>" in payload["html"]
        assert "<script>" not in payload["html"]


def test_http_400_on_path_traversal_and_non_md(tmp_path: Path):
    client, _vault, _db = _make_client(tmp_path)
    with client:
        assert client.post(
            "/save",
            data={"rel_path": "../../evil.md", "content": "nope"},
        ).status_code == 400

        assert client.post(
            "/save",
            data={"rel_path": "notes/not_markdown.txt", "content": "nope"},
        ).status_code == 400

        assert client.get("/new", params={"path": "../outside.md"}).status_code == 400
        assert client.get("/note/%2e%2e/secret.md").status_code == 400
