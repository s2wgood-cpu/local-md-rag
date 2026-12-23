---
title: "Eval Pipeline Work Log"
type: work-log
status: active
updated: 2026-12-23
tags: [evaluation, benchmarks, recall, mrr, testing]
---

# Eval Pipeline

> Index: [[work-logs/00_INDEX|Work Log Index]] · Agents: [[moc/00_MOC_AI_Agents|AI Agents MOC]]

## Active State

- **Dataset**: 24 synthetic golden queries covering English acronyms, Korean phrases, and typo recovery
- **Metrics**: `Recall@3`, `MRR`, and estimated context token reduction vs full-file injection
- **Target Under Test**: [[work-logs/projects/search-engine|Search Engine]] lexical and hybrid modes
- **CI Integration**: Runs deterministically with zero network calls as part of [[knowledge/ci-release-checklist|CI Release Checklist]]

---

<!-- LOG_TOP -->

### 2026-12-23 11:45 - Add token savings regression metric to golden suite
- **[Agent]**: demo-agent / **[Host]**: dev-box
- **Change**: Measured total bytes returned by top-3 heading chunks versus reading the full matching Markdown files (see [[knowledge/prompt-caching-tokens]]).
- **Gotcha**: Compare UTF-8 byte counts consistently across runs so multi-byte Korean notes are not skewed by character length.
- **Verify**: Precision chunk mode achieved 86% average context reduction on the golden set.

### 2026-12-21 09:25 - Baseline Recall@3 and MRR for bilingual queries
- **[Agent]**: demo-agent / **[Host]**: dev-box
- **Change**: Split golden queries into EN exact, EN concept, and KO mixed subsets to spot tokenization regressions early.
- **Gotcha**: Always seed a fresh temporary SQLite file before each benchmark run so stale cache state cannot hide bugs.
- **Verify**: Lexical FTS5 baseline reached `Recall@3 = 0.92` and `MRR = 0.84` offline.

### 2026-12-18 12:10 - Enforce zero private canary leakage assertion
- **[Agent]**: demo-agent / **[Host]**: dev-box
- **Change**: Added an automated negative test querying the synthetic canary string from `private-vault/` and asserting zero hits.
- **Gotcha**: Test both direct searches and symlinked aliases so exclusion covers canonical resolved paths.
- **Verify**: Canary query returned `0` results across CLI, library, and graph extraction.

---
> **Parent**: [[work-logs/00_INDEX]] | [[moc/00_MOC_AI_Agents]]
