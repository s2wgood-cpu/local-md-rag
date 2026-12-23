---
title: "Search Engine Work Log"
type: work-log
status: active
updated: 2026-12-23
tags: [search, sqlite, fts5, hybrid, bilingual]
---

# Search Engine

> Index: [[work-logs/00_INDEX|Work Log Index]] · Architecture: [[moc/00_MOC_Architecture|Architecture MOC]] · Archive: [[work-logs/archive/search-engine_prev|Legacy v0.0 Notes]]

## Active State

- **Index Backend**: Single-file SQLite WAL database using FTS5 with custom BM25 column weights
- **Tokenization**: Mixed English + Korean 2-gram fallback for partial substring and Hangul compound queries
- **Hybrid Rescue**: Optional float16 cosine reranking triggered only when top FTS5 score `< 28.0`
- **Latency**: Median lexical query under `12ms` on a 1,000-note synthetic vault

---

<!-- LOG_TOP -->

### 2026-12-23 09:40 - Gate hybrid embedding rescue behind FTS5 confidence threshold
- **[Agent]**: demo-agent / **[Host]**: dev-box
- **Change**: Skipped query embedding HTTP calls whenever the top FTS5 BM25 score is `>= 28.0`.
- **Gotcha**: Exact code identifiers and acronyms already rank first lexically; calling the embedding server adds ~80ms with zero precision gain (see [[knowledge/local-embedding-setup]]).
- **Verify**: Offline test suite confirmed zero outbound requests for strong lexical hits.

### 2026-12-21 16:05 - Tune bilingual EN+KO FTS5 weights and 2-gram indexing
- **[Agent]**: demo-agent / **[Host]**: dev-box
- **Change**: Raised title and alias column weights above body text and added 2-gram indexing for Hangul phrases (see [[knowledge/sqlite-fts5-tuning]]).
- **Gotcha**: Normalize all paths and queries to Unicode NFC so macOS NFD filenames still match NFC search terms.
- **Verify**: Queries like `메모리 부족` and `OOM killer` both surface `oom-memory-troubleshooting.md` at rank 1.

### 2026-12-19 11:20 - Replace linear file scan with incremental mtime sync
- **[Agent]**: demo-agent / **[Host]**: dev-box
- **Change**: Tracked file `mtime_ns` and byte size in `notes_meta` to re-index only modified Markdown files.
- **Gotcha**: Deleted notes must also prune stale rows from FTS5 and `chunk_embeddings` in the same transaction.
- **Verify**: Second sync with zero edits finishes in under 15ms.

---
> **Parent**: [[work-logs/00_INDEX]] | [[moc/00_MOC_Architecture]] | [[work-logs/archive/search-engine_prev]]
