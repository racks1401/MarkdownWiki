---
title: Linux Processes, File Descriptors & Signals
tags:
  - systems
  - linux
  - concurrency
created: 2026-11-15
updated: 2026-11-28
---

# Linux Processes, File Descriptors & Signals

Understanding the process boundary, descriptor table, and signal delivery is essential for debugging production servers.

## File Descriptors & Atomic Replacement

Every open file, socket, or pipe maps to an integer file descriptor in the process descriptor table. Open descriptors point to kernel file descriptions, not filenames.

Because directory entries and inodes are decoupled, replacing a file atomically works cleanly:

```python
import os
import tempfile
from pathlib import Path


def atomic_write(target: Path, text: str) -> None:
    with tempfile.NamedTemporaryFile("w", dir=target.parent, delete=False, encoding="utf-8") as tmp:
        tmp.write(text)
        tmp.flush()
        os.fsync(tmp.fileno())
        tmp_name = tmp.name
    os.replace(tmp_name, target)
```

## Common POSIX Signals

| Signal | Default Action | Typical Use |
| --- | --- | --- |
| `SIGTERM` | Terminate | Graceful shutdown request from systemd/Docker |
| `SIGINT` | Terminate | Interactive Ctrl+C interrupt |
| `SIGHUP` | Terminate | Reload configuration in daemons |
| `SIGKILL` | Immediate kill | Uncatchable termination by kernel |

Cross-references: [[databases/sqlite-internals|SQLite WAL]] and [[algorithms/git-internals|Git Object DAG]].
