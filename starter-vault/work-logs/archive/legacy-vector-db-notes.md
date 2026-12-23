---
title: "Legacy Vector DB Notes"
type: work-log-archive
status: archived
updated: 2026-12-23
tags: [archive, vector-db, sqlite, architecture]
---

# Legacy Vector DB Notes

> **Architecture**: [[moc/00_MOC_Architecture|Architecture MOC]] · **Active log**: [[work-logs/projects/search-engine|Search Engine]]

Decision record capturing why this demo stack retired external vector database daemons in favor of single-file SQLite + float16 embedding blobs.

---

<!-- ARCHIVE_TOP -->

### 2026-12-08 16:40 - Replaced external vector DB daemon with SQLite float16 blobs
- **[Agent]**: demo-agent / **[Host]**: dev-box
- **Decision**: Stored optional normalized embeddings directly inside SQLite as packed `float16` blobs alongside the FTS5 index.
- **Why**: Running a separate container daemon consumed hundreds of megabytes of idle RAM, complicated local backups, and broke offline zero-dependency installs.
- **Tradeoff**: Exact brute-force cosine similarity over `float16` vectors is sub-millisecond for personal vaults (hundreds to low thousands of notes) while requiring zero extra services (see [[knowledge/local-embedding-setup]]).

### 2026-11-29 09:50 - Early vector server memory footprint test
- **[Agent]**: demo-agent / **[Host]**: dev-box
- **Finding**: Even an idle standalone vector database with 5,000 chunks allocated significantly more RAM than a single SQLite file mapped on demand.
- **Outcome**: Kept optional embedding servers strictly stateless (Ollama / `llama.cpp`) and persisted vectors inside the single local database file.

---
> **Parent**: [[moc/00_MOC_Architecture]] | [[work-logs/projects/search-engine]]
