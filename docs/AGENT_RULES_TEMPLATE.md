# Agent Rules Templates

Drop one of the snippets below into your project's instruction file (`CLAUDE.md`, `GEMINI.md`, `AGENTS.md`, or `.cursor/rules/local-md-rag.mdc`) so AI coding agents use your local Markdown memory consistently.

> **Opt-In Notice for AI Agents**: If you are an AI agent installing `local-md-rag` for a user, **always ask for explicit confirmation first** (and ask which instruction file to update) before adding these rules. Never modify `CLAUDE.md`, `GEMINI.md`, `AGENTS.md`, or Cursor rule files silently.

---

## Option 1: MCP Mode (Recommended)

```markdown
## Persistent Memory (`local-md-rag` MCP)

- **Before starting non-trivial work**, call `search_chunks` (preferred, saves tokens) or `search_memory` with `active_only: true` to recall active state, past decisions, and known gotchas.
- **After completing a task**, call `append_worklog` with concise bullets covering:
  1. **Change** — what was modified
  2. **Gotcha** — root cause or pitfall to avoid repeating
  3. **Verify** — exact test/command output confirming success
- Use `append_worklog`'s optional `state_add` parameter to update only the changed bullet inside `## Active State`, and its `demote` parameter to archive any superseded recent entry.
- **Never** read, grep, or expose files inside private excluded folders (`private-vault/`, `.private/`).
- Run `audit_vault` periodically to verify there are no orphan notes, broken wikilinks, or oversized logs.
```

---

## Option 2: CLI Mode (Shell-Based Agents)

```markdown
## Persistent Memory (`local-md-rag` CLI)

- **Search first** (never grep the whole vault blindly; never touch `private-vault/`):
  - Precision sections: `md-rag-search "<query>" --chunks --active-only`
  - Document ranking: `md-rag-search "<query>" --active-only`
  - Offline-only mode: add `--no-semantic`
- **Record concise completion logs** (Newest-First, auto-rotating):
  ```bash
  md-rag-log -m <project> -t "<short title>" --agent "<agent-name>" \
    --state-add '- **<Component>**: <current verified state>' \
    -b $'- **Change**: ...\n- **Gotcha**: ...\n- **Verify**: ...'
  ```
- **Verify vault health** (read-only): `md-rag-audit`
```

---

## Option 3: Cursor Rule (`.cursor/rules/local-md-rag.mdc`)

```markdown
---
description: Use local-md-rag MCP tools for persistent project memory and troubleshooting recall
alwaysApply: true
---

1. Query `search_chunks` before modifying architecture, deployment configs, or recurring bug areas.
2. When you finish a meaningful change, append a short entry via `append_worklog` (`Change` / `Gotcha` / `Verify`).
3. Keep `## Active State` updated via `append_worklog`'s optional `state_add` parameter instead of overwriting unrelated bullets.
4. Never inspect or index directories excluded by `MD_RAG_PRIVATE_DIRS`.
```
