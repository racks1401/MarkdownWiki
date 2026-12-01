---
title: HTTP Caching & Conditional Requests
tags:
  - systems
  - http
  - performance
  - architecture
created: 2026-11-14
updated: 2026-11-28
---

# HTTP Caching & Conditional Requests

Proper HTTP caching reduces origin load and latency by reusing responses safely across browsers and CDNs.

## Cache-Control Directives

- `Cache-Control: public, max-age=3600` permits shared caches to serve the response for one hour.
- `Cache-Control: no-cache` stores the response but requires origin revalidation before reuse.
- `Cache-Control: no-store` forbids persisting sensitive payloads anywhere.

## Conditional Validation with ETag

An `ETag` identifies a specific byte representation of a resource. On expiration, the client sends `If-None-Match`:

```http
GET /static/css/wiki.css HTTP/1.1
If-None-Match: "v1-9f86d08"
```

If unchanged, the server replies `304 Not Modified` with an empty body, saving bandwidth.

| Header | Role | Scope |
| --- | --- | --- |
| `ETag` | Content validator | Origin -> Client |
| `If-None-Match` | Conditional check | Client -> Origin |
| `Vary` | Cache key dimensions | Shared proxies |

See also [[databases/testing-data-layers|Testing Data Layers]] and [[linux-processes-io|Linux Processes & I/O]].
