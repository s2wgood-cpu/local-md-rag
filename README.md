# local-md-rag

[![CI](https://github.com/s2wgood-cpu/local-md-rag/actions/workflows/ci.yml/badge.svg)](https://github.com/s2wgood-cpu/local-md-rag/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/local-md-rag)](https://pypi.org/project/local-md-rag/)
![Python 3.9–3.13](https://img.shields.io/badge/python-3.9--3.13-blue)
![Dependencies: 0](https://img.shields.io/badge/dependencies-0-brightgreen)
![License: MIT](https://img.shields.io/badge/license-MIT-green)
[![Release](https://img.shields.io/github/v/release/s2wgood-cpu/local-md-rag)](https://github.com/s2wgood-cpu/local-md-rag/releases)

**A zero-dependency local Markdown AI memory layer for Claude Code, Cursor, Codex, Gemini CLI, and Obsidian.**

Built specifically for **50–5,000 personal & team Markdown notes** where running Docker, Qdrant, or Chroma is overkill — combining **Korean + English hybrid SQLite FTS5**, **2-Tier auto-rotating worklogs** (`## Active State` + `_prev.md` / `_YYYY-MM.md` so AI memory never rots), a **built-in stdio MCP server**, and a **3D Knowledge Observatory (`md-rag-ui`)** with zero external pip/npm dependencies. Runs 100% offline out of the box and optionally adds float16 vector search via any OpenAI-compatible `/v1/embeddings` server (Ollama, `llama.cpp`, LM Studio, vLLM, OpenAI).

[English](README.md) · [한국어](README.ko.md) · [Agent Rules](docs/AGENT_RULES_TEMPLATE.md) · [Benchmarks](docs/BENCHMARKS.md) · [Architecture](docs/ARCHITECTURE.md) · [Security](SECURITY.md) · [Changelog](CHANGELOG.md)

**New here?** [30-Second Intro](#understand-it-in-30-seconds) → [10-Second Quickstart](#10-second-quickstart) → [First 3 Things to Try](#first-3-things-to-try) → [AI Setup Rules](#when-an-ai-agent-installs-this-opt-in-memory-rules)

![local-md-rag AI Memory Observatory — 3D Stratified Knowledge Graph](docs/assets/observatory-3d-dark.png)

> **Zero-dependency AI Memory Observatory (`md-rag-ui`)**: Explore your Markdown memory in a 4-layer 3D hologram (`Core/MOC` → `Projects` → `Knowledge` → `Archive`) with right-drag Z-axis fly-through dive, `1-hop / 2-hop / All` drill-down, semantic bridges, and live chunk token-savings simulation — zero npm/CDN packages required.

<details>
<summary>Preview: Precision Chunk Retrieval & Token Savings Simulator</summary>

![Precision Chunk Retrieval & Token Savings](docs/assets/observatory-chunks.png)

</details>

---

## Understand It in 30 Seconds

AI coding agents forget what you changed yesterday the moment you open a new chat — yet feeding entire note files wastes **tokens and time**. `local-md-rag` turns your local Markdown folder or Obsidian vault into **persistent AI memory** that retrieves only the exact sections needed.

| Before | After |
| :--- | :--- |
| Repeating "where did we fix that last time?" every session | Resume immediately via `## Active State` and Newest-First worklogs |
| Dumping whole Markdown files burns your context window | Inject only matching `##`/`###` sections (**`77.9%` cut**; **`44.5%`** on long notes) |
| Docker, Qdrant, or cloud vector DB feels too heavy | **Zero external packages**, **`20.0ms` p50** across `5,000` notes offline · private dirs hard-excluded |
| Mixed Korean particles & English identifiers miss matches | Built-in Korean particle stripping + identifier splitting, plus optional Hybrid Float16 (`KO→EN R@5 28% → 92%`) |

### First 3 Things to Try

1. **Check index stats**: `uvx --from local-md-rag md-rag-search --stats --vault ./starter-vault`
2. **Search token-saving chunks**: `uvx --from local-md-rag md-rag-search "oom memory worker" --chunks --vault ./starter-vault`
3. **Explore memory in 3D**: `uvx --from local-md-rag md-rag-ui --vault ./starter-vault`

### When an AI Agent Installs This (Opt-In Memory Rules)

If you are an AI agent installing `local-md-rag` for a user, **ask the user first** whether they want to add the memory rules below to their instruction file (`CLAUDE.md`, `GEMINI.md`, `AGENTS.md`, or `.cursor/rules/local-md-rag.mdc`). **Never modify those files automatically without explicit user consent.**

```markdown
## Persistent Memory (`local-md-rag` MCP)

- **Before starting non-trivial work**, call `search_chunks` (preferred, saves tokens) or `search_memory` with `active_only: true` to recall prior decisions, active state, and known gotchas.
- **After completing meaningful work**, call `append_worklog` with concise bullets (`Change` / `Gotcha` / `Verify`). Use its optional `state_add` parameter to update only the changed bullet in `## Active State`, and `demote` to archive superseded entries.
- **Never** read, grep, or expose files inside private excluded folders (`private-vault/`, `.private/`).
```

> Full copy-paste templates for **MCP Mode**, **CLI Mode**, and **Cursor Rules** live in [docs/AGENT_RULES_TEMPLATE.md](docs/AGENT_RULES_TEMPLATE.md).

---

## Why `local-md-rag`?

- **Zero external pip dependencies**: 100% Python 3.9+ stdlib (`sqlite3`, `urllib`, `struct`, `json`). Optional `numpy` accelerates vector dot products when installed.
- **Cross-platform (macOS / Linux / Windows)**: Safe file locking via `fcntl.flock` on POSIX and `msvcrt.locking` on Windows (always exclusive on Windows, which is strictly safe).
- **Markdown as Single Source of Truth (SSOT)**: Delete `.local-md-rag/index.db` anytime and rebuild cleanly from plain Markdown files. Works standalone or inside an Obsidian vault.
- **2-Tier Auto-Rotating Worklogs**: Prevents AI memory bloat automatically. Active logs keep a compact `## Active State` snapshot plus the newest 8 entries (`<= 18KB`); older entries rotate losslessly to `_prev.md` (Tier 1) and split into `_YYYY-MM.md` once `_prev.md` exceeds 50 entries or `80KB` (Tier 2).
- **Bilingual English + Korean Hybrid FTS5**: Unicode NFC normalization, identifier splitting (`snake_case`, `kebab-case`, `camelCase`), Korean particle stripping + 2-grams, and multi-field BM25 weighting with tier and recency boosts.
- **Optional Hybrid Float16 Vector Search**: Connects to any OpenAI-compatible `/v1/embeddings` endpoint with `plain`, `embeddinggemma`, or `e5` prompt formatting. Zero HTTP calls when disabled or when FTS5 already has a strong hit (`score >= 28.0`); auto-rescues weak/zero FTS5 queries and falls back silently on timeout or offline servers.
- **Strict Private Vault Isolation**: Directories in `MD_RAG_PRIVATE_DIRS` (defaults always include `private-vault`, `.private`, `.local-md-rag`, `.obsidian`, `.trash`, `.git`, `node_modules`, `__pycache__`) are hard-excluded on both lexical and symlink-resolved paths at walk, read, index, search, embedding, and audit time.
- **Built-in Stdio MCP Server**: Pure stdlib JSON-RPC 2.0 MCP server exposing `search_memory`, `search_chunks`, `append_worklog`, `audit_vault`, and `vault_stats`.

---

## Verified Benchmarks (`v0.3.0`)

Measured on `macOS arm64` (Python `3.9.6`, SQLite `3.51.0`, stdlib-only run; optional live Hybrid Float16 measured via `embeddinggemma-2` Q8_0) — full methodology, non-saturated **Part D** tables, and honest trade-offs in [docs/BENCHMARKS.md](docs/BENCHMARKS.md):

| Metric | Baseline / Setup | `local-md-rag` (`v0.3.0`) |
| :--- | :--- | :--- |
| Part A — Korean inflected Recall@1 (`ko_inflected`) | `0.0%` (`unicode61 AND`) / `90.0%` (`unicode61 OR`) | **`100.0%`** (`MRR 1.0000`, `0` leaks) |
| Part B — Context payload (`--chunks`, k=5 vs top-3 full) | `289,824` chars (50 queries) | **`64,006` chars (`77.9%` cut, `74.0%` hint hit)** |
| Part C — `5,000`-note cold build / 1-file inc. sync | `v0.2.0`: `1.69s` / `152.9ms` | **`1.49s` / `60.4ms` (`2.53×` faster `os.scandir`)** |
| Part C — `5,000`-note FTS5 search & Vec384 scan | `15,000` synthetic chunks | **`20.0ms` p50 / `24.2ms` p95 · `127.6ms` stdlib**\*\* |
| Part D — 500-note realistic corpus (offline FTS5) | `unicode61 OR`: `56.7%` R@1 / `0.0%` KO→EN | **`61.1%` R@1 / `75.6%` R@5 (`MRR 0.6689`)** |
| Part D — Live Hybrid Float16 (91-note subset, 100q) | FTS5 KO→EN: `12.0%` R@1 / `28.0%` R@5 | **`56.0%` R@1 / `92.0%` R@5 (`+64 pp` KO→EN)**\* |
| Part D — Long-section chunk cap (`raw` vs `900` chars) | `484,318` chars full top-3 (80 pos q) | **`18.0%` raw → `44.5%` capped (`81.1%` hint hit)** |

*\*Overall Hybrid Float16 on the 91-note subset rose `62.2% → 72.2%` R@1 and `75.6% → 93.3%` R@5 (`0` `private-vault/` leaks; `en_paraphrase` dipped slightly and forced `semantic=True` reduced OOB suppression — see [docs/BENCHMARKS.md](docs/BENCHMARKS.md)). \*\*NumPy `1.26.4` reference from `v0.2.0`: `0.88ms` p50.*

Reproduce locally:

```bash
PYTHONPATH=src python3 benchmarks/run_benchmark.py --scales 100,1000,5000
```

### When to use `local-md-rag` vs dedicated vector DBs

- **Best fit (`local-md-rag`)**: **50–5,000** personal & team Markdown/Obsidian notes, single-machine AI coding memory (Claude Code / Cursor / Codex / Gemini CLI), zero-daemon offline workflows, and auto-rotating project worklogs.
- **Bilingual precision without a model server**: Exact identifier splitting + Korean particle stripping out of the box, with optional OpenAI-compatible embeddings when you want semantic rescue.
- **Honest limit — use Chroma / Qdrant / pgvector / LanceDB when**: You need **50,000+** documents, multi-tenant ACLs, distributed replication, or approximate nearest-neighbor (ANN) indexes at enterprise scale.

---

## 10-Second Quickstart

### Option A: PyPI Quickstart (`uvx` / `pip`)

```bash
# Fastest — run MCP server directly from PyPI with uvx (no clone or install needed)
uvx --from local-md-rag md-rag-mcp --vault /path/to/vault

# Or install CLI tools from PyPI
pip install local-md-rag
# Optional NumPy acceleration for float16 vector search
pip install "local-md-rag[numpy]"
```

*(Tip: to run the latest unreleased `main` branch instead, use `pip install git+https://github.com/s2wgood-cpu/local-md-rag.git`.)*

### Option B: Editable Install & Bundled `./starter-vault` Walkthrough

```bash
git clone https://github.com/s2wgood-cpu/local-md-rag.git
cd local-md-rag
pip install -e .

# 1. Search the bundled starter vault (100% offline SQLite FTS5)
md-rag-search "oom memory worker" --vault ./starter-vault

# 2. Extract precision ##/### section chunks (saves agent tokens)
md-rag-search "redis cache" --chunks --vault ./starter-vault

# 3. Verify index stats (secret_vault_count is always 0)
md-rag-search --stats --vault ./starter-vault

# 4. Run the read-only vault health auditor
md-rag-audit --vault ./starter-vault

# 5. Append a worklog entry (creates/updates Active State + Auto-Rotates)
md-rag-log --vault ./starter-vault -m sample-api \
  -t "Add connection pool cap" --agent "claude-code" \
  --state-add '- **DB Pool**: max 20 connections with 5s timeout' \
  -b $'- **Change**: Set SQLAlchemy pool_size=20 and pool_timeout=5\n- **Gotcha**: Burst traffic leaked idle connections under old defaults\n- **Verify**: Staging soak test held steady at 14 active connections'

# 6. Launch the local AI Memory Observatory & interactive graph UI
md-rag-ui --vault ./starter-vault --open
```

### Option C: Zero-Install (No `pip` Required)

```bash
PYTHONPATH=src python3 -m local_md_rag.search "oom memory" --vault ./starter-vault
PYTHONPATH=src python3 -m local_md_rag.auditor --vault ./starter-vault
PYTHONPATH=src python3 -m local_md_rag.log_append --vault ./starter-vault --help
PYTHONPATH=src python3 -m local_md_rag.mcp_server --vault ./starter-vault
PYTHONPATH=src python3 -m local_md_rag.web_ui --vault ./starter-vault --open
```

---

## CLI Commands

| Command | Purpose |
| :--- | :--- |
| `md-rag-search` | Offline SQLite FTS5 & optional hybrid vector search (`--chunks`, `--stats`, `--embed-sync`) |
| `md-rag-log` | Lock-safe Newest-First worklog appender with `## Active State` and 2-Tier Auto-Rotate |
| `md-rag-audit` | Read-only vault health auditor (orphans, broken links, oversized logs, ordering) |
| `md-rag-mcp` | Zero-dependency stdio JSON-RPC 2.0 MCP server for AI coding agents |
| `md-rag-ui` | Local AI Memory Observatory & interactive knowledge graph web UI |

---

## `md-rag-ui` — Local AI Memory Observatory

Launch a visual, zero-dependency, offline-first observatory over your local vault with a single command:

```bash
md-rag-ui --vault /path/to/vault --open

# Hardened mode (v0.2.0): require auth token and block mutating endpoints
md-rag-ui --vault /path/to/vault --token "$SECRET" --read-only
```

- **Zero-Dependency 2D / 3D Stratified Depth Graph**: Explore wikilinks alongside **Semantic Bridges** across 4 hologram layers (`Core/MOC → Projects → Knowledge → Archive`) with smooth orbit projection, right-drag Z-axis fly-through dive (with near-plane clipping), adjustable layer depth, and interactive `1-hop / 2-hop / All` drill-down.
- **Live Search Trace Lighting**: Type in the global search bar to light up matching notes directly on the graph and step through hits in real time.
- **Precision Chunk & Token Savings Simulator**: Compare exact `##`/`###` chunk injection against full-note loading, inspect cosine scores, line ranges, and estimated token savings.
- **Project Active State Cards & Safe Demote**: Monitor rolling worklog entry/size thresholds, review `## Active State` snapshots, and safely demote outdated entries to `_prev.md` archives.
- **Vault Health Auditor**: Read-only structural checks for orphan notes, broken wikilinks, oversized logs, and worklog ordering warnings.
- **1-Click MCP Config Generator**: Copy ready-to-use JSON snippets for Claude Desktop, Cursor, Windsurf, Claude Code, and Antigravity, and probe optional embedding endpoint latency.
- **Security Hardening (`v0.3.0`) & Offline-First**: Pure Python stdlib HTTP server and vanilla ES modules (`graph-math.js`, `graph-layout.js`, `graph-render.js`, `app-api.js`) with zero bundler/CDN calls, strict security headers (`Content-Security-Policy`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`), SSRF default-deny for `.md-rag.json` embedding URLs (`MD_RAG_TRUST_VAULT_CONFIG=1` opt-in) plus metadata/link-local IP blocking, bounded concurrency semaphore (`32` in-flight → `503`), per-IP rate limiting (`300/min`, burst `80` → `429` with `Retry-After`), optional `--token` / `MD_RAG_UI_TOKEN` auth, `--read-only` mode (blocks `/api/sync`, `/api/worklogs/demote`, `/api/test-embed`), and subpath-safe mounting (`/` or `/memory/`).

---

## MCP Server Setup (1-Line & Config Snippets)

The built-in stdio MCP server (`md-rag-mcp`) exposes 5 tools:

| Tool | Purpose |
| :--- | :--- |
| `search_memory` | Ranked note search (FTS5 + optional semantic rescue) |
| `search_chunks` | Token-saving `##`/`###` section retrieval with line ranges |
| `append_worklog` | Lock-safe Newest-First log append + `state_add` + `demote` + 2-Tier Auto-Rotate |
| `audit_vault` | Read-only check for orphans, broken wikilinks, oversized logs, and ordering |
| `vault_stats` | Note counts, chunk counts, category distribution, and private exclusion check |

### Read-Only MCP Mode (`v0.2.0`)

Add `--read-only` to hide and block `append_worklog` while opening SQLite in read-only mode (ideal for untrusted agents or audit-only sessions):

```bash
md-rag-mcp --vault /path/to/your-vault --read-only
```

### Claude Code

```bash
# Via uvx (no global install)
claude mcp add local-md-rag -- uvx --from local-md-rag md-rag-mcp --vault /path/to/your-vault

# Or if installed via pip
claude mcp add local-md-rag -- md-rag-mcp --vault /path/to/your-vault
```

### Claude Desktop (`claude_desktop_config.json`)

```json
{
  "mcpServers": {
    "local-md-rag": {
      "command": "uvx",
      "args": ["--from", "local-md-rag", "md-rag-mcp", "--vault", "/path/to/your-vault"]
    }
  }
}
```

### Cursor (`.cursor/mcp.json`)

```json
{
  "mcpServers": {
    "local-md-rag": {
      "command": "md-rag-mcp",
      "args": ["--vault", "/path/to/your-vault"]
    }
  }
}
```

*(Both `"command": "uvx"` with `["--from", "local-md-rag", "md-rag-mcp", ...]` and local `"command": "md-rag-mcp"` work in any MCP client. If running without `pip install` or `uvx`, set `"command": "python3"`, `"args": ["-m", "local_md_rag.mcp_server", "--vault", "/path/to/your-vault"]`, and `"env": {"PYTHONPATH": "/path/to/local-md-rag/src"}`.)*

---

## Optional Hybrid Vector Search (`/v1/embeddings`)

By default, `MD_RAG_EMBED_URL` is empty and **no network requests are ever made**. Should you turn on optional embeddings (e.g., `EmbeddingGemma 2` via `llama.cpp`)? Compare the trade-offs from our measured benchmarks ([docs/BENCHMARKS.md](docs/BENCHMARKS.md)):

| Dimension | Offline FTS5 Only (Default) | Hybrid Float16 (`EmbeddingGemma 2` Q8_0) |
| :--- | :--- | :--- |
| **Setup & extra RAM** | Zero setup · **`0 MB`** extra | Local server + `296 MB` model (`~626.5 MiB` RSS on POCO F1) |
| **Query latency (91-note Part D)** | **`~6 ms`** mean (`~10 ms` p95) | **`~217 ms`** mean (`~295 ms` p95, LAN CPU, forced `semantic=True`) |
| **KO → EN cross-lingual recall (`R@5`)** | `28.0%` (`R@1 12.0%`) | **`92.0%`** (`R@1 56.0%`, **`+64 pp`**) |
| **Overall recall (`R@1` / `R@5`)** | `62.2%` / `75.6%` | **`72.2%`** / **`93.3%`** |
| **Trade-off to know** | Misses paraphrased / cross-language concepts | Under `v0.3.0` forced `semantic=True`, `en_paraphrase` R@1 slipped `60% → 48%` and OOB suppression dropped `60% → 0%` *(mitigated in `v0.3.1` with `DEFAULT_MIN_COSINE=0.42` and adaptive FTS5-dominant blending)* |
| **Best for** | Code/identifier lookup, same-language notes, instant zero-daemon CLI | Mixed Korean + English notes, vague/paraphrased queries, long-term memory recall |

To enable hybrid float16 chunk vectors, configure any OpenAI-compatible server:

### Ollama (`nomic-embed-text`)

```bash
ollama pull nomic-embed-text
export MD_RAG_EMBED_URL="http://localhost:11434/v1"
export MD_RAG_EMBED_MODEL="nomic-embed-text"
export MD_RAG_EMBED_PROMPT_STYLE="plain"
md-rag-search --embed-sync --vault ./starter-vault
```

### `llama.cpp` (`EmbeddingGemma 2`)

```bash
export MD_RAG_EMBED_URL="http://localhost:18082"
export MD_RAG_EMBED_PROMPT_STYLE="embeddinggemma"
md-rag-search --embed-sync --vault ./starter-vault
```

> **Low-memory real-world example (`POCO F1`, CPU-only)**: We run `embeddinggemma-2-Q8_0.gguf` (`296 MB`) continuously on a 2018 **POCO F1** (Snapdragon 845, `5.4 GiB` usable RAM, Debian 13 / Mobian, CPU-only, `-t 4 -c 2048 -b 512 -ub 512`). Measured resident memory (`RSS`) of `llama-server` is only **`626.5 MiB`** (`11.2%` of RAM, leaving **`4.4 GiB` available**), and float16 vector packing halves index memory vs float32 — so keeping it running on a regular laptop or mini PC uses virtually negligible RAM.
>
> ```bash
> llama-server -m embeddinggemma-2-Q8_0.gguf --embeddings --pooling mean \
>   --host 127.0.0.1 --port 18082 -c 2048 -b 512 -ub 512 -t 4 --no-ui
> ```

### OpenAI (`text-embedding-3-small`)

```bash
export MD_RAG_EMBED_URL="https://api.openai.com/v1"
export MD_RAG_EMBED_MODEL="text-embedding-3-small"
export MD_RAG_EMBED_API_KEY="sk-your-key"
export MD_RAG_EMBED_PROMPT_STYLE="plain"
md-rag-search --embed-sync --vault ./starter-vault
```

### Strict Category Filtering & Fallback

```bash
# Filter strictly to a single universal domain category (infra, dev, incident, docs, product, research)
# Note: --category-only matches notes/chunks indexed by --embed-sync
md-rag-search "memory leak" --category incident --category-only --vault ./starter-vault

# Force pure FTS5 even when an embedding endpoint is configured
md-rag-search "redis cache" --no-semantic --vault ./starter-vault
```

---

## Environment Variables

| Variable | Default | Description |
| :--- | :--- | :--- |
| `MD_RAG_VAULT` | `./starter-vault` (if present) else CWD | Vault root directory (`--vault` overrides) |
| `MD_RAG_DB` | `<vault>/.local-md-rag/index.db` | SQLite index path (`chmod 0600` on POSIX) |
| `MD_RAG_PRIVATE_DIRS` | *(merged with defaults)* | Extra comma-separated excluded folder names. Defaults always include `private-vault`, `.private`, `.local-md-rag`, `.obsidian`, `.trash`, `.git`, `node_modules`, `__pycache__` |
| `MD_RAG_WORKLOG_DIR` | `work-logs` *(auto-detects `작업-로그`)* | Worklog root directory inside vault |
| `MD_RAG_LOCALE_PRESET` | `default` *(auto-detects `ko`)* | Vault convention preset: `default` (pure English) or `ko` (opt-in Korean Obsidian worklog conventions) |
| `MD_RAG_UI_TOKEN` | `""` | Optional bearer / `X-MD-RAG-Token` auth token for `md-rag-ui` `/api/*` endpoints (`--token` overrides) |
| `MD_RAG_EMBED_URL` | `""` *(offline)* | Single OpenAI-compatible base URL or `/v1/embeddings` URL |
| `MD_RAG_EMBED_URLS` | `""` *(offline)* | Comma-separated failover embedding URLs |
| `MD_RAG_EMBED_API_KEY` | `""` | Optional Bearer token for embedding API |
| `MD_RAG_EMBED_MODEL` | `""` | Optional `"model"` payload field (omitted if empty) |
| `MD_RAG_EMBED_PROMPT_STYLE` | `plain` | `plain`, `embeddinggemma`, or `e5` |
| `MD_RAG_EMBED_TIMEOUT_MS` | `950` | Query embedding timeout budget in milliseconds |
| `MD_RAG_TRUST_VAULT_CONFIG` | `""` *(deny)* | Set to `1` to opt into trusting `embed_url`/`embed_urls` inside `<vault>/.md-rag.json` (SSRF default-deny in `v0.3.0`) |
| `MD_RAG_NO_SEMANTIC` | `""` | Set to `1` to disable all semantic HTTP calls |
| `MD_RAG_NO_LOG` | `""` | Set to `1` to disable query telemetry in `query_log` |

### Per-Vault Config (`.md-rag.json`)

Optionally place a `.md-rag.json` file at the root of your vault to pin defaults without environment variables (CLI flags and env vars still take precedence). Leave `embed_url` / `embed_urls` omitted to stay 100% offline:

```json
{
  "locale_preset": "default",
  "private_dirs": ["secrets", "personal-notes"],
  "worklog_dir": "work-logs",
  "embed_url": "http://localhost:11434/v1",
  "embed_urls": ["http://localhost:11434/v1", "http://localhost:18082"],
  "embed_model": "nomic-embed-text",
  "embed_prompt_style": "plain"
}
```

> **Locale preset (`v0.2.0`)**: The default preset is pure English. Set `MD_RAG_LOCALE_PRESET=ko` or `"locale_preset": "ko"` in `.md-rag.json` to opt into Korean Obsidian worklog conventions (also auto-detected when only `작업-로그/` exists).

---

## Modular Architecture & CI Matrix (`v0.3.0`)

- **Clean modular internals**: Split monolithic search and embedding code into focused stdlib modules (`search_tokenizer.py`, `search_index.py`, `search_ranking.py`, `chunking.py`), and split the Web Observatory UI into zero-bundler ES modules (`graph-math.js`, `graph-layout.js`, `graph-render.js`, `app-api.js`).
- **Automated 3-OS CI & release gate** (`publish.yml` gated on `ci.yml`):

| Runner OS | Python Versions | Extra Checks |
| :--- | :--- | :--- |
| `Ubuntu` (`ubuntu-24.04` / `ubuntu-latest`) | `3.9`, `3.11`, `3.13` (+ `3.13` w/ `numpy`) | `ruff`, `mypy`, `node --check`, `coverage >= 70%`, `build` + `twine` + wheel data |
| `Windows` (`windows-latest`) | `3.9`, `3.11`, `3.13` | stdlib unit tests + CLI smoke (`search --stats`, `audit`) |
| `macOS` (`macos-latest`) | `3.11`, `3.13` | stdlib unit tests + CLI smoke (`search --stats`, `audit`) |

## Running Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

---

## License

[MIT License](LICENSE) — Copyright (c) 2026 local-md-rag contributors.
