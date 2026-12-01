---
title: Git Internals & Object DAG
tags:
  - algorithms
  - git
  - systems
created: 2026-11-18
updated: 2026-11-28
---

# Git Internals & Object DAG

Git is a content-addressable filesystem built on immutable SHA-1/SHA-256 objects linked into a directed acyclic graph (DAG).

## Core Object Types

1. **Blob**: Raw compressed file contents (no filename metadata).
2. **Tree**: Directory listing mapping names and permissions to blob or sub-tree hashes.
3. **Commit**: Snapshot pointing to a root tree, zero or more parent commits, author, and message.

```bash
git cat-file -t HEAD
git cat-file -p HEAD
```

## Exporting Clean Snapshots

When packaging a repository without `.git/` metadata or ignored artifacts, `git archive` reads directly from the committed tree object:

```bash
git archive --format=zip --prefix=eng-wiki/ -o ../eng-wiki.zip HEAD
```

| Command | Reads From | Includes Untracked Files? |
| --- | --- | --- |
| `git archive HEAD` | Committed tree object | No |
| `zip -r` | Working directory | Yes, unless excluded |

Commit history forms a DAG traversable with [[graph-traversals#Kahn's Topological Sort|Topological Sort]].
