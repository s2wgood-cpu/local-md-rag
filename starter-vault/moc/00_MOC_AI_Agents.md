---
title: "AI Agents MOC"
type: moc
status: active
updated: 2026-12-23
tags: [moc, agents, mcp, rag, evaluation]
---

# AI Agents MOC

Map of content for connecting coding agents to a local Markdown knowledge base with minimal token overhead and strict privacy boundaries.

> Parent: [[work-logs/00_INDEX|Work Log Index]]

## Active Agent Workstreams

- [[work-logs/projects/mcp-gateway|MCP Gateway]] — Stdio JSON-RPC 2.0 server exposing vault search and chunk retrieval tools.
- [[work-logs/projects/eval-pipeline|Eval Pipeline]] — Automated golden query benchmarks verifying Recall@3 and MRR.

## Core References

- [[knowledge/mcp-protocol-notes|MCP Protocol Notes]] — Framing, tool schemas, timeout guards, and read-only sandboxing.
- [[knowledge/local-embedding-setup|Local Embedding Setup]] — Configuring optional Ollama, `llama.cpp`, or OpenAI embedding endpoints.
- [[knowledge/prompt-caching-tokens|Prompt Caching & Token Budget]] — Using line-range chunk retrieval to cut context tokens by 85%+.

## Operating Principles

- Default to offline FTS5 retrieval; only invoke embeddings when query confidence is low.
- Never load full multi-kilobyte logs when a targeted heading chunk answers the question.
- Hard-exclude private directories at walk, index, search, and MCP response layers.
