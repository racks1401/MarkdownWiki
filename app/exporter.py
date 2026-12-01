"""Self-contained static HTML and ZIP exporter for full or tag-filtered vaults."""

from __future__ import annotations

import html
import io
import posixpath
import sqlite3
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

from app.parser import TocItem, parse_note, render_markdown_with_toc
from app.repository import list_notes, read_note_file
from app.wikilinks import slugify_heading

EMBEDDED_EXPORT_CSS = """
:root {
  --bg: #f8fafc; --surface: #ffffff; --border: #e2e8f0;
  --text: #0f172a; --muted: #475569; --accent: #2563eb; --code-bg: #0f172a;
}
* { box-sizing: border-box; }
body {
  margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  background: var(--bg); color: var(--text); line-height: 1.65;
}
.container { max-width: 980px; margin: 2rem auto; padding: 0 1.25rem; }
.nav { display: flex; justify-content: space-between; align-items: center; margin-bottom: 1.5rem; }
.card { background: var(--surface); border: 1px solid var(--border); border-radius: 8px; padding: 1.75rem; }
.meta { color: var(--muted); font-size: 0.88rem; margin-bottom: 1rem; display: flex; gap: 0.8rem; flex-wrap: wrap; }
.tag { background: #eff6ff; color: var(--accent); padding: 0.1rem 0.55rem; border-radius: 999px; font-size: 0.8rem; }
.toc { background: #f1f5f9; border: 1px solid var(--border); border-radius: 6px; padding: 0.85rem 1.1rem; margin-bottom: 1.25rem; }
.toc ul { margin: 0.4rem 0 0; padding-left: 1.1rem; }
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
pre { background: var(--code-bg); color: #e2e8f0; padding: 1rem; border-radius: 6px; overflow-x: auto; }
code { font-family: Consolas, monospace; font-size: 0.9em; background: #f1f5f9; padding: 0.12rem 0.3rem; border-radius: 4px; }
pre code { background: transparent; padding: 0; }
table { width: 100%; border-collapse: collapse; margin: 1rem 0; }
th, td { border: 1px solid var(--border); padding: 0.5rem 0.7rem; text-align: left; }
th { background: #f1f5f9; }
blockquote { margin: 1rem 0; padding: 0.4rem 1rem; border-left: 4px solid var(--accent); background: #f1f5f9; }
.wikilink-unexported, .wikilink-broken { color: #b45309; border-bottom: 1px dashed #b45309; }
"""


def _html_rel_path(md_rel_path: str) -> str:
    """Convert a .md relative path into its corresponding .html relative path."""
    if md_rel_path.lower().endswith(".md"):
        return md_rel_path[:-3] + ".html"
    return md_rel_path + ".html"


def _relative_href(source_html: str, target_html: str) -> str:
    """Compute relative POSIX link from source_html to target_html."""
    source_dir = posixpath.dirname(source_html) or "."
    rel = posixpath.relpath(target_html, start=source_dir)
    return quote(rel, safe="/")


def _render_toc_html(toc: list[TocItem]) -> str:
    if not toc:
        return ""
    items = "\n".join(
        f'<li style="margin-left:{max(0, (item.level - 1) * 12)}px">'
        f'<a href="#{html.escape(item.slug, quote=True)}">{html.escape(item.text)}</a></li>'
        for item in toc
    )
    return f'<nav class="toc"><strong>Contents</strong><ul>{items}</ul></nav>'


def _build_note_html_document(
    note: dict[str, Any],
    rendered_body: str,
    toc: list[TocItem],
    index_href: str,
) -> str:
    title = html.escape(note["title"])
    rel_path = html.escape(note["rel_path"])
    tags_html = "".join(f'<span class="tag">#{html.escape(t)}</span>' for t in note.get("tags", []))
    toc_html = _render_toc_html(toc)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{title} — Engineering Wiki Export</title>
  <style>{EMBEDDED_EXPORT_CSS}</style>
</head>
<body>
  <div class="container">
    <div class="nav">
      <a href="{html.escape(index_href, quote=True)}">&larr; Back to Index</a>
      <span>{rel_path}</span>
    </div>
    <article class="card">
      <h1>{title}</h1>
      <div class="meta">
        <span>{note["word_count"]} words</span>
        {f'<span>Created: {html.escape(note["created_at"])}</span>' if note.get("created_at") else ''}
        {f'<span>Updated: {html.escape(note["updated_at"])}</span>' if note.get("updated_at") else ''}
        {tags_html}
      </div>
      {toc_html}
      <div class="markdown-body">{rendered_body}</div>
    </article>
  </div>
</body>
</html>
"""


def _build_index_html(notes: list[dict[str, Any]], tag: str | None) -> str:
    subtitle = f"Filtered by tag #{html.escape(tag)}" if tag else "Complete vault export"
    rows = []
    for note in sorted(notes, key=lambda n: n["rel_path"]):
        href = quote(_html_rel_path(note["rel_path"]), safe="/")
        tags_html = " ".join(f'<span class="tag">#{html.escape(t)}</span>' for t in note.get("tags", []))
        rows.append(
            f'<li><a href="{href}"><strong>{html.escape(note["title"])}</strong></a> '
            f'<small>({html.escape(note["rel_path"])} • {note["word_count"]} words)</small> '
            f"{tags_html}</li>"
        )
    list_html = "\n".join(rows) if rows else "<li>No notes matched the export criteria.</li>"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Engineering Wiki — Static Export</title>
  <style>{EMBEDDED_EXPORT_CSS}</style>
</head>
<body>
  <div class="container">
    <article class="card">
      <h1>Engineering Wiki Export</h1>
      <p class="meta"><span>{subtitle}</span><span>{len(notes)} note(s)</span></p>
      <ul>{list_html}</ul>
    </article>
  </div>
</body>
</html>
"""


def generate_static_site_files(
    conn: sqlite3.Connection,
    vault_dir: Path,
    tag: str | None = None,
) -> dict[str, str]:
    """Generate mapping of relative output file paths -> HTML contents."""
    notes = list_notes(conn, tag=tag, limit=10000)
    exported_paths = [n["rel_path"] for n in notes]
    exported_set = set(exported_paths)

    all_paths = [
        row["rel_path"]
        for row in conn.execute("SELECT rel_path FROM notes ORDER BY rel_path ASC").fetchall()
    ]

    output_files: dict[str, str] = {"index.html": _build_index_html(notes, tag)}

    for note in notes:
        src_md = note["rel_path"]
        src_html = _html_rel_path(src_md)
        _, _, raw_content = read_note_file(vault_dir, src_md)
        parsed = parse_note(raw_content, rel_path=src_md)

        def _export_url_builder(target_md: str, heading: str | None, _src=src_html) -> str:
            if target_md not in exported_set:
                return ""
            target_html = _html_rel_path(target_md)
            href = _relative_href(_src, target_html)
            if heading:
                href += "#" + slugify_heading(heading)
            return href

        rendered_body, toc = render_markdown_with_toc(
            parsed.body,
            all_rel_paths=all_paths,
            source_rel_path=src_md,
            url_builder=_export_url_builder,
        )
        index_href = _relative_href(src_html, "index.html")
        output_files[src_html] = _build_note_html_document(note, rendered_body, toc, index_href)

    return output_files


def export_to_directory(
    conn: sqlite3.Connection,
    vault_dir: Path,
    output_dir: Path,
    tag: str | None = None,
) -> tuple[Path, int]:
    """Write self-contained static HTML files into output_dir and return (path, note_count)."""
    files = generate_static_site_files(conn, vault_dir, tag=tag)
    output_dir.mkdir(parents=True, exist_ok=True)
    for rel_out, content in files.items():
        dest = (output_dir / rel_out).resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")
    return output_dir, max(0, len(files) - 1)


def export_to_zip_bytes(
    conn: sqlite3.Connection,
    vault_dir: Path,
    tag: str | None = None,
) -> tuple[bytes, int]:
    """Build an in-memory ZIP archive of the static HTML export."""
    files = generate_static_site_files(conn, vault_dir, tag=tag)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel_out, content in sorted(files.items()):
            zf.writestr(rel_out, content.encode("utf-8"))
    return buf.getvalue(), max(0, len(files) - 1)
