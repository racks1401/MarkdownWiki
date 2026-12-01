---
title: SQLite Internals, WAL & FTS5
tags:
  - databases
  - sqlite
  - search
  - performance
created: 2026-11-10
updated: 2026-11-28
---

# SQLite Internals, WAL & FTS5

SQLite stores an entire relational database inside a single cross-platform file, making it ideal for local-first applications and embedded indexes.

## B-Tree Storage & Write-Ahead Logging

SQLite tables use B+trees where interior pages store keys and leaf pages store row payloads. Enabling `PRAGMA journal_mode=WAL` changes how writes commit:

- Appends modified pages to a `-wal` file instead of overwriting the main database immediately.
- Allows concurrent readers to observe a consistent snapshot while a single writer commits.
- Checkpoints periodically merge WAL pages back into the main `.db` file.

```sql
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
```

## Full-Text Search with FTS5

FTS5 builds an inverted index mapping normalized tokens to document IDs and byte offsets.

| Feature | Setting | Purpose |
| --- | --- | --- |
| Tokenizer | `porter unicode61` | Case-insensitive Unicode folding + English stemming |
| Ranking | `bm25()` | Term frequency / inverse document frequency scoring |
| Excerpts | `snippet()` | Contextual match windows around hits |

```python
import sqlite3

conn = sqlite3.connect(":memory:")
conn.execute(
    "CREATE VIRTUAL TABLE notes_fts USING fts5(rel_path UNINDEXED, title, body, tokenize='porter unicode61')"
)
conn.execute(
    "INSERT INTO notes_fts VALUES (?, ?, ?)",
    ("databases/sqlite-internals.md", "SQLite Internals", "WAL mode enables concurrent reads."),
)
rows = conn.execute("SELECT title, bm25(notes_fts) FROM notes_fts WHERE notes_fts MATCH 'concurrent'").fetchall()
```

## Related Notes & Review

- See [[databases/testing-data-layers|Testing Data Layers]] for verifying full SQLite rebuildability from disk.
- See [[systems/linux-processes-io#File Descriptors & Atomic Replacement|Atomic File Replacement]] for crash-safe persistence.

:::flashcard
Q: Why does SQLite WAL mode improve read concurrency?
A: Writers append modified pages to the `-wal` file instead of overwriting the main database immediately, allowing readers to query a consistent snapshot concurrently.
:::
