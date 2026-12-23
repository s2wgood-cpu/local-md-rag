---
title: "Hybrid RAG Roadmap"
type: project-spec
status: active
updated: 2026-12-23
tags: [projects, rag, fts5, embeddings]
---

# Hybrid RAG Roadmap

Architecture plan for pairing zero-dependency SQLite FTS5 lexical search with optional OpenAI-compatible vector rescue.

## Goals
- Keep strong exact-keyword queries at `0` network calls (`< 20ms`).
- Trigger hybrid rescue automatically when top-1 score or term coverage is weak.
- Related: [[work-logs/projects/search-engine|Search Engine Worklog]] · [[knowledge/sqlite-fts5-tuning|SQLite FTS5 Tuning]] · [[knowledge/local-embedding-setup|Local Embedding Setup]] · [[moc/00_MOC_Architecture|Architecture MOC]]
