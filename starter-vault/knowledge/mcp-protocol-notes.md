---
title: "MCP Protocol Notes"
type: knowledge
status: active
updated: 2026-12-23
aliases: [mcp, json-rpc, stdio transport, tool schema]
tags: [mcp, json-rpc, protocol, agents, security]
summary: "Reference notes on JSON-RPC 2.0 stdio transport, clean tool schemas, and safety boundaries for local MCP servers."
---

# MCP Protocol Notes

Related: [[moc/00_MOC_AI_Agents|AI Agents MOC]] · [[work-logs/projects/mcp-gateway|MCP Gateway]] · [[knowledge/prompt-caching-tokens|Prompt Caching & Token Budget]]

## Stdio JSON-RPC 2.0 Framing

Local MCP servers communicate over `stdin` and `stdout` using newline-delimited JSON-RPC 2.0 messages.

- Reserve `stdout` strictly for valid JSON-RPC frames.
- Send all logs, warnings, and timing metrics to `stderr`.
- Respond cleanly to `initialize`, `tools/list`, and `tools/call` with explicit error codes (`-32601` unknown method, `-32602` invalid params).

## Tool Schema Design

Keep schemas narrow, strongly typed, and self-documenting:

- Provide sensible defaults (`limit: 5`, `active_only: false`).
- Return compact metadata (`path`, `title`, `score`, `line_range`, `snippet`) instead of giant raw document blobs.
- Accept an optional `--chunks` or section selector so agents can drill down selectively.

## Safety Boundaries

- Restrict all file access to the resolved vault root using canonical path checks (`Path.resolve()`).
- Reject symlink escapes and private directories before opening any file descriptor.
- Default MCP servers to read-only operations; keep write/append helpers explicitly opt-in and file-locked.
- Bound per-call execution time and response byte size so a single malformed query cannot stall the client.
