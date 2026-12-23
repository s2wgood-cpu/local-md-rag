---
title: "MCP Gateway Work Log"
type: work-log
status: active
updated: 2026-12-23
tags: [mcp, json-rpc, agents, stdio, security]
---

# MCP Gateway

> Index: [[work-logs/00_INDEX|Work Log Index]] · Agents: [[moc/00_MOC_AI_Agents|AI Agents MOC]]

## Active State

- **Transport**: Stdio JSON-RPC 2.0 server with zero external runtime dependencies
- **Exposed Tools**: Read-only search, heading-level chunk retrieval, and vault health audit
- **Privacy Guard**: Hard-excludes private directories on both lexical paths and resolved symlinks
- **Token Policy**: Prefers targeted chunk slices over full-document dumps (see [[knowledge/prompt-caching-tokens]])

---

<!-- LOG_TOP -->

### 2026-12-23 11:15 - Enforce strict stdout hygiene for JSON-RPC framing
- **[Agent]**: demo-agent / **[Host]**: dev-box
- **Change**: Routed all diagnostic warnings and timing logs exclusively to `stderr` so `stdout` carries only valid JSON-RPC frames.
- **Gotcha**: Even a single stray print statement corrupts MCP client framing and disconnects the session (see [[knowledge/mcp-protocol-notes]]).
- **Verify**: Smoke test sent `initialize` and `tools/list` over stdio with zero parse errors.

### 2026-12-21 13:50 - Add line-range chunk slicing to search responses
- **[Agent]**: demo-agent / **[Host]**: dev-box
- **Change**: Wired heading chunk metadata from [[work-logs/projects/search-engine|Search Engine]] into the MCP response payload so agents request exact line ranges.
- **Gotcha**: Clamp returned chunk size with a sensible byte ceiling to avoid blowing out small model context windows.
- **Verify**: Sample lookup dropped payload size from ~12KB full-note read to ~900 bytes.

### 2026-12-18 15:25 - Document client configuration templates
- **[Agent]**: demo-agent / **[Host]**: dev-box
- **Change**: Added minimal stdio launch snippets with explicit `MD_RAG_VAULT` environment variables and zero shell wrappers.
- **Gotcha**: Use absolute interpreter paths when desktop clients launch subprocesses with a stripped `PATH`.
- **Verify**: Client handshake succeeded on clean shell environment.

---
> **Parent**: [[work-logs/00_INDEX]] | [[moc/00_MOC_AI_Agents]]
