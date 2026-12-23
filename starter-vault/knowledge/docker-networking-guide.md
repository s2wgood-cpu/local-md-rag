---
title: "Docker Networking Guide"
type: knowledge
status: active
updated: 2026-12-23
aliases: [docker network, bridge networking, container dns, healthcheck]
tags: [docker, networking, dns, containers, ops]
summary: "Choosing between bridge and host networking, configuring container DNS, and writing reliable Compose healthchecks."
---

# Docker Networking Guide

Related: [[moc/00_MOC_Runbooks|Runbooks MOC]] · [[work-logs/projects/edge-deployments|Edge Deployments]] · [[work-logs/projects/sample-api|Sample API]] · [[knowledge/oom-memory-troubleshooting|OOM Memory Troubleshooting]]

## Bridge vs Host Networking

| Mode | Isolation | Service DNS | Typical Use |
| --- | --- | --- | --- |
| User-defined `bridge` | High | Automatic (`service-name`) | Multi-container web apps, APIs, Redis |
| `host` | Low | Shared host namespace | Low-latency proxies or local tooling |
| `none` | Maximum | Disabled | Offline batch workers and sandbox jobs |

Prefer a user-defined bridge over the legacy default `bridge` network because Docker's embedded DNS resolver only activates on user-defined networks.

## Container DNS Debugging

When one service cannot reach another by name, verify membership on the same network before checking firewall rules:

```bash
docker network inspect app-net --format '{{range .Containers}}{{.Name}} {{end}}'
docker compose exec api getent hosts redis
```

Avoid publishing internal databases (Redis, Postgres) to `0.0.0.0` on the host; keep them reachable strictly inside the compose network.

## Healthchecks & Startup Ordering

Combine explicit `healthcheck` definitions with `condition: service_healthy` so reverse proxies wait until upstreams are truly ready:

```yaml
healthcheck:
  test: ["CMD", "python3", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')"]
  interval: 10s
  timeout: 3s
  retries: 3
```
