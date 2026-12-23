---
title: "Architecture MOC"
type: moc
status: active
updated: 2026-12-23
tags: [moc, architecture, search, infrastructure]
---

# Architecture MOC

Map of content covering local-first storage, bilingual search indexing, graph visualization, and container deployment architecture.

> Parent: [[work-logs/00_INDEX|Work Log Index]]

## Core Subsystems

- [[work-logs/projects/search-engine|Search Engine]] — Single-file SQLite FTS5 index with optional float16 vector fallback.
- [[work-logs/projects/observatory-ui|Observatory UI]] — Interactive 3D stratified knowledge graph using zero external frontend libraries.
- [[work-logs/projects/edge-deployments|Edge Deployments]] — Stateless edge containers fronted by a reverse proxy with automated TLS.

## Active Project Specs

- [[projects/rag-hybrid-roadmap|Hybrid RAG Roadmap]] · [[projects/mcp-client-matrix|MCP Client Matrix]] · [[projects/graph-3d-engine|3D Graph Engine Spec]] · [[projects/edge-deploy-spec|Edge Deployment Spec]] · [[projects/eval-benchmark-plan|Eval Benchmark Plan]]

## Technical Guides

- [[knowledge/sqlite-fts5-tuning|SQLite FTS5 Tuning]] — Column weighting, WAL read concurrency, and bilingual 2-gram tokens.
- [[knowledge/docker-networking-guide|Docker Networking Guide]] — Isolated bridge networks, service DNS, and readiness probes.

## Design Decisions & Archives

- [[work-logs/archive/legacy-vector-db-notes|Legacy Vector DB Notes]] — Decision record explaining why external vector daemons were retired in favor of embedded SQLite + float16 blobs.
