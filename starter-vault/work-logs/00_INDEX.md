---
title: "Work Log Index"
type: index
status: active
updated: 2026-12-23
tags: [index, worklog, memory, hub]
---

# Work Log Index

Central entry point for active project logs, maps of content, curated knowledge notes, and rotated archives in this demo vault.

## Maps of Content

- [[moc/00_MOC_Architecture|Architecture MOC]] — Search engine, stratified graph UI, deployment topology, and storage decisions.
- [[moc/00_MOC_Runbooks|Runbooks MOC]] — Incident response, container OOM mitigation, networking, and release checks.
- [[moc/00_MOC_AI_Agents|AI Agents MOC]] — MCP transport, hybrid embeddings, prompt caching, and evaluation workflows.

## Active Projects

- [[work-logs/projects/sample-api|Sample API]] — REST service deployment, Redis caching, and worker memory tuning.
- [[work-logs/projects/search-engine|Search Engine]] — SQLite FTS5 indexing, bilingual EN+KO tokenization, and hybrid vector rescue.
- [[work-logs/projects/mcp-gateway|MCP Gateway]] — Stdio JSON-RPC 2.0 server exposing safe read-only vault tools.
- [[work-logs/projects/observatory-ui|Observatory UI]] — Zero-dependency 3D stratified knowledge graph rendered on HTML Canvas.
- [[work-logs/projects/edge-deployments|Edge Deployments]] — Docker Compose stacks, reverse proxy routing, and automated TLS renewal.
- [[work-logs/projects/eval-pipeline|Eval Pipeline]] — Golden query regression suite tracking Recall@3 and MRR across releases.

## Knowledge Base

- [[knowledge/oom-memory-troubleshooting|OOM Memory Troubleshooting]] — Diagnosing and preventing Linux and Docker OOM kills.
- [[knowledge/local-embedding-setup|Local Embedding Setup]] — Connecting optional OpenAI-compatible `/v1/embeddings` servers.
- [[knowledge/sqlite-fts5-tuning|SQLite FTS5 Tuning]] — BM25 column weights, CJK 2-gram indexing, and WAL concurrency.
- [[knowledge/mcp-protocol-notes|MCP Protocol Notes]] — JSON-RPC 2.0 stdio lifecycle, tool schemas, and safety boundaries.
- [[knowledge/docker-networking-guide|Docker Networking Guide]] — Bridge vs host networking, container DNS, and healthchecks.
- [[knowledge/ci-release-checklist|CI Release Checklist]] — Zero-dependency packaging, deterministic tests, and changelog discipline.
- [[knowledge/prompt-caching-tokens|Prompt Caching & Token Budget]] — Precision chunk injection versus full-file loading.

## Archives

- [[work-logs/archive/sample-api_prev|Sample API Archive]] — Rotated historical entries moved out of the active API log.
- [[work-logs/archive/search-engine_prev|Search Engine Archive]] — Legacy v0.0 keyword scanner notes prior to FTS5.
- [[work-logs/archive/legacy-vector-db-notes|Legacy Vector DB Notes]] — Why external vector servers were replaced with single-file SQLite.
