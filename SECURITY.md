# Security Policy

`local-md-rag` is designed to run locally over personal and engineering Markdown vaults. This document describes the project's security model, supported versions, and how to report vulnerabilities.

## Supported Versions

| Version | Supported |
| ------- | --------- |
| `0.3.x` | Yes |
| `< 0.3.0` | No (upgrade recommended) |

## Threat Model & Built-in Defenses

### 1. Private Directory Isolation
- Hard-excluded directory names are defined by `DEFAULT_PRIVATE_DIRS` (`private-vault`, `.private`, `.local-md-rag`, `.obsidian`, `.trash`, `.git`, `node_modules`, `__pycache__`).
- Defaults are **always merged** and cannot be disabled by `.md-rag.json` or `MD_RAG_PRIVATE_DIRS`; additional exclusions may only be appended.
- Exclusion checks normalize Unicode to **NFC** and apply case-folding (handling macOS NFD vs Linux/Windows NFC and case-insensitive filesystems).
- Both **lexical paths** and **symlink-resolved targets** are validated against the vault root and private directory list across walk, index, search, embed, graph, and audit paths.
- On POSIX systems, the SQLite index database is restricted to mode `0600` (owner read/write only).

### 2. Embedding Endpoint Trust Boundary
- Hybrid vector search is optional and disabled unless explicitly configured.
- An untrusted `embed_url` defined in a vault's `<vault>/.md-rag.json` **never** receives `MD_RAG_EMBED_API_KEY`; API keys are only sent to environment/CLI-configured endpoints.
- **SSRF default-deny**: `embed_url` / `embed_urls` in a vault's `.md-rag.json` are **ignored by default**. Set `MD_RAG_TRUST_VAULT_CONFIG=1` (or pass `trust_vault_config=True`) only for vaults you fully trust.
- **Metadata IP & DNS-resolution SSRF filtering**: Cloud-metadata, link-local, unspecified and multicast targets (`169.254.0.0/16`, `::ffff:169.254.169.254`, `fd00:ec2::254`, `fe80::/10`, `0.0.0.0`, `::`, `metadata.google.internal`, `metadata.goog`) are always rejected, even for env/CLI/trusted endpoints, and by `/api/test-embed`. Non-`localhost` hostnames are also pre-resolved via `socket.getaddrinfo()` to block metadata/link-local/loopback (`127.0.0.0/8`, `::1`) targets while keeping legitimate LAN/Tailscale hostnames (e.g., RFC1918) allowed (fail-open on offline DNS errors; note: does not pin the resolved IP for the subsequent HTTP connection).
- Embedding URLs are restricted to `http` and `https` schemes.
- `_NoRedirectHandler` blocks HTTP `30x` redirects to prevent SSRF pivots and credential/header leakage to unintended hosts.
- HTTP responses from embedding endpoints are capped at **16 MiB** to prevent memory exhaustion from oversized or hostile payloads.

### 3. Local Web UI (`md-rag-ui`) Defenses
- **DNS-rebinding guard**: Validates the HTTP `Host` header against loopback hosts when bound locally.
- **CSRF guard**: State-changing endpoints require the `X-MD-RAG-UI: 1` header and verify same-origin `Origin` headers.
- **Read-only mode (`--read-only`)**: Blocks mutating and outbound actions including index sync, worklog demotion, and `/api/test-embed`.
- **Optional token auth (`--token` / `MD_RAG_UI_TOKEN`)**: Protects UI API requests with header-based token authentication.
- **DoS protection**: A bounded concurrency semaphore (default 32 in-flight requests) returns `503` when saturated, and a per-client-IP token bucket (default 300/min, burst 80, bounded to 1024 tracked IPs) returns `429` with `Retry-After`.
- **Security headers**: Responses include strict Content Security Policy (CSP), `X-Content-Type-Options: nosniff`, and `X-Frame-Options: DENY`.

> [!WARNING]
> Do **not** bind `md-rag-ui` to `--host 0.0.0.0` (or any non-loopback interface) without configuring `--token` / `MD_RAG_UI_TOKEN` or placing it behind an authenticated reverse proxy (and TLS if crossing untrusted networks).

### 4. MCP Server (`md-rag-mcp`) Defenses
- Supports `--read-only` to disable the write tool (`append_worklog`) for untrusted or analysis-only agent sessions.
- All write paths enforce strict vault boundary checks, private-directory rejection, cross-platform file locking, and atomic LF writes.
- Logs diagnostics exclusively to `stderr` so `stdout` remains clean JSON-RPC 2.0.

## Reporting a Vulnerability

Please report security issues responsibly through **GitHub Security Advisories** on this repository:

- https://github.com/s2wgood-cpu/local-md-rag/security/advisories/new

If you cannot access Security Advisories, open a minimal issue at https://github.com/s2wgood-cpu/local-md-rag/issues requesting a private contact channel — do **not** post exploit details, private vault paths, or credentials in public issues.

Please include:
- Affected version and OS / Python version
- Surface (`search`, `log`, `audit`, `mcp`, `ui`, or `semantic`)
- Minimal reproduction steps and security impact

We will acknowledge reports as promptly as possible and coordinate a fix before public disclosure.
