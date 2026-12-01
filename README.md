# Engineering Wiki

A fast, local-first personal engineering wiki and study knowledge base backed by plain UTF-8 Markdown files on disk and indexed in SQLite FTS5.

## Features

### Version 1 — Core Knowledge Vault
- **Disk-Backed Markdown Vault**: Notes are stored as standard `.md` files with optional YAML frontmatter (`title`, `tags`, `created`, `updated`).
- **Rebuildable SQLite FTS5 Index**: On startup or manual reindex, notes are hashed (SHA-256) and incrementally synced to SQLite (`notes`, `notes_fts`, `tags`, `note_tags`). Delete `wiki_index.db` anytime and restart to rebuild deterministically.
- **Path-Safe & XSS-Safe**: Strict `Path.resolve().is_relative_to(vault_root)` validation blocks path traversal, atomic writes prevent partial files, and `nh3` sanitizes all rendered HTML.
- **Split-Pane Live Editor**: Edit notes alongside a server-rendered preview (`POST /api/preview` with 250ms debounce).

### Version 2 — Knowledge Graph, Refactoring, Revisions, Study & CLI
1. **`[[Wikilink]]` Parser & Backlinks Panel**: Code-aware extraction/rendering for `[[Note]]`, `[[folder/note|Display Alias]]`, and `[[note#Heading]]` outside fenced and inline code blocks, with incoming Backlinks on every note.
2. **Safe Note Rename & Link Refactoring**: Move or rename notes via UI, `POST /api/rename`, or CLI while rewriting all incoming prose wikilinks (preserving aliases, anchors, and code blocks).
3. **Vault Health Audit (`/health` & `/api/health`)**: Reports broken links (with exact `path:line`), ambiguous basenames, orphan notes, and frontmatter schema checks.
4. **Local Revision History & Diff/Restore (`/history/...`)**: Deduplicated pre-edit snapshots in `note_revisions`, unified diff viewer, and non-destructive one-click restore.
5. **Self-Contained Static HTML & ZIP Exporter (`/export` & `/export/download`)**: Export the full vault or a tag-filtered subset with rewritten relative links, embedded CSS, and a generated `index.html`.
6. **Spaced-Repetition Flashcards (`/flashcards`)**: Extract fenced `:::flashcard` Q&A blocks and schedule daily reviews using SM-2 (`ease_factor`, `interval_days`, `due_date`).
7. **Structured Search Operators & BM25 Ranking**: Supports `tag:...`, `folder:...`, `title:...`, and full-text terms ranked by FTS5 `bm25()` with highlighted snippets.
8. **Deterministic Heading Anchors & Sticky TOC**: Unique heading slugs (`-2`, `-3` on duplicates) and sticky Table of Contents panel.
9. **Note Templates & Frontmatter Schema Check**: Reusable templates loaded from `_templates/` (`system-design`, `postmortem`, `study-note`).
10. **Headless CLI Utility (`wiki_cli.py`)**: Scriptable `reindex`, `check-links`, `rename`, and `export-html` commands.

## Quickstart

```bash
python -m venv .venv
source .venv/bin/activate  # or .venv\Scripts\activate on Windows
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000` in your browser.

### Headless CLI Examples

```bash
python wiki_cli.py reindex
python wiki_cli.py check-links
python wiki_cli.py rename Target.md guides/NewTarget.md
python wiki_cli.py export-html ./dist --zip
```

### Environment Variables

- `WIKI_VAULT_DIR` (default: `./sample_vault`)
- `WIKI_DB_PATH` (default: `./wiki_index.db`)

## Running Tests

```bash
pytest -v
```
