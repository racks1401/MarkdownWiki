# Engineering Wiki

A fast, local-first personal engineering wiki and study knowledge base backed by plain UTF-8 Markdown files on disk and indexed in SQLite FTS5.

## Features (Version 1)

- **Disk-backed Markdown Vault**: Notes are stored as standard `.md` files with optional YAML frontmatter (`title`, `tags`, `created`, `updated`).
- **Rebuildable SQLite FTS5 Index**: On startup or manual reindex, notes are hashed (SHA-256) and incrementally synced to SQLite (`notes`, `notes_fts`, `tags`, `note_tags`). Delete `wiki_index.db` anytime and restart to rebuild deterministically.
- **Path-Safe & XSS-Safe**: Strict `Path.resolve().is_relative_to(vault_root)` validation blocks path traversal, atomic writes prevent partial files, and `nh3` sanitizes all rendered HTML.
- **Split-Pane Live Editor**: Edit notes alongside a server-rendered preview (`POST /api/preview` with 250ms debounce).

## Quickstart

```bash
python -m venv .venv
source .venv/bin/activate  # or .venv\Scripts\activate on Windows
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000` in your browser.

### Environment Variables

- `WIKI_VAULT_DIR` (default: `./sample_vault`)
- `WIKI_DB_PATH` (default: `./wiki_index.db`)

## Running Tests

```bash
pytest -v
```
