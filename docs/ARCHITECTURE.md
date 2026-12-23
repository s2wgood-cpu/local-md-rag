# Architecture

`local-md-rag` is designed around five principles: **zero required dependencies**, **human-readable Markdown SSOT**, **bounded active context**, **strict privacy isolation**, and **graceful hybrid retrieval**.

```text
Markdown Vault (SSOT)
 ├── work-logs/projects/*.md      (Active State + LOG_TOP, <= 8 entries / 18KB)
 ├── work-logs/archive/*_prev.md  (Tier-1 Archive, <= 50 entries / 80KB)
 ├── work-logs/archive/*_YYYY-MM.md (Tier-2 Monthly Archive)
 ├── knowledge/*.md               (Curated durable guides & troubleshooting)
 └── private-vault/               (Hard-excluded on walk, symlink, search, embed, audit)
            │
            ▼ (incremental mtime+size sync, chmod 0600 on POSIX)
   .local-md-rag/index.db         (Disposable SQLite cache)
     ├── notes_meta               (tier, tier_weight, title, tags, aliases, updated)
     ├── notes_fts                (FTS5 multi-field bilingual EN+KO hybrid index)
     ├── chunk_embeddings         (Optional IEEE 754 float16 BLOBs + category centroids)
     └── query_log                (Sliding-cap search telemetry)
```

## 1. Markdown SSOT + Disposable SQLite Index

All canonical knowledge and project history live in plain Markdown files with optional YAML frontmatter. SQLite (`index.db`) is strictly a derived cache:
- Every search runs a lightweight TTL-gated incremental sync (`mtime` + `size`).
- Deleting `index.db` never loses data.
- Rebuilding FTS5 (`--reindex`) preserves valid `chunk_embeddings` rows and prunes only deleted or excluded paths.
- On POSIX platforms, `index.db` is restricted to `0o600` (owner read/write only).

## 2. Bilingual EN + KO Hybrid FTS5 (`search.py`)

Standard SQLite `unicode61` handles English words well but struggles with Korean agglutinative particles and compound nouns. `local-md-rag` applies a lightweight stdlib tokenizer at index and query time:
- Unicode NFC normalization (eliminates macOS NFD vs Linux/Windows NFC mismatches).
- Identifier splitting (`snake_case`, `kebab-case`, `camelCase`, mixed alphanumeric/Hangul spans).
- Single trailing Korean particle stripping (`에서`, `으로`, `은`, `는`, `이`, `가`, etc.) when stem length `>= 2`.
- Hangul character 2-grams for compound-word recall.
- Universal bilingual tech synonyms (`oom`/`memory`/`메모리`/`램`, `docker`/`도커`, `auth`/`인증`/`로그인`, etc.).
- Weighted BM25 across 7 fields (`rel_path`, `title`, `aliases`, `tags`, `summary`, `headings`, `body`) multiplied by:
  - Tier weight (`active_core` 3.4, `active_knowledge` 2.8, `moc` 2.0, `active_project` 1.8, `other` 1.0, `archive` 0.45, `raw_archive` 0.15)
  - Group coverage & header match bonuses
  - Recency boost (`updated` or `mtime` within 30 days)
  - Archive-intent auto-detection (elevates `archive` tier when queries include words like `archive`, `previous`, `legacy`, `이전`, `아카이브`, `과거`).

## 3. Optional Hybrid Float16 Vector Search (`semantic.py`)

When `MD_RAG_EMBED_URL` (or `MD_RAG_EMBED_URLS`) is configured, `semantic.py` splits Markdown notes by `##` and `###` headings while ignoring fenced code blocks and preserving accurate 1-based `line_start` / `line_end` indices.

- **Endpoint normalization**: Handles base URLs (`http://localhost:18082`), `/v1` bases (`http://localhost:11434/v1`), and full `/v1/embeddings` paths without duplicating `/v1/v1/embeddings`.
- **Prompt styles**: `plain`, `embeddinggemma` (`task: search result | query:` / `title: ... | text: ...`), and `e5` (`query: ` / `passage: `).
- **Compact storage**: L2-normalized vectors are packed as IEEE 754 float16 (`struct.pack(f"<{dim}e", ...)`), halving disk and memory footprint compared to float32.
- **Shrink retry**: Automatically retries long single-item inputs at a smaller character cap on HTTP 400/500 responses from strict local servers (e.g., 512-token context limits).
- **Zero-overhead fast path**: Makes **zero HTTP calls** when:
  1. `MD_RAG_EMBED_URL` is empty or `MD_RAG_NO_SEMANTIC=1`,
  2. `chunk_embeddings` has no rows, or
  3. FTS5 top-1 score is already `>= 28.0` (unless `--semantic` or `--category` is requested).
- **Auto-rescue & RRF fusion**: Weak or zero-hit FTS5 queries invoke `embed_query_fast` within `MD_RAG_EMBED_TIMEOUT_MS` and fuse vector chunks using rank-aware RRF scoring. Any network error or timeout silently falls back to FTS5 with exit code `0`.
- **Strict category filtering**: `--category <name> --category-only` applies `WHERE top_category = ?` directly in SQL across 6 universal categories (`infra`, `dev`, `incident`, `docs`, `product`, `research`).

## 4. 2-Tier Auto-Rotating Worklogs (`log_append.py`)

AI agents frequently append to project logs concurrently. `log_append.py` protects log files with `locking.file_lock` (`fcntl.flock` on POSIX, `msvcrt.locking` on Windows) and keeps active files small:
1. **`## Active State` snapshot**: `--state-add` replaces matching bullet keys in-place while preserving unrelated lines; emits a non-blocking warning above 10 bullets or 3.5KB.
2. **`<!-- LOG_TOP -->` prepend**: Newest entries are inserted at the top. Pure-character guard (excluding URLs/links) defaults to 1,200 chars / 18 lines.
3. **`--demote <keyword>`**: Immediately moves matching superseded entries into `archive/<project>_prev.md`.
4. **Tier-1 rotation**: When active entries exceed `8` or file size exceeds `18KB`, oldest entries move losslessly to `archive/<project>_prev.md`.
5. **Tier-2 monthly rotation**: When `_prev.md` exceeds `50` entries or `80KB`, oldest entries split into `archive/<project>_YYYY-MM.md`.

## 5. Strict Private Vault Exclusion

Every directory name returned by `config.get_private_dirs()` is blocked in:
- Filesystem walking (`search._walk_vault_markdown`, `auditor.audit_vault`)
- Lexical path checks AND symlink-resolved path checks (prevents symlink escape attacks)
- SQLite cleanup during `sync_index` (purges any leaked rows if the DB was edited externally)
- Semantic search & chunk extraction

Defaults **always** include:
`private-vault`, `.private`, `.local-md-rag`, `.obsidian`, `.trash`, `.git`, `node_modules`, `__pycache__`.

Users can add extra folder names via `MD_RAG_PRIVATE_DIRS=secrets,personal,vault-lock`.

## 6. Zero-Dependency Stdio MCP Server (`mcp_server.py`)

`mcp_server.py` implements newline-delimited JSON-RPC 2.0 over `stdin`/`stdout` with zero external libraries. All diagnostic logs go exclusively to `stderr` to prevent protocol corruption on `stdout`.
