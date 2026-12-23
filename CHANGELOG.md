# Changelog

All notable changes to `local-md-rag` are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.3.1] - 2026-12-23

### Added
- **Minimum Cosine Cutoff (`min_cosine`)**: Added `DEFAULT_MIN_COSINE = 0.42` and `get_min_cosine()` (`override > MD_RAG_MIN_COSINE > DEFAULT_MIN_COSINE`) with `math.isfinite()` guard and `[0.0, 1.0]` clamping in `semantic.py`. Threaded `min_cosine` through `search_vault()` into both chunks and docs semantic searches.
- **UI JS Unit Tests**: Added zero-dependency `node:test` suites (`tests/js/graph-math.test.mjs`, `tests/js/app-api.test.mjs`) with Node ESM global guards in `app-api.js`, wired into `.github/workflows/ci.yml`.
- **Benchmark Harness Clarity**: Separated `secret_leak_count` (actual `private-vault/` leaks) from `canary_false_positive_count` (opaque canary OOB hits) across JSON and Markdown Part A/D tables, and added `local_md_rag_hybrid_auto` (`semantic=None`) alongside `local_md_rag_hybrid_f16` (`semantic=True`).

### Changed
- **Adaptive FTS5-Dominant Hybrid Blending**: Aligned `_sem_points()` in `search.py` with `is_weak_or_zero` so weak/low-coverage/zero-hit FTS5 queries receive strong semantic rescue while strong FTS5 matches are no longer demoted by vector noise.

### Security
- **DNS-Resolution SSRF Filtering**: Extended `config.is_disallowed_embed_url()` to block AWS IPv6 IMDS (`fd00:ec2::254`), IPv4-mapped metadata (`::ffff:169.254.169.254`), and non-`localhost` hostnames resolving via `socket.getaddrinfo()` to metadata/link-local/loopback targets (keeping LAN/Tailscale hostnames allowed and failing open on offline DNS errors). Clarified in `SECURITY.md` that resolved IPs are not pinned for the subsequent HTTP connection.

## [0.3.0] - 2026-12-23

### Added
- **Modular Architecture**:
  - Split search and semantic internals into focused zero-dependency modules: `search_tokenizer.py`, `search_index.py`, `search_ranking.py`, and `chunking.py`.
  - Split Observatory Web UI JavaScript into zero-bundler ES modules: `graph-math.js`, `graph-layout.js`, `graph-render.js`, and `app-api.js`.
- **Non-Saturated Realistic Benchmark Suite (Part D)**:
  - Added `benchmarks/external_corpus.py` generating 500 deterministic bilingual EN/KO technical/ops notes (+1 excluded `private-vault/` canary) and 100 challenging queries across `en_paraphrase`, `ko_cross_paraphrase`, `multi_topic_trap`, `archive_history`, and `negative_oob`.
  - Extended `benchmarks/run_benchmark.py` with Part D evaluation, long-section chunk `raw` vs `capped(900)` comparison, `--embed-prompt-style`, `--embed-batch-size`, `--embed-timeout-ms`, `--part-d-notes`, and `--no-part-d`.
  - Recorded live `embeddinggemma-2` Q8_0 Hybrid Float16 vs offline FTS5 results (`ko_cross_paraphrase` Recall@5 `28.0% → 92.0%`, overall Recall@5 `75.6% → 93.3%`, with honest latency and OOB trade-offs documented in `docs/BENCHMARKS.md`).
- **CI Quality Gates**:
  - Added `mypy src/local_md_rag`, `node --check src/local_md_rag/ui_assets/*.js`, and `coverage >= 70%` gate to `ci.yml`, plus updated wheel verification for all split ES modules.
  - Gated `publish.yml` behind the full 3-OS CI workflow (`Ubuntu 3.9/3.11/3.13 + numpy`, `Windows 3.9/3.11/3.13`, `macOS 3.11/3.13`).

### Changed
- **Incremental Sync Performance**: Replaced `os.walk()` + per-file `stat()` traversal with iterative `os.scandir()` in `search_index.py`, cutting 5,000-note 1-file incremental sync from `152.90 ms` (`v0.2.0`) to `60.38 ms` (**2.53× faster**) and cold build from `1.688 s` to `1.492 s`.
- **Documentation**: Refreshed `docs/BENCHMARKS.md`, `README.md`, and `README.ko.md` with `v0.3.0` benchmark tables, modular layout, security hardening, and accurate CI runner matrix.

### Security
- **SSRF Default-Deny for Vault Config**: `.md-rag.json` `embed_url` / `embed_urls` are now ignored by default unless `MD_RAG_TRUST_VAULT_CONFIG=1` (or `trust_vault_config=True`) is explicitly set.
- **Metadata / Link-Local IP Filtering**: Blocked cloud-metadata, link-local, unspecified, and multicast targets (`169.254.0.0/16`, `fe80::/10`, `0.0.0.0`, `::`, `metadata.google.internal`, `metadata.goog`, including IPv4-mapped IPv6) across embedding config and Web UI `/api/test-embed`.
- **Web UI DoS Protection**: Added a bounded request concurrency semaphore (default `32` in-flight → HTTP `503`) and bounded-memory per-IP token bucket rate limiter (default `300/min`, burst `80`, max `1024` IPs → HTTP `429` with `Retry-After`).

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
