---
title: "Prompt Caching & Token Budget"
type: knowledge
status: active
updated: 2026-12-23
aliases: [prompt caching, token savings, chunk injection, context window]
tags: [tokens, rag, llm, caching, context]
summary: "Why precision heading-level chunk retrieval beats full-file loading and saves 85%+ of context tokens."
---

# Prompt Caching & Token Budget

Related: [[moc/00_MOC_AI_Agents|AI Agents MOC]] · [[knowledge/mcp-protocol-notes|MCP Protocol Notes]] · [[work-logs/projects/mcp-gateway|MCP Gateway]] · [[work-logs/projects/eval-pipeline|Eval Pipeline]]

## Full-File Loading vs Precision Chunks

| Strategy | Typical Payload | Noise Ratio | Best For |
| --- | --- | --- | --- |
| Full-file injection | 4,000–12,000 bytes | High (stale entries, unrelated sections) | First-time deep edits |
| Top-3 heading chunks | 600–1,400 bytes | Low (exact matching `##` / `###` section) | Q&A, debugging, runbooks |
| Line-range drill-down | 300–900 bytes | Minimal | Pinpoint follow-up checks |

Passing only the relevant `##` / `###` section typically reduces retrieved prompt tokens by **85%+** while improving answer precision because the model is not distracted by older log entries.

## Practical Chunking Rules

- Split Markdown documents cleanly on `##` and `###` boundaries so every section is self-contained.
- Keep frontmatter concise (`title`, `type`, `status`, `updated`, `tags`) so index snippets stay readable.
- Prefix each returned chunk with its `rel_path` and `start_line..end_line` range so agents can cite exact sources.

## Preserving Prompt Cache Hits

Keep stable system instructions and tool definitions at the front of the prompt, and append dynamic search chunks at the end. Changing dynamic chunks never invalidates the cached prefix.
