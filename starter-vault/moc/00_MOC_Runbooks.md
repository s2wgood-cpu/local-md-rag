---
title: "Runbooks MOC"
type: moc
status: active
updated: 2026-12-23
tags: [moc, runbook, ops, reliability]
---

# Runbooks MOC

Operational runbooks for triaging production incidents, container restarts, TLS expiration, and release regressions.

> Parent: [[work-logs/00_INDEX|Work Log Index]]

## Incident & Operations Guides

- [[knowledge/oom-memory-troubleshooting|OOM Memory Troubleshooting]] — Exit code `137`, cgroup memory inspection, and worker sizing.
- [[knowledge/docker-networking-guide|Docker Networking Guide]] — Resolving container DNS timeouts, port conflicts, and failed healthchecks.
- [[knowledge/ci-release-checklist|CI Release Checklist]] — Pre-release verification gates for deterministic, zero-dependency builds.

## Monitored Services

- [[work-logs/projects/sample-api|Sample API]] — Memory-capped REST API service with Redis read-through caching.
- [[work-logs/projects/edge-deployments|Edge Deployments]] — Reverse proxy routing, blue/green container swaps, and certificate renewal.

## Escalation Notes

1. Confirm container health and exit codes before restarting a crashing service.
2. Capture peak RSS and recent query latency metrics in the corresponding project worklog.
3. Rotate resolved incident details out to `work-logs/archive/` once the active log exceeds eight entries.
