---
title: Testing Data Layers & Vault Isolation
tags:
  - testing
  - databases
  - python
  - architecture
created: 2026-11-12
updated: 2026-11-28
---

# Testing Data Layers & Vault Isolation

Reliable integration tests exercise real filesystem and SQLite behavior without touching developer state.

## Isolated Temporary Fixtures

Using `pytest`'s built-in `tmp_path` fixture guarantees every test runs against a clean vault directory and disposable SQLite database.

```python
from fastapi.testclient import TestClient
from app.main import create_app


def make_client(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    db = tmp_path / "index.db"
    app = create_app(vault_dir=vault, db_path=db)
    return TestClient(app)
```

## Rebuildability & Parity Checks

A local-first index must always be reproducible from disk alone:

1. Write, edit, and delete `.md` notes via both HTTP routes and direct disk operations.
2. Delete the `.db` file completely.
3. Re-run `sync_vault()` and assert identical row counts, tags, and FTS5 search results.

## Security Assertions

| Attack Vector | Expected Behavior |
| --- | --- |
| `../../etc/passwd` in path | Reject with HTTP 400 before touching disk |
| Raw `<script>alert(1)</script>` | Stripped by `nh3` HTML sanitizer |
| Interrupted write | Prevented by same-directory temp file + `os.replace` |

Related: [[sqlite-internals|SQLite Internals]] and [[systems/http-caching|HTTP Caching]].

:::flashcard
Q: Why should atomic writes create the temporary file in the same directory as the destination?
A: Keeping the temporary file on the same filesystem ensures `os.replace` performs an atomic rename rather than a cross-device copy.
:::
