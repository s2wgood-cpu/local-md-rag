---
title: "Edge Deployments Work Log"
type: work-log
status: active
updated: 2026-12-23
tags: [docker, deploy, tls, proxy, ops]
---

# Edge Deployments

> Index: [[work-logs/00_INDEX|Work Log Index]] · Runbooks: [[moc/00_MOC_Runbooks|Runbooks MOC]]

## Active State

- **Stack**: Docker Compose v2 with a reverse proxy terminating TLS in front of stateless app containers
- **TLS**: Automated certificate renewal dry-run scheduled weekly with 30-day expiry warning
- **Upstream**: Routes `/api/` traffic to [[work-logs/projects/sample-api|Sample API]] over internal container DNS
- **Release Gate**: All image promotions follow [[knowledge/ci-release-checklist|CI Release Checklist]]

---

<!-- LOG_TOP -->

### 2026-12-23 07:30 - Verify automated TLS renewal timer and reload hook
- **[Agent]**: demo-agent / **[Host]**: dev-box
- **Change**: Added a graceful proxy config reload hook after certificate renewal so active HTTP/2 connections do not drop.
- **Gotcha**: Always run a dry-run renewal check in staging to catch broken ACME challenge routes before the 30-day window.
- **Verify**: Staging dry-run succeeded and proxy reloaded cleanly with zero dropped requests.

### 2026-12-20 18:10 - Standardize container healthchecks across compose stack
- **[Agent]**: demo-agent / **[Host]**: dev-box
- **Change**: Configured `healthcheck` intervals, timeouts, and `depends_on: condition: service_healthy` between proxy and backend containers (see [[knowledge/docker-networking-guide]]).
- **Gotcha**: Avoid short `start_period` values on services that run startup index checks.
- **Verify**: Simulated cold boot brought proxy online only after upstream `/healthz` returned `200`.

### 2026-12-17 14:00 - Pin base image digests for reproducible builds
- **[Agent]**: demo-agent / **[Host]**: dev-box
- **Change**: Replaced floating `:latest` tags with pinned minor versions and documented rebuild steps in [[knowledge/ci-release-checklist]].
- **Gotcha**: Floating base tags can silently alter OpenSSL or SQLite versions between releases.
- **Verify**: Rebuilding the image twice produced identical dependency versions.

---
> **Parent**: [[work-logs/00_INDEX]] | [[moc/00_MOC_Runbooks]]
