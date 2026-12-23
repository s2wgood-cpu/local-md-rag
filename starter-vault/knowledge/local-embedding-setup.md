---
title: "Local Embedding Setup"
type: knowledge
status: active
updated: 2026-12-23
aliases: [embeddings, ollama, llama.cpp, vector search, 임베딩 설정]
tags: [embeddings, ollama, rag, config, vector]
summary: "Optional guide for enabling hybrid vector search with Ollama, llama.cpp, LM Studio, or OpenAI."
---

# Local Embedding Setup

Related: [[work-logs/00_INDEX|Work Log Index]] · [[moc/00_MOC_AI_Agents|AI Agents MOC]] · [[knowledge/sqlite-fts5-tuning|SQLite FTS5 Tuning]] · [[work-logs/projects/search-engine|Search Engine]]

`local-md-rag` runs 100% offline with SQLite FTS5 by default. You can optionally layer hybrid float16 vector search on top using any OpenAI-compatible `/v1/embeddings` endpoint.

## Ollama

```bash
ollama pull nomic-embed-text
export MD_RAG_EMBED_URL="http://localhost:11434/v1"
export MD_RAG_EMBED_MODEL="nomic-embed-text"
export MD_RAG_EMBED_PROMPT_STYLE="plain"
md-rag-search --embed-sync
```

## llama.cpp Server

Start `llama-server` with `--embedding` enabled, then point `MD_RAG_EMBED_URL` at it:

```bash
export MD_RAG_EMBED_URL="http://localhost:18082"
export MD_RAG_EMBED_PROMPT_STYLE="embeddinggemma"
md-rag-search --embed-sync
```

## OpenAI

```bash
export MD_RAG_EMBED_URL="https://api.openai.com/v1"
export MD_RAG_EMBED_MODEL="text-embedding-3-small"
export MD_RAG_EMBED_API_KEY="sk-your-key"
export MD_RAG_EMBED_PROMPT_STYLE="plain"
md-rag-search --embed-sync
```

## Fallback Behavior

- If `MD_RAG_EMBED_URL` is unset, zero HTTP requests are made.
- If the FTS5 top score is already strong (`>= 28.0`), query embedding is skipped for minimum latency.
- If the embedding server goes offline or exceeds `MD_RAG_EMBED_TIMEOUT_MS` (default `800`), `local-md-rag` silently falls back to FTS5 with exit code `0`.
