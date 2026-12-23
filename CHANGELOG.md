# Changelog

All notable changes to `local-md-rag` are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.2.0] - 2026-12-23

### Added
- **CI/CD & Packaging**:
  - Added 3-OS × 3-Python GitHub Actions CI matrix (`ubuntu-latest`, `macos-latest`, `windows-latest` × Python `3.9`, `3.11`, `3.13`), plus dedicated `numpy` extra test job and `ruff` / `build` / `twine` wheel-contents check.
  - Added PyPI Trusted Publishing (OIDC) release workflow triggered on `v*` tags (`.github/workflows/publish.yml`).
  - Added PEP 561 `py.typed` marker and included it in wheel package data.
  - Added `dev` optional dependency group (`ruff`, `build`, `twine`) and `[tool.ruff]` configuration.
- **Reproducible Benchmarks**:
  - Added reproducible KO/EN retrieval quality and indexing scale benchmark suite under `benchmarks/`.
- **Security & Access Controls**:
  - Added `--read-only` flag to `md-rag-mcp` to disable `append_worklog`.
  - Added optional `--token` / `MD_RAG_UI_TOKEN` header authentication and strict CSP headers to `md-rag-ui`.
- **OSS Governance & Internationalization**:
  - Added `SECURITY.md`, `CHANGELOG.md`, `CONTRIBUTING.md`, GitHub issue templates, and PR template.
  - Added opt-in locale presets for internationalized workflows.

### Changed
- Sharpened package metadata description and URLs (`Changelog`, `Security`) in `pyproject.toml`.
- Capped semantic bridge generation for large vaults to keep 3D Observatory rendering responsive.

### Fixed
- **Windows Locking**: Fixed 0-byte `msvcrt` file-locking race condition.
- **Embedding Safety**: Enforced a 16 MiB response size cap on embedding endpoint HTTP responses.
- **Read-Only UI**: Blocked `/api/test-embed` when `md-rag-ui` runs in `--read-only` mode.
- **3D Observatory UX**: Fixed pointer-capture handling during 3D graph interactions.

## [0.1.1] - 2026-12-23

### Security & Fixes
- Hardened private-directory exclusion propagation across indexing, search, graph, audit, and embedding paths.
- Tightened MCP UI schema, read-only mode enforcement, and WCAG/3D Observatory UX polish.

## [0.1.0] - 2026-12-23

### Added
- Initial release of `local-md-rag` with zero external runtime dependencies.
- Bilingual (KO/EN) SQLite FTS5 Markdown search (`md-rag-search`) with term-coverage rescue guard and archival-intent tier weights.
- Cross-platform locked Newest-First worklog appender with 2-Tier Auto-Rotate (`md-rag-log`).
- Read-only vault hygiene auditor (`md-rag-audit`).
- Built-in stdio JSON-RPC 2.0 MCP server (`md-rag-mcp`).
- Zero-dependency local Web UI & 3D stratified depth Observatory (`md-rag-ui`) with interactive knowledge graph, 1/2-hop drill-down, and Z-axis fly-through camera.
- Optional stdlib-only OpenAI-compatible hybrid vector search with failover TTL and model-change re-embedding (`numpy` optional accelerator).
- 4-layer `starter-vault` and repository documentation.
