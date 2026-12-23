---
title: "Sample API Work Log"
type: work-log
tags: [api, backend, docker, memory]
updated: 2026-12-20
---

# Sample API

> Index: [[work-logs/00_INDEX|Work Log Index]] · Archive: [[work-logs/archive/sample-api_prev|Previous Entries]]

## Active State

- **Runtime**: `python:3.12-slim` container with `--memory=2g` limit and 2 Gunicorn workers
- **Cache**: Redis 7 LRU eviction (`maxmemory 256mb`) with 300s default TTL
- **Health**: `/healthz` returns `200 OK` (p95 latency `42ms`)

---

<!-- LOG_TOP -->

### 2026-12-20 14:30 - Add container memory limit and tune worker count
- **[Agent]**: demo-agent / **[Host]**: dev-box
- **Change**: Capped container RAM at `2g` and reduced Gunicorn workers from 4 to 2.
- **Gotcha**: Each worker preloads ~480MB of lookup tables; 4 workers triggered kernel OOM killer under burst load (see [[knowledge/oom-memory-troubleshooting]]).
- **Verify**: Load test at 200 req/s stayed under 1.3GB RSS with zero restarts.

### 2026-12-18 09:15 - Enable Redis LRU cache for read endpoints
- **[Agent]**: demo-agent / **[Host]**: dev-box
- **Change**: Added Redis read-through cache for `/v1/items` with a 300s TTL.
- **Gotcha**: Always serialize normalized UTF-8 keys so bilingual queries do not fragment cache hit rates.
- **Verify**: Cache hit ratio reached 84% in staging; p95 latency dropped from 180ms to 42ms.

---
> **Parent**: [[work-logs/00_INDEX]] | [[work-logs/archive/sample-api_prev]]
